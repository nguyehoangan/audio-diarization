function report = analyze_audio(inputFile, outDir, specRanges)
%ANALYZE_AUDIO Phân tích đặc điểm âm học của bản ghi (bản MATLAB của analyze_audio.py).
%
%   report = analyze_audio('input/phonghop1vs1(tv).m4a')
%   report = analyze_audio(inputFile, outDir, [0 40; 300 340])
%
%   Tính:
%     - Độ to tích hợp (LUFS) và LRA (chỉ khi có Audio Toolbox)
%     - Phân bố năng lượng theo dải tần
%     - Mức nền / mức tín hiệu theo dải -> SNR ước lượng, dải động
%     - Đỉnh nhiễu tần thấp trong các khung yên lặng
%     - Ứng viên tiếng xung băng rộng (kéo ghế, va chạm)
%     - Cao độ F0 (YIN rút gọn), phân bố và các mode
%     - Ảnh spectrogram, histogram F0, report.json
%
%   Chỉ dùng hàm MATLAB cơ bản (R2019b trở lên). Nếu có Signal Processing
%   Toolbox thì dùng resample() để đổi tần số lấy mẫu chính xác hơn; nếu có
%   Audio Toolbox thì tính thêm LUFS/LRA. audioread đọc được .m4a trên
%   Windows/macOS; trên Linux nên chuyển sang .wav trước bằng ffmpeg.

    if nargin < 2 || isempty(outDir)
        [~, stem] = fileparts(inputFile);
        stem = regexprep(stem, '[^\w\-]+', '_');
        stem = regexprep(stem, '^_+|_+$', '');
        outDir = fullfile('output', stem, 'analysis');
    end
    if nargin < 3 || isempty(specRanges)
        specRanges = [0 40; 300 340];
    end
    if ~exist(outDir, 'dir')
        mkdir(outDir);
    end

    SR = 16000;
    fprintf('Đọc: %s\n', inputFile);
    x = loadAudio(inputFile, SR);

    report = struct();
    report.file = inputFile;
    report.duration_s = round1(numel(x) / SR);
    report.loudness = loudness(x, SR);
    report.band_energy_share_pct = bandEnergyShare(x, SR);
    report.noise = noiseVsSignal(x, SR);
    report.impulsive_events = impulsiveEvents(x, SR);

    fprintf('Ước lượng F0...\n');
    f0 = yinF0(x, SR);
    report.pitch = pitchSummary(f0);

    plotSpectrogram(x, SR, specRanges, fullfile(outDir, 'spectrogram.png'));
    plotF0Hist(f0, fullfile(outDir, 'f0_histogram.png'));

    try
        txt = jsonencode(report, 'PrettyPrint', true);
    catch
        txt = jsonencode(report);
    end
    fid = fopen(fullfile(outDir, 'report.json'), 'w', 'n', 'UTF-8');
    fprintf(fid, '%s', txt);
    fclose(fid);

    disp(txt);
    fprintf('\nĐã lưu: %s\n', outDir);
end

% ======================================================================
% I/O
% ======================================================================

function x = loadAudio(path, SR)
    [x, fs] = audioread(path);
    x = mean(x, 2);                       % mono
    if fs ~= SR
        if exist('resample', 'file') == 2
            [p, q] = rat(SR / fs);
            x = resample(x, p, q);
        else
            % dự phòng khi không có Signal Processing Toolbox:
            % lọc trung bình đơn giản rồi nội suy
            k = max(1, round(fs / SR));
            x = filter(ones(k, 1) / k, 1, x);
            tOld = (0:numel(x) - 1)' / fs;
            tNew = (0:1/SR:tOld(end))';
            x = interp1(tOld, x, tNew, 'linear');
        end
    end
    x = x(:);
end

function L = loudness(x, SR)
    L = struct('integrated_lufs', [], 'lra_lu', []);
    try
        [lufs, lra] = integratedLoudness(x, SR);   % Audio Toolbox
        L.integrated_lufs = round1(lufs);
        L.lra_lu = round1(lra);
    catch
        fprintf('(Không có Audio Toolbox: bỏ qua LUFS/LRA)\n');
    end
