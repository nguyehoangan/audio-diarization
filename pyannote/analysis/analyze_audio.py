"""
Phân tích đặc điểm âm học của một bản ghi trước khi đưa vào pipeline
diarization + phiên âm.

Các chỉ số tính được:
  - Độ to tích hợp (LUFS) và dải biến thiên độ to (LRA) theo EBU R128 (qua ffmpeg)
  - Phân bố năng lượng theo dải tần
  - Mức nền (10% khung yên nhất) và mức tín hiệu (10% khung to nhất) theo dải -> SNR ước lượng
  - Đỉnh nhiễu tần thấp trong các khung yên lặng (ù điều hòa, rung phòng...)
  - Sự kiện xung băng rộng (tiếng kéo ghế, va chạm, gõ bàn)
  - Cao độ (F0) của lời nói bằng thuật toán YIN rút gọn: phân bố, các mode
  - Ảnh phổ (spectrogram) và histogram F0

Cách dùng:
    python analysis/analyze_audio.py "input/phonghop1vs1(tv).m4a"
    python analysis/analyze_audio.py input/abc.wav --out output/abc/analysis --spec 0:40 300:340

Phụ thuộc: numpy, scipy, matplotlib, ffmpeg (trong PATH).
"""

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import stft, welch, find_peaks

SR = 16000

BANDS = [
    (40, 70), (70, 150), (150, 300), (300, 600),
    (600, 1000), (1000, 2000), (2000, 4000), (4000, 8000),
]


# ---------------------------------------------------------------------------
# I/O
# ---------------------------------------------------------------------------

def load_audio(path: Path) -> np.ndarray:
    """Giải mã mọi định dạng ffmpeg đọc được -> mono 16 kHz float32."""
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "a.wav"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(path),
             "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(wav)],
            check=True,
        )
        sr, x = wavfile.read(wav)
    return x.astype(np.float32) / 32768.0


