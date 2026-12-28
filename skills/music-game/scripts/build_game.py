#!/usr/bin/env python3
"""Bundle audio, beatmap JSON, and theme palette into a self-contained HTML rhythm game."""

from __future__ import annotations

import argparse
import base64
import html as html_escape
import json
import mimetypes
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
DEFAULT_TEMPLATE = ASSETS_DIR / "game-template.html"
COMPRESS_THRESHOLD_BYTES = 3_500_000

THEMES: dict[str, dict[str, Any]] = {
    "cyberpunk": {
        "name": "Cyberpunk Neon",
        "bg": "#080914",
        "surface": "#121528",
        "text": "#f4f7ff",
        "muted": "#8c96b8",
        "accent": "#00f0ff",
        "accent2": "#ff2a85",
        "lanes": ["#00f0ff", "#ff2a85", "#ff2a85", "#00f0ff", "#b84dff", "#ffe600", "#00ff9d"],
    },
    "synthwave": {
        "name": "Sunset Synthwave",
        "bg": "#12071f",
        "surface": "#1e0d33",
        "text": "#fff4fb",
        "muted": "#b894c9",
        "accent": "#ff5e9c",
        "accent2": "#ffb84d",
        "lanes": ["#ff5e9c", "#ffb84d", "#ffb84d", "#ff5e9c", "#7c5cff", "#00e5ff", "#ff3d6e"],
    },
    "arcade": {
        "name": "Classic Arcade",
        "bg": "#0a0e12",
        "surface": "#151d26",
        "text": "#f7fafc",
        "muted": "#8fa3b8",
        "accent": "#38ef7d",
        "accent2": "#ffd200",
        "lanes": ["#38ef7d", "#00c6ff", "#ffd200", "#ff5858", "#c471ed", "#f64f59", "#12c2e9"],
    },
    "midnight": {
        "name": "Midnight Lo-Fi",
        "bg": "#0d1117",
        "surface": "#161b22",
        "text": "#e6edf3",
        "muted": "#8b949e",
        "accent": "#a371f7",
        "accent2": "#58a6ff",
        "lanes": ["#58a6ff", "#a371f7", "#a371f7", "#58a6ff", "#f778ba", "#3fb950", "#d29922"],
    },
    "solar": {
        "name": "Solar Flare",
        "bg": "#140b06",
        "surface": "#24130b",
        "text": "#fff6ed",
        "muted": "#c9a087",
        "accent": "#ff7b00",
        "accent2": "#ffcf33",
        "lanes": ["#ff7b00", "#ffcf33", "#ffcf33", "#ff7b00", "#ff3b30", "#ff9f1c", "#ffd166"],
    },
}


