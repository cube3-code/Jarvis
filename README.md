# J.A.R.V.I.S.

Ein lokaler Sprachassistent für CachyOS im Jarvis-Stil: Wake-Word, Spracherkennung
und Sprachausgabe laufen **offline auf deinem Rechner**, das Denken übernimmt
Claude. Dazu ein HUD im Browser, das mitzeichnet, was gerade passiert, und auf dem
Claude Rechercheergebnisse, Listen und Details ablegen kann.

```
Mikrofon ──► VAD ──► Whisper ──► Wake-Word ──► Claude ──► Piper ──► Lautsprecher
   (lokal)   (lokal)   (lokal)      (lokal)     (Abo)     (lokal)
                                       │
                                       └──► HUD (WebSocket, localhost)
```

Den Rechner verlässt nur der erkannte **Text** — nie dein Audio.

Für das Denken nutzt Jarvis standardmäßig **dein vorhandenes Claude-Abo** über die
Claude-Code-CLI. Es wird kein API-Schlüssel gebraucht und es entstehen **keine
Kosten pro Frage**; verbraucht wird das Kontingent des Abos, dessen Auslastung das
HUD anzeigt.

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

Danach einmalig bei Claude anmelden — dafür reicht dein Abo:

```bash
claude
```

Beim ersten Start führt die CLI durch die Anmeldung im Browser. Danach `/exit`.
Fehlt die CLI noch, installiert `install.sh` sie mit; von Hand geht auch:

```bash
npm install -g @anthropic-ai/claude-code
```

Eine `.env` ist für den Standardbetrieb **nicht nötig**. Wer etwas ändern will
(Stimme, Mikrofon, Whisper-Modell), kopiert `.env.example` nach `.env` und passt
an — dort steht auch, wie man auf den kostenpflichtigen API-Zugang umstellt.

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
| `JARVIS_BACKEND` | `claude_cli` | `api` schaltet auf den kostenpflichtigen API-Zugang um |
| `JARVIS_CLI_MODEL` | leer | Modell der CLI; leer = Standardmodell deines Abos |
| `JARVIS_MODEL` | `claude-opus-5` | nur bei `JARVIS_BACKEND=api` |
| `JARVIS_EFFORT` | `medium` | nur bei `JARVIS_BACKEND=api` |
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

**`install.sh` bricht mit vielen 404-Fehlern ab.** Die lokale Paketdatenbank ist
veraltet — die eingetragenen Paketversionen liegen nicht mehr auf den Mirrors.
Arch und CachyOS brauchen dann eine vollständige Aktualisierung
(Teilaktualisierungen werden nicht unterstützt): `sudo pacman -Syu`, danach
`./scripts/install.sh` erneut. Wenn dabei der Kernel erneuert wird, vorher
neu starten.

**„Die Anmeldung wird nicht akzeptiert."** Die CLI ist abgemeldet. Einmal
`claude` im Terminal starten, anmelden, `/exit` — danach läuft Jarvis wieder.

**„Das Nutzungskontingent ist aufgebraucht."** Das Abo-Fenster ist voll. Im HUD
steht unter *Kontingent*, wie es aussieht; nach dem Reset geht es von selbst
weiter.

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
    __init__.py    Backend-Auswahl (Abo oder API)
    cli.py         Claude-Code-CLI als Backend - läuft über das Abo
    client.py      Anthropic-API als Backend - verbraucht API-Guthaben
    mcp_server.py  reicht Jarvis' Werkzeuge an die CLI weiter
    sentences.py   zerlegt den Antwortstrom satzweise für die Sprachausgabe
    errors.py      Fehler beider Backends -> sprechbarer Satz
    tools.py       Lokale Werkzeuge (Systemstatus, HUD, Notizen)
hud/               Oberfläche (HTML/CSS/JS, keine Frameworks)
tests/             Kernlogik ohne Hardware
```

Tests: `python tests/test_logic.py` und `python tests/test_cli_backend.py`

---

## Kosten und Kontingent

Im Standardbetrieb (`JARVIS_BACKEND=claude_cli`) entstehen **keine zusätzlichen
Kosten**: Spracherkennung und Ausgabe laufen lokal, und das Denken läuft über
dein bestehendes Claude-Abo. Es wird kein API-Guthaben angefasst.

Was sich verbraucht, ist das **Nutzungskontingent des Abos**. Die CLI meldet nach
jeder Antwort, wie voll die beiden Fenster sind — ein rollendes
5-Stunden-Fenster und ein Wochenfenster. Jarvis zeigt beides im HUD unter
*Kontingent* an; ab 80 Prozent färbt sich die Zeile, ab 95 Prozent wird sie rot.
Ist ein Fenster aufgebraucht, sagt Jarvis das und wartet auf den Reset, statt
still zu scheitern.

Sparsamer wird es mit einem kleineren Modell (`JARVIS_CLI_MODEL=claude-sonnet-5`)
und mit kurzen Fragen — jede Runde schickt den bisherigen Gesprächsverlauf mit.
Der Knopf *Neu* setzt den Verlauf zurück und macht die nächste Runde wieder
billig.

Wer stattdessen den API-Zugang nutzt (`JARVIS_BACKEND=api`), zahlt pro Anfrage
nach den üblichen API-Preisen; dann ist auch `pip install "anthropic>=1.2"`
nötig.
