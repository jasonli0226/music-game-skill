from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.test_analyze_beats import synthesize_test_song

REPO_ROOT = Path(__file__).resolve().parents[1]
GENERATE_SCRIPT = REPO_ROOT / "skills" / "music-game" / "scripts" / "generate_game.py"
CLI_JS = REPO_ROOT / "bin" / "cli.js"


class TestEndToEnd(unittest.TestCase):
    def test_generate_game_cli_produces_playable_single_file_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wav = tmp_path / "Synthwave Artist - Night Drive.wav"
            out_html = tmp_path / "night-drive.html"
            out_bm = tmp_path / "night-drive.beatmap.json"
            synthesize_test_song(wav, bpm=120.0, duration_s=10.0)

            proc = subprocess.run(
                [
                    sys.executable,
                    str(GENERATE_SCRIPT),
                    "--file",
                    str(wav),
                    "--out",
                    str(out_html),
                    "--theme",
                    "synthwave",
                    "--lanes",
                    "4",
                    "--engine",
                    "numpy",
                    "--save-beatmap",
                    str(out_bm),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"CLI failed:\n{proc.stderr}\n{proc.stdout}")

            summary = json.loads(proc.stdout)
            self.assertEqual(summary["title"], "Night Drive")
            self.assertEqual(summary["artist"], "Synthwave Artist")
            self.assertEqual(summary["theme"], "synthwave")
            self.assertTrue(out_html.is_file())
            self.assertTrue(out_bm.is_file())

            # When ffmpeg is installed, WAV is compressed to compact MP3 data URI; otherwise WAV data URI
            html = out_html.read_text(encoding="utf-8")
            expected_mime = "data:audio/mpeg;base64," if shutil.which("ffmpeg") else "data:audio/wav;base64,"
            self.assertIn(expected_mime, html)
            self.assertIn("Sunset Synthwave", html)

    def test_npm_cli_check_and_install(self) -> None:
        check_proc = subprocess.run(
            ["node", str(CLI_JS), "check"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(check_proc.returncode, 0, check_proc.stderr)
        self.assertIn("music-game-skill environment check", check_proc.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            install_proc = subprocess.run(
                ["node", str(CLI_JS), "install", "--target", tmp],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(install_proc.returncode, 0, install_proc.stderr)
            installed_skill = Path(tmp) / "music-game" / "SKILL.md"
            self.assertTrue(installed_skill.is_file())


if __name__ == "__main__":
    unittest.main()
