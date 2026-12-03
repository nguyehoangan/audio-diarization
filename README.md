# audio-diarization

Pipeline **phân tách người nói** (pyannote) và **phiên âm** (faster-whisper) cho bản ghi
cuộc họp tiếng Việt. Kết quả cuối là biên bản dạng `[thời gian] NGƯỜI_NÓI: nội dung`.

```
input/*.m4a|mp4  ──extract_audio──▶ audio.wav (mono 16 kHz)
                                     │
                     ┌───────────────┼──────────────────┐
              preprocess (tuỳ chọn)  │                  │
                     ▼               ▼                  ▼
            audio_light/denoise ─▶ diarize.py      transcribe.py
                                     │  (ai nói, khi nào)  │ (nói gì, từng từ)
                                     └──────▶ merge.py ◀──┘
                                                 ▼
                                         conversation.txt/.csv ──▶ evaluate.py
```

## Cấu trúc

| Đường dẫn | Vai trò |
|---|---|
| `pyannote/extract_audio.py` | Chuyển audio/video về WAV mono 16 kHz |
| `pyannote/preprocess.py` | Tiền xử lý: `light`, `denoise`, `legacy` (chuỗi lọc cũ) |
| `pyannote/diarize.py` | Phân tách người nói, `speaker-diarization-community-1` |
| `pyannote/transcribe.py` | Phiên âm, mặc định `large-v3-turbo`, tiếng Việt, timestamp từng từ |
| `pyannote/merge.py` | Ghép: gán người nói cho **từng từ** rồi gộp thành lượt nói |
| `pyannote/evaluate.py` | DER, WER, CER, cpWER trên đoạn đã gán nhãn tay |
| `pyannote/analysis/analyze_audio.py` | Phân tích âm học (độ to, phổ, nhiễu, xung, cao độ F0) |
| `pyannote/analysis/analyze_audio.m` | Bản MATLAB của script phân tích |
| `docs/phonghop1vs1/` | Kết quả phân tích bản ghi thử nghiệm (hình + `report.json`) |

## Cài đặt

```bash
cd pyannote
pip install -r requirements.txt      # cần thêm ffmpeg trong PATH
export HF_TOKEN=hf_...               # đã chấp nhận điều khoản model community-1 trên Hugging Face
```

## Chạy

```bash
cd pyannote
python extract_audio.py "input/phonghop1vs1(tv).m4a"
python preprocess.py --mode light                       # tuỳ chọn, dùng cho diarize
python diarize.py --audio audio_light.wav --num-speakers 2
python transcribe.py --prompt "Tên người, đơn vị, thuật ngữ của cuộc họp"
python merge.py
```

Mỗi script mặc định làm việc trên thư mục mới nhất trong `output/`; dùng `--dir <tên>` để chỉ định.
Xem `python <script>.py -h` cho toàn bộ tham số.

---

## Phân tích bản ghi thử nghiệm `phonghop1vs1(tv).m4a`

**Bối cảnh:** cuộc họp 2 người trong phòng kín, tiếng Việt, phòng khá vang, có tiếng dịch chuyển ghế.
Độ dài 19 phút 57 giây, AAC mono 48 kHz.

```bash
python analysis/analyze_audio.py "input/phonghop1vs1(tv).m4a" --out ../docs/phonghop1vs1
```
```matlab
analyze_audio('input/phonghop1vs1(tv).m4a', '../docs/phonghop1vs1')
```

### Số liệu

| Chỉ số | Giá trị | Ý nghĩa |
|---|---|---|
| Độ to tích hợp | −28,3 LUFS | Ghi khá nhỏ |
| Dải biến thiên độ to (LRA) | 9,2 LU | Chênh lệch vừa phải giữa hai người |
| Năng lượng < 1 kHz | ~95% (90–300 Hz: 46,8%; 300–1000 Hz: 43,1%) | Giọng rất **đục** |
| Năng lượng 1–8 kHz | ~5% | Dải chứa phụ âm, âm cuối gần như mất |
| Dải động khung 20 ms (p90 − p10) | 13,1 dB | Tiếng nền/vang lấp các khoảng lặng |
| SNR ước lượng theo dải | 6,5 dB (40–70 Hz) · 13 dB (70–150 Hz) · 16–18 dB (150–1000 Hz) · 14–15 dB (1–8 kHz) | **SNR thấp** |
| Dải nhiễu nền mạnh nhất | 70–150 Hz, đỉnh ~86 Hz và ~141 Hz | Ù tần thấp (điều hoà / rung phòng) |
| Ứng viên tiếng xung băng rộng | 127 sự kiện (~6,4/phút) | Kéo ghế, va chạm, gõ bàn |
| Cao độ F0 (p10 / p50 / p90) | 102 / 136 / 173 Hz | |
| Tỷ lệ khung F0 < 165 Hz | 84,1% | |
| Mode của phân bố F0 | ~108 Hz và ~132 Hz | |

