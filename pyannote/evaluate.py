"""
Đánh giá kết quả trên một đoạn đã gán nhãn thủ công.

Chuẩn bị nhãn (ví dụ 5 phút có nhiều chuyển lượt + tiếng ghế):
  ref.rttm : nhãn người nói chuẩn, định dạng RTTM
             SPEAKER <uri> 1 <start> <duration> <NA> <NA> <speaker> <NA> <NA>
  ref.txt  : lời nói chuẩn, mỗi dòng một lượt, cùng định dạng conversation.txt
             [12.30s -> 15.80s] A: nội dung câu nói
             (dòng "A: nội dung" không có thời gian cũng được)

    python evaluate.py --ref-rttm labels/ref.rttm --ref-text labels/ref.txt \
        --start 300 --end 600 --dir phonghop1vs1_tv

Kết quả in ra màn hình, lưu vào output/<tên>/eval.json và nối vào
output/eval_log.csv để so sánh nhiều cấu hình (dùng --label để đặt tên).

Chỉ số:
  DER   : lỗi phân tách người nói (pyannote.metrics), collar mặc định 0.25 s
          DER = Miss + FA + Confusion, đều chia cho tổng thời lượng lời nói chuẩn
  Miss  : thời lượng có người nói nhưng hệ thống bỏ sót
  FA    : thời lượng hệ thống báo có lời nói nhưng thực tế không có
          (tiếng ghế, tiếng vang, tiếng ồn bị nhận nhầm)
  Conf. : thời lượng phát hiện đúng lời nói nhưng gán nhầm người
  WER   : lỗi từ của phiên âm (bỏ qua người nói)
  CER   : lỗi ký tự – phản ánh rõ lỗi dấu/âm cuối tiếng Việt
  cpWER : WER khi ghép lời theo từng người nói với hoán vị nhãn tốt nhất;
          cpWER - WER ≈ phần lỗi do gán sai người nói
"""

import argparse
import csv
import itertools
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import jiwer
from pyannote.core import Segment, Timeline
from pyannote.database.util import load_rttm
from pyannote.metrics.diarization import DiarizationErrorRate

from common import OUTPUT_ROOT, result_dir

LINE = re.compile(r"^\s*(?:\[(\d+(?:\.\d+)?)s\s*->\s*(\d+(?:\.\d+)?)s\]\s*)?([^:]+?)\s*:\s*(.*)$")