def safe_inline_json(payload: Any) -> str:
    """Serialize JSON safely for embedding inside HTML <script> blocks."""
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    return (
        raw.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _guess_mime(audio_path: Path) -> str:
    ext_map = {
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".flac": "audio/flac",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
        ".opus": "audio/opus",
        ".webm": "audio/webm",
    }
    return ext_map.get(audio_path.suffix.lower()) or mimetypes.guess_type(str(audio_path))[0] or "audio/mpeg"


def _encode_audio_data_uri(audio_path: Path, compress_audio: bool) -> str:
    source_path = audio_path
    should_compress = (
        compress_audio
        and shutil.which("ffmpeg") is not None
        and (audio_path.suffix.lower() in {".wav", ".flac"} or audio_path.stat().st_size > COMPRESS_THRESHOLD_BYTES)
    )

    if should_compress:
        with tempfile.TemporaryDirectory() as tmp:
            compressed = Path(tmp) / "embedded.mp3"
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-i",
                    str(audio_path),
                    "-vn",
                    "-codec:a",
                    "libmp3lame",
                    "-b:a",
                    "128k",
                    str(compressed),
                ],
                capture_output=True,
                check=False,
            )
            if proc.returncode == 0 and compressed.is_file() and compressed.stat().st_size > 0:
                encoded = base64.b64encode(compressed.read_bytes()).decode("ascii")
                return f"data:audio/mpeg;base64,{encoded}"

    mime = _guess_mime(source_path)
    encoded = base64.b64encode(source_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


VALID_CUSTOM_KEY_NAMES = frozenset(
    {
        *(chr(c) for c in range(ord("A"), ord("Z") + 1)),
        *(str(d) for d in range(10)),
        "SPACE",
        "SPC",
        "LEFT",
        "DOWN",
        "UP",
        "RIGHT",
        ";",
        ",",
        ".",
        "/",
        "[",
        "]",
    }
)


def validate_custom_keys(custom_keys: list[str] | None, lanes: int) -> list[str] | None:
    """Validate optional custom key labels match lane count, supported keys, and uniqueness."""
    if custom_keys is None:
        return None
    cleaned = [k.strip() for k in custom_keys if k.strip()]
    if len(cleaned) != lanes:
        raise ValueError(f"Expected {lanes} custom keys for {lanes} lanes, got {len(cleaned)}: {cleaned}")
    normalized = [k.upper() for k in cleaned]
    invalid = [k for k in normalized if k not in VALID_CUSTOM_KEY_NAMES]
    if invalid:
        raise ValueError(
            f"Unsupported custom key name(s): {invalid}. Use A-Z, 0-9, SPACE, LEFT/DOWN/UP/RIGHT, or ; , . / [ ]."
        )
    if len(set(normalized)) != lanes:
        raise ValueError(f"Custom keys must be unique, got duplicates: {cleaned}")
    return normalized


def build_game_html(
    *,
    audio_path: str | Path,
    beatmap: dict[str, Any],
    output_path: str | Path,
    theme_name: str = "cyberpunk",
    custom_theme: dict[str, Any] | None = None,
    custom_keys: list[str] | None = None,
    embed_audio: bool = True,
    compress_audio: bool = True,
    template_path: str | Path = DEFAULT_TEMPLATE,
) -> Path:
    """Inject beatmap, audio, theme, and optional custom keys into the HTML template."""
    if theme_name not in THEMES:
        available = ", ".join(sorted(THEMES.keys()))
        raise ValueError(f"Unknown theme '{theme_name}'. Available themes: {available}")

    lanes = int(beatmap.get("lanes", 4))
    validated_keys = validate_custom_keys(custom_keys, lanes)

    theme = dict(THEMES[theme_name])
    if custom_theme:
        theme.update(custom_theme)

    audio_file = Path(audio_path).expanduser().resolve()
    if not audio_file.is_file():
        raise FileNotFoundError(f"Audio file not found: {audio_file}")

    tpl_file = Path(template_path)
    if not tpl_file.is_file():
        raise FileNotFoundError(f"Game template not found: {tpl_file}")

    if embed_audio:
        audio_src = _encode_audio_data_uri(audio_file, compress_audio=compress_audio)
    else:
        audio_src = audio_file.name

    page_title = html_escape.escape(f"{beatmap.get('title', 'Music Game')} — Rhythm Game", quote=True)
    bundled_themes = {key: dict(val) for key, val in THEMES.items()}
    if custom_theme:
        bundled_themes[theme_name] = dict(theme)

    replacements = {
        "__PAGE_TITLE__": page_title,
        "__BEATMAP_JSON__": safe_inline_json(beatmap),
        "__THEME_JSON__": safe_inline_json(theme),
        "__THEME_KEY_JSON__": safe_inline_json(theme_name),
        "__THEMES_JSON__": safe_inline_json(bundled_themes),
        "__KEYS_JSON__": safe_inline_json(validated_keys),
        "__AUDIO_DATA_URI__": safe_inline_json(audio_src),
    }
    placeholder_re = re.compile("|".join(re.escape(k) for k in replacements))
    rendered = placeholder_re.sub(lambda m: replacements[m.group(0)], tpl_file.read_text(encoding="utf-8"))

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(rendered, encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a single-file HTML rhythm game from audio + beatmap JSON.")
    parser.add_argument("--audio", required=True, help="Audio file path")
    parser.add_argument("--beatmap", required=True, help="Beatmap JSON path")
    parser.add_argument("--out", required=True, help="Output HTML file path")
    parser.add_argument("--theme", default="cyberpunk", choices=sorted(THEMES.keys()), help="Visual theme preset")
    parser.add_argument("--keys", help="Comma-separated lane keys (e.g. A,S,K,L)")
    parser.add_argument("--no-embed", action="store_true", help="Reference audio by filename instead of Base64")
    parser.add_argument("--no-compress", action="store_true", help="Skip MP3 compression when embedding audio")
    args = parser.parse_args(argv)

    beatmap = json.loads(Path(args.beatmap).read_text(encoding="utf-8"))
    custom_keys = [k.strip() for k in args.keys.split(",")] if args.keys else None
    out = build_game_html(
        audio_path=args.audio,
        beatmap=beatmap,
        output_path=args.out,
        theme_name=args.theme,
        custom_keys=custom_keys,
        embed_audio=not args.no_embed,
        compress_audio=not args.no_compress,
    )
    size_mb = out.stat().st_size / (1024 * 1024)
    print(f"Built self-contained game: {out} ({size_mb:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
