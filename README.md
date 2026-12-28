# Music Game Skill

[![CI](https://github.com/jasonli0226/music-game-skill/actions/workflows/ci.yml/badge.svg)](https://github.com/jasonli0226/music-game-skill/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A cross-agent skill (compatible with [jas-agent](https://github.com/jasonli0226/jas-agent), Pi, Antigravity, Claude Code, Codex, Cursor, and any Agent Skills-compatible harness) and npm CLI that turns any local song or song search into a **self-contained, single-file HTML5 keyboard rhythm game**—inspired by Steam's *Music Game*.

## Demo

![BESTie — Love Options gameplay preview (muted)](demo/love-option-preview.gif)

*Silent preview generated from **BESTie — Love Options** (`123 BPM`, `librosa` MIR engine, `synthwave` theme, Hard 4K mode).*

## Install as an Agent Skill

```bash
# Universal Agent Skills CLI (jas-agent, Antigravity, Claude Code, Codex, Cursor, etc.)
npx skills add jasonli0226/music-game-skill

# Pi coding agent (Pi catalog / npm or git)
pi install npm:music-game-skill
pi install git:github.com/jasonli0226/music-game-skill

# Or via npm CLI directly
npx music-game-skill install           # installs to ~/.agents/skills/music-game
npx music-game-skill install --claude  # installs to ~/.claude/skills/music-game
```

Once installed, ask your agent:
> "Make a cyberpunk 4-key rhythm game from `~/Music/track.mp3`"
> "I'm bored—build a playable music game for Daft Punk - Digital Love"

## Direct CLI Usage

```bash
# Check environment (uv, python3, ffmpeg, yt-dlp)
npx music-game-skill check

# From a local audio file (works offline)
npx music-game-skill generate --file ./song.mp3 --theme synthwave --out ./song-game.html

# From a song name or URL (uses yt-dlp or auto-falls back to uvx yt-dlp + ffmpeg)
npx music-game-skill generate --song "Porter Robinson - Shelter" --lanes 4 --theme cyberpunk
```

## Features

- **Hybrid Audio Pipeline:** Works with local `.mp3`/`.wav`/`.ogg`/`.flac`/`.m4a` files out of the box, plus optional `yt-dlp` (or automatic `uvx yt-dlp` fallback) + `ffmpeg` song search.
- **MIR Beatmap Engine:** Uses `librosa` (auto-provisioned via PEP 723 + `uv run`) for HPSS harmonic/percussive separation, beat tracking, and 4-band onset-to-lane mapping, with a built-in zero-install NumPy + `ffmpeg` spectral-flux fallback.
- **4 Difficulties in One File:** Generates Easy, Normal, Hard, and Insane charts with tap + hold notes and playability constraints (anti-jack, chord caps, release buffers).
- **Single-File Portable HTML:** Base64-embeds compressed audio directly into the HTML and decodes via Web Audio `AudioContext.decodeAudioData()`—double-click anywhere with zero `file://` CORS issues.
- **Full Rhythm Game Experience:** 4K–7K keyboard + Arrow keys + multi-touch input, click-to-rebind keys (`localStorage`-saved) or `--keys A,S,K,L`, live in-game **Theme** switcher, `prefers-reduced-motion` accessibility mode, 1.5s pre-roll countdown, `AudioContext.currentTime` + output-latency sync, audio offset calibration, scroll speed & practice rate (`0.5x–1.5x`), live FFT + seek-bar waveform visualizer, Autoplay demo, and No-Fail mode.

## Development & Tests

```bash
python3 -m unittest discover -s tests -v
node bin/cli.js check
```

## Note on Audio Sources

Local audio files require no network access. When using `--song`, `yt-dlp` downloads audio locally for personal offline play—respect copyright and platform terms of service and avoid committing copyrighted audio files to public repositories.
