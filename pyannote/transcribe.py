"""
Bước 4: phiên âm bằng faster-whisper, có timestamp từng từ.

    python transcribe.py                                  # large-v3-turbo, tiếng Việt
    python transcribe.py --model medium
    python transcribe.py --model path/to/PhoWhisper-large-ct2
    python transcribe.py --prompt "Cuộc họp giữa anh Nam và chị Lan về ngân sách đề tài."

Mô hình PhoWhisper (VinAI) ở định dạng HF Transformers; muốn dùng với
faster-whisper cần chuyển sang CTranslate2:
    ct2-transformers-converter --model vinai/PhoWhisper-large \
        --output_dir PhoWhisper-large-ct2 --quantization float16

Kết quả (trong output/<tên>/):
  transcript.txt : [start -> end] câu       (định dạng cũ)
  words.json     : danh sách câu kèm từng từ (start, end, word, probability)

Không tự cắt đoạn 30 s: faster-whisper tự xử lý audio dài; tự cắt có chồng
lấn sẽ làm câu ở chỗ nối bị phiên âm hai lần.
"""

import argparse
import json
import os
import re
import site
import sysconfig
from pathlib import Path


def add_cuda_dll_dirs():
    """
    Windows: CTranslate2 (lõi của faster-whisper) cần cublas64_12.dll và cuDNN 9
    nhưng không tự tìm trong môi trường ảo. Thêm các thư mục DLL có sẵn vào
    đường dẫn tìm kiếm trước khi import faster_whisper:
      - site-packages/nvidia/*/bin  (pip install nvidia-cublas-cu12 nvidia-cudnn-cu12)
      - site-packages/torch/lib     (torch bản CUDA 12 kèm sẵn các DLL này)
    """
    if os.name != "nt":
        return
    roots = set(site.getsitepackages()) | {sysconfig.get_paths()["purelib"]}
    dirs = []
    for r in map(Path, roots):
        dirs += [p for p in (r / "nvidia").glob("*/bin") if p.is_dir()]
        if (r / "torch" / "lib").is_dir():
            dirs.append(r / "torch" / "lib")
    for d in dirs:
        os.add_dll_directory(str(d))
        os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


add_cuda_dll_dirs()

from faster_whisper import WhisperModel  # noqa: E402  (import sau khi thêm DLL)

from common import load_wav, result_dir


# Câu "ảo giác" quen thuộc của Whisper tiếng Việt: học từ phần chào cuối video
# YouTube trong dữ liệu huấn luyện, hay xuất hiện khi audio nhỏ/nhiễu/im lặng.
HALLUCINATION = re.compile(
    r"subscribe|đăng ký kênh|ghiền mì gõ|bỏ lỡ những video|"
    r"cảm ơn các bạn đã (theo dõi|xem|lắng nghe)|hẹn gặp lại các bạn|"
    r"like và share|bấm chuông|vietsub|phụ đề (bởi|được)",
    re.IGNORECASE,
)


