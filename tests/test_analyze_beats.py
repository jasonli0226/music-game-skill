from __future__ import annotations

import importlib.util
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "music-game" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import analyze_beats  # noqa: E402


def synthesize_test_song(path: Path, bpm: float = 120.0, duration_s: float = 12.0, sr: int = 22050) -> None:
    """Create a deterministic 120 BPM track with bass kicks, mid snares, hi-hats, and a sustained synth."""
    n = int(duration_s * sr)
    t = np.arange(n, dtype=np.float32) / sr
    signal = np.zeros(n, dtype=np.float32)

    beat_period = 60.0 / bpm
    beat_idx = 0
    while beat_idx * beat_period < duration_s - 0.5:
        bt = beat_idx * beat_period
        start = int(bt * sr)

        # Bass kick on every beat (low freq)
        k_len = min(int(0.16 * sr), n - start)
        kt = np.arange(k_len, dtype=np.float32) / sr
        freq_sweep = 130.0 * np.exp(-kt * 18.0) + 45.0
        kick = 0.75 * np.sin(2.0 * np.pi * freq_sweep * kt) * np.exp(-kt * 16.0)
        signal[start : start + k_len] += kick

        # Mid vocal/snare burst on off-beats (2 & 4)
        if beat_idx % 2 == 1:
            s_len = min(int(0.12 * sr), n - start)
            st = np.arange(s_len, dtype=np.float32) / sr
            snare = 0.5 * np.sin(2.0 * np.pi * 780.0 * st) * np.exp(-st * 22.0)
            signal[start : start + s_len] += snare

        # Eighth-note high chirp
        half_start = int((bt + beat_period * 0.5) * sr)
        if half_start < n - int(0.06 * sr):
            h_len = int(0.05 * sr)
            ht = np.arange(h_len, dtype=np.float32) / sr
            hat = 0.35 * np.sin(2.0 * np.pi * 3400.0 * ht) * np.exp(-ht * 45.0)
            signal[half_start : half_start + h_len] += hat

        beat_idx += 1

    # Add two sustained synth phrases (1.2s each) so hold-note detection has clear candidates
    for pad_start_s in (3.0, 7.0):
        p_start = int(pad_start_s * sr)
        p_len = min(int(1.2 * sr), n - p_start)
        pt = np.arange(p_len, dtype=np.float32) / sr
        env = np.minimum(pt / 0.03, 1.0) * np.minimum((1.2 - pt) / 0.08, 1.0)
        pad = 0.45 * np.sin(2.0 * np.pi * 440.0 * pt) * env
        signal[p_start : p_start + p_len] += pad

    peak = float(np.max(np.abs(signal))) or 1.0
    pcm = np.clip(signal / peak * 0.9, -1.0, 1.0)
    int16_samples = (pcm * 32767.0).astype(np.int16)

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(int16_samples.tobytes())


