# J.A.R.V.I.S.

Ein lokaler Sprachassistent für CachyOS im Jarvis-Stil: Wake-Word, Spracherkennung
und Sprachausgabe laufen **offline auf deinem Rechner**, das Denken übernimmt
Claude. Dazu ein HUD im Browser, das mitzeichnet, was gerade passiert, und auf dem
Claude Rechercheergebnisse, Listen und Details ablegen kann.

```
Mikrofon ──► VAD ──► Whisper ──► Wake-Word ──► Claude ──► Piper ──► Lautsprecher
   (lokal)   (lokal)   (lokal)      (lokal)     (API)     (lokal)
                                       │
                                       └──► HUD (WebSocket, localhost)
```

Den Rechner verlässt nur der erkannte **Text** — nie dein Audio.

---

## Installation

Zeile für Zeile eingeben — nicht als Block einfügen, sonst laufen die Befehle
weiter, obwohl einer davor fehlgeschlagen ist.

```bash
git clone https://github.com/cube3-code/Jarvis.git ~/Jarvis
cd ~/Jarvis
./scripts/install.sh
```

> Solange der Einrichtungs-PR noch offen ist, liegt der Code nicht auf `main`.
> Bis zum Merge stattdessen den Branch klonen:
> `git clone -b claude/jarvis-cachy-os-env-7kydvl https://github.com/cube3-code/Jarvis.git ~/Jarvis`

Das Skript installiert Systempakete (`portaudio`, `ffmpeg`, `espeak-ng`), legt ein
Python-Venv unter `.venv/` an, zieht die Abhängigkeiten und lädt die
Piper-Stimmen nach `~/.local/share/jarvis/models/`.

