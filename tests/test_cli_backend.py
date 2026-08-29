"""Tests für das Abo-Backend: stream-json-Parsing, MCP-Server, Backend-Wahl.

Die JSON-Zeilen stammen aus einem echten Lauf von
`claude -p --output-format stream-json --include-partial-messages`.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.brain import cli as cli_mod
from jarvis.brain import mcp_server
from jarvis.brain.sentences import SentenceEmitter


def _delta(text: str) -> dict:
    return {
        "type": "stream_event",
        "event": {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": text},
        },
    }


class FakeBrain(cli_mod.CliBrain):
    """CliBrain ohne Subprozess - nur die Ereignisverarbeitung."""

    def __init__(self) -> None:  # bewusst ohne super().__init__
        self.limits = {}
        self._session_id = None
        self._confirmed_session = False
        self._error_text = None


class SentenceSplitTest(unittest.TestCase):
    def test_speaks_sentence_before_answer_is_complete(self) -> None:
        spoken: list[str] = []
        emitter = SentenceEmitter(on_sentence=spoken.append)
        for chunk in ["Der Rechner ", "läuft stabil. ", "Die CPU ist bei "]:
            emitter.feed(chunk)
        # Erster Satz ist raus, obwohl die Antwort noch weiterläuft.
        self.assertEqual(spoken, ["Der Rechner läuft stabil."])
        emitter.feed("40 Prozent.", force=True)
        self.assertEqual(spoken[-1], "Die CPU ist bei 40 Prozent.")

    def test_full_text_survives_splitting(self) -> None:
        emitter = SentenceEmitter()
        emitter.feed("Eins. ")
        emitter.feed("Zwei.")
        emitter.flush()
        self.assertEqual(emitter.text, "Eins. Zwei.")

    def test_drop_pending_discards_unspoken_rest(self) -> None:
        spoken: list[str] = []
        emitter = SentenceEmitter(on_sentence=spoken.append)
        emitter.feed("Angefangener Satz ohne Ende")
        emitter.drop_pending()
        emitter.flush()
        self.assertEqual(spoken, [])


class StreamParsingTest(unittest.TestCase):
    def test_text_deltas_become_spoken_sentences(self) -> None:
        brain = FakeBrain()
        spoken: list[str] = []
        emitter = SentenceEmitter(on_sentence=spoken.append)
        for chunk in ["Hall", "o. ", "Alles klar."]:
            brain._handle_event(_delta(chunk), emitter, None)
        emitter.flush()
        self.assertEqual(spoken, ["Hallo.", "Alles klar."])
        self.assertEqual(emitter.text, "Hallo. Alles klar.")

    def test_non_text_events_are_ignored(self) -> None:
        brain = FakeBrain()
        emitter = SentenceEmitter()
        for event in (
            {"type": "system", "subtype": "init"},
            {"type": "stream_event", "event": {"type": "message_start"}},
            {"type": "stream_event", "event": {"type": "content_block_stop", "index": 0}},
        ):
            self.assertIsNone(brain._handle_event(event, emitter, None))
        self.assertEqual(emitter.text, "")

    def test_parse_line_skips_noise(self) -> None:
        self.assertIsNone(cli_mod._parse_line(b"Shell cwd was reset\n"))
        self.assertIsNone(cli_mod._parse_line(b"\n"))
        self.assertIsNone(cli_mod._parse_line(b"{kaputt\n"))
        self.assertEqual(cli_mod._parse_line(b'{"type":"x"}\n'), {"type": "x"})

    def test_error_result_produces_speakable_sentence(self) -> None:
        brain = FakeBrain()
        message = brain._handle_event(
            {"type": "result", "is_error": True, "result": "Usage limit reached"},
            SentenceEmitter(),
            None,
        )
        self.assertIn("kontingent", message.lower())

    def test_successful_result_confirms_session(self) -> None:
        brain = FakeBrain()
        brain._handle_event(
            {"type": "result", "is_error": False, "session_id": "abc"},
            SentenceEmitter(),
            None,
        )
        self.assertEqual(brain._session_id, "abc")
        self.assertTrue(brain._confirmed_session)


class ToolStatusTest(unittest.TestCase):
    """Das HUD soll während eines Werkzeugaufrufs umschalten."""

    def test_tool_use_reports_readable_status(self) -> None:
        brain = FakeBrain()
        seen: list[tuple[str, str]] = []
        # Genau die Form, die die CLI liefert (geprüft an echtem Ausgabestrom).
        brain._handle_event(
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "WebSearch", "input": {}},
            ]}},
            SentenceEmitter(),
            lambda kind, detail: seen.append((kind, detail)),
        )
        self.assertEqual(seen, [("tool", "Recherche")])

    def test_mcp_tool_names_are_shortened_for_display(self) -> None:
        self.assertEqual(cli_mod._tool_label("mcp__jarvis__system_status"), "Systemstatus")
        self.assertEqual(cli_mod._tool_label("mcp__jarvis__hud_panel"), "Anzeige")
        # Unbekanntes Werkzeug: lieber der nackte Name als gar nichts.
        self.assertEqual(cli_mod._tool_label("mcp__jarvis__neu"), "neu")

    def test_text_blocks_do_not_trigger_status(self) -> None:
        brain = FakeBrain()
        seen: list = []
        brain._handle_event(
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "hi"}]}},
            SentenceEmitter(), lambda k, d: seen.append((k, d)))
        self.assertEqual(seen, [])


class RateLimitTest(unittest.TestCase):
    # Genau die Struktur, die die CLI liefert.
    RAW = {
        "status": "allowed",
        "unifiedWindows": {
            "five_hour": {"utilization": 0.39, "resetsAt": 1788051000},
            "seven_day": {"utilization": 0.04, "resetsAt": 1788220800},
        },
    }

    def test_reads_subscription_usage(self) -> None:
        summary = cli_mod._limit_summary(self.RAW)
        self.assertEqual(summary["five_hour"], 39.0)
        self.assertEqual(summary["seven_day"], 4.0)
        self.assertFalse(summary["warn"])

    def test_warns_when_window_nearly_spent(self) -> None:
        raw = {"unifiedWindows": {"five_hour": {"utilization": 0.91}}}
        summary = cli_mod._limit_summary(raw)
        self.assertTrue(summary["warn"])
        self.assertIn("91", summary["label"])

    def test_survives_missing_and_broken_fields(self) -> None:
        self.assertEqual(cli_mod._limit_summary({})["five_hour"], 0.0)
        broken = {"unifiedWindows": {"five_hour": {"utilization": "viel"}}}
        self.assertEqual(cli_mod._limit_summary(broken)["five_hour"], 0.0)

    def test_brain_stores_limits_for_the_hud(self) -> None:
        brain = FakeBrain()
        brain._handle_event(
            {"type": "rate_limit_event", "rate_limit_info": self.RAW},
            SentenceEmitter(),
            None,
        )
        self.assertEqual(brain.limits["five_hour"], 39.0)


class McpServerTest(unittest.TestCase):
    TOOLS = [{"name": "hud_panel", "description": "d", "inputSchema": {"type": "object"}}]

    def test_initialize_mirrors_client_protocol_version(self) -> None:
        reply = mcp_server.handle(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-03-26"}},
            self.TOOLS,
        )
        self.assertEqual(reply["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(reply["result"]["serverInfo"]["name"], "jarvis")

    def test_lists_tools(self) -> None:
        reply = mcp_server.handle(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, self.TOOLS)
        self.assertEqual(reply["result"]["tools"], self.TOOLS)

    def test_notifications_get_no_reply(self) -> None:
        self.assertIsNone(mcp_server.handle(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}, self.TOOLS))

    def test_unknown_method_is_an_error_not_a_crash(self) -> None:
        reply = mcp_server.handle(
            {"jsonrpc": "2.0", "id": 3, "method": "was/auch/immer"}, self.TOOLS)
        self.assertEqual(reply["error"]["code"], -32601)

    def test_tool_call_reports_unreachable_jarvis(self) -> None:
        original = mcp_server.call_jarvis
        mcp_server.call_jarvis = lambda *a, **k: (_ for _ in ()).throw(OSError("weg"))
        try:
            reply = mcp_server.handle(
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "hud_panel", "arguments": {}}},
                self.TOOLS,
            )
        finally:
            mcp_server.call_jarvis = original
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("nicht erreichbar", reply["result"]["content"][0]["text"])

    def test_tool_call_passes_result_through(self) -> None:
        original = mcp_server.call_jarvis
        mcp_server.call_jarvis = lambda path, payload, **k: {"result": "ok: " + payload["name"]}
        try:
            reply = mcp_server.handle(
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                 "params": {"name": "system_status", "arguments": {}}},
                self.TOOLS,
            )
        finally:
            mcp_server.call_jarvis = original
        self.assertEqual(reply["result"]["content"][0]["text"], "ok: system_status")
        self.assertNotIn("isError", reply["result"])

    def test_tool_definitions_convert_to_mcp_shape(self) -> None:
        from jarvis.brain.tools import TOOL_DEFINITIONS
        converted = mcp_server._to_mcp_tools(TOOL_DEFINITIONS)
        self.assertTrue(converted)
        for tool in converted:
            self.assertIn("name", tool)
            self.assertIn("inputSchema", tool)
            self.assertNotIn("input_schema", tool)


class BackendSelectionTest(unittest.TestCase):
    def test_default_backend_uses_the_subscription(self) -> None:
        from jarvis.config import Config
        self.assertEqual(Config().brain.backend, "claude_cli")

    def test_mcp_config_is_written_private(self) -> None:
        from jarvis.brain import write_mcp_config
        from jarvis.config import Config
        path = Path(write_mcp_config(Config(), "geheim"))
        try:
            data = json.loads(path.read_text())
            server = data["mcpServers"]["jarvis"]
            self.assertEqual(server["env"]["JARVIS_TOOL_TOKEN"], "geheim")
            self.assertIn("8765", server["env"]["JARVIS_TOOL_URL"])
            # Das Token steht in der Datei - sie darf nur dem Nutzer gehören.
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        finally:
            path.unlink(missing_ok=True)

    def test_command_contains_streaming_and_safety_flags(self) -> None:
        from jarvis.config import Config
        brain = cli_mod.CliBrain(Config(), tools=None)
        cmd = brain._build_command("Wie spät ist es?")
        self.assertIn("-p", cmd)
        self.assertIn("--restricted", cmd)
        self.assertIn("stream-json", cmd)
        self.assertIn("--include-partial-messages", cmd)
        for blocked in cli_mod.BLOCKED_TOOLS:
            self.assertIn(blocked, cmd)
        self.assertIn("Wie spät ist es?", cmd)

    def test_second_turn_resumes_the_session(self) -> None:
        from jarvis.config import Config
        brain = cli_mod.CliBrain(Config(), tools=None)
        brain._build_command("erste Frage")
        brain._handle_event(
            {"type": "result", "is_error": False, "session_id": "sess-1"},
            SentenceEmitter(), None)
        cmd = brain._build_command("zweite Frage")
        self.assertIn("--resume", cmd)
        self.assertIn("sess-1", cmd)

    def test_errors_are_described_without_the_anthropic_package(self) -> None:
        from jarvis.brain.errors import describe_failure
        self.assertIn("kontingent", describe_failure(RuntimeError("usage limit reached")).lower())
        self.assertIn("verbindung", describe_failure(OSError("connection refused")).lower())
        self.assertIn("an", describe_failure(RuntimeError("not logged in")).lower())


class PiperLookupTest(unittest.TestCase):
    """pip legt piper ins Venv, nicht in den PATH - das muss gefunden werden."""

    def test_finds_binary_next_to_the_interpreter(self) -> None:
        import os
        import tempfile
        from unittest import mock
        from jarvis.audio.tts import find_piper

        with tempfile.TemporaryDirectory() as tmp:
            fake_venv_bin = Path(tmp) / "bin"
            fake_venv_bin.mkdir()
            (fake_venv_bin / "piper").write_text("#!/bin/sh\n")
            (fake_venv_bin / "piper").chmod(0o755)
            with mock.patch("sys.executable", str(fake_venv_bin / "python")):
                found = find_piper("piper")
            self.assertEqual(found, str(fake_venv_bin / "piper"))

    def test_absolute_path_is_used_as_given(self) -> None:
        from jarvis.audio.tts import find_piper
        self.assertIsNone(find_piper("/gibt/es/nicht/piper"))
        self.assertEqual(find_piper(sys.executable), sys.executable)

    def test_falls_back_to_path(self) -> None:
        from unittest import mock
        from jarvis.audio.tts import find_piper
        with mock.patch("shutil.which", return_value="/usr/bin/piper"):
            self.assertEqual(find_piper("piper"), "/usr/bin/piper")


if __name__ == "__main__":
    unittest.main(verbosity=2)
