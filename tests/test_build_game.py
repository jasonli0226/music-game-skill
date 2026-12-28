from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "music-game" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from tests.test_analyze_beats import synthesize_test_song  # noqa: E402
import analyze_beats  # noqa: E402
import build_game  # noqa: E402


class TestBuildGame(unittest.TestCase):
    def test_build_single_file_html_embeds_audio_beatmap_and_valid_js(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wav = tmp_path / "demo.wav"
            synthesize_test_song(wav, duration_s=6.0)
            chart = analyze_beats.analyze_audio_to_beatmap(
                audio_path=wav,
                title="Neon Pulse </script><script>alert(1)</script>",
                artist="Synth Bot",
                lanes=4,
                engine="numpy",
            )
            out_html = tmp_path / "neon-pulse.html"

            result_path = build_game.build_game_html(
                audio_path=wav,
                beatmap=chart,
                output_path=out_html,
                theme_name="cyberpunk",
                embed_audio=True,
                compress_audio=False,
            )

            self.assertEqual(result_path, out_html)
            html = out_html.read_text(encoding="utf-8")

            # Must not leave raw placeholders or break out of script tags
            self.assertNotIn("__BEATMAP_JSON__", html)
            self.assertNotIn("__AUDIO_DATA_URI__", html)
            self.assertNotIn("__THEME_JSON__", html)
            self.assertNotIn("__THEMES_JSON__", html)
            self.assertNotIn("__KEYS_JSON__", html)
            self.assertNotIn("<script>alert(1)</script>", html)
            self.assertNotIn("editorPanel", html)
            self.assertNotIn("btnEditor", html)
            self.assertIn("data:audio/wav;base64,", html)
            self.assertIn("btnResetKeys", html)
            self.assertIn("visibilitychange", html)
            self.assertIn("activePointers", html)
            self.assertIn("outputLatency", html)
            self.assertIn("HOLD BREAK", html)
            self.assertIn("energyBar", html)
            self.assertIn("BEATMAP.energyCurve", html)
            self.assertIn("PREROLL_S", html)
            self.assertIn("selTheme", html)
            self.assertIn("chkReducedMotion", html)
            self.assertIn("prefers-reduced-motion", html)
            self.assertIn('aria-label="Rhythm game highway"', html)
            for preset in ("cyberpunk", "synthwave", "arcade", "midnight", "solar"):
                self.assertIn(f'"{preset}":', html)

            # Extract inline script and syntax-check it with Node.js
            scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
            self.assertGreaterEqual(len(scripts), 1)
            js_file = tmp_path / "extracted.js"
            js_file.write_text("\n".join(scripts), encoding="utf-8")
            proc = subprocess.run(
                ["node", "--check", str(js_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"Generated JS syntax error:\n{proc.stderr}")

    def test_custom_keys_embedded_and_validated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wav = tmp_path / "demo.wav"
            synthesize_test_song(wav, duration_s=4.0)
            chart = analyze_beats.analyze_audio_to_beatmap(audio_path=wav, lanes=4, engine="numpy")

            out_html = tmp_path / "custom-keys.html"
            build_game.build_game_html(
                audio_path=wav,
                beatmap=chart,
                output_path=out_html,
                custom_keys=["A", "S", "K", "L"],
                compress_audio=False,
            )
            html = out_html.read_text(encoding="utf-8")
            self.assertIn('["A","S","K","L"]', html)

            with self.assertRaises(ValueError):
                build_game.build_game_html(
                    audio_path=wav,
                    beatmap=chart,
                    output_path=tmp_path / "bad.html",
                    custom_keys=["A", "S"],
                )
            with self.assertRaises(ValueError):
                build_game.build_game_html(
                    audio_path=wav,
                    beatmap=chart,
                    output_path=tmp_path / "dup.html",
                    custom_keys=["A", "A", "K", "L"],
                )
            with self.assertRaises(ValueError):
                build_game.build_game_html(
                    audio_path=wav,
                    beatmap=chart,
                    output_path=tmp_path / "invalid.html",
                    custom_keys=["HELLO", "S", "K", "L"],
                )

    def test_placeholder_token_inside_song_title_is_not_corrupted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wav = tmp_path / "demo.wav"
            synthesize_test_song(wav, duration_s=3.0)
            chart = analyze_beats.analyze_audio_to_beatmap(
                audio_path=wav,
                title="Track __KEYS_JSON__ Test",
                lanes=4,
                engine="numpy",
            )
            out_html = tmp_path / "placeholder.html"
            build_game.build_game_html(
                audio_path=wav,
                beatmap=chart,
                output_path=out_html,
                custom_keys=["A", "S", "K", "L"],
                compress_audio=False,
            )
            html = out_html.read_text(encoding="utf-8")
            self.assertIn("Track __KEYS_JSON__ Test", html)

    def test_unknown_theme_raises_value_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "demo.wav"
            synthesize_test_song(wav, duration_s=3.0)
            chart = analyze_beats.analyze_audio_to_beatmap(audio_path=wav, lanes=4, engine="numpy")
            with self.assertRaises(ValueError):
                build_game.build_game_html(
                    audio_path=wav,
                    beatmap=chart,
                    output_path=Path(tmp) / "out.html",
                    theme_name="nonexistent-theme",
                )


if __name__ == "__main__":
    unittest.main()