def pick_device(device: str, compute_type: str | None):
    if device == "auto":
        try:
            import ctranslate2
            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:
            device = "cpu"
    if compute_type is None:
        compute_type = "float16" if device == "cuda" else "int8"
    return device, compute_type


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", help="thư mục kết quả trong output/ (mặc định: mới nhất)")
    ap.add_argument("--audio", default="audio.wav",
                    help="file trong thư mục kết quả (nên dùng audio.wav gốc cho Whisper)")
    ap.add_argument("--model", default="large-v3-turbo")
    ap.add_argument("--language", default="vi")
    ap.add_argument("--prompt", default=None,
                    help="initial_prompt: tên người, đơn vị, thuật ngữ của cuộc họp")
    ap.add_argument("--prompt-file", type=Path, default=None)
    ap.add_argument("--beam-size", type=int, default=5)
    ap.add_argument("--vad-threshold", type=float, default=0.6,
                    help="ngưỡng Silero VAD; cao hơn mặc định 0.5 để bỏ tiếng ghế/vang")
    ap.add_argument("--min-speech-ms", type=int, default=250)
    ap.add_argument("--min-silence-ms", type=int, default=400)
    ap.add_argument("--speech-pad-ms", type=int, default=200)
    ap.add_argument("--no-vad", action="store_true",
                    help="tắt VAD (dùng khi VAD bỏ sót lời nói nhỏ/đục)")
    ap.add_argument("--hallucination-silence", type=float, default=2.0,
                    help="bỏ đoạn nghi 'ảo giác' quanh khoảng lặng dài hơn (giây); 0 = tắt")
    ap.add_argument("--no-speech-threshold", type=float, default=0.6,
                    help="tăng (vd 0.8) nếu Whisper bỏ qua đoạn có lời nói nhỏ")
    ap.add_argument("--keep-hallucinations", action="store_true",
                    help="không lọc các câu 'ảo giác' quen thuộc (subscribe, cảm ơn đã theo dõi...)")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--compute-type", default=None)
    args = ap.parse_args()

    out_dir = result_dir(args.dir)
    audio_file = out_dir / args.audio
    if not audio_file.exists():
        raise FileNotFoundError(f"Không tìm thấy {audio_file}")
    print("Using audio:", audio_file)

    prompt = args.prompt
    if args.prompt_file:
        prompt = args.prompt_file.read_text(encoding="utf-8").strip()

    sr, audio = load_wav(audio_file)
    if sr != 16000:
        raise ValueError(f"Cần audio 16 kHz, nhận {sr} Hz – chạy lại extract_audio.py")

    device, compute_type = pick_device(args.device, args.compute_type)
    print(f"Model: {args.model} | device: {device} | compute: {compute_type}")
    model = WhisperModel(args.model, device=device, compute_type=compute_type)

    segments, info = model.transcribe(
        audio,
        language=args.language,
        beam_size=args.beam_size,
        initial_prompt=prompt,
        vad_filter=not args.no_vad,
        vad_parameters=dict(
            threshold=args.vad_threshold,
            min_speech_duration_ms=args.min_speech_ms,
            min_silence_duration_ms=args.min_silence_ms,
            speech_pad_ms=args.speech_pad_ms,
        ),
        condition_on_previous_text=False,
        word_timestamps=True,
        hallucination_silence_threshold=(args.hallucination_silence
                                         if args.hallucination_silence > 0 else None),
        no_speech_threshold=args.no_speech_threshold,
    )

    records, dropped = [], 0
    with open(out_dir / "transcript.txt", "w", encoding="utf-8") as f:
        for seg in segments:
            text = seg.text.strip()
            if not text:
                continue
            if not args.keep_hallucinations and HALLUCINATION.search(text):
                print(f"[bỏ – nghi ảo giác] [{seg.start:.2f}s -> {seg.end:.2f}s] {text}")
                dropped += 1
                continue
            line = f"[{seg.start:.2f}s -> {seg.end:.2f}s] {text}\n"
            print(line, end="")
            f.write(line)
            records.append({
                "start": round(seg.start, 3),
                "end": round(seg.end, 3),
                "text": text,
                "avg_logprob": round(seg.avg_logprob, 3),
                "no_speech_prob": round(seg.no_speech_prob, 3),
                "words": [
                    {"start": round(w.start, 3), "end": round(w.end, 3),
                     "word": w.word, "probability": round(w.probability, 3)}
                    for w in (seg.words or [])
                ],
            })

    with open(out_dir / "words.json", "w", encoding="utf-8") as f:
        json.dump({"model": args.model, "language": args.language,
                   "audio": args.audio, "segments": records},
                  f, ensure_ascii=False, indent=1)

    if records:
        print(f"\nCâu đầu tiên bắt đầu ở {records[0]['start']:.1f}s; "
              f"{len(records)} câu, bỏ {dropped} câu nghi ảo giác")
    print("\nSaved:", out_dir / "transcript.txt", "và words.json")


if __name__ == "__main__":
    main()
