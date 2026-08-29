"""Übersetzt Fehler beider Backends in einen Satz, den Jarvis sprechen kann.

Die API wirft `anthropic`-Ausnahmen, die CLI meldet Fehler als Text oder stirbt
mit einem Rückgabewert. Beides landet hier, damit die Pipeline nicht wissen
muss, welches Backend gerade läuft - und damit `anthropic` im Abo-Betrieb gar
nicht installiert sein muss.
"""

from __future__ import annotations


def describe_failure(exc: BaseException) -> str:
    """Ein gesprochener Satz für einen fehlgeschlagenen Gesprächsversuch."""
    name = type(exc).__name__
    text = f"{name} {exc}".lower()

    if "cliunavailable" in name.lower() or "not found" in text and "claude" in text:
        return (
            "Die Claude-Code-Kommandozeile fehlt. "
            "Installiere sie mit npm install -g at anthropic-ai claude-code."
        )
    if "connection" in text or "unreachable" in text or "network" in text:
        return "Keine Verbindung zu Claude."
    if "ratelimit" in name.lower() or "rate limit" in text or "usage limit" in text:
        return "Das Nutzungskontingent ist gerade erschöpft. Versuch es später noch einmal."
    if "authentication" in name.lower() or "unauthorized" in text or "not logged in" in text:
        return (
            "Die Anmeldung wird nicht akzeptiert. "
            "Starte einmal claude im Terminal und melde dich an."
        )
    if "timeout" in name.lower() or "timeout" in text:
        return "Die Antwort hat zu lange gedauert."
    return "Da ist etwas schiefgelaufen."