# Tiếng ngập ngừng thuần tuý: tính là lời nói khi chấm DER (có trong ref.rttm)
# nhưng bỏ khi tính WER/CER vì mô hình phiên âm thường không ghi lại.
# Không lọc "ừ", "à", "ạ" vì đó là từ có nghĩa trong tiếng Việt.
FILLERS = re.compile(r"\b(ừm|ờm|ừ+m+|ơ+|ờ+|ư+|hừm|hmm+|ậm|ậm ừ)\b")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    text = text.replace("vầng", "vâng")
    text = FILLERS.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def read_conversation(path: Path, start=None, end=None):
    """-> list[(speaker, text)], lọc theo điểm giữa của lượt nói nếu có thời gian."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = LINE.match(line)
        if not m or not m.group(4).strip():
            continue
        if m.group(1) and start is not None:
            mid = (float(m.group(1)) + float(m.group(2))) / 2
            if mid < start or (end is not None and mid > end):
                continue
        out.append((m.group(3).strip(), normalize(m.group(4))))
    return out


def word_errors(ref: str, hyp: str) -> int:
    r, h = ref.split(), hyp.split()
    if not r:
        return len(h)
    if not h:
        return len(r)
    o = jiwer.process_words(ref, hyp)
    return o.substitutions + o.deletions + o.insertions


def cpwer(ref_turns, hyp_turns):
    ref_spk, hyp_spk = defaultdict(list), defaultdict(list)
    for s, t in ref_turns:
        ref_spk[s].append(t)
    for s, t in hyp_turns:
        hyp_spk[s].append(t)
    R = {k: " ".join(v) for k, v in ref_spk.items()}
    H = {k: " ".join(v) for k, v in hyp_spk.items()}
    n_ref = sum(len(v.split()) for v in R.values())

    rk, hk = list(R), list(H)
    size = max(len(rk), len(hk))
    rk += [None] * (size - len(rk))
    hk += [None] * (size - len(hk))
    best, best_map = None, None
    for perm in itertools.permutations(hk):
        err = sum(word_errors(R.get(r, ""), H.get(h, "")) for r, h in zip(rk, perm))
        if best is None or err < best:
            best, best_map = err, dict(zip(rk, perm))
    return best / max(n_ref, 1), {k: v for k, v in best_map.items() if k}


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", help="thư mục kết quả trong output/ (mặc định: mới nhất)")
    ap.add_argument("--ref-rttm", type=Path)
    ap.add_argument("--ref-text", type=Path)
    ap.add_argument("--hyp-rttm", default="diarization.rttm")
    ap.add_argument("--hyp-text", default="conversation.txt")
    ap.add_argument("--start", type=float, default=None, help="đầu đoạn đánh giá (giây)")
    ap.add_argument("--end", type=float, default=None, help="cuối đoạn đánh giá (giây)")
    ap.add_argument("--collar", type=float, default=0.25,
                    help="bỏ qua ±collar giây quanh mỗi ranh giới lượt nói (0 = chặt nhất)")
    ap.add_argument("--skip-overlap", action="store_true",
                    help="không tính các vùng hai người nói chồng lên nhau")
    ap.add_argument("--label", default="",
                    help="tên cấu hình để ghi vào output/eval_log.csv, vd 'light+turbo'")
    args = ap.parse_args()

    out_dir = result_dir(args.dir)
    print("Thư mục:", out_dir)

    row = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "dir": out_dir.name,
        "label": args.label,
        "hyp_rttm": args.hyp_rttm,
        "collar": args.collar,
        "skip_overlap": args.skip_overlap,
    }

    if args.ref_rttm:
        row.update(diarization_metrics(args, out_dir))

    if args.ref_text:
        ref_turns = read_conversation(args.ref_text)
        hyp_turns = read_conversation(out_dir / args.hyp_text, args.start, args.end)
        ref_all = " ".join(t for _, t in ref_turns)
        hyp_all = " ".join(t for _, t in hyp_turns)
        cp, mapping = cpwer(ref_turns, hyp_turns)
        row.update({
            "wer": round(jiwer.wer(ref_all, hyp_all), 4),
            "cer": round(jiwer.cer(ref_all, hyp_all), 4),
            "cpwer": round(cp, 4),
        })
        print("\nPhiên âm")
        print(f"  WER   = {row['wer']:.2%}")
        print(f"  CER   = {row['cer']:.2%}")
        print(f"  cpWER = {row['cpwer']:.2%}   ánh xạ người nói: {mapping}")

    save(row, out_dir)


def diarization_metrics(args, out_dir) -> dict:
    """DER và các thành phần Miss / False alarm / Confusion (tỷ lệ và giây)."""
    ref = next(iter(load_rttm(args.ref_rttm).values()))
    hyp = next(iter(load_rttm(out_dir / args.hyp_rttm).values()))
    s = args.start if args.start is not None else ref.get_timeline().extent().start
    e = args.end if args.end is not None else ref.get_timeline().extent().end
    uem = Timeline([Segment(s, e)])

    metric = DiarizationErrorRate(collar=args.collar, skip_overlap=args.skip_overlap)
    d = metric(ref, hyp, uem=uem, detailed=True)
    total = d["total"] or 1.0   # tổng thời lượng lời nói trong nhãn chuẩn (giây)

    m = {
        "start": round(s, 2), "end": round(e, 2),
        "ref_speech_s": round(d["total"], 2),
        "der": round(d["diarization error rate"], 4),
        "miss": round(d["missed detection"] / total, 4),
        "fa": round(d["false alarm"] / total, 4),
        "confusion": round(d["confusion"] / total, 4),
        "miss_s": round(d["missed detection"], 2),
        "fa_s": round(d["false alarm"], 2),
        "confusion_s": round(d["confusion"], 2),
    }

    print(f"\nPhân tách người nói  [{s:.1f}s – {e:.1f}s | collar {args.collar}s"
          f"{' | bỏ vùng chồng lời' if args.skip_overlap else ''}]")
    print(f"  Lời nói trong nhãn chuẩn: {m['ref_speech_s']:.1f} s")
    print(f"  {'Chỉ số':<28}{'Tỷ lệ':>9}{'Giây':>10}")
    print(f"  {'Miss (bỏ sót lời nói)':<28}{m['miss']:>9.2%}{m['miss_s']:>10.1f}")
    print(f"  {'FA (báo nhầm là lời nói)':<28}{m['fa']:>9.2%}{m['fa_s']:>10.1f}")
    print(f"  {'Confusion (nhầm người nói)':<28}{m['confusion']:>9.2%}{m['confusion_s']:>10.1f}")
    print(f"  {'DER = Miss + FA + Confusion':<28}{m['der']:>9.2%}"
          f"{m['miss_s'] + m['fa_s'] + m['confusion_s']:>10.1f}")
    return m


def save(row: dict, out_dir: Path):
    """Ghi eval.json vào thư mục kết quả và nối một dòng vào output/eval_log.csv."""
    with open(out_dir / "eval.json", "w", encoding="utf-8") as f:
        json.dump(row, f, ensure_ascii=False, indent=2)

    log = OUTPUT_ROOT / "eval_log.csv"
    fields = ["time", "dir", "label", "hyp_rttm", "collar", "skip_overlap",
              "start", "end", "ref_speech_s", "der", "miss", "fa", "confusion",
              "miss_s", "fa_s", "confusion_s", "wer", "cer", "cpwer"]
    new = not log.exists()
    with open(log, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in fields})
    print(f"\nĐã lưu: {out_dir / 'eval.json'} và {log}")


if __name__ == "__main__":
    main()
