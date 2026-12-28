from __future__ import annotations

import math
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "music-game" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fetch_audio  # noqa: E402


def _write_silent_wav(path: Path, duration_s: float = 0.5, sr: int = 22050) -> None:
    frames = int(duration_s * sr)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00" * frames)


class TestFetchAudio(unittest.TestCase):
    def test_sanitize_slug_strips_unsafe_chars(self) -> None:
        self.assertEqual(fetch_audio.sanitize_slug("Daft Punk - One More Time!!"), "daft-punk-one-more-time")
        self.assertEqual(fetch_audio.sanitize_slug("   "), "untitled-track")

    def test_parse_artist_title_handles_mv_tags_and_underscore_separator(self) -> None:
        self.assertEqual(
            fetch_audio.parse_artist_title("[MV] BESTie _ Love Options (Official Video)"),
            ("BESTie", "Love Options"),
        )

    def test_resolve_local_file_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "My Track - Demo.wav"
            _write_silent_wav(wav)
            meta = fetch_audio.resolve_audio(file_path=str(wav))
            self.assertEqual(meta.source, "local")
            self.assertEqual(Path(meta.audio_path).resolve(), wav.resolve())
            self.assertEqual(meta.title, "Demo")
            self.assertEqual(meta.artist, "My Track")

    def test_resolve_local_file_rejects_missing_or_unsupported(self) -> None:
        with self.assertRaises(fetch_audio.AudioFetchError):
            fetch_audio.resolve_audio(file_path="/nonexistent/song.mp3")

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "notes.txt"
            bad.write_text("not audio", encoding="utf-8")
            with self.assertRaises(fetch_audio.AudioFetchError):
                fetch_audio.resolve_audio(file_path=str(bad))

    def test_resolve_song_query_without_ytdlp_gives_actionable_error(self) -> None:
        with mock.patch("fetch_audio.shutil.which", return_value=None):
            with self.assertRaises(fetch_audio.AudioFetchError) as ctx:
                fetch_audio.resolve_audio(song_query="Bad Apple")
            self.assertIn("yt-dlp", str(ctx.exception))
            self.assertIn("--file", str(ctx.exception))

    def test_resolve_ytdlp_falls_back_to_uvx(self) -> None:
        def fake_which(name: str) -> str | None:
            return "/usr/local/bin/uvx" if name == "uvx" else None

        with mock.patch("fetch_audio.shutil.which", side_effect=fake_which):
            self.assertEqual(fetch_audio._resolve_ytdlp_command(), ["/usr/local/bin/uvx", "yt-dlp"])

    def test_resolve_requires_either_file_or_query(self) -> None:
        with self.assertRaises(fetch_audio.AudioFetchError):
            fetch_audio.resolve_audio()

    def test_malformed_ytdlp_json_raises_audio_fetch_error(self) -> None:
        fake_proc = mock.Mock(returncode=0, stdout="WARNING: noisy stdout\nnot json", stderr="")
        with (
            mock.patch("fetch_audio._resolve_ytdlp_command", return_value=["yt-dlp"]),
            mock.patch("fetch_audio.shutil.which", return_value="/usr/bin/ffmpeg"),
            mock.patch("fetch_audio.subprocess.run", return_value=fake_proc),
            tempfile.TemporaryDirectory() as tmp,
        ):
            with self.assertRaises(fetch_audio.AudioFetchError) as ctx:
                fetch_audio.resolve_audio(song_query="Test Song", output_dir=tmp)
            self.assertIn("parse", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