![Spectrogram](docs/phonghop1vs1/spectrogram.png)

*Phổ 0–40 s và 300–340 s. Vệt dọc sáng (≈7,6 s; 8,1 s; 8,9 s; 10,9 s; 32,9 s; 332 s; 336 s) là tiếng xung băng
rộng; năng lượng lời nói tập trung dưới ~1 kHz. Quanh 37–39 s có vài âm dạng tông (2,4 / 3 / 4,3 kHz),
có thể là chuông/thông báo điện thoại.*

![Phân bố F0](docs/phonghop1vs1/f0_histogram.png)

### Nhận định

1. **Bản ghi SNR thấp và đục.** Tiếng vang cùng tiếng ù nền lấp gần hết khoảng lặng giữa các câu
   (dải động chỉ ~13 dB), nên không ước lượng được thời gian vang T60 một cách đáng tin.
   Gần như toàn bộ năng lượng nằm dưới 1 kHz – đặc trưng của micro đặt xa trong phòng vang
   (âm cao bị hấp thụ, âm phản xạ tần thấp tích tụ). Thông tin phụ âm và âm cuối tiếng Việt
   (t/c/p, s/x, ch/tr) nằm ở dải cao, nên đây là chỗ Whisper dễ sai nhất.
2. **Nhiễu ù tần thấp 70–150 Hz trùng với dải cao độ giọng nam.** Không thể cắt mạnh dải này
   mà không làm mất thông tin người nói.
3. **Cao độ của hai người gần nhau.** 84% khung hữu thanh có F0 < 165 Hz, phân bố có hai mode gần
   nhau (~108 và ~132 Hz). Nhiều khả năng cả hai giọng đều trầm (giọng nam) hoặc có cao độ chồng lấn,
   nên pyannote phải dựa vào âm sắc nhiều hơn cao độ để phân biệt – điều này khó hơn khi audio đục.
   Đỉnh ~100–105 Hz cũng có thể bị nhiễu nền tần thấp góp vào; cần đối chiếu với nhãn người nói.
4. **Tiếng ghế là xung ngắn, băng rộng (0–6 kHz).** EQ không loại được; dễ bị VAD nhận nhầm là lời
   nói và bị Whisper “phiên âm” thành chữ ảo, hoặc bị pyannote tạo thành lượt nói rất ngắn.
5. **Chuỗi tiền xử lý cũ (`legacy`) bất lợi cho bản ghi này:** bản ghi gần như không có năng lượng
   < 50 Hz để cắt, trong khi cắt −12/−8 dB ở 100–150 Hz làm mất cao độ giọng nam; bộ nén
   `ratio=5, makeup=6` kéo tiếng nền và đuôi vang lên gần ngang tiếng nói.

## Hướng xử lý

| Bước | Thay đổi | Lý do |
|---|---|---|
| Tiền xử lý | Mặc định `--mode light`: chỉ highpass 80 Hz + `dynaudnorm` nhẹ; `--mode denoise` thêm `afftdn` | Giữ dải giọng nam, không nén kéo nhiễu lên; khử nhiễu ổn định để thử cho phòng có điều hoà |
| Tiền xử lý | Chỉ dùng audio đã xử lý cho **pyannote**; Whisper mặc định chạy trên `audio.wav` gốc | Khử nhiễu/khử vang thường gây méo làm tăng WER |
| Diarization | Giữ `--num-speakers 2` | Audio đục dễ khiến mô hình tách một người thành hai nếu tự đoán số người |
| Diarization | `--min-on 0.25`: bỏ lượt nói < 0,25 s | Loại lượt “ảo” do tiếng ghế |
| Diarization | Xuất thêm `diarization_exclusive` (mỗi thời điểm 1 người) | Thiết kế để ghép với timestamp phiên âm |
| Phiên âm | `language="vi"` (trước là `"en"`) | Lỗi lớn nhất của phiên bản cũ |
| Phiên âm | `large-v3-turbo` thay `medium` | Chính xác hơn rõ, tốc độ tương đương nhờ decoder 4 lớp |
| Phiên âm | Bỏ tự cắt đoạn 30 s chồng 2 s | Tránh câu bị phiên âm hai lần ở chỗ nối |
| Phiên âm | VAD `threshold=0.6`, `min_speech_duration_ms=250`, `hallucination_silence_threshold=2.0` | Chặn tiếng ghế/vang bị “dịch” thành chữ |
| Phiên âm | `--prompt`: tên người, đơn vị, thuật ngữ | Bù cho phụ âm bị mờ, giúp viết đúng danh từ riêng |
| Ghép | Gán người nói theo **từng từ**, lưu `words.json` | Phòng vang làm nhoè ranh giới chuyển lượt |