Danach den API-Schlüssel eintragen — aus der
[Anthropic Console](https://console.anthropic.com/settings/keys). Trag deinen
Editor ein; `nano` ist auf CachyOS immer da:

```bash
nano .env         # ANTHROPIC_API_KEY=sk-ant-...
```

Einrichtung prüfen:

```bash
.venv/bin/python -m jarvis --check
```

Starten:

```bash
.venv/bin/python -m jarvis --open
```

Das HUD läuft dann auf <http://127.0.0.1:8765>. Beim allerersten Start lädt
faster-whisper noch das Erkennungsmodell (bei `medium` rund 1,5 GB) — danach geht
es sofort los.

---

## Bedienung

| Aktion | Wie |
|---|---|
| Frage stellen | „**Jarvis**, wie warm wird die CPU gerade?" |
| Nachfragen | Direkt weiterreden — 25 Sekunden lang ohne Namen |
| Unterbrechen | „**Jarvis, stopp**", `Esc`, oder Knopf *Stopp* |
| Tippen statt sprechen | Eingabefeld unten, `/` springt hinein |
| Verlauf löschen | Knopf *Neu* |

Deutsch und Englisch werden automatisch erkannt — Jarvis antwortet in der Sprache,
in der du ihn ansprichst, mit passender Stimme.

### Was Jarvis kann

- **Recherchieren** — Claude durchsucht das Web, wenn die Frage aktuelles Wissen
  braucht. Gesprochen kommt die Zusammenfassung, die Details landen im HUD.
- **Den Rechner beobachten** — CPU, RAM, Temperaturen, GPU, Akku, Uptime.
- **Anzeigen** — alles, was man lieber liest als hört, schiebt Claude als Panel
  ins rechte Feld.
- **Sich Dinge merken** — dauerhaft in `~/.local/share/jarvis/memory.json`.
- **Lautstärke setzen** — über `wpctl` / `pactl` / `amixer`.

Bewusst *nicht* eingebaut: freies Ausführen von Shell-Befehlen. Ein Assistent, der
auf Zuruf beliebige Kommandos ausführt, ist eine Fernsteuerung deines Rechners
über den Mikrofonkanal. Falls du das willst, ist `jarvis/brain/tools.py` die
Stelle dafür — dann aber bitte mit Allowlist.

---

## Autostart

```bash
mkdir -p ~/.config/systemd/user
sed "s|%JARVIS_DIR%|$PWD|g" systemd/jarvis.service > ~/.config/systemd/user/jarvis.service
systemctl --user daemon-reload
systemctl --user enable --now jarvis
journalctl --user -u jarvis -f
```

---

## Einstellungen

Alles über `.env` (siehe `.env.example`). Die Stellschrauben, die am meisten
ausmachen:

| Variable | Standard | Wirkung |
|---|---|---|
| `JARVIS_MODEL` | `claude-opus-5` | `claude-sonnet-5` antwortet schneller und kostet weniger |
| `JARVIS_EFFORT` | `medium` | `low` für kürzere Wartezeit, `high` für harte Fragen |
| `JARVIS_STT_MODEL` | `medium` | `small` auf schwacher CPU, `large-v3-turbo` mit GPU |
| `JARVIS_VAD_FACTOR` | `3.0` | Höher = unempfindlicher gegen Hintergrundgeräusche |
| `JARVIS_WAKE_WORD` | `true` | `false` = reagiert auf alles (nur in ruhiger Umgebung) |
| `JARVIS_BARGE_IN` | `false` | `true` = Unterbrechen während der Ausgabe (**nur mit Kopfhörern**) |
| `JARVIS_INPUT_DEVICE` | leer | Gerätename; Liste mit `python -m sounddevice` |

Die Persönlichkeit steht in `jarvis/persona.md` — reiner Text, direkt änderbar.
Dort steht auch, warum die Antworten kurz sind: sie werden vorgelesen.

---

## Fehlersuche

**Er hört mich nicht.** `python -m sounddevice` zeigt die Geräte; den richtigen
Namen in `JARVIS_INPUT_DEVICE` eintragen. Reagiert er zu selten, `JARVIS_VAD_FACTOR`
auf `2.0` senken.

**Er antwortet auf sich selbst.** Passiert nur mit `JARVIS_BARGE_IN=true` über
Lautsprecher — dann wieder auf `false`.

**Keine Stimme.** `python -m jarvis --check` sagt, ob Piper und die Stimmdateien
da sind. Fehlen sie: `./scripts/download-models.sh`.

**Erkennung ist ungenau.** Größeres Modell: `JARVIS_STT_MODEL=large-v3-turbo`.
Auf CPU spürbar langsamer, mit NVIDIA-GPU kaum.

**Whisper findet die GPU nicht.** `sudo pacman -S cudnn`, dann
`JARVIS_STT_DEVICE=cuda`.

---

## Aufbau

```
jarvis/
  __main__.py      CLI, Start, Selbsttest (--check)
  config.py        Konfiguration aus .env / Umgebung
  pipeline.py      Regelkreis: Mikro → Erkennung → Claude → Ausgabe
  bus.py           Event-Bus zwischen Pipeline und HUD
  server.py        HTTP + WebSocket für das HUD
  persona.md       Charakter und Antwortstil
  audio/
    capture.py     Mikrofon, adaptive Sprachsegmentierung
    stt.py         faster-whisper
    tts.py         Piper, satzweise gestreamt
  brain/
    client.py      Claude: Streaming, Werkzeug-Schleife, Verlauf
    tools.py       Lokale Werkzeuge (Systemstatus, HUD, Notizen)
hud/               Oberfläche (HTML/CSS/JS, keine Frameworks)
tests/             Kernlogik ohne Hardware
```

Tests: `python tests/test_logic.py`

---

## Kosten

Nur die Claude-Anfragen kosten etwas; Erkennung und Ausgabe sind lokal und
kostenlos. Eine typische kurze Frage-Antwort-Runde mit Opus 5 liegt im
niedrigen einstelligen Cent-Bereich, eine Runde mit Websuche etwas darüber.
Wer viel plaudert, fährt mit `JARVIS_MODEL=claude-sonnet-5` deutlich günstiger.