class TestAnalyzeBeats(unittest.TestCase):
    def test_numpy_engine_generates_valid_four_difficulty_chart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "test_120bpm.wav"
            synthesize_test_song(wav, bpm=120.0, duration_s=12.0)

            chart = analyze_beats.analyze_audio_to_beatmap(
                audio_path=wav,
                title="Synthetic Groove",
                artist="Test Synth",
                source="local",
                lanes=4,
                engine="numpy",
            )

            self.assertEqual(chart["version"], 1)
            self.assertEqual(chart["lanes"], 4)
            self.assertEqual(chart["engine"], "numpy")
            self.assertAlmostEqual(chart["duration"], 12.0, delta=0.2)
            # 120 BPM (or half/double time harmonic 60/240 normalized into 75..195 range -> ~120)
            self.assertTrue(110.0 <= chart["bpm"] <= 130.0, f"Unexpected BPM: {chart['bpm']}")
            self.assertEqual(len(chart["energyCurve"]), analyze_beats.ENERGY_BUCKETS)

            diffs = chart["difficulties"]
            self.assertEqual(list(diffs.keys()), ["easy", "normal", "hard", "insane"])

            counts = [diffs[k]["noteCount"] for k in ("easy", "normal", "hard", "insane")]
            self.assertGreater(counts[0], 4, "Easy chart should have playable notes")
            self.assertLessEqual(counts[0], counts[1])
            self.assertLessEqual(counts[1], counts[2])
            self.assertLessEqual(counts[2], counts[3])

            # Verify invariants across all difficulties
            for key, diff in diffs.items():
                notes = diff["notes"]
                self.assertEqual(len(notes), diff["noteCount"])
                prev_t = -1.0
                lane_free_at = [0.0] * 4
                for note in notes:
                    self.assertGreaterEqual(note["t"], prev_t)
                    prev_t = note["t"]
                    lane = note["lane"]
                    self.assertIn(lane, range(4))
                    self.assertGreaterEqual(
                        note["t"],
                        lane_free_at[lane] - 1e-6,
                        f"Overlapping note on lane {lane} in {key}: {note}",
                    )
                    if note["type"] == "hold":
                        self.assertGreaterEqual(note["dur"], analyze_beats.MIN_HOLD_S - 1e-6)
                        lane_free_at[lane] = note["t"] + note["dur"] + analyze_beats.HOLD_RELEASE_BUFFER_S
                    else:
                        self.assertEqual(note["dur"], 0.0)
                        lane_free_at[lane] = note["t"] + 0.05

    def test_lane_count_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "short.wav"
            synthesize_test_song(wav, duration_s=4.0)
            with self.assertRaises(ValueError):
                analyze_beats.analyze_audio_to_beatmap(audio_path=wav, lanes=3, engine="numpy")
            with self.assertRaises(ValueError):
                analyze_beats.analyze_audio_to_beatmap(audio_path=wav, lanes=8, engine="numpy")

            chart_6k = analyze_beats.analyze_audio_to_beatmap(audio_path=wav, lanes=6, engine="numpy")
            self.assertEqual(chart_6k["lanes"], 6)
            for note in chart_6k["difficulties"]["normal"]["notes"]:
                self.assertIn(note["lane"], range(6))

    def test_sustained_phrases_produce_hold_notes_without_spam(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "sustained_song.wav"
            synthesize_test_song(wav, bpm=120.0, duration_s=16.0)
            chart = analyze_beats.analyze_audio_to_beatmap(audio_path=wav, lanes=4, engine="numpy")

            for key in ("easy", "normal", "hard", "insane"):
                notes = chart["difficulties"][key]["notes"]
                holds = [n for n in notes if n["type"] == "hold"]
                self.assertGreaterEqual(len(holds), 1, f"Expected hold notes in {key} difficulty")
                self.assertLessEqual(
                    len(holds) / max(1, len(notes)),
                    0.35,
                    f"Too many hold notes in {key}: {len(holds)}/{len(notes)}",
                )

    def test_soft_quantize_snaps_within_window_and_leaves_swing_alone(self) -> None:
        # 120 BPM => 16th note = 0.125s; phase=0.0 => grid at 2.000s
        self.assertAlmostEqual(analyze_beats._soft_quantize(2.015, bpm=120.0, phase_s=0.0), 2.000, places=3)
        self.assertAlmostEqual(analyze_beats._soft_quantize(2.045, bpm=120.0, phase_s=0.0), 2.045, places=3)

    def test_lane_order_for_band_covers_all_lanes_uniquely(self) -> None:
        for lanes in (4, 5, 6, 7):
            for band in range(4):
                for parity in (0, 1):
                    order = analyze_beats._lane_order_for_band(band, lanes, parity)
                    self.assertEqual(sorted(order), list(range(lanes)))

    def test_estimate_bpm_autocorr_on_synthetic_impulse_train(self) -> None:
        frame_dt = analyze_beats.HOP_LENGTH / float(analyze_beats.SAMPLE_RATE)
        n_frames = int(12.0 / frame_dt)
        env = np.zeros(n_frames, dtype=np.float32)
        beat_period = 60.0 / 128.0
        t = 0.0
        while t < 12.0:
            env[int(round(t / frame_dt))] = 1.0
            t += beat_period
        est = analyze_beats._estimate_bpm_autocorr(env, frame_dt)
        self.assertAlmostEqual(est, 128.0, delta=2.0)

    @unittest.skipUnless(importlib.util.find_spec("librosa") is not None, "librosa not installed in active interpreter")
    def test_librosa_engine_generates_valid_chart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "librosa_test.wav"
            synthesize_test_song(wav, bpm=120.0, duration_s=10.0)
            chart = analyze_beats.analyze_audio_to_beatmap(audio_path=wav, lanes=4, engine="librosa")
            self.assertEqual(chart["engine"], "librosa")
            self.assertGreater(chart["difficulties"]["normal"]["noteCount"], 4)

    def test_silent_and_flat_drone_tracks_produce_no_fake_notes(self) -> None:
        sr = 22050
        duration_s = 6.0
        n = int(sr * duration_s)
        with tempfile.TemporaryDirectory() as tmp:
            silent_wav = Path(tmp) / "silent.wav"
            with wave.open(str(silent_wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(np.zeros(n, dtype=np.int16).tobytes())
            silent_chart = analyze_beats.analyze_audio_to_beatmap(audio_path=silent_wav, lanes=4, engine="numpy")
            self.assertEqual(silent_chart["difficulties"]["insane"]["noteCount"], 0)

            # Pure quiet sine drone with no transients should not emit random notes
            drone_wav = Path(tmp) / "drone.wav"
            t = np.arange(n, dtype=np.float32) / sr
            drone = (0.04 * np.sin(2.0 * np.pi * 220.0 * t) * 32767.0).astype(np.int16)
            with wave.open(str(drone_wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(drone.tobytes())
            drone_chart = analyze_beats.analyze_audio_to_beatmap(audio_path=drone_wav, lanes=4, engine="numpy")
            self.assertLessEqual(drone_chart["difficulties"]["normal"]["noteCount"], 2)

    def test_section_aware_density_favors_loud_drop_over_quiet_breakdown(self) -> None:
        sr = 22050
        duration_s = 16.0
        n = int(sr * duration_s)
        signal = np.zeros(n, dtype=np.float32)
        beat_period = 0.5  # 120 BPM
        idx = 0
        while idx * beat_period < duration_s - 0.5:
            bt = idx * beat_period
            start = int(bt * sr)
            # Quiet breakdown in first half (0..8s), loud drop in second half (8..16s)
            amp = 0.22 if bt < 8.0 else 0.92
            k_len = min(int(0.14 * sr), n - start)
            kt = np.arange(k_len, dtype=np.float32) / sr
            signal[start : start + k_len] += amp * np.sin(2.0 * np.pi * 140.0 * kt) * np.exp(-kt * 18.0)
            half = int((bt + 0.25) * sr)
            if half < n - int(0.06 * sr):
                h_len = int(0.05 * sr)
                ht = np.arange(h_len, dtype=np.float32) / sr
                signal[half : half + h_len] += (amp * 0.7) * np.sin(2.0 * np.pi * 2400.0 * ht) * np.exp(-ht * 35.0)
            idx += 1

        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "dynamics.wav"
            pcm = (np.clip(signal, -1.0, 1.0) * 32767.0).astype(np.int16)
            with wave.open(str(wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm.tobytes())

            chart = analyze_beats.analyze_audio_to_beatmap(audio_path=wav, lanes=4, engine="numpy")
            notes = chart["difficulties"]["normal"]["notes"]
            quiet_notes = [x for x in notes if 1.5 <= x["t"] < 8.0]
            drop_notes = [x for x in notes if 8.0 <= x["t"] < 14.5]
            self.assertGreater(
                len(drop_notes),
                len(quiet_notes),
                f"Expected more notes in loud drop ({len(drop_notes)}) than quiet breakdown ({len(quiet_notes)})",
            )

    def test_rolling_band_baseline_tracks_local_energy(self) -> None:
        # 200 frames: first 100 quiet (1.0), last 100 loud (10.0)
        series = np.concatenate([np.full(100, 1.0, dtype=np.float64), np.full(100, 10.0, dtype=np.float64)])
        baseline = analyze_beats._compute_rolling_baseline(series, window_frames=21)
        self.assertEqual(len(baseline), 200)
        # Local baseline in quiet region should stay much lower than in loud region
        self.assertLess(float(baseline[25]), 3.0)
        self.assertGreater(float(baseline[175]), 7.0)

    def test_bar_one_opening_notes_preserved_before_one_second(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "opening.wav"
            synthesize_test_song(wav, bpm=120.0, duration_s=8.0)
            chart = analyze_beats.analyze_audio_to_beatmap(audio_path=wav, lanes=4, engine="numpy")
            normal_notes = chart["difficulties"]["normal"]["notes"]
            early_notes = [n for n in normal_notes if n["t"] < 1.1]
            self.assertGreaterEqual(len(early_notes), 1, "Expected bar-one opening notes before 1.1s")

    def test_difficulty_rating_weights_chords_holds_and_peak_bursts(self) -> None:
        # 20 single taps spaced evenly over 10s
        single_taps = [{"t": round(0.5 * i, 3), "lane": i % 4, "dur": 0.0, "type": "tap"} for i in range(20)]
        # Same 20 notes, but paired into 10 two-note chords over 10s
        chords = [
            {"t": round(1.0 * i, 3), "lane": lane, "dur": 0.0, "type": "tap"}
            for i in range(10)
            for lane in (0, 3)
        ]
        # Same 20 notes, but with 1.0s holds
        holds = [{"t": round(0.5 * i, 3), "lane": i % 4, "dur": 1.0, "type": "hold"} for i in range(20)]
        # 20 single taps concentrated into a 4s burst inside a 10s track
        burst = [{"t": round(3.0 + 0.2 * i, 3), "lane": i % 4, "dur": 0.0, "type": "tap"} for i in range(20)]

        r_single = analyze_beats._compute_difficulty_rating(single_taps, 10.0)
        r_chords = analyze_beats._compute_difficulty_rating(chords, 10.0)
        r_holds = analyze_beats._compute_difficulty_rating(holds, 10.0)
        r_burst = analyze_beats._compute_difficulty_rating(burst, 10.0)

        self.assertGreater(r_chords, r_single)
        self.assertGreater(r_holds, r_single)
        self.assertGreater(r_burst, r_single)


if __name__ == "__main__":
    unittest.main()
