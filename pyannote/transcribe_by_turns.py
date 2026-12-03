"""
Phiên âm THEO TỪNG LƯỢT NÓI của pyannote (thay cho transcribe.py + merge.py).

Thay vì để Whisper tự chia đoạn và tự đặt mốc thời gian trên cả bản ghi dài,
script cắt audio theo các lượt nói trong diarization_exclusive.csv rồi phiên âm
riêng từng lượt. Ưu điểm với bản ghi phòng vang / giọng nhỏ:
  - không bỏ sót đoạn nào pyannote đã phát hiện là có người nói
    (transcribe.py từng mất cả đoạn 63–192 s);
  - vòng lặp "Dùng... Dùng... Dùng..." nếu có chỉ ảnh hưởng một lượt,
    và được tự rút gọn;
  - người nói gắn sẵn theo lượt, không cần ghép theo timestamp từng từ;
  - hợp với PhoWhisper (huấn luyện trên câu ngắn, timestamp không đáng tin).

Chạy (sau extract_audio.py, preprocess.py, diarize.py):
    python transcribe_by_turns.py --dir phonghop1vs1_tv --prompt "..."
    python transcribe_by_turns.py --dir phonghop1vs1_tv --model models/PhoWhisper-medium-ct2

Kết quả (trong output/<tên>/), dùng trực tiếp với evaluate.py:
  conversation.txt / conversation.csv : [start -> end] SPEAKER: nội dung
  turns.json                          : chi tiết từng đoạn (độ tin cậy, đã lọc gì)
Lưu ý: GHI ĐÈ conversation.txt do merge.py tạo; dùng --out-name để đổi tên.
"""

import argparse
import csv
import json
import re
import time
from pathlib import Path

import numpy as np

# transcribe.py: thêm thư mục DLL CUDA (Windows), bộ lọc câu ảo giác, chọn thiết bị
from transcribe import HALLUCINATION, pick_device
from faster_whisper import WhisperModel

from common import load_wav, result_dir

SR = 16000


# ---------------------------------------------------------------------------
# Chuẩn bị các lượt nói
# ---------------------------------------------------------------------------

def load_turns(path: Path):
    turns = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            turns.append([float(row["start"]), float(row["end"]), row["speaker"]])
    turns.sort()
    return turns


def merge_turns(turns, max_gap: float, max_len: float):
    """Gộp các lượt liền nhau của cùng người nói (cách nhau <= max_gap) để có
    thêm ngữ cảnh, miễn tổng độ dài không vượt max_len."""
    out = []
    for s, e, spk in turns:
        if out and out[-1][2] == spk and s - out[-1][1] <= max_gap \
                and e - out[-1][0] <= max_len:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e, spk])
    return out


