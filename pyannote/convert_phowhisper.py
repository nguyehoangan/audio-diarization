"""
Tải PhoWhisper (VinAI) và chuyển sang định dạng CTranslate2 để dùng với
faster-whisper / transcribe.py.

PhoWhisper được tinh chỉnh từ Whisper trên 844 giờ tiếng Việt nhiều vùng miền,
nhưng phát hành ở định dạng Hugging Face Transformers, nên cần chuyển một lần.

Cài thêm (một lần):
    pip install transformers

Chạy:
    python convert_phowhisper.py                     # PhoWhisper-medium (~3 GB tải về)
    python convert_phowhisper.py --size large        # PhoWhisper-large (~6 GB tải về)

Kết quả: models/PhoWhisper-<size>-ct2/  -> dùng với
    python transcribe.py --model models/PhoWhisper-medium-ct2
"""

import argparse
import shutil
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", default="medium",
                    choices=["tiny", "base", "small", "medium", "large"])
    ap.add_argument("--out", type=Path, default=None,
                    help="thư mục kết quả (mặc định models/PhoWhisper-<size>-ct2)")
    ap.add_argument("--quantization", default="float16",
                    help="float16 (GPU), int8_float16, int8 (CPU), float32")
    args = ap.parse_args()

    from ctranslate2.converters import TransformersConverter
    from huggingface_hub import snapshot_download
    from transformers import AutoTokenizer

    repo = f"vinai/PhoWhisper-{args.size}"
    out = args.out or Path("models") / f"PhoWhisper-{args.size}-ct2"
    out.parent.mkdir(parents=True, exist_ok=True)

    print(f"Tải {repo} ... (lần đầu mất vài phút)")
    local = Path(snapshot_download(repo))

    copy = [f for f in ("preprocessor_config.json", "tokenizer.json")
            if (local / f).exists()]
    print("Chuyển sang CTranslate2 ->", out)
    converter = TransformersConverter(
        str(local),
        copy_files=copy,
        load_as_float16=args.quantization in ("float16", "int8_float16"),
    )
    converter.convert(str(out), quantization=args.quantization, force=True)

    # faster-whisper cần tokenizer.json; PhoWhisper chỉ có vocab.json + merges.txt
    # nên tạo tokenizer.json từ tokenizer "fast" của transformers.
    if not (out / "tokenizer.json").exists():
        tok = AutoTokenizer.from_pretrained(str(local), use_fast=True)
        tok.backend_tokenizer.save(str(out / "tokenizer.json"))

    for f in ("preprocessor_config.json",):
        if (local / f).exists() and not (out / f).exists():
            shutil.copy(local / f, out / f)

    print("\nXong. Dùng:")
    print(f"    python transcribe.py --model {out.as_posix()}")


if __name__ == "__main__":
    main()
