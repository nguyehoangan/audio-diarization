"""
Bước 5: ghép phiên âm với kết quả phân tách người nói.

Gán người nói THEO TỪNG TỪ (dùng words.json + diarization_exclusive.csv):
phòng vang làm ranh giới chuyển lượt bị nhoè, gán theo cả câu dễ đẩy nửa câu
của người A sang người B. Nếu thiếu words.json thì quay về gán theo câu như cũ.

    python merge.py
    python merge.py --dir phonghop1vs1_tv --max-gap 1.5

Kết quả: conversation.txt và conversation.csv trong output/<tên>/
"""

import argparse
import bisect
import csv
import json
import re

from common import result_dir

NEAREST_MAX = 1.0   # giây: từ rơi vào khe trống thì lấy người nói gần nhất trong ngưỡng này


def load_turns(path):
    turns = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            turns.append((float(row["start"]), float(row["end"]), row["speaker"]))
    turns.sort()
    return turns


class SpeakerLookup:
    def __init__(self, turns):
        self.turns = turns
        self.starts = [t[0] for t in turns]

    def at(self, start, end, nearest_max=NEAREST_MAX):
        """Người nói có độ chồng lấn lớn nhất với [start, end]; nếu không có,
        người nói gần nhất trong nearest_max giây; nếu không, None."""
        if not self.turns:
            return None
        i = bisect.bisect_right(self.starts, end)
        best, best_ov = None, 0.0
        nearest, nearest_d = None, float("inf")
        # chỉ cần xét các lượt quanh vị trí i
        for s, e, spk in self.turns[max(0, i - 50): i + 1]:
            ov = min(end, e) - max(start, s)
            if ov > best_ov:
                best, best_ov = spk, ov
            d = s - end if end < s else (start - e if start > e else 0.0)
            if d < nearest_d:
                nearest, nearest_d = spk, d
        if best is not None:
            return best
        return nearest if nearest_d <= nearest_max else None


def words_mode(words_file, lookup, max_gap):
    data = json.loads(words_file.read_text(encoding="utf-8"))
    words = [w for seg in data["segments"] for w in seg["words"]]

    labelled, prev = [], "UNKNOWN"
    for w in words:
        spk = lookup.at(w["start"], w["end"]) or prev
        labelled.append((w["start"], w["end"], spk, w["word"]))
        prev = spk

    utterances = []
    for s, e, spk, word in labelled:
        if utterances and utterances[-1]["speaker"] == spk \
                and s - utterances[-1]["end"] <= max_gap:
            utterances[-1]["text"] += word
            utterances[-1]["end"] = e
        else:
            utterances.append({"speaker": spk, "start": s, "end": e, "text": word})
    for u in utterances:
        u["text"] = u["text"].strip()
    return utterances


def segments_mode(transcript_file, lookup, max_gap):
    """Dự phòng: gán theo câu (hành vi cũ)."""
    pattern = re.compile(r"\[(\d+(?:\.\d+)?)s\s*->\s*(\d+(?:\.\d+)?)s\]\s*(.*)")
    utterances = []
    for line in transcript_file.read_text(encoding="utf-8").splitlines():
        m = pattern.match(line.strip())
        if not m:
            continue
        s, e, text = float(m.group(1)), float(m.group(2)), m.group(3).strip()
        spk = lookup.at(s, e, nearest_max=2.5) or "UNKNOWN"
        if utterances and utterances[-1]["speaker"] == spk \
                and s - utterances[-1]["end"] <= max_gap:
            utterances[-1]["text"] += " " + text
            utterances[-1]["end"] = e
        else:
            utterances.append({"speaker": spk, "start": s, "end": e, "text": text})
    return utterances


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", help="thư mục kết quả trong output/ (mặc định: mới nhất)")
    ap.add_argument("--max-gap", type=float, default=1.5,
                    help="gộp các từ/câu cùng người nói nếu cách nhau <= giây")
    args = ap.parse_args()

    out_dir = result_dir(args.dir)
    print("Using folder:", out_dir)

    diar = out_dir / "diarization_exclusive.csv"
    if not diar.exists():
        diar = out_dir / "diarization.csv"
    lookup = SpeakerLookup(load_turns(diar))
    print("Diarization:", diar.name)

    words_file = out_dir / "words.json"
    if words_file.exists():
        print("Chế độ: gán theo từng từ")
        utterances = words_mode(words_file, lookup, args.max_gap)
    else:
        print("Chế độ: gán theo câu (không có words.json)")
        utterances = segments_mode(out_dir / "transcript.txt", lookup, args.max_gap)

    with open(out_dir / "conversation.txt", "w", encoding="utf-8") as f:
        for u in utterances:
            line = f"[{u['start']:.2f}s -> {u['end']:.2f}s] {u['speaker']}: {u['text']}\n"
            print(line, end="")
            f.write(line)

    with open(out_dir / "conversation.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["speaker", "start", "end", "text"])
        w.writeheader()
        for u in utterances:
            w.writerow({**u, "start": round(u["start"], 3), "end": round(u["end"], 3)})

    print("\nSaved:", out_dir / "conversation.txt")


if __name__ == "__main__":
    main()
