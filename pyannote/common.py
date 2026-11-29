"""Hàm dùng chung cho các bước của pipeline."""

from pathlib import Path

import numpy as np
from scipy.io import wavfile

OUTPUT_ROOT = Path("output")


def safe_name(stem: str) -> str:
    return stem.replace(" ", "_").replace("(", "_").replace(")", "")


def result_dir(arg: str | None) -> Path:
    """
    Trả về thư mục kết quả của một bản ghi.
    - Có tham số: dùng output/<tên> (hoặc đường dẫn đầy đủ nếu tồn tại).
    - Không có: lấy thư mục trong output/ được sửa gần nhất (hành vi cũ).
    """
    if arg:
        p = Path(arg)
        if p.is_dir():
            return p
        p = OUTPUT_ROOT / safe_name(arg)
        if p.is_dir():
            return p
        raise FileNotFoundError(f"Không tìm thấy thư mục kết quả: {arg}")

    folders = [p for p in OUTPUT_ROOT.iterdir() if p.is_dir()] if OUTPUT_ROOT.exists() else []
    if not folders:
        raise FileNotFoundError("Không tìm thấy thư mục nào trong output/")
    return max(folders, key=lambda p: p.stat().st_mtime)


def load_wav(path: Path) -> tuple[int, np.ndarray]:
    """Đọc wav -> (sample_rate, float32 mono trong [-1, 1])."""
    sr, audio = wavfile.read(path)
    if audio.dtype == np.int16:
        audio = audio.astype(np.float32) / 32768.0
    else:
        audio = audio.astype(np.float32)
    if audio.ndim == 2:
        audio = audio.mean(axis=1)
    return sr, audio
