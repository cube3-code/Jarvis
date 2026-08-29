"""Zerlegt einen Token-Strom satzweise, damit die Ausgabe früh sprechen kann."""

from __future__ import annotations

import re
from typing import Any, Callable

# Satzende für die stückweise Übergabe an die Sprachausgabe.
FLUSH_AT = re.compile(r"[.!?…:]\s|\n")


class SentenceEmitter:
    """Sammelt Deltas und gibt fertige Sätze weiter.

    Beide Backends (API und Claude-Code-CLI) liefern Text in Häppchen. Damit
    Jarvis nicht erst nach der kompletten Antwort zu sprechen beginnt, wird hier
    an Satzgrenzen geschnitten und jeder fertige Satz sofort ausgeliefert.
    """

    def __init__(
        self,
        on_sentence: Callable[[str], Any] | None = None,
        on_delta: Callable[[str], Any] | None = None,
    ) -> None:
        self._on_sentence = on_sentence
        self._on_delta = on_delta
        self._pending = ""
        self._parts: list[str] = []

    def feed(self, text: str, force: bool = False) -> None:
        """Nimmt ein Textstück auf und schiebt fertige Sätze weiter."""
        if text:
            self._pending += text
            self._parts.append(text)
            if self._on_delta is not None:
                self._on_delta(text)

        while True:
            match = FLUSH_AT.search(self._pending)
            if not match:
                break
            sentence = self._pending[: match.end()].strip()
            self._pending = self._pending[match.end():]
            if sentence and self._on_sentence is not None:
                self._on_sentence(sentence)

        if force and self._pending.strip():
            if self._on_sentence is not None:
                self._on_sentence(self._pending.strip())
            self._pending = ""

    def flush(self) -> None:
        self.feed("", force=True)

    @property
    def text(self) -> str:
        """Der bisher gesammelte Gesamttext."""
        return "".join(self._parts).strip()

    def drop_pending(self) -> None:
        """Verwirft angefangenen Text - nach einem Abbruch."""
        self._pending = ""
