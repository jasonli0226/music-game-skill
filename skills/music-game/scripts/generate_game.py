#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "librosa>=0.10",
#   "numpy>=1.24",
#   "soundfile>=0.12",
# ]
# ///
"""End-to-end CLI: resolve audio -> analyze beats -> build single-file HTML rhythm game."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from analyze_beats import analyze_audio_to_beatmap  # noqa: E402
from build_game import THEMES, build_game_html  # noqa: E402
from fetch_audio import AudioFetchError, resolve_audio  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Turn any song or local audio file into a playable self-contained HTML keyboard rhythm game."
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--song", help="Song name or YouTube URL (uses yt-dlp + ffmpeg)")
    source_group.add_argument("--file", dest="file_path", help="Path to local audio file (.mp3/.wav/.ogg/.flac/.m4a)")

    parser.add_argument("--out", help="Output HTML file path (default: ./<song-slug>-game.html)")
    parser.add_argument("--cache-dir", default="./.music-game-cache", help="Directory for downloaded audio")
    parser.add_argument("--title", help="Override song title")
    parser.add_argument("--artist", help="Override artist name")
    parser.add_argument("--lanes", type=int, default=4, choices=(4, 5, 6, 7), help="Number of keyboard lanes")
    parser.add_argument("--keys", help="Comma-separated custom lane keys (e.g. A,S,K,L)")
    parser.add_argument("--theme", default="cyberpunk", choices=sorted(THEMES.keys()), help="Visual theme preset")
    parser.add_argument("--offset-ms", type=int, default=0, help="Initial audio offset in ms")
    parser.add_argument("--engine", choices=("auto", "librosa", "numpy"), default="auto", help="MIR analysis engine")
    parser.add_argument("--no-embed", action="store_true", help="Link external audio instead of Base64 embedding")
    parser.add_argument("--save-beatmap", help="Optional path to also write the raw beatmap JSON")
    args = parser.parse_args(argv)

    try:
        meta = resolve_audio(
            file_path=args.file_path,
            song_query=args.song,
            output_dir=args.cache_dir,
            title_override=args.title,
            artist_override=args.artist,
        )
    except AudioFetchError as exc:
        print(f"Audio resolution failed: {exc}", file=sys.stderr)
        return 1

    beatmap = analyze_audio_to_beatmap(
        audio_path=meta.audio_path,
        title=meta.title,
        artist=meta.artist,
        source=meta.source,
        lanes=args.lanes,
        offset_ms=args.offset_ms,
        engine=args.engine,
    )

    if args.save_beatmap:
        bm_path = Path(args.save_beatmap)
        bm_path.parent.mkdir(parents=True, exist_ok=True)
        bm_path.write_text(json.dumps(beatmap, indent=2), encoding="utf-8")

    custom_keys = [k.strip() for k in args.keys.split(",")] if args.keys else None
    out_path = Path(args.out) if args.out else Path(f"{meta.slug}-game.html")
    built = build_game_html(
        audio_path=meta.audio_path,
        beatmap=beatmap,
        output_path=out_path,
        theme_name=args.theme,
        custom_keys=custom_keys,
        embed_audio=not args.no_embed,
    )

    summary = {
        "html": str(built.resolve()),
        "sizeMB": round(built.stat().st_size / (1024 * 1024), 2),
        "title": beatmap["title"],
        "artist": beatmap["artist"],
        "bpm": beatmap["bpm"],
        "duration": beatmap["duration"],
        "lanes": beatmap["lanes"],
        "engine": beatmap["engine"],
        "theme": args.theme,
        "difficulties": {k: v["noteCount"] for k, v in beatmap["difficulties"].items()},
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