def ebur128(path: Path) -> dict:
    """Độ to tích hợp (LUFS) và LRA (LU) theo EBU R128."""
    proc = subprocess.run(
        ["ffmpeg", "-nostats", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    summary = proc.stderr.split("Summary:")[-1]
    i = re.search(r"I:\s*(-?[\d.]+)\s*LUFS", summary)
    lra = re.search(r"LRA:\s*(-?[\d.]+)\s*LU", summary)
    return {
        "integrated_lufs": float(i.group(1)) if i else None,
        "lra_lu": float(lra.group(1)) if lra else None,
    }


# ---------------------------------------------------------------------------
# Phổ & nhiễu
# ---------------------------------------------------------------------------

def band_energy_share(x: np.ndarray) -> dict:
    f, p = welch(x, SR, nperseg=4096)
    total = p.sum()
    edges = [(0, 90), (90, 300), (300, 1000), (1000, 3000), (3000, 8000)]
    return {f"{a}-{b}Hz": round(float(100 * p[(f >= a) & (f < b)].sum() / total), 1)
            for a, b in edges}


def noise_vs_signal(x: np.ndarray) -> dict:
    """So sánh 10% khung yên nhất (nền) với 10% khung to nhất (tín hiệu) theo dải."""
    f, t, Z = stft(x, SR, nperseg=2048, noverlap=1024)
    P = np.abs(Z) ** 2
    frame_db = 10 * np.log10(P.sum(0) + 1e-12)
    quiet = P[:, frame_db < np.percentile(frame_db, 10)].mean(1)
    loud = P[:, frame_db > np.percentile(frame_db, 90)].mean(1)

    bands = []
    for a, b in BANDS:
        m = (f >= a) & (f < b)
        q = float(10 * np.log10(quiet[m].mean() + 1e-20))
        l = float(10 * np.log10(loud[m].mean() + 1e-20))
        bands.append({"band": f"{a}-{b}Hz", "quiet_db": round(q, 1),
                      "loud_db": round(l, 1), "snr_db": round(l - q, 1)})

    # đỉnh nhiễu tần thấp trong khung yên lặng
    m = (f > 30) & (f < 400)
    q_db = 10 * np.log10(quiet[m] + 1e-20)
    pk, _ = find_peaks(q_db, prominence=2)
    peaks = sorted(f[m][pk][np.argsort(q_db[pk])[-5:]].round(0).tolist())
    strongest = bands[int(np.argmax([b["quiet_db"] for b in bands]))]["band"]

    # dải động khung 20 ms
    fr = int(0.02 * SR)
    n = len(x) // fr
    e = 10 * np.log10((x[: n * fr].reshape(n, fr) ** 2).mean(1) + 1e-12)
    p10, p50, p90 = (float(v) for v in np.percentile(e, [10, 50, 90]))

    return {
        "bands": bands,
        "strongest_noise_band": strongest,
        "low_freq_noise_peaks_hz": peaks,
        "frame_db_p10_p50_p90": [round(p10, 1), round(p50, 1), round(p90, 1)],
        "dynamic_range_p90_p10_db": round(p90 - p10, 1),
    }


def impulsive_events(x: np.ndarray, min_gap=0.3) -> dict:
    """
    Phát hiện tiếng xung băng rộng (kéo ghế, va chạm): năng lượng dải 2–6 kHz
    vọt cao hơn nền cục bộ (trung vị 2 s) ít nhất 12 dB, đồng thời dải
    0,5–2 kHz cũng vọt ít nhất 8 dB (để loại phụ âm xát s/x vốn chỉ có năng
    lượng ở dải cao), và kéo dài < 0,5 s. Kết quả là danh sách *ứng viên*,
    nên nghe lại vài mốc để xác nhận.
    """
    f, t, Z = stft(x, SR, nperseg=512, noverlap=352)  # bước 10 ms
    P = np.abs(Z) ** 2
    hop = t[1] - t[0]

    def jump(lo, hi):
        band = 10 * np.log10(P[(f >= lo) & (f < hi)].sum(0) + 1e-12)
        win = int(2.0 / hop)
        pad = np.pad(band, win // 2, mode="edge")
        step = max(1, int(0.25 / hop))
        centers = np.arange(0, len(band), step)
        med = np.array([np.median(pad[c: c + win]) for c in centers])
        return band - np.interp(np.arange(len(band)), centers, med)

    hits = t[(jump(2000, 6000) > 12) & (jump(500, 2000) > 8)]

    events = []
    for ti in hits:
        if events and ti - events[-1][1] < min_gap:
            events[-1][1] = ti
        else:
            events.append([ti, ti])
    events = [e for e in events if e[1] - e[0] < 0.5]
    dur_min = len(x) / SR / 60
    return {
        "count": len(events),
        "per_minute": round(len(events) / dur_min, 1),
        "times_s": [round(e[0], 1) for e in events],
    }


# ---------------------------------------------------------------------------
# Cao độ (F0) – YIN rút gọn
# ---------------------------------------------------------------------------

def yin_f0(x: np.ndarray, fmin=60.0, fmax=400.0, frame=0.04, hop=0.01,
           threshold=0.15) -> np.ndarray:
    """Trả về mảng F0 (Hz) cho từng khung; NaN với khung không hữu thanh."""
    n = int(frame * SR)
    h = int(hop * SR)
    tau_min = int(SR / fmax)
    tau_max = int(SR / fmin)
    nfr = 1 + (len(x) - n - tau_max) // h
    if nfr <= 0:
        return np.array([])

    # chỉ xét khung có năng lượng trên trung vị (loại khoảng lặng / nền)
    idx = np.arange(nfr) * h
    rms = np.array([np.sqrt(np.mean(x[i: i + n] ** 2)) for i in idx])
    gate = rms > np.median(rms)

    f0 = np.full(nfr, np.nan)
    W = n + tau_max
    nfft = 1 << int(np.ceil(np.log2(2 * W)))
    for k in np.where(gate)[0]:
        seg = x[idx[k]: idx[k] + W]
        # hàm sai phân qua tự tương quan
        S = np.fft.rfft(seg, nfft)
        r = np.fft.irfft(S * np.conj(S), nfft)[: tau_max + 1]
        cs = np.concatenate(([0.0], np.cumsum(seg ** 2)))
        e0 = cs[n]
        taus = np.arange(tau_max + 1)
        et = cs[taus + n] - cs[taus]
        d = e0 + et - 2 * r
        d[0] = 0
        # chuẩn hoá tích luỹ (CMND)
        cm = np.cumsum(d[1:])
        dn = np.ones_like(d)
        dn[1:] = d[1:] * np.arange(1, tau_max + 1) / np.maximum(cm, 1e-12)
        cand = np.where(dn[tau_min:] < threshold)[0]
        if cand.size == 0:
            continue
        t0 = cand[0] + tau_min
        while t0 + 1 <= tau_max and dn[t0 + 1] < dn[t0]:
            t0 += 1
        # nội suy parabol
        if 1 <= t0 < tau_max:
            a, b, c = dn[t0 - 1], dn[t0], dn[t0 + 1]
            den = a - 2 * b + c
            t0 = t0 + 0.5 * (a - c) / den if den != 0 else t0
        f0[k] = SR / t0
    return f0


def pitch_summary(f0: np.ndarray) -> dict:
    v = f0[~np.isnan(f0)]
    if v.size == 0:
        return {"voiced_frames": 0}
    hist, edges = np.histogram(v, bins=np.arange(60, 405, 5))
    smooth = np.convolve(hist, np.ones(3) / 3, mode="same")
    pk, _ = find_peaks(smooth, prominence=smooth.max() * 0.15, distance=4)
    modes = [round((edges[i] + edges[i + 1]) / 2) for i in pk]
    return {
        "voiced_frames": int(v.size),
        "voiced_share_pct": round(100 * v.size / f0.size, 1),
        "f0_p10_p50_p90_hz": np.percentile(v, [10, 50, 90]).round(0).tolist(),
        "share_below_165hz_pct": round(100 * np.mean(v < 165), 1),
        "share_above_165hz_pct": round(100 * np.mean(v >= 165), 1),
        "histogram_modes_hz": modes,
    }


# ---------------------------------------------------------------------------
# Hình
# ---------------------------------------------------------------------------

def plot_spectrogram(x, ranges, out_png):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(len(ranges), 1, figsize=(14, 3.5 * len(ranges)),
                             squeeze=False)
    for ax, (s, e) in zip(axes[:, 0], ranges):
        seg = x[int(s * SR): int(e * SR)]
        f, t, Z = stft(seg, SR, nperseg=1024, noverlap=768)
        ax.pcolormesh(t + s, f, 20 * np.log10(np.abs(Z) + 1e-7),
                      vmin=-110, vmax=-30, shading="auto", cmap="magma")
        ax.set_ylim(0, 6000)
        ax.set_ylabel("Hz")
    axes[-1, 0].set_xlabel("Thời gian (s)")
    fig.tight_layout()
    fig.savefig(out_png, dpi=80)
    plt.close(fig)


def plot_f0_hist(f0, out_png):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    v = f0[~np.isnan(f0)]
    fig, ax = plt.subplots(figsize=(8, 3.5))
    ax.hist(v, bins=np.arange(60, 405, 5), color="#4a6fa5")
    ax.axvline(165, ls="--", c="gray")
    ax.set_xlabel("F0 (Hz)")
    ax.set_ylabel("Số khung")
    ax.set_title("Phân bố cao độ (F0) các khung hữu thanh")
    fig.tight_layout()
    fig.savefig(out_png, dpi=90)
    plt.close(fig)


# ---------------------------------------------------------------------------

def _to_py(o):
    """Chuyển kiểu numpy sang kiểu Python để ghi JSON."""
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o))


def parse_range(s):
    a, b = s.split(":")
    return float(a), float(b)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", type=Path)
    ap.add_argument("--out", type=Path, default=None,
                    help="thư mục kết quả (mặc định output/<tên file>/analysis)")
    ap.add_argument("--spec", nargs="*", default=["0:40", "300:340"],
                    help="các đoạn vẽ spectrogram, dạng bắt_đầu:kết_thúc (giây)")
    args = ap.parse_args()

    stem = re.sub(r"[^\w\-]+", "_", args.input.stem).strip("_")
    out = args.out or Path("output") / stem / "analysis"
    out.mkdir(parents=True, exist_ok=True)

    print("Đọc:", args.input)
    x = load_audio(args.input)

    report = {
        "file": str(args.input),
        "duration_s": round(len(x) / SR, 1),
        "loudness": ebur128(args.input),
        "band_energy_share_pct": band_energy_share(x),
        "noise": noise_vs_signal(x),
        "impulsive_events": impulsive_events(x),
    }

    print("Ước lượng F0...")
    f0 = yin_f0(x)
    report["pitch"] = pitch_summary(f0)

    plot_spectrogram(x, [parse_range(r) for r in args.spec], out / "spectrogram.png")
    plot_f0_hist(f0, out / "f0_histogram.png")

    with open(out / "report.json", "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, default=_to_py)

    print(json.dumps(report, ensure_ascii=False, indent=2, default=_to_py))
    print("\nĐã lưu:", out)


if __name__ == "__main__":
    main()
