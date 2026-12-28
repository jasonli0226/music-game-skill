# Music Game Skill Reference

## Architecture

1. **`scripts/fetch_audio.py`** — Resolves local audio files or fetches MP3 via optional `yt-dlp` + `ffmpeg`.
2. **`scripts/analyze_beats.py`** — Extracts BPM, energy curve, multi-band onsets, and harmonic sustain:
   - **Primary (`librosa`)**: HPSS (harmonic/percussive separation), `beat_track`, `onset_detect(backtrack=True)`, 4-band STFT lane mapping, and harmonic RMS hold detection.
   - **Fallback (`numpy`)**: `ffmpeg` PCM decode → STFT log spectral flux → adaptive peak picking → autocorrelation BPM estimation.
3. **`scripts/build_game.py`** — Compresses large/uncompressed audio to 128 kbps MP3 (when `ffmpeg` is available), Base64-encodes it into `assets/game-template.html`, and safely escapes embedded JSON.
4. **`scripts/generate_game.py`** — Single CLI entrypoint chaining all three steps.

## CLI Options

| Flag | Default | Description |
| --- | --- | --- |
| `--file <path>` | — | Local `.mp3`, `.wav`, `.ogg`, `.flac`, `.m4a`, `.aac`, `.opus`, `.webm` |
| `--song <query>` | — | Song search query or URL (requires `yt-dlp` + `ffmpeg`) |
| `--out <path>` | `./<slug>-game.html` | Output HTML path |
| `--lanes <4\|5\|6\|7>` | `4` | Keyboard lane count |
| `--keys <A,S,K,L>` | — | Custom default lane keybindings (must match lane count) |
| `--theme <preset>` | `cyberpunk` | `cyberpunk`, `synthwave`, `arcade`, `midnight`, `solar` |
| `--offset-ms <int>` | `0` | Initial audio timing offset in milliseconds |
| `--engine <auto\|librosa\|numpy>` | `auto` | Force MIR backend |
| `--no-embed` | `false` | Link audio externally instead of Base64-inlining |
| `--save-beatmap <path>` | — | Also emit standalone beatmap JSON |

## Beatmap JSON Schema (v1)

```json
{
  "version": 1,
  "title": "Track Title",
  "artist": "Artist",
  "source": "local",
  "duration": 182.4,
  "bpm": 128.0,
  "lanes": 4,
  "engine": "librosa",
  "offsetMs": 0,
  "energyCurve": [0.12, 0.48],
  "difficulties": {
    "easy": {
      "label": "Easy",
      "rating": 2.4,
      "noteCount": 140,
      "notes": [
        { "t": 1.25, "lane": 0, "dur": 0.0, "type": "tap", "strength": 0.82 },
        { "t": 2.5, "lane": 3, "dur": 0.62, "type": "hold", "strength": 0.91 }
      ]
    }
  }
}
```

## Keybindings in Generated Game

| Lanes | Keys |
| --- | --- |
| 4K | `D`, `F`, `J`, `K` (or Arrow keys `← ↓ ↑ →`) |
| 5K | `D`, `F`, `Space`, `J`, `K` |
| 6K | `S`, `D`, `F`, `J`, `K`, `L` |
| 7K | `S`, `D`, `F`, `Space`, `J`, `K`, `L` |

In-game shortcuts: `Space`/`Enter` start, `Esc` pause, `R` restart. Click any keycap on the start menu to rebind lanes (saved in `localStorage`) or click **Reset Keys** to restore defaults. Switch between all 5 color palettes live from the **Theme** dropdown, or toggle **Reduced Motion** (auto-enabled when OS `prefers-reduced-motion: reduce` is set). Touch/mouse taps on lanes also work.

## Scoring & Timing Economy

- **Pre-roll countdown:** Starting from the beginning (`PLAY` or `Restart`) runs a `1.5s` visual countdown (`3 → 2 → 1`) while opening bar-one notes scroll cleanly from the top of the highway.
- **Hit windows:** `PERFECT` (`±45 ms`, 300 pts, 100% acc), `GREAT` (`±90 ms`, 200 pts, 75% acc), `GOOD` (`±135 ms`, 100 pts, 50% acc), `MISS` (`>165 ms`, 0 pts, resets combo).
- **Combo multiplier:** Scales `+0.25x` every 15 combo up to `3.0x` on tap/head judgements.
- **Hold notes:** Head judgement uses the standard hit windows above. While held, awards `+35` tick points every `0.12s` and a `+150` completion bonus (with a `0.14s × playbackRate` release grace window). Releasing early triggers `HOLD BREAK` (resets combo and applies a scaled health penalty without double-counting tap accuracy).
- **Difficulty star rating (`★ 1.0–10.0`):** Combines average and 90th-percentile 4-second peak density weighted for chords and hold durations.

## Troubleshooting

- **`yt-dlp is not installed`**: Install with `brew install yt-dlp`, `uv tool install yt-dlp`, or `pip install yt-dlp` (plus `ffmpeg`), or use `--file` with a local MP3/WAV.
- **Audio feels slightly early/late**: Finish one run and click **Apply Avg Offset** on the results screen, or drag the Audio Offset slider in the menu.
- **Large WAV makes huge HTML**: Install `ffmpeg` so `build_game.py` automatically transcodes WAV/FLAC to compact 128 kbps MP3 before Base64 embedding.
