#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "librosa>=0.10",
#   "numpy>=1.24",
#   "soundfile>=0.12",
# ]
# ///
"""MIR beatmap generator with librosa primary engine and zero-dep NumPy+ffmpeg fallback."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 22050
HOP_LENGTH = 512
FFT_SIZE = 2048
MIN_LANES = 4
MAX_LANES = 7
ENERGY_BUCKETS = 120
MIN_HOLD_S = 0.28
MAX_HOLD_S = 2.40
HOLD_RELEASE_BUFFER_S = 0.14
QUANTIZE_WINDOW_S = 0.022
START_BUFFER_S = 0.15
END_BUFFER_S = 0.60
ROLLING_BAND_WINDOW_S = 3.0
SECTION_WINDOW_S = 8.0
MIN_SIGNAL_RMS = 0.003
MIN_RAW_LIBROSA_ONSET = 0.15
MIN_RAW_NUMPY_FLUX = 0.025
MIN_EVENT_RMS = 0.012


@dataclass(frozen=True)
class DifficultyProfile:
    key: str
    label: str
    min_global_gap_s: float
    min_lane_gap_s: float
    strength_percentile: float
    max_chord_size: int
    chord_percentile: float
    hold_sustain_percentile: float
    max_hold_ratio: float
    min_hold_spacing_s: float
    max_same_lane_streak: int


DIFFICULTY_PROFILES: tuple[DifficultyProfile, ...] = (
    DifficultyProfile("easy", "Easy", 0.34, 0.42, 62.0, 1, 101.0, 74.0, 0.14, 2.0, 1),
    DifficultyProfile("normal", "Normal", 0.21, 0.28, 42.0, 2, 92.0, 72.0, 0.15, 1.5, 2),
    DifficultyProfile("hard", "Hard", 0.13, 0.19, 24.0, 2, 86.0, 70.0, 0.16, 1.15, 2),
    DifficultyProfile("insane", "Insane", 0.085, 0.12, 10.0, 3, 80.0, 68.0, 0.16, 0.85, 3),
)


@dataclass(frozen=True)
class OnsetEvent:
    time_s: float
    strength: float
    band_energies: tuple[float, float, float, float]
    sustain_s: float


def _load_pcm_wav_stdlib(audio_path: Path, target_sr: int) -> tuple[np.ndarray, int]:
    with wave.open(str(audio_path), "rb") as wf:
        sr = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())

    if sampwidth == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise RuntimeError(f"Unsupported WAV sample width: {sampwidth}")

    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)

    if sr != target_sr and len(data) > 1:
        new_len = max(1, int(round(len(data) * target_sr / sr)))
        old_idx = np.linspace(0.0, len(data) - 1, num=len(data), dtype=np.float32)
        new_idx = np.linspace(0.0, len(data) - 1, num=new_len, dtype=np.float32)
        data = np.interp(new_idx, old_idx, data).astype(np.float32)
        sr = target_sr

    return data, sr


def _load_pcm_ffmpeg(audio_path: Path, target_sr: int) -> tuple[np.ndarray, int]:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        if audio_path.suffix.lower() == ".wav":
            return _load_pcm_wav_stdlib(audio_path, target_sr)
        raise RuntimeError("ffmpeg is required to decode non-WAV audio when librosa is unavailable.")

    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-i",
            str(audio_path),
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "-ac",
            "1",
            "-ar",
            str(target_sr),
            "pipe:1",
        ],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg decode failed: {proc.stderr.decode('utf-8', errors='replace').strip()}")

    samples = np.frombuffer(proc.stdout, dtype=np.float32).copy()
    if samples.size == 0:
        raise RuntimeError(f"Decoded audio is empty: {audio_path}")
    return samples, target_sr


def _compute_energy_curve(y: np.ndarray, buckets: int = ENERGY_BUCKETS) -> list[float]:
    if y.size == 0:
        return [0.0] * buckets
    chunk_size = max(1, y.size // buckets)
    values: list[float] = []
    for idx in range(buckets):
        start = idx * chunk_size
        end = y.size if idx == buckets - 1 else min(y.size, start + chunk_size)
        chunk = y[start:end]
        rms = float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0
        values.append(rms)
    peak = max(values) or 1.0
    return [round(v / peak, 3) for v in values]


def _normalize_bpm(raw_bpm: float) -> float:
    bpm = float(raw_bpm)
    if not math.isfinite(bpm) or bpm <= 0.0:
        return 120.0
    while bpm < 75.0:
        bpm *= 2.0
    while bpm > 195.0:
        bpm /= 2.0
    return round(bpm, 1)


def _estimate_sustain_seconds(rms_frames: np.ndarray, frame_idx: int, frame_dt: float) -> float:
    """Measure how long harmonic/RMS energy stays elevated after an onset for hold-note candidates."""
    if frame_idx >= len(rms_frames) - 2:
        return 0.0
    baseline = float(rms_frames[frame_idx])
    if baseline < 0.18:
        return 0.0
    floor = baseline * 0.72
    max_frames = int(MAX_HOLD_S / frame_dt)
    held = 0
    for offset in range(1, min(max_frames, len(rms_frames) - frame_idx)):
        if float(rms_frames[frame_idx + offset]) >= floor:
            held += 1
        else:
            break
    dur = held * frame_dt
    return round(dur, 3) if dur >= MIN_HOLD_S else 0.0


def _analyze_with_librosa(audio_path: Path) -> tuple[float, float, list[float], list[OnsetEvent], float]:
    import librosa  # type: ignore[import-not-found]

    y, sr = librosa.load(str(audio_path), sr=SAMPLE_RATE, mono=True)
    duration = float(len(y) / sr)
    energy_curve = _compute_energy_curve(y)

    y_harm, y_perc = librosa.effects.hpss(y)
    onset_env = librosa.onset.onset_strength(y=y_perc, sr=sr, hop_length=HOP_LENGTH)
    mel_onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=HOP_LENGTH)
    combined_env = 0.65 * onset_env + 0.35 * mel_onset

    tempo_est, beat_frames = librosa.beat.beat_track(
        onset_envelope=combined_env,
        sr=sr,
        hop_length=HOP_LENGTH,
    )
    tempo_val = float(np.atleast_1d(tempo_est)[0]) if tempo_est is not None else 120.0
    bpm = _normalize_bpm(tempo_val)
    first_beat_s = float(librosa.frames_to_time(beat_frames[0], sr=sr, hop_length=HOP_LENGTH)) if len(beat_frames) else 0.0

    onset_frames = librosa.onset.onset_detect(
        onset_envelope=combined_env,
        sr=sr,
        hop_length=HOP_LENGTH,
        backtrack=True,
        pre_max=2,
        post_max=2,
        pre_avg=3,
        post_avg=3,
        delta=0.05,
        wait=2,
    )

    stft_mag = np.abs(librosa.stft(y, n_fft=FFT_SIZE, hop_length=HOP_LENGTH))
    freqs = librosa.fft_frequencies(sr=sr, n_fft=FFT_SIZE)
    harm_rms = librosa.feature.rms(y=y_harm, frame_length=FFT_SIZE, hop_length=HOP_LENGTH)[0]
    harm_rms_norm = harm_rms / (float(np.max(harm_rms)) or 1.0)

    env_peak = float(np.max(combined_env)) if combined_env.size else 0.0
    signal_rms = float(np.sqrt(np.mean(y * y))) if y.size else 0.0
    frame_dt = HOP_LENGTH / float(sr)

    if signal_rms < MIN_SIGNAL_RMS or env_peak < MIN_RAW_LIBROSA_ONSET:
        return duration, bpm, energy_curve, [], first_beat_s

    events = _extract_onset_events(
        onset_frames=onset_frames,
        onset_strength=combined_env / env_peak,
        stft_mag=stft_mag,
        freqs=freqs,
        harm_rms_norm=harm_rms_norm,
        raw_rms=harm_rms,
        frame_dt=frame_dt,
        duration=duration,
    )
    return duration, bpm, energy_curve, events, first_beat_s


def _analyze_with_numpy(audio_path: Path) -> tuple[float, float, list[float], list[OnsetEvent], float]:
    y, sr = _load_pcm_ffmpeg(audio_path, SAMPLE_RATE)
    duration = float(len(y) / sr)
    energy_curve = _compute_energy_curve(y)

    if len(y) < FFT_SIZE:
        return duration, 120.0, energy_curve, [], 0.0

    num_frames = 1 + (len(y) - FFT_SIZE) // HOP_LENGTH
    window = np.hanning(FFT_SIZE).astype(np.float32)
    strides = (y.strides[0] * HOP_LENGTH, y.strides[0])
    frames = np.lib.stride_tricks.as_strided(y, shape=(num_frames, FFT_SIZE), strides=strides)
    spectrum = np.abs(np.fft.rfft(frames * window, axis=1)).T  # shape: (freq_bins, num_frames)
    freqs = np.fft.rfftfreq(FFT_SIZE, d=1.0 / sr)

    log_spec = np.log1p(10.0 * spectrum)
    diff = np.maximum(0.0, np.diff(log_spec, axis=1, prepend=log_spec[:, :1]))
    flux = diff.mean(axis=0)

    # Local adaptive thresholding via moving average
    win = 11
    kernel = np.ones(win, dtype=np.float32) / win
    local_mean = np.convolve(flux, kernel, mode="same")
    onset_env = np.maximum(0.0, flux - local_mean * 0.9)
    env_peak = float(np.max(onset_env)) if onset_env.size else 0.0
    signal_rms = float(np.sqrt(np.mean(y * y))) if y.size else 0.0

    if signal_rms < MIN_SIGNAL_RMS or env_peak < MIN_RAW_NUMPY_FLUX:
        return duration, 120.0, energy_curve, [], 0.0

    norm_env = onset_env / env_peak

    # Pick local maxima
    onset_frames_list: list[int] = []
    min_wait = 2
    last_frame = -min_wait
    for idx in range(2, len(norm_env) - 2):
        val = float(norm_env[idx])
        if val < 0.08:
            continue
        if val >= float(np.max(norm_env[idx - 2 : idx + 3])) and idx - last_frame >= min_wait:
            onset_frames_list.append(idx)
            last_frame = idx

    frame_dt = HOP_LENGTH / float(sr)
    bpm = _estimate_bpm_autocorr(norm_env, frame_dt)
    first_beat_s = float(onset_frames_list[0] * frame_dt) if onset_frames_list else 0.0

    frame_rms = np.sqrt(np.mean(frames * frames, axis=1))
    harm_rms_norm = frame_rms / (float(np.max(frame_rms)) or 1.0)

    events = _extract_onset_events(
        onset_frames=np.array(onset_frames_list, dtype=np.int64),
        onset_strength=norm_env,
        stft_mag=spectrum,
        freqs=freqs,
        harm_rms_norm=harm_rms_norm,
        raw_rms=frame_rms,
        frame_dt=frame_dt,
        duration=duration,
    )
    return duration, bpm, energy_curve, events, first_beat_s


def _estimate_bpm_autocorr(onset_env: np.ndarray, frame_dt: float) -> float:
    if len(onset_env) < 32:
        return 120.0
    # Lightly smooth spiky onsets so non-integer beat periods correlate cleanly across frames
    smooth = np.convolve(onset_env, np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="same")
    centered = smooth - float(np.mean(smooth))
    if float(np.std(centered)) < 1e-6:
        return 120.0

    n = len(centered)
    raw_corr = np.correlate(centered, centered, mode="full")[n - 1 :]
    corr = raw_corr / np.arange(n, 0, -1, dtype=np.float32)

    def interp_corr(lag_f: float) -> float:
        if lag_f <= 0.0 or lag_f >= n - 1:
            return 0.0
        lo = int(lag_f)
        frac = lag_f - lo
        return float(corr[lo] * (1.0 - frac) + corr[lo + 1] * frac)

    best_bpm = 120.0
    best_score = -1e9
    for bpm_x2 in range(150, 391):  # 75.0 to 195.0 BPM in 0.5 BPM increments
        bpm_cand = bpm_x2 * 0.5
        lag_f = (60.0 / bpm_cand) / frame_dt
        score = interp_corr(lag_f) + 0.65 * interp_corr(2.0 * lag_f) + 0.35 * interp_corr(4.0 * lag_f)
        prior = math.exp(-0.5 * (math.log2(bpm_cand / 120.0) / 0.8) ** 2)
        weighted = score * prior
        if weighted > best_score:
            best_score = weighted
            best_bpm = bpm_cand

    return _normalize_bpm(best_bpm)


def _compute_rolling_baseline(series: np.ndarray, window_frames: int) -> np.ndarray:
    """Compute an edge-normalized rolling mean blended with a global floor to avoid silent-section blowup."""
    arr = np.asarray(series, dtype=np.float64)
    n = arr.size
    if n == 0:
        return arr
    win = max(1, min(int(window_frames), n))
    half = win // 2
    csum = np.concatenate(([0.0], np.cumsum(arr)))
    idx = np.arange(n)
    lo = np.maximum(0, idx - half)
    hi = np.minimum(n, idx + half + 1)
    local_mean = (csum[hi] - csum[lo]) / np.maximum(1, hi - lo)
    global_mean = float(np.mean(arr))
    blended = 0.8 * local_mean + 0.2 * global_mean
    return np.where(blended > 1e-6, blended, 1.0)


def _extract_onset_events(
    *,
    onset_frames: np.ndarray,
    onset_strength: np.ndarray,
    stft_mag: np.ndarray,
    freqs: np.ndarray,
    harm_rms_norm: np.ndarray,
    raw_rms: np.ndarray,
    frame_dt: float,
    duration: float,
) -> list[OnsetEvent]:
    band_masks = (
        (freqs >= 20) & (freqs < 220),     # Bass / Kick
        (freqs >= 220) & (freqs < 900),    # Low-mid / Snare / Melody body
        (freqs >= 900) & (freqs < 3000),   # Vocals / Lead synth
        (freqs >= 3000) & (freqs <= 11025),  # Hi-hats / Sparkle
    )
    num_spec_frames = stft_mag.shape[1]
    rolling_win = max(5, int(round(ROLLING_BAND_WINDOW_S / max(1e-6, frame_dt))))
    band_series = [
        np.mean(stft_mag[mask], axis=0) if np.any(mask) else np.zeros(num_spec_frames, dtype=np.float64)
        for mask in band_masks
    ]
    band_baselines = [_compute_rolling_baseline(series, rolling_win) for series in band_series]

    events: list[OnsetEvent] = []
    max_time = max(0.0, duration - END_BUFFER_S)

    for raw_frame in onset_frames:
        frame = int(raw_frame)
        t_s = frame * frame_dt
        if t_s < START_BUFFER_S or t_s > max_time:
            continue
        rms_idx = min(frame, len(raw_rms) - 1)
        if len(raw_rms) > 0 and float(raw_rms[rms_idx]) < MIN_EVENT_RMS:
            continue
        spec_idx = min(frame, num_spec_frames - 1)
        strength = float(onset_strength[min(frame, len(onset_strength) - 1)])
        energies = tuple(
            float(band_series[i][spec_idx] / band_baselines[i][spec_idx])
            for i in range(4)
        )
        sustain = _estimate_sustain_seconds(harm_rms_norm, min(frame, len(harm_rms_norm) - 1), frame_dt)
        events.append(
            OnsetEvent(
                time_s=round(t_s, 3),
                strength=round(min(1.0, max(0.0, strength)), 3),
                band_energies=(energies[0], energies[1], energies[2], energies[3]),
                sustain_s=sustain,
            )
        )
    return events


def _soft_quantize(t_s: float, bpm: float, phase_s: float) -> float:
    sixteenth = (60.0 / bpm) / 4.0
    if sixteenth <= 0.0:
        return t_s
    step = round((t_s - phase_s) / sixteenth)
    snapped = phase_s + step * sixteenth
    if abs(snapped - t_s) <= QUANTIZE_WINDOW_S and snapped >= START_BUFFER_S:
        return round(snapped, 3)
    return round(t_s, 3)


def _lane_order_for_band(dominant_band: int, lanes: int, flip_parity: int) -> list[int]:
    """Map frequency bands to ergonomic lane preferences (bass -> outer, vocals -> inner)."""
    if lanes == 4:
        table = (
            [0, 3, 1, 2] if flip_parity == 0 else [3, 0, 2, 1],
            [1, 2, 0, 3] if flip_parity == 0 else [2, 1, 3, 0],
            [2, 1, 3, 0] if flip_parity == 0 else [1, 2, 0, 3],
            [3, 0, 2, 1] if flip_parity == 0 else [0, 3, 1, 2],
        )
        return table[dominant_band]

    base_pos = int(round((dominant_band / 3.0) * (lanes - 1)))
    if flip_parity == 1:
        base_pos = (lanes - 1) - base_pos
    return sorted(range(lanes), key=lambda lane: (abs(lane - base_pos), (lane + flip_parity) % lanes))


def _section_scales(t_s: float, duration: float, energy_curve: list[float]) -> tuple[float, float]:
    """Modulate note threshold & spacing from local energy so drops feel denser and breakdowns breathe."""
    if not energy_curve or duration <= 0.0:
        return 1.0, 1.0
    idx = min(len(energy_curve) - 1, max(0, int((t_s / duration) * len(energy_curve))))
    local_e = float(energy_curve[idx])
    # Map energy in [0.25 .. 0.85] -> threshold multiplier [1.24 .. 0.86] and gap multiplier [1.22 .. 0.88]
    clamped = max(0.0, min(1.0, (local_e - 0.25) / 0.60))
    thresh_scale = 1.24 - 0.38 * clamped
    gap_scale = 1.22 - 0.34 * clamped
    return thresh_scale, gap_scale


def _compute_difficulty_rating(notes: list[dict[str, Any]], duration: float) -> float:
    """Rate chart difficulty (1.0-10.0) using chord, hold, and 90th-percentile peak burst density."""
    if not notes or duration <= 0.0:
        return 1.0

    # Count simultaneous chord size per quantized timestamp
    chord_counts: dict[float, int] = {}
    for n in notes:
        bucket = round(float(n["t"]), 2)
        chord_counts[bucket] = chord_counts.get(bucket, 0) + 1

    times = np.empty(len(notes), dtype=np.float64)
    weights = np.empty(len(notes), dtype=np.float64)
    for i, n in enumerate(notes):
        t_val = float(n["t"])
        times[i] = t_val
        dur = float(n.get("dur", 0.0))
        csize = chord_counts[round(t_val, 2)]
        hold_bonus = 0.45 * min(dur, 1.5) if n.get("type") == "hold" and dur > 0.0 else 0.0
        chord_bonus = 0.35 * (csize - 1) / csize if csize > 1 else 0.0
        weights[i] = 1.0 + hold_bonus + chord_bonus

    avg_eff_nps = float(np.sum(weights)) / max(1.0, duration)

    # Peak local effective density over sliding 4s windows
    win_s = min(4.0, max(1.0, duration))
    if duration <= win_s:
        peak_eff_nps = avg_eff_nps
    else:
        win_densities: list[float] = []
        lo = 0
        hi = 0
        n_total = len(notes)
        t_cursor = 0.0
        while t_cursor + win_s <= duration + 1e-6:
            while lo < n_total and times[lo] < t_cursor:
                lo += 1
            while hi < n_total and times[hi] < t_cursor + win_s:
                hi += 1
            win_densities.append(float(np.sum(weights[lo:hi])) / win_s)
            t_cursor += 1.0
        peak_eff_nps = float(np.percentile(win_densities, 90.0)) if win_densities else avg_eff_nps

    blended_nps = 0.55 * avg_eff_nps + 0.45 * peak_eff_nps
    return round(min(10.0, max(1.0, blended_nps * 1.30)), 1)


def _build_difficulty_chart(
    events: list[OnsetEvent],
    profile: DifficultyProfile,
    lanes: int,
    bpm: float,
    phase_s: float,
    duration: float,
    energy_curve: list[float] | None = None,
) -> dict[str, Any]:
    if not events:
        return {"label": profile.label, "rating": 1.0, "noteCount": 0, "notes": []}

    times = np.array([e.time_s for e in events], dtype=np.float64)
    strengths = np.array([e.strength for e in events], dtype=np.float64)
    threshold = float(np.percentile(strengths, profile.strength_percentile))
    chord_threshold = (
        float(np.percentile(strengths, profile.chord_percentile))
        if profile.chord_percentile <= 100.0
        else 2.0
    )
    triple_chord_threshold = float(np.percentile(strengths, 96.0))

    sustain_candidates = np.array(
        [e.sustain_s for e in events if e.strength >= threshold - 1e-6 and e.sustain_s >= MIN_HOLD_S],
        dtype=np.float64,
    )
    sustain_threshold = (
        float(np.percentile(sustain_candidates, profile.hold_sustain_percentile))
        if sustain_candidates.size > 0
        else MAX_HOLD_S + 1.0
    )

    notes: list[dict[str, Any]] = []
    lane_free_at = [0.0] * lanes
    last_global_t = -10.0
    last_hold_end_t = -10.0
    hold_count = 0
    last_lane = -1
    same_lane_streak = 0
    parity = 0
    beat_s = 60.0 / max(40.0, bpm)
    half_sec_win = SECTION_WINDOW_S * 0.5
    win_lo = 0
    win_hi = 0
    n_events = len(events)

    for ev in events:
        while win_lo < n_events and times[win_lo] < ev.time_s - half_sec_win:
            win_lo += 1
        while win_hi < n_events and times[win_hi] <= ev.time_s + half_sec_win:
            win_hi += 1

        local_slice = strengths[win_lo:win_hi]
        local_thresh = float(np.percentile(local_slice, profile.strength_percentile)) if local_slice.size >= 4 else threshold
        thresh_scale, gap_scale = _section_scales(ev.time_s, duration, energy_curve or [])
        effective_thresh = (0.55 * threshold + 0.45 * local_thresh) * thresh_scale

        if ev.strength < effective_thresh:
            continue
        t_s = _soft_quantize(ev.time_s, bpm, phase_s)
        if t_s - last_global_t < profile.min_global_gap_s * gap_scale:
            continue

        dominant_band = int(np.argmax(ev.band_energies))
        preferred_lanes = _lane_order_for_band(dominant_band, lanes, parity % 2)

        available = [lane for lane in preferred_lanes if t_s >= lane_free_at[lane]]
        if not available:
            continue

        chosen_lane = available[0]
        if chosen_lane == last_lane and same_lane_streak >= profile.max_same_lane_streak and len(available) > 1:
            chosen_lane = available[1]

        # Decide hold note independently before chord expansion so sustained phrases produce real long bars
        within_hold_budget = (hold_count == 0) or ((hold_count + 1) / (len(notes) + 1) <= profile.max_hold_ratio)
        is_hold = (
            ev.sustain_s >= MIN_HOLD_S
            and ev.sustain_s >= sustain_threshold - 1e-6
            and (t_s - last_hold_end_t) >= profile.min_hold_spacing_s
            and within_hold_budget
            and (t_s + MIN_HOLD_S) < (duration - END_BUFFER_S)
        )

        if is_hold:
            musical_cap = min(MAX_HOLD_S, beat_s * 3.0)
            raw_dur = min(ev.sustain_s, musical_cap, max(0.0, (duration - END_BUFFER_S) - t_s))
            # Snap hold duration to nearest half-beat when close for crisp release timing
            half_beat = beat_s * 0.5
            snapped_dur = max(MIN_HOLD_S, round(raw_dur / half_beat) * half_beat)
            hold_dur = min(snapped_dur, musical_cap, max(MIN_HOLD_S, (duration - END_BUFFER_S) - t_s))
            chord_lanes = [chosen_lane]
        else:
            hold_dur = 0.0
            chord_lanes = [chosen_lane]
            if profile.max_chord_size >= 2 and ev.strength >= chord_threshold:
                extra_needed = 2 if (profile.max_chord_size >= 3 and ev.strength >= triple_chord_threshold) else 1
                for candidate in available:
                    if candidate not in chord_lanes:
                        chord_lanes.append(candidate)
                    if len(chord_lanes) >= 1 + extra_needed:
                        break

        for lane in sorted(chord_lanes):
            notes.append(
                {
                    "t": round(t_s, 3),
                    "lane": lane,
                    "dur": round(hold_dur, 3) if hold_dur > 0.0 else 0.0,
                    "type": "hold" if hold_dur > 0.0 else "tap",
                    "strength": ev.strength,
                }
            )
            if hold_dur > 0.0:
                lane_free_at[lane] = t_s + hold_dur + HOLD_RELEASE_BUFFER_S
            else:
                lane_free_at[lane] = t_s + profile.min_lane_gap_s

        if hold_dur > 0.0:
            hold_count += 1
            last_hold_end_t = t_s + hold_dur

        if chosen_lane == last_lane:
            same_lane_streak += 1
        else:
            last_lane = chosen_lane
            same_lane_streak = 1

        last_global_t = t_s
        parity += 1

    notes.sort(key=lambda item: (item["t"], item["lane"]))
    rating = _compute_difficulty_rating(notes, duration)
    return {
        "label": profile.label,
        "rating": rating,
        "noteCount": len(notes),
        "notes": notes,
    }


def _select_engine(requested: str) -> str:
    if requested not in {"auto", "librosa", "numpy"}:
        raise ValueError(f"Unsupported engine '{requested}'. Use auto, librosa, or numpy.")
    if requested == "numpy":
        return "numpy"
    try:
        import librosa  # noqa: F401
        return "librosa"
    except ImportError:
        if requested == "librosa":
            raise RuntimeError(
                "librosa is not installed. Run with `uv run skills/music-game/scripts/generate_game.py ...` "
                "or install via `pip install librosa soundfile`, or pass `--engine numpy`."
            )
        return "numpy"


def analyze_audio_to_beatmap(
    *,
    audio_path: str | Path,
    title: str = "Untitled Track",
    artist: str = "Unknown Artist",
    source: str = "local",
    lanes: int = 4,
    offset_ms: int = 0,
    engine: str = "auto",
) -> dict[str, Any]:
    """Analyze audio into a 4-difficulty rhythm game beatmap dictionary."""
    if not (MIN_LANES <= lanes <= MAX_LANES):
        raise ValueError(f"Lane count must be between {MIN_LANES} and {MAX_LANES}, got {lanes}.")

    path = Path(audio_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Audio file not found: {path}")

    active_engine = _select_engine(engine)
    if active_engine == "librosa":
        duration, bpm, energy_curve, events, phase_s = _analyze_with_librosa(path)
    else:
        duration, bpm, energy_curve, events, phase_s = _analyze_with_numpy(path)

    difficulties = {
        profile.key: _build_difficulty_chart(events, profile, lanes, bpm, phase_s, duration, energy_curve)
        for profile in DIFFICULTY_PROFILES
    }

    return {
        "version": 1,
        "title": title,
        "artist": artist,
        "source": source,
        "duration": round(duration, 3),
        "bpm": bpm,
        "lanes": lanes,
        "engine": active_engine,
        "offsetMs": int(offset_ms),
        "energyCurve": energy_curve,
        "difficulties": difficulties,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a multi-difficulty JSON beatmap from an audio file.")
    parser.add_argument("audio_path", help="Path to audio file")
    parser.add_argument("--out", required=True, help="Output beatmap JSON path")
    parser.add_argument("--title", default="Untitled Track", help="Song title")
    parser.add_argument("--artist", default="Unknown Artist", help="Artist name")
    parser.add_argument("--source", default="local", help="Audio source label")
    parser.add_argument("--lanes", type=int, default=4, help="Lane count (4-7)")
    parser.add_argument("--offset-ms", type=int, default=0, help="Audio offset in milliseconds")
    parser.add_argument("--engine", choices=("auto", "librosa", "numpy"), default="auto", help="MIR backend")
    args = parser.parse_args(argv)

    chart = analyze_audio_to_beatmap(
        audio_path=args.audio_path,
        title=args.title,
        artist=args.artist,
        source=args.source,
        lanes=args.lanes,
        offset_ms=args.offset_ms,
        engine=args.engine,
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(chart, indent=2), encoding="utf-8")
    summary = {k: v["noteCount"] for k, v in chart["difficulties"].items()}
    print(f"Beatmap saved to {out_path} (engine={chart['engine']}, bpm={chart['bpm']}, notes={summary})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