end

% ======================================================================
% Phổ & nhiễu
% ======================================================================

function [P, f, t] = stftPower(x, nfft, hop, SR)
%STFTPOWER Phổ công suất với cửa sổ Hann, chuẩn hoá giống scipy.signal.stft
%   (chia cho tổng cửa sổ) để số dB khớp với bản Python. P có kích thước
%   [bin x khung], kiểu single, tính theo từng khối để tiết kiệm bộ nhớ.
    w = 0.5 - 0.5 * cos(2 * pi * (0:nfft - 1)' / nfft);
    nfr = 1 + floor((numel(x) - nfft) / hop);
    nb = nfft / 2 + 1;
    P = zeros(nb, nfr, 'single');
    block = 2000;
    for s0 = 1:block:nfr
        k = s0:min(nfr, s0 + block - 1);
        idx = (1:nfft)' + (k - 1) * hop;
        X = fft(x(idx) .* w, nfft) / sum(w);
        P(:, k) = single(abs(X(1:nb, :)).^2);
    end
    P = double(P);
    f = (0:nfft/2)' * SR / nfft;
    t = ((0:nfr - 1) * hop + nfft / 2) / SR;
end

function s = bandEnergyShare(x, SR)
    [P, f] = stftPower(x, 4096, 2048, SR);
    p = mean(P, 2);
    tot = sum(p);
    edges = [0 90; 90 300; 300 1000; 1000 3000; 3000 8000];
    s = struct();
    for i = 1:size(edges, 1)
        m = f >= edges(i, 1) & f < edges(i, 2);
        name = sprintf('b%d_%dHz', edges(i, 1), edges(i, 2));
        s.(name) = round1(100 * sum(p(m)) / tot);
    end
end

function r = noiseVsSignal(x, SR)
    [P, f] = stftPower(x, 2048, 1024, SR);
    frameDb = 10 * log10(sum(P, 1) + 1e-12);
    quiet = mean(P(:, frameDb < pct(frameDb, 10)), 2);
    loud  = mean(P(:, frameDb > pct(frameDb, 90)), 2);

    B = [40 70; 70 150; 150 300; 300 600; 600 1000; 1000 2000; 2000 4000; 4000 8000];
    bands = struct('band', {}, 'quiet_db', {}, 'loud_db', {}, 'snr_db', {});
    for i = 1:size(B, 1)
        m = f >= B(i, 1) & f < B(i, 2);
        q = 10 * log10(mean(quiet(m)) + 1e-20);
        l = 10 * log10(mean(loud(m)) + 1e-20);
        bands(i).band = sprintf('%d-%dHz', B(i, 1), B(i, 2));
        bands(i).quiet_db = round1(q);
        bands(i).loud_db = round1(l);
        bands(i).snr_db = round1(l - q);
    end
    [~, iMax] = max([bands.quiet_db]);

    % đỉnh nhiễu tần thấp (30–400 Hz) trong khung yên lặng
    m = f > 30 & f < 400;
    fm = f(m);
    qdb = 10 * log10(quiet(m) + 1e-20);
    pk = simplePeaks(qdb, 2, 5);
    [~, order] = sort(qdb(pk), 'descend');
    pk = pk(order(1:min(5, numel(order))));

    % dải động khung 20 ms
    fr = round(0.02 * SR);
    n = floor(numel(x) / fr);
    e = 10 * log10(mean(reshape(x(1:n*fr), fr, n).^2, 1) + 1e-12);
    p10 = pct(e, 10); p50 = pct(e, 50); p90 = pct(e, 90);

    r = struct();
    r.bands = bands;
    r.strongest_noise_band = bands(iMax).band;
    r.low_freq_noise_peaks_hz = sort(round(fm(pk)))';
    r.frame_db_p10_p50_p90 = round1([p10 p50 p90]);
    r.dynamic_range_p90_p10_db = round1(p90 - p10);
end

function ev = impulsiveEvents(x, SR)
%IMPULSIVEEVENTS Ứng viên tiếng xung băng rộng (kéo ghế, va chạm).
%   Năng lượng dải 2–6 kHz cao hơn trung vị trượt 2 s ít nhất 12 dB, đồng
%   thời dải 0,5–2 kHz cao hơn ít nhất 8 dB (loại phụ âm xát s/x), kéo dài
%   dưới 0,5 s. Nên nghe lại vài mốc để xác nhận.
    [P, f, t] = stftPower(x, 512, 160, SR);      % bước 10 ms
    hop = t(2) - t(1);
    win = round(2.0 / hop);
    jump = @(lo, hi) bandDb(P, f, lo, hi) - movmedian(bandDb(P, f, lo, hi), win);
    hit = (jump(2000, 6000) > 12) & (jump(500, 2000) > 8);
    th = t(hit);

    events = zeros(0, 2);
    for k = 1:numel(th)
        if ~isempty(events) && th(k) - events(end, 2) < 0.3
            events(end, 2) = th(k);
        else
            events(end + 1, :) = [th(k) th(k)]; %#ok<AGROW>
        end
    end
    events = events(events(:, 2) - events(:, 1) < 0.5, :);

    durMin = numel(x) / SR / 60;
    ev = struct();
    ev.count = size(events, 1);
    ev.per_minute = round1(ev.count / durMin);
    ev.times_s = round1(events(:, 1))';
end

function b = bandDb(P, f, lo, hi)
    b = 10 * log10(sum(P(f >= lo & f < hi, :), 1) + 1e-12);
end

% ======================================================================
% Cao độ (F0) – YIN rút gọn
% ======================================================================

function f0 = yinF0(x, SR)
    fmin = 60; fmax = 400; frame = 0.04; hop = 0.01; thr = 0.15;
    n = round(frame * SR);
    h = round(hop * SR);
    tauMin = floor(SR / fmax);
    tauMax = floor(SR / fmin);
    W = n + tauMax;
    nfr = 1 + floor((numel(x) - W) / h);
    f0 = nan(nfr, 1);
    if nfr <= 0
        return;
    end

    starts = (0:nfr - 1)' * h + 1;
    rms = zeros(nfr, 1);
    for k = 1:nfr
        seg = x(starts(k):starts(k) + n - 1);
        rms(k) = sqrt(mean(seg.^2));
    end
    gate = find(rms > median(rms));        % bỏ khoảng lặng / nền

    nfft = 2^nextpow2(2 * W);
    taus = (0:tauMax)';
    for k = gate'
        seg = x(starts(k):starts(k) + W - 1);
        S = fft(seg, nfft);
        r = real(ifft(S .* conj(S)));
        r = r(1:tauMax + 1);
        cs = [0; cumsum(seg.^2)];
        e0 = cs(n + 1);
        et = cs(taus + n + 1) - cs(taus + 1);
        d = e0 + et - 2 * r;
        d(1) = 0;
        cm = cumsum(d(2:end));
        dn = ones(size(d));
        dn(2:end) = d(2:end) .* (1:tauMax)' ./ max(cm, 1e-12);

        cand = find(dn(tauMin + 1:end) < thr, 1);
        if isempty(cand)
            continue;
        end
        i0 = cand + tauMin;                 % chỉ số MATLAB (tau = i0 - 1)
        while i0 + 1 <= tauMax + 1 && dn(i0 + 1) < dn(i0)
            i0 = i0 + 1;
        end
        tau = i0 - 1;
        if i0 > 1 && i0 < tauMax + 1        % nội suy parabol
            a = dn(i0 - 1); b = dn(i0); c = dn(i0 + 1);
            den = a - 2 * b + c;
            if den ~= 0
                tau = tau + 0.5 * (a - c) / den;
            end
        end
        f0(k) = SR / tau;
    end
end

function s = pitchSummary(f0)
    v = f0(~isnan(f0));
    s = struct();
    s.voiced_frames = numel(v);
    if isempty(v)
        return;
    end
    s.voiced_share_pct = round1(100 * numel(v) / numel(f0));
    s.f0_p10_p50_p90_hz = round([pct(v, 10) pct(v, 50) pct(v, 90)]);
    s.share_below_165hz_pct = round1(100 * mean(v < 165));
    s.share_above_165hz_pct = round1(100 * mean(v >= 165));

    edges = 60:5:400;
    hc = histcounts(v, edges);
    sm = conv(hc, ones(1, 3) / 3, 'same');
    pk = simplePeaks(sm(:), 0.15 * max(sm), 4);
    centers = (edges(1:end-1) + edges(2:end)) / 2;
    s.histogram_modes_hz = round(sort(centers(pk)));
end

% ======================================================================
% Hình
% ======================================================================

function plotSpectrogram(x, SR, ranges, outPng)
    fig = figure('Visible', 'off', 'Position', [100 100 1100 280 * size(ranges, 1)]);
    for i = 1:size(ranges, 1)
        a = max(1, round(ranges(i, 1) * SR) + 1);
        b = min(numel(x), round(ranges(i, 2) * SR));
        [P, f, t] = stftPower(x(a:b), 1024, 256, SR);
        subplot(size(ranges, 1), 1, i);
        imagesc(t + ranges(i, 1), f, 10 * log10(P + 1e-14));
        axis xy; ylim([0 6000]); caxis([-110 -30]);
        colormap(hot); ylabel('Hz');
    end
    xlabel('Thời gian (s)');
    print(fig, outPng, '-dpng', '-r80');
    close(fig);
end

function plotF0Hist(f0, outPng)
    v = f0(~isnan(f0));
    fig = figure('Visible', 'off', 'Position', [100 100 800 350]);
    histogram(v, 60:5:400, 'FaceColor', [0.29 0.44 0.65]);
    hold on; xline(165, '--', 'Color', [0.5 0.5 0.5]);
    xlabel('F0 (Hz)'); ylabel('Số khung');
    title('Phân bố cao độ (F0) các khung hữu thanh');
    print(fig, outPng, '-dpng', '-r90');
    close(fig);
end

% ======================================================================
% Tiện ích (không cần Statistics/Signal Toolbox)
% ======================================================================

function v = pct(x, p)
%PCT Phân vị p (%) với nội suy tuyến tính, giống numpy.percentile.
    x = sort(x(:));
    n = numel(x);
    pos = 1 + (n - 1) * p / 100;
    lo = floor(pos); hi = min(ceil(pos), n);
    v = x(lo) + (pos - lo) * (x(hi) - x(lo));
end

function idx = simplePeaks(y, minProm, minDist)
%SIMPLEPEAKS Cực đại cục bộ có độ nổi >= minProm so với đáy thấp hơn trong
%   cửa sổ ±minDist*3, cách nhau tối thiểu minDist mẫu.
    y = y(:);
    n = numel(y);
    cand = find([false; y(2:end-1) > y(1:end-2) & y(2:end-1) >= y(3:end); false]);
    keep = false(size(cand));
    R = 3 * minDist;
    for k = 1:numel(cand)
        i = cand(k);
        left = min(y(max(1, i - R):i));
        right = min(y(i:min(n, i + R)));
        keep(k) = y(i) - max(left, right) >= minProm;
    end
    cand = cand(keep);
    % loại các đỉnh quá gần nhau, giữ đỉnh cao hơn
    [~, order] = sort(y(cand), 'descend');
    chosen = [];
    for k = order'
        if all(abs(cand(k) - chosen) >= minDist)
            chosen(end + 1) = cand(k); %#ok<AGROW>
        end
    end
    idx = sort(chosen(:));
end

function y = round1(x)
    y = round(x * 10) / 10;
end
