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

Chỉ số:
  DER   : lỗi phân tách người nói (pyannote.metrics), collar mặc định 0.25 s
  WER   : lỗi từ của phiên âm (bỏ qua người nói)
  CER   : lỗi ký tự – phản ánh rõ lỗi dấu/âm cuối tiếng Việt
  cpWER : WER khi ghép lời theo từng người nói với hoán vị nhãn tốt nhất;
          cpWER - WER ≈ phần lỗi do gán sai người nói
"""

import argparse
import itertools
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

import jiwer
from pyannote.core import Segment, Timeline
from pyannote.database.util import load_rttm
from pyannote.metrics.diarization import DiarizationErrorRate

from common import result_dir

LINE = re.compile(r"^\s*(?:\[(\d+(?:\.\d+)?)s\s*->\s*(\d+(?:\.\d+)?)s\]\s*)?([^:]+?)\s*:\s*(.*)$")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower()
    text = re.sub(r"[^\w\s]", " ", text)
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
    ap.add_argument("--collar", type=float, default=0.25)
    args = ap.parse_args()

    out_dir = result_dir(args.dir)
    print("Thư mục:", out_dir)

    if args.ref_rttm:
        ref = next(iter(load_rttm(args.ref_rttm).values()))
        hyp = next(iter(load_rttm(out_dir / args.hyp_rttm).values()))
        s = args.start if args.start is not None else ref.get_timeline().extent().start
        e = args.end if args.end is not None else ref.get_timeline().extent().end
        uem = Timeline([Segment(s, e)])
        metric = DiarizationErrorRate(collar=args.collar, skip_overlap=False)
        der = metric(ref, hyp, uem=uem, detailed=True)
        total = der["total"] or 1
        print(f"\nDER  = {der['diarization error rate']:.2%}  "
              f"(miss {der['missed detection'] / total:.2%}, "
              f"false alarm {der['false alarm'] / total:.2%}, "
              f"confusion {der['confusion'] / total:.2%})  "
              f"[{s:.1f}s – {e:.1f}s, collar {args.collar}s]")

    if args.ref_text:
        ref_turns = read_conversation(args.ref_text)
        hyp_turns = read_conversation(out_dir / args.hyp_text, args.start, args.end)
        ref_all = " ".join(t for _, t in ref_turns)
        hyp_all = " ".join(t for _, t in hyp_turns)
        print(f"WER  = {jiwer.wer(ref_all, hyp_all):.2%}")
        print(f"CER  = {jiwer.cer(ref_all, hyp_all):.2%}")
        cp, mapping = cpwer(ref_turns, hyp_turns)
        print(f"cpWER= {cp:.2%}   ánh xạ người nói: {mapping}")


if __name__ == "__main__":
    main()