def split_long(s, e, audio, max_len: float):
    """Tách lượt dài hơn max_len tại điểm yên nhất trong khoảng 60–100% của cửa sổ."""
    pieces = []
    fr = int(0.02 * SR)
    while e - s > max_len:
        lo = int((s + 0.6 * max_len) * SR)
        hi = int((s + max_len) * SR)
        seg = audio[lo:hi]
        n = len(seg) // fr
        if n == 0:
            cut = s + max_len
        else:
            energy = (seg[: n * fr].reshape(n, fr) ** 2).mean(1)
            cut = (lo + int(np.argmin(energy)) * fr + fr // 2) / SR
        pieces.append((s, cut))
        s = cut
    pieces.append((s, e))
    return pieces


# ---------------------------------------------------------------------------
# Hậu xử lý văn bản
# ---------------------------------------------------------------------------

def _key(tok: str) -> str:
    return re.sub(r"[^\w]", "", tok.lower())


def collapse_repeats(text: str, max_repeat: int = 2, max_n: int = 4):
    """
    Rút gọn cụm từ lặp liên tiếp quá max_repeat lần (vòng lặp kiểu
    "Dùng... Dùng... Dùng..."). Giữ tối đa max_repeat lần vì lặp 2 lần
    có thể là thật ("đúng không, đúng không").
    Trả về (văn bản, số token đã bỏ).
    """
    toks = text.split()
    keys = [_key(t) for t in toks]
    removed = 0
    for n in range(max_n, 0, -1):
        i = 0
        out_t, out_k = [], []
        while i < len(toks):
            gram = keys[i:i + n]
            if len(gram) == n and any(gram):
                reps = 1
                while keys[i + reps * n: i + (reps + 1) * n] == gram:
                    reps += 1
                if reps > max_repeat:
                    out_t += toks[i: i + max_repeat * n]
                    out_k += keys[i: i + max_repeat * n]
                    removed += (reps - max_repeat) * n
                    i += reps * n
                    continue
            out_t.append(toks[i])
            out_k.append(keys[i])
            i += 1
        toks, keys = out_t, out_k
    return " ".join(toks), removed


def strip_hallucinations(text: str):
    """
    Bỏ PHẦN câu ảo giác, giữ phần lời nói thật.
    Whisper hay nối câu chào cuối video ("Hãy subscribe cho kênh ... để không
    bỏ lỡ những video hấp dẫn") vào SAU lời nói thật khi đoạn audio ngắn có
    khoảng lặng ở cuối, nên bỏ cả đoạn sẽ mất luôn lời nói thật.
    Trả về (văn bản còn lại, danh sách phần đã bỏ).
    """
    dropped = []
    kept = []
    for sent in re.split(r"(?<=[.!?…])\s+", text):
        if HALLUCINATION.search(sent):
            m = HALLUCINATION.search(sent)
            head = sent[: m.start()]
            head = re.sub(r"(?i)\b(hãy|nhớ|các bạn)\s*$", "", head).strip()
            # phần trước cụm ảo giác chỉ giữ lại nếu đủ dài để là lời nói thật
            if len(head.split()) >= 2:
                kept.append(head)
                dropped.append(sent[len(head):].strip())
            else:
                dropped.append(sent.strip())
        else:
            kept.append(sent)
    # câu nối tiếp của lời chào ("Để không bỏ lỡ những video hấp dẫn") đã bị
    # tách thành câu riêng thì HALLUCINATION cũng bắt được ở vòng trên
    return " ".join(k for k in kept if k).strip(), dropped


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", help="thư mục kết quả trong output/ (mặc định: mới nhất)")
    ap.add_argument("--audio", default=None,
                    help="mặc định audio_light.wav nếu có, nếu không thì audio.wav")
    ap.add_argument("--diar", default="diarization_exclusive.csv",
                    help="file lượt nói của diarize.py")
    ap.add_argument("--model", default="large-v3-turbo",
                    help="tên model faster-whisper hoặc đường dẫn CTranslate2 (vd PhoWhisper)")
    ap.add_argument("--language", default="vi")
    ap.add_argument("--prompt", default=None, help="tên người, thuật ngữ của cuộc họp")
    ap.add_argument("--prompt-file", type=Path, default=None)
    ap.add_argument("--context", action="store_true",
                    help="nối thêm câu của lượt trước vào prompt (thử nếu câu bị đứt mạch)")
    ap.add_argument("--beam-size", type=int, default=5)
    ap.add_argument("--pad", type=float, default=0.15,
                    help="nới mỗi đầu lượt nói (giây) để không cắt mất âm đầu/cuối")
    ap.add_argument("--merge-gap", type=float, default=1.0,
                    help="gộp lượt cùng người cách nhau <= giây")
    ap.add_argument("--max-len", type=float, default=25.0,
                    help="độ dài tối đa một đoạn đưa vào mô hình (giây, < 30)")
    ap.add_argument("--min-len", type=float, default=0.2,
                    help="bỏ qua lượt ngắn hơn (giây)")
    ap.add_argument("--max-repeat", type=int, default=2,
                    help="số lần lặp liên tiếp tối đa được giữ cho một cụm từ")
    ap.add_argument("--no-speech-threshold", type=float, default=0.6)
    ap.add_argument("--min-logprob", type=float, default=-0.5,
                    help="bỏ đoạn có avg_logprob thấp hơn (thường là tiếng ồn bị phiên âm bừa)")
    ap.add_argument("--short-len", type=float, default=1.5,
                    help="đoạn ngắn hơn (giây) phải đạt --short-min-logprob mới được giữ")
    ap.add_argument("--short-min-logprob", type=float, default=-0.35)
    ap.add_argument("--keep-hallucinations", action="store_true")
    ap.add_argument("--start", type=float, default=0.0,
                    help="chỉ phiên âm từ giây này (vd 0)")
    ap.add_argument("--end", type=float, default=None,
                    help="chỉ phiên âm đến giây này (vd 300 cho 5 phút đầu)")
    ap.add_argument("--out-name", default="conversation",
                    help="tên file kết quả (không đuôi)")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--compute-type", default=None)
    args = ap.parse_args()

    out_dir = result_dir(args.dir)
    audio_name = args.audio or ("audio_light.wav" if (out_dir / "audio_light.wav").exists()
                                else "audio.wav")
    audio_file = out_dir / audio_name
    diar_file = out_dir / args.diar
    if not diar_file.exists():
        diar_file = out_dir / "diarization.csv"
    for p in (audio_file, diar_file):
        if not p.exists():
            raise FileNotFoundError(f"Không tìm thấy {p}")

    prompt = args.prompt
    if args.prompt_file:
        prompt = args.prompt_file.read_text(encoding="utf-8").strip()

    sr, audio = load_wav(audio_file)
    if sr != SR:
        raise ValueError(f"Cần audio 16 kHz, nhận {sr} Hz")
    dur = len(audio) / SR

    end_t = args.end if args.end is not None else dur
    raw_turns = [[max(s, args.start), min(e, end_t), spk]
                 for s, e, spk in load_turns(diar_file)
                 if e > args.start and s < end_t]
    turns = merge_turns(raw_turns, args.merge_gap, args.max_len)
    chunks = []
    for s, e, spk in turns:
        if e - s < args.min_len:
            continue
        for a, b in split_long(s, e, audio, args.max_len):
            chunks.append((a, b, spk))

    print(f"Audio: {audio_file}")
    if args.start > 0 or args.end is not None:
        print(f"Chỉ phiên âm đoạn {args.start:.0f}s – {end_t:.0f}s")
    print(f"Lượt nói: {diar_file.name} -> {len(chunks)} đoạn "
          f"(gộp cách <= {args.merge_gap}s, tối đa {args.max_len}s)")

    device, compute_type = pick_device(args.device, args.compute_type)
    print(f"Model: {args.model} | device: {device} | compute: {compute_type}\n")
    model = WhisperModel(args.model, device=device, compute_type=compute_type)

    results, prev_text = [], ""
    n_empty = n_halluc = n_rep_tok = n_lowconf = 0
    t0 = time.time()
    for k, (s, e, spk) in enumerate(chunks, 1):
        a = max(0.0, s - args.pad)
        b = min(dur, e + args.pad)
        clip = audio[int(a * SR): int(b * SR)]

        p = prompt
        if args.context and prev_text:
            p = f"{prompt or ''} {prev_text[-200:]}".strip()

        segments, _ = model.transcribe(
            clip,
            language=args.language,
            beam_size=args.beam_size,
            initial_prompt=p,
            vad_filter=False,
            condition_on_previous_text=False,
            without_timestamps=True,
            no_speech_threshold=args.no_speech_threshold,
        )
        segs = list(segments)
        text = " ".join(x.text.strip() for x in segs).strip()
        info = {
            "start": round(s, 3), "end": round(e, 3), "speaker": spk,
            "raw": text,
            "avg_logprob": round(min((x.avg_logprob for x in segs), default=0.0), 3),
            "no_speech_prob": round(max((x.no_speech_prob for x in segs), default=0.0), 3),
            "compression_ratio": round(max((x.compression_ratio for x in segs), default=0.0), 2),
            "note": "",
        }

        if text and not args.keep_hallucinations:
            text, dropped = strip_hallucinations(text)
            if dropped:
                info["note"] = "bỏ ảo giác: " + " | ".join(dropped)
                print(f"[bỏ – nghi ảo giác] [{s:.2f}s -> {e:.2f}s] {spk}: {' | '.join(dropped)}")
                n_halluc += 1

        # PhoWhisper đôi khi sinh token "unk" (từ ngoài từ điển)
        text = re.sub(r"\s*\bunk\b", "", text).strip()

        # Đoạn mô hình không chắc chắn: thường là vùng pyannote báo nhầm (FA)
        # bị phiên âm thành câu vô nghĩa. avg_logprob = độ tin cậy trung bình.
        lp = info["avg_logprob"]
        low_conf = lp < args.min_logprob or \
            (e - s < args.short_len and lp < args.short_min_logprob)
        if text and low_conf:
            info["note"] = (info["note"] + "; " if info["note"] else "") + \
                f"bỏ: độ tin cậy thấp ({lp})"
            print(f"[bỏ – tin cậy thấp {lp}] [{s:.2f}s -> {e:.2f}s] {spk}: {text}")
            n_lowconf += 1
            text = ""

        if text:
            text, removed = collapse_repeats(text, args.max_repeat)
            if removed:
                info["note"] = f"rút gọn {removed} token lặp"
                n_rep_tok += removed

        info["text"] = text
        results.append(info)
        if text:
            prev_text = text
            print(f"[{s:.2f}s -> {e:.2f}s] {spk}: {text}")
        else:
            n_empty += 1

        if k % 25 == 0:
            el = time.time() - t0
            print(f"   ... {k}/{len(chunks)} đoạn, {el:.0f}s, "
                  f"còn ~{el / k * (len(chunks) - k):.0f}s")

    with open(out_dir / f"{args.out_name}.txt", "w", encoding="utf-8") as f:
        for r in results:
            if r["text"]:
                f.write(f"[{r['start']:.2f}s -> {r['end']:.2f}s] {r['speaker']}: {r['text']}\n")

    with open(out_dir / f"{args.out_name}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["speaker", "start", "end", "text"])
        w.writeheader()
        for r in results:
            if r["text"]:
                w.writerow({k: r[k] for k in ("speaker", "start", "end", "text")})

    with open(out_dir / "turns.json", "w", encoding="utf-8") as f:
        json.dump({"model": args.model, "audio": audio_name, "diarization": diar_file.name,
                   "prompt": prompt, "turns": results}, f, ensure_ascii=False, indent=1)

    print(f"\nXong {len(chunks)} đoạn trong {time.time() - t0:.0f}s: "
          f"{len(chunks) - n_empty} có chữ, {n_empty} trống, "
          f"lọc ảo giác ở {n_halluc} đoạn, bỏ {n_lowconf} đoạn tin cậy thấp, "
          f"rút gọn {n_rep_tok} token lặp")
    print("Saved:", out_dir / f"{args.out_name}.txt", "và turns.json")


if __name__ == "__main__":
    main()
