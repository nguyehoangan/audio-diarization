"""
Bước 2 (tuỳ chọn): tiền xử lý audio.wav.

Các chế độ:
  light   -> audio_light.wav   : highpass 80 Hz + chuẩn hoá âm lượng động nhẹ.
                                 Giữ nguyên dải 85–180 Hz (cao độ giọng nam) để
                                 pyannote còn thông tin phân biệt người nói;
                                 kéo người ngồi xa micro lên gần mức người kia.
  denoise -> audio_denoise.wav : như light + khử nhiễu nền ổn định (afftdn)
                                 cho phòng có điều hoà / tiếng ù tần thấp.
  legacy  -> audio_clean.wav   : chuỗi lọc cũ (EQ cắt sâu 50/100/150 Hz + nén
                                 ratio 5, makeup 6 dB). Giữ lại để so sánh;
                                 KHÔNG khuyến nghị cho bản ghi SNR thấp vì nén
                                 kéo cả tiếng nền và tiếng vang lên.

Lưu ý: khử nhiễu/khử vang có thể làm Whisper nhận dạng KÉM hơn do méo âm.
Hãy đo DER/WER cho từng chế độ (evaluate.py) trước khi chọn.

    python preprocess.py --mode light
    python preprocess.py --mode denoise --dir phonghop1vs1_tv
"""

import argparse
import subprocess

from common import result_dir

FILTERS = {
    "light": (
        "audio_light.wav",
        "highpass=f=80,"
        "dynaudnorm=f=250:g=15:m=8:p=0.9",
    ),
    "denoise": (
        "audio_denoise.wav",
        "highpass=f=80,"
        "afftdn=nr=12:nf=-40:tn=1,"
        "dynaudnorm=f=250:g=15:m=8:p=0.9",
    ),
    "legacy": (
        "audio_clean.wav",
        "highpass=f=90,"
        "equalizer=f=50:t=q:w=1.5:g=-18,"
        "equalizer=f=100:t=q:w=1.8:g=-12,"
        "equalizer=f=150:t=q:w=2:g=-8,"
        "lowpass=f=7000,"
        "acompressor=threshold=-28dB:ratio=5:attack=15:release=280:makeup=6,"
        "alimiter=limit=0.85",
    ),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=FILTERS, default="light")
    ap.add_argument("--dir", help="thư mục kết quả trong output/ (mặc định: mới nhất)")
    args = ap.parse_args()

    out_dir = result_dir(args.dir)
    src = out_dir / "audio.wav"
    if not src.exists():
        raise FileNotFoundError(f"Không tìm thấy {src} – chạy extract_audio.py trước")

    name, chain = FILTERS[args.mode]
    dst = out_dir / name
    print("Input :", src)
    print("Output:", dst)
    print("Filter:", chain)

    subprocess.run(
        ["ffmpeg", "-y", "-i", str(src), "-af", chain,
         "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst)],
        check=True,
    )
    print("\nDone:", dst)


if __name__ == "__main__":
    main()
