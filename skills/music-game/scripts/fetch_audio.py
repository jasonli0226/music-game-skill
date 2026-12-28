#!/usr/bin/env python3
"""Hybrid audio resolver: accepts a local audio file or fetches via optional yt-dlp."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

SUPPORTED_EXTENSIONS = frozenset({".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".webm"})
MAX_SLUG_LENGTH = 64
YTDLP_TIMEOUT_SECONDS = 180


class AudioFetchError(RuntimeError):
    """Raised when audio cannot be resolved or downloaded."""


@dataclass(frozen=True)
class AudioMetadata:
    audio_path: str
    title: str
    artist: str
    source: str
    slug: str
    source_url: str | None = None


def sanitize_slug(text: str) -> str:
    """Convert arbitrary title text into a safe lowercase filename slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    if not cleaned:
        return "untitled-track"
    return cleaned[:MAX_SLUG_LENGTH].rstrip("-") or "untitled-track"


def parse_artist_title(raw_name: str) -> tuple[str, str]:
    """Split 'Artist - Title' or 'Artist _ Title' strings; fall back to ('Unknown Artist', raw_name)."""
    cleaned = re.sub(
        r"^\s*[\[(](?:mv|official\s*(?:music\s*)?video|audio|pv)[\])]\s*",
        "",
        raw_name,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\s*[\[(](official\s*(music\s*)?video|mv|audio|lyrics?|hd|4k)[\])]",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    for sep in (" - ", " _ ", " – ", " — "):
        if sep in cleaned:
            artist, title = cleaned.split(sep, 1)
            return artist.strip() or "Unknown Artist", title.strip() or cleaned
    return "Unknown Artist", cleaned or "Untitled Track"


def _resolve_local_file(file_path: str, title_override: str | None, artist_override: str | None) -> AudioMetadata:
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise AudioFetchError(f"Audio file not found: {path}")
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise AudioFetchError(f"Unsupported audio format '{path.suffix}'. Supported: {supported}")

    inferred_artist, inferred_title = parse_artist_title(path.stem)
    title = title_override or inferred_title
    artist = artist_override or inferred_artist
    return AudioMetadata(
        audio_path=str(path),
        title=title,
        artist=artist,
        source="local",
        slug=sanitize_slug(f"{artist}-{title}" if artist != "Unknown Artist" else title),
    )


def _resolve_ytdlp_command() -> list[str]:
    """Return the yt-dlp invocation command, falling back to `uvx yt-dlp` if uvx is available."""
    ytdlp_bin = shutil.which("yt-dlp")
    if ytdlp_bin:
        return [ytdlp_bin]
    uvx_bin = shutil.which("uvx")
    if uvx_bin:
        return [uvx_bin, "yt-dlp"]
    raise AudioFetchError(
        "yt-dlp is not installed. Either install it (`brew install yt-dlp`, `uv tool install yt-dlp`, or `pip install yt-dlp`) "
        "or pass a local audio file with `--file path/to/song.mp3`."
    )


def _fetch_via_ytdlp(
    song_query: str,
    output_dir: Path,
    title_override: str | None,
    artist_override: str | None,
) -> AudioMetadata:
    ytdlp_cmd = _resolve_ytdlp_command()
    if not shutil.which("ffmpeg"):
        raise AudioFetchError(
            "ffmpeg is required to extract MP3 audio with yt-dlp. Install ffmpeg or pass a local audio file with `--file`."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    target = song_query if re.match(r"^https?://", song_query.strip()) else f"ytsearch1:{song_query.strip()}"

    meta_proc = subprocess.run(
        [*ytdlp_cmd, "--no-playlist", "--dump-single-json", "--skip-download", target],
        capture_output=True,
        text=True,
        timeout=YTDLP_TIMEOUT_SECONDS,
        check=False,
    )
    if meta_proc.returncode != 0:
        raise AudioFetchError(f"yt-dlp search failed: {meta_proc.stderr.strip() or meta_proc.stdout.strip()}")

    try:
        info = json.loads(meta_proc.stdout)
    except json.JSONDecodeError as exc:
        raise AudioFetchError(f"Failed to parse yt-dlp metadata JSON: {exc}") from exc
    entry = info["entries"][0] if isinstance(info.get("entries"), list) and info["entries"] else info
    raw_title = str(entry.get("title") or song_query)
    uploader = str(entry.get("artist") or entry.get("uploader") or entry.get("channel") or "").strip()
    webpage_url = entry.get("webpage_url") or entry.get("original_url")

    inferred_artist, inferred_title = parse_artist_title(raw_title)
    title = title_override or inferred_title
    artist = artist_override or (inferred_artist if inferred_artist != "Unknown Artist" else (uploader or "Unknown Artist"))
    slug = sanitize_slug(title)

    out_template = str(output_dir / f"{slug}.%(ext)s")
    dl_proc = subprocess.run(
        [
            *ytdlp_cmd,
            "--no-playlist",
            "-x",
            "--audio-format",
            "mp3",
            "--audio-quality",
            "128K",
            "-o",
            out_template,
            webpage_url or target,
        ],
        capture_output=True,
        text=True,
        timeout=YTDLP_TIMEOUT_SECONDS,
        check=False,
    )
    if dl_proc.returncode != 0:
        raise AudioFetchError(f"yt-dlp download failed: {dl_proc.stderr.strip() or dl_proc.stdout.strip()}")

    mp3_path = output_dir / f"{slug}.mp3"
    if not mp3_path.is_file():
        candidates = sorted(output_dir.glob(f"{slug}.*"))
        if not candidates:
            raise AudioFetchError(f"yt-dlp finished but no audio file was created in {output_dir}")
        mp3_path = candidates[0]

    return AudioMetadata(
        audio_path=str(mp3_path.resolve()),
        title=title,
        artist=artist,
        source="youtube",
        slug=slug,
        source_url=str(webpage_url) if webpage_url else None,
    )


def resolve_audio(
    *,
    file_path: str | None = None,
    song_query: str | None = None,
    output_dir: str | Path = ".",
    title_override: str | None = None,
    artist_override: str | None = None,
) -> AudioMetadata:
    """Resolve audio from a local path or optional yt-dlp query."""
    if file_path:
        return _resolve_local_file(file_path, title_override, artist_override)
    if song_query and song_query.strip():
        return _fetch_via_ytdlp(song_query.strip(), Path(output_dir), title_override, artist_override)
    raise AudioFetchError("Provide either --file <local-audio> or --song <query-or-url>.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resolve a local audio file or fetch audio via yt-dlp.")
    parser.add_argument("--file", dest="file_path", help="Path to local audio file (.mp3/.wav/.ogg/.flac/.m4a)")
    parser.add_argument("--song", dest="song_query", help="Song name or YouTube URL (requires yt-dlp + ffmpeg)")
    parser.add_argument("--out-dir", default="./audio-cache", help="Directory for downloaded audio")
    parser.add_argument("--title", help="Override song title")
    parser.add_argument("--artist", help="Override artist name")
    args = parser.parse_args(argv)

    try:
        meta = resolve_audio(
            file_path=args.file_path,
            song_query=args.song_query,
            output_dir=args.out_dir,
            title_override=args.title,
            artist_override=args.artist,
        )
    except AudioFetchError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(asdict(meta), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
