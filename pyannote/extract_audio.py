"""
Bước 1: tách/chuyển audio về WAV mono 16 kHz.

    python extract_audio.py                       # file mới nhất trong input/
    python extract_audio.py "input/phonghop1vs1(tv).m4a"
"""

import argparse
import subprocess
from pathlib import Path

from common import OUTPUT_ROOT, safe_name

INPUT_DIR = Path("input")
EXTENSIONS = {".mp4", ".m4a", ".wav", ".mp3", ".mov", ".mkv"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", nargs="?", type=Path,
                    help="file audio/video (mặc định: file mới nhất trong input/)")
    args = ap.parse_args()

    if args.input:
        src = args.input
    else:
        files = [f for f in INPUT_DIR.iterdir()
                 if f.is_file() and f.suffix.lower() in EXTENSIONS]
        if not files:
            raise FileNotFoundError("Không có file audio/video trong thư mục input")
        src = max(files, key=lambda p: p.stat().st_mtime)

    out_dir = OUTPUT_ROOT / safe_name(src.stem)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "audio.wav"

    print("Input :", src)
    print("Output:", out)

    subprocess.run(
        ["ffmpeg", "-y", "-i", str(src),
         "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out)],
        check=True,
    )
    print("\nSaved:", out)


if __name__ == "__main__":
    main()