### Mô hình phiên âm tiếng Việt nên thử

| Mô hình | Ghi chú |
|---|---|
| `large-v3-turbo` (OpenAI) | Mặc định; nhanh, đa ngôn ngữ; không có cải tiến riêng cho tiếng Việt |
| `large-v3` | Chậm hơn, có thể nhỉnh hơn turbo với audio khó |
| [PhoWhisper](https://huggingface.co/vinai/PhoWhisper-large) (VinAI) | Tinh chỉnh trên 844 giờ tiếng Việt nhiều vùng miền; cần chuyển sang CTranslate2 (xem `transcribe.py`) |
| [EraX-WoW-Turbo](https://huggingface.co/erax-ai/EraX-WoW-Turbo-V1.1-CT2) | Turbo tinh chỉnh cho tiếng Việt, có sẵn bản CTranslate2; số liệu WER do tác giả tự báo cáo |

### Kế hoạch đánh giá

1. Chọn ~5 phút có nhiều chuyển lượt và tiếng ghế; gán nhãn tay `ref.rttm` (ai nói, khi nào) và
   `ref.txt` (nội dung từng lượt).
2. Chạy các cấu hình: tiền xử lý {gốc, light, denoise, legacy} × mô hình {medium, turbo, large-v3, PhoWhisper}.
3. So sánh bằng `evaluate.py`:
   ```bash
   python evaluate.py --ref-rttm labels/ref.rttm --ref-text labels/ref.txt \
       --start 300 --end 600 --label "light+turbo"
   ```
   Ví dụ phần phân tách người nói in ra:
   ```
   Phân tách người nói  [300.0s – 600.0s | collar 0.25s]
     Lời nói trong nhãn chuẩn: 240.0 s
     Chỉ số                          Tỷ lệ      Giây
     Miss (bỏ sót lời nói)           5.00%      12.0
     FA (báo nhầm là lời nói)        7.67%      18.4
     Confusion (nhầm người nói)      5.43%      13.0
     DER = Miss + FA + Confusion    18.10%      43.4
   ```
   Mỗi lần chạy lưu `output/<tên>/eval.json` và nối một dòng vào `output/eval_log.csv`
   (DER, Miss, FA, Confusion theo tỷ lệ và giây, WER, CER, cpWER) để lập bảng so sánh các cấu hình.
   Tuỳ chọn: `--collar 0` (chấm chặt nhất), `--skip-overlap` (bỏ vùng chồng lời),
   `--hyp-rttm diarization_exclusive.rttm` (chấm bản exclusive).
   - **DER** = Miss + FA + Confusion, chia cho tổng thời lượng lời nói trong nhãn chuẩn
   - **Miss**: có người nói nhưng hệ thống bỏ sót (thường do VAD/ngưỡng quá chặt, giọng nhỏ)
   - **FA** (false alarm): hệ thống báo có lời nói nhưng thực tế không có – với bản ghi này chủ yếu
     là tiếng ghế, đuôi vang, tiếng ồn
   - **Confusion**: phát hiện đúng lời nói nhưng gán nhầm người
   - **WER**, **CER**: lỗi phiên âm; CER phản ánh rõ lỗi dấu và âm cuối
   - **cpWER**: lỗi phiên âm có tính việc gán đúng người nói; `cpWER − WER` ≈ phần lỗi do gán sai người

> Các tham số trên là điểm khởi đầu dựa trên phân tích âm học, chưa được kiểm chứng bằng số đo
> DER/WER trên bản ghi này.

## Lưu ý dữ liệu

Thư mục `input/` đã nằm trong `.gitignore` nhưng các file được commit trước đó vẫn đang được theo dõi.
Nếu là bản ghi cuộc họp thật, nên chuyển repo sang private hoặc gỡ file khỏi repo
(`git rm --cached "pyannote/input/<file>"`).
