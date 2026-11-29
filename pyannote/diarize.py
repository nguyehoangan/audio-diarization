"""
Bước 3: phân tách người nói bằng pyannote speaker-diarization-community-1.

    python diarize.py                                 # audio.wav, 2 người
    python diarize.py --audio audio_light.wav
    python diarize.py --min-speakers 2 --max-speakers 5
    python diarize.py --dir phonghop1vs1_tv --min-on 0.25

Kết quả (trong thư mục output/<tên>/):
  diarization.csv / .rttm                 : kết quả đầy đủ (có đoạn chồng lời)
  diarization_exclusive.csv / .rttm       : mỗi thời điểm chỉ 1 người nói,
                                            dùng để ghép với phiên âm (merge.py)
  result.txt                              : dạng dễ đọc

Cần biến môi trường HF_TOKEN.
"""

import argparse
import csv
import os

import torch
from pyannote.audio import Pipeline
from pyannote.core import Annotation

from common import load_wav, result_dir


def drop_short(annotation: Annotation, min_on: float) -> Annotation:
    """Bỏ các lượt nói ngắn hơn min_on giây (thường là tiếng ghế, va chạm)."""
    if min_on <= 0:
        return annotation
    out = Annotation(uri=annotation.uri)
    for seg, track, label in annotation.itertracks(yield_label=True):
        if seg.duration >= min_on:
            out[seg, track] = label
    return out


def save(annotation: Annotation, out_dir, stem: str):
    with open(out_dir / f"{stem}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["speaker", "start", "end", "duration"])
        for turn, _, spk in annotation.itertracks(yield_label=True):
            w.writerow([spk, round(turn.start, 3), round(turn.end, 3),
                        round(turn.duration, 3)])
    with open(out_dir / f"{stem}.rttm", "w", encoding="utf-8") as f:
        annotation.write_rttm(f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", help="thư mục kết quả trong output/ (mặc định: mới nhất)")
    ap.add_argument("--audio", default="audio.wav",
                    help="file trong thư mục kết quả: audio.wav | audio_light.wav | "
                         "audio_denoise.wav | audio_clean.wav")
    ap.add_argument("--num-speakers", type=int, default=2,
                    help="số người nói cố định (đặt 0 để dùng min/max)")
    ap.add_argument("--min-speakers", type=int)
    ap.add_argument("--max-speakers", type=int)
    ap.add_argument("--min-on", type=float, default=0.25,
                    help="bỏ lượt nói ngắn hơn ngưỡng này (giây)")
    ap.add_argument("--no-tuning", action="store_true",
                    help="dùng tham số mặc định của pipeline thay vì bộ đã chỉnh")
    args = ap.parse_args()

    out_dir = result_dir(args.dir)
    audio_file = out_dir / args.audio
    if not audio_file.exists():
        raise FileNotFoundError(f"Không tìm thấy {audio_file}")
    print("Using audio:", audio_file)

    pipeline = Pipeline.from_pretrained(
        "pyannote/speaker-diarization-community-1",
        token=os.environ["HF_TOKEN"],
    )
    if not args.no_tuning:
        pipeline.instantiate({
            "segmentation": {"min_duration_off": 0.3},
            "clustering": {"threshold": 0.6, "Fa": 0.07, "Fb": 0.8},
        })

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    pipeline.to(device)
    print("Device:", device)

    sr, audio = load_wav(audio_file)
    waveform = torch.from_numpy(audio).unsqueeze(0)   # [channels, samples]

    kwargs = {}
    if args.num_speakers and args.num_speakers > 0:
        kwargs["num_speakers"] = args.num_speakers
    else:
        if args.min_speakers:
            kwargs["min_speakers"] = args.min_speakers
        if args.max_speakers:
            kwargs["max_speakers"] = args.max_speakers
    print("Running diarization...", kwargs)

    result = pipeline({"waveform": waveform, "sample_rate": sr}, **kwargs)

    full = drop_short(result.speaker_diarization, args.min_on)
    exclusive = drop_short(result.exclusive_speaker_diarization, args.min_on)

    save(full, out_dir, "diarization")
    save(exclusive, out_dir, "diarization_exclusive")

    with open(out_dir / "result.txt", "w", encoding="utf-8") as f:
        for turn, _, spk in full.itertracks(yield_label=True):
            line = f"{turn.start:.2f}s -> {turn.end:.2f}s : {spk}\n"
            print(line, end="")
            f.write(line)

    print("\nSaved to:", out_dir)


if __name__ == "__main__":
    main()
