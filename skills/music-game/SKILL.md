---
name: music-game
description: Turn any local audio file or song name into a playable single-file HTML keyboard rhythm game with auto-generated multi-difficulty beatmaps, hold notes, custom keybindings, live FFT visuals, and practice mode. Use when the user asks to make a music game, rhythm game, beatmap, or playable keyboard game from a song or MP3/WAV file, or says they are bored and want to play a song.
license: MIT
---

# Music Game

Generate a self-contained, double-click-playable HTML5 keyboard rhythm game (4K–7K falling-note VSRG) from a local audio file or a song search.

## Workflow

1. **Resolve the audio source**
   - If the user provides a local audio file (`.mp3`, `.wav`, `.ogg`, `.flac`, `.m4a`), pass `--file "<path>"`.
   - If the user gives a song name or URL, pass `--song "<query>"` (uses local `yt-dlp` + `ffmpeg`). If `yt-dlp` is not installed, tell the user how to install it or ask for a local audio file.

2. **Pick options matching the song's vibe**
   - `--lanes`: `4` (default `D F J K` + arrows), `5`, `6`, or `7`.
   - `--keys`: optional comma-separated custom keys (e.g. `--keys "A,S,K,L"`). Players can also click any keycap on the menu to rebind in-browser.
   - `--theme`: pick the best fit (`cyberpunk`, `synthwave`, `arcade`, `midnight`, `solar`).

3. **Run the generator**
   Prefer `uv run` so `librosa` + `soundfile` are auto-provisioned for full MIR beat/onset analysis:
   ```bash
   uv run scripts/generate_game.py --file "/path/to/song.mp3" --theme synthwave --out "./song-game.html"
   ```
   Or with a song query (requires `yt-dlp` and `ffmpeg`):
   ```bash
   uv run scripts/generate_game.py --song "Artist - Song Name" --theme cyberpunk --out "./song-game.html"
   ```
   If `uv` is unavailable, run `python3 scripts/generate_game.py ...` (uses `librosa` if installed, or automatically falls back to the built-in NumPy + `ffmpeg` spectral-flux engine).

4. **Deliver & play**
   - Report the generated `.html` file path, detected BPM, MIR engine used, and note counts across Easy / Normal / Hard / Insane.
   - Remind the user they can open the single `.html` file directly in any browser (no server needed) and play with `D F J K` (or Arrow keys), click any keycap on the menu to rebind keys, and adjust scroll speed or audio offset.

## Reference

See [REFERENCE.md](REFERENCE.md) for beatmap JSON schema, theme customization, dependency setup, and troubleshooting.
