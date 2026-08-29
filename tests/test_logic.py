"""Tests der Kernlogik ohne Hardware: Wake-Word, Satzteilung, Bus, Werkzeuge.

Ausführen:  python -m pytest tests/ -q   (oder: python tests/test_logic.py)
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.audio.tts import split_sentences  # noqa: E402
from jarvis.brain.tools import LocalTools  # noqa: E402
from jarvis.bus import EventBus  # noqa: E402
from jarvis.config import Config  # noqa: E402
from jarvis.pipeline import Pipeline  # noqa: E402


def make_pipeline() -> Pipeline:
    cfg = Config()
    cfg.memory_path = Path(tempfile.mkdtemp()) / "memory.json"
    return Pipeline(cfg, EventBus())


class WakeWordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pipe = make_pipeline()

    def test_wake_word_erkannt_und_entfernt(self) -> None:
        for spoken, expected in [
            ("Jarvis, wie warm ist es draußen?", "wie warm ist es draußen?"),
            ("Hey Jarvis was läuft auf der CPU", "was läuft auf der CPU"),
            ("Dscharvis, mach mal lauter", "mach mal lauter"),
        ]:
            addressed, text = self.pipe._check_wake_word(spoken)
            self.assertTrue(addressed, spoken)
            self.assertEqual(text, expected)

    def test_ohne_wake_word_ignoriert(self) -> None:
        addressed, _ = self.pipe._check_wake_word("Ich rede gerade mit jemand anderem")
        self.assertFalse(addressed)

    def test_nachfrage_ohne_namen_im_zeitfenster(self) -> None:
        self.pipe._last_reply_at = time.time()
        addressed, text = self.pipe._check_wake_word("Und wie sieht es morgen aus?")
        self.assertTrue(addressed)
        self.assertEqual(text, "Und wie sieht es morgen aus?")

    def test_zeitfenster_laeuft_ab(self) -> None:
        self.pipe._last_reply_at = time.time() - 120
        addressed, _ = self.pipe._check_wake_word("Und wie sieht es morgen aus?")
        self.assertFalse(addressed)

    def test_stopp_kommando(self) -> None:
        self.assertTrue(self.pipe._is_stop_command("Stopp!"))
        self.assertTrue(self.pipe._is_stop_command("ruhe"))
        self.assertFalse(self.pipe._is_stop_command("Stopp die Zeit für mich"))


class SentenceTests(unittest.TestCase):
    def test_teilt_an_satzenden(self) -> None:
        text = ("Die Auslastung liegt bei zwölf Prozent. "
                "Der Speicher ist zu einem Drittel belegt. "
                "Alles unauffällig.")
        parts = split_sentences(text)
        self.assertEqual(len(parts), 3)
        self.assertTrue(parts[0].startswith("Die Auslastung"))

    def test_kurze_fragmente_werden_verschmolzen(self) -> None:
        # Ein Zwei-Wort-Satz allein klänge in der Ausgabe abgehackt.
        parts = split_sentences("Ja. Das stimmt. Und zwar deutlich mehr als erwartet.")
        self.assertEqual(len(parts), 1)

    def test_leerer_text(self) -> None:
        self.assertEqual(split_sentences("   "), [])


class BusTests(unittest.TestCase):
    def test_zustand_und_verlauf(self) -> None:
        bus = EventBus()
        bus.publish("state", state="thinking", detail="Denke nach")
        bus.publish("level", value=0.5)
        bus.publish("reply", text="Fertig.")

        self.assertEqual(bus.state["state"], "thinking")
        kinds = [e["kind"] for e in bus.history()]
        self.assertIn("reply", kinds)
        self.assertNotIn("level", kinds)  # Pegel gehören nicht in den Verlauf

    def test_abonnent_erhaelt_events(self) -> None:
        async def scenario() -> dict:
            bus = EventBus()
            stream = bus.subscribe()
            task = asyncio.ensure_future(stream.__anext__())
            await asyncio.sleep(0)  # Abonnement registrieren lassen
            bus.publish("notice", text="hallo")
            return await asyncio.wait_for(task, timeout=1)

        event = asyncio.run(scenario())
        self.assertEqual(event["text"], "hallo")


class ToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp()) / "memory.json"
        self.panels: list[dict] = []
        self.tools = LocalTools(
            self.tmp,
            hud_publish=lambda **kw: self.panels.append(kw),
        )

    def test_notizen_ueberdauern_neustart(self) -> None:
        self.tools.run("remember", {"key": "editor", "value": "Neovim"})
        wieder_geladen = LocalTools(self.tmp)
        self.assertIn("Neovim", wieder_geladen.run("recall", {}))
        self.assertIn("editor", wieder_geladen.memory_summary())

    def test_hud_panel_wird_veroeffentlicht(self) -> None:
        self.tools.run("hud_panel", {"title": "Wetter", "body": "- 18 Grad", "accent": "amber"})
        self.assertEqual(self.panels[0]["title"], "Wetter")
        self.assertEqual(self.panels[0]["accent"], "amber")

    def test_system_status_liefert_json(self) -> None:
        data = json.loads(self.tools.run("system_status", {}))
        self.assertIn("kernel", data)

    def test_unbekanntes_werkzeug_wirft_nicht(self) -> None:
        self.assertIn("Unbekannt", self.tools.run("rm_rf", {}))


class CaptureTests(unittest.TestCase):
    """Segmentierung ohne echtes Mikrofon: Blöcke direkt in den Callback geben."""

    def _feed(self, mic, amplitude: float, blocks: int) -> None:
        import numpy as np

        for _ in range(blocks):
            block = (np.random.default_rng(0).normal(0, amplitude, mic._block)
                     .astype("float32").reshape(-1, 1))
            mic._callback(block, mic._block, None, None)

    def test_sprache_wird_als_segment_ausgegeben(self) -> None:
        from jarvis.audio.capture import MicrophoneStream

        async def scenario():
            cfg = Config().audio
            mic = MicrophoneStream(cfg)
            mic._loop = asyncio.get_running_loop()
            self._feed(mic, 0.001, 10)   # Ruhe: Noise-Floor einpegeln
            self._feed(mic, 0.20, 40)    # Sprache
            self._feed(mic, 0.001, 30)   # Stille -> Segment abschließen
            await asyncio.sleep(0.05)    # call_soon_threadsafe abarbeiten lassen
            return mic._segments.qsize()

        self.assertEqual(asyncio.run(scenario()), 1)

    def test_kurzes_geraeusch_wird_verworfen(self) -> None:
        from jarvis.audio.capture import MicrophoneStream

        async def scenario():
            cfg = Config().audio
            mic = MicrophoneStream(cfg)
            mic._loop = asyncio.get_running_loop()
            self._feed(mic, 0.001, 10)
            self._feed(mic, 0.20, 3)     # Türklappen: zu kurz für Sprache
            self._feed(mic, 0.001, 30)
            await asyncio.sleep(0.05)
            return mic._segments.qsize()

        self.assertEqual(asyncio.run(scenario()), 0)

    def test_stummschaltung_unterdrueckt_aufnahme(self) -> None:
        from jarvis.audio.capture import MicrophoneStream

        async def scenario():
            cfg = Config().audio
            mic = MicrophoneStream(cfg)
            mic._loop = asyncio.get_running_loop()
            mic.set_muted(True)
            self._feed(mic, 0.20, 40)
            self._feed(mic, 0.001, 30)
            await asyncio.sleep(0.05)
            return mic._segments.qsize()

        self.assertEqual(asyncio.run(scenario()), 0)


class ConfigTests(unittest.TestCase):
    def test_umgebungsvariable_ueberschreibt(self) -> None:
        import os

        os.environ["JARVIS_PORT"] = "9999"
        os.environ["JARVIS_WAKE_WORD"] = "false"
        try:
            cfg = Config.load()
            self.assertEqual(cfg.server.port, 9999)
            self.assertFalse(cfg.wake.enabled)
        finally:
            del os.environ["JARVIS_PORT"], os.environ["JARVIS_WAKE_WORD"]


if __name__ == "__main__":
    unittest.main(verbosity=2)
