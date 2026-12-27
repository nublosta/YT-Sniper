<div align="center">
  <img src="../assets/icon.png" alt="YT-Sniper" width="96">
  <h1>YT-Sniper</h1>
  <p>Eine moderne Windows-Desktop-Oberfläche für <a href="https://github.com/yt-dlp/yt-dlp">yt-dlp</a> und <a href="https://ffmpeg.org/">ffmpeg</a> (mit optionaler <a href="https://aria2.github.io/">aria2c</a>-Beschleunigung), mit Dunkel- und Hell-Design.</p>

  <p>
    <a href="../README.md">English</a> |
    <a href="ReadMe_uk.md">Українська</a> |
    <a href="ReadMe_es.md">Español</a> |
    <a href="ReadMe_pt-BR.md">Português (BR)</a> |
    <a href="ReadMe_hi.md">हिन्दी</a> |
    <a href="ReadMe_id.md">Bahasa Indonesia</a> |
    <a href="ReadMe_tr.md">Türkçe</a> |
    <a href="ReadMe_pl.md">Polski</a> |
    Deutsch
  </p>

  <p>
    <img src="https://img.shields.io/badge/version-v3.0.0-blue" alt="Version">
    <img src="https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6" alt="Platform">
    <img src="https://img.shields.io/badge/python-3.10%2B-3776AB" alt="Python">
    <img src="https://img.shields.io/badge/tests-41%2B%20passing-brightgreen" alt="Tests">
  </p>
</div>

Entwickelt mit Python und `CustomTkinter`.

<img src="../docs/screenshots/de/main.png" alt="YT-Sniper Hauptfenster" width="760">

*Vorschau mit Demo-Metadaten.*

<details>
<summary>Weitere Screenshots</summary>

<table>
  <tr>
    <td align="center"><img src="../docs/screenshots/de/audio-dropdown.png" alt="Audiospuren-Dropdown" width="420"><br><sub>Audiospuren-Dropdown</sub></td>
    <td align="center"><img src="../docs/screenshots/de/settings-general.png" alt="Einstellungen — Allgemein" width="380"><br><sub>Einstellungen — Allgemein</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="../docs/screenshots/de/settings-downloads.png" alt="Einstellungen — Downloads" width="380"><br><sub>Einstellungen — Downloads</sub></td>
    <td align="center"><img src="../docs/screenshots/de/settings-components.png" alt="Einstellungen — Komponenten" width="380"><br><sub>Einstellungen — Komponenten</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="2"><img src="../docs/screenshots/de/settings-bridge.png" alt="Einstellungen — Brücke" width="380"><br><sub>Einstellungen — Brücke</sub></td>
  </tr>
</table>

</details>

### Helles & dunkles Design

Wechsle über die obere Leiste nahtlos zwischen hellem und dunklem Design oder folge automatisch dem Windows-Design.

<img src="../docs/screenshots/theme-wipe.gif" alt="YT-Sniper Wechsel zwischen hellem und dunklem Design" width="760">

## Überblick & Funktionen

- **Moderne Oberfläche (Dunkel & Hell)**: `CustomTkinter`-UI mit **Dunkel- und Hell-Design** (Live-Umschaltung über die obere Leiste oder **Einstellungen**, optionaler Windows-Design-Synchronisierung), nach unten öffnenden Dropdowns und flackerfreiem Win32-Splash-Screen.
- **Automatische Umgebungserkennung**: Erkennt `yt-dlp`, `ffmpeg`, `ffprobe` sowie optionale `aria2c` / `deno` (**Bereit**).
- **Intelligente URL-Eingabe & Zwischenablage**: Automatische URL-Erkennung und Fallback auf den Windows-Zwischenablageverlauf (`Win + V`) über **Einfügen & Abrufen**.
- **Mehrspur-Audio & Untertitel**: Mehrfachauswahl für Audiospuren (`(Original)` und `(AI)`) und eingebettete Untertitel mit vollständigen MKV-Metadaten oder sterilem MP4-Modus.
- **Titel-Lokalisierung**: Übersetzt Videotitel optional in die aktive UI-Sprache mit Caching und Tier-1-Prefetch.
- **SponsorBlock-Integration**: Entfernt gesponserte Segmente und Eigenwerbung mit einem Klick.
- **Anonym zuerst**: Öffentliche Videos werden anonym mit bis zu 16 Threads geladen; `cookies.txt` (8 Threads) greift nur bei Einschränkungen.
- **Livestreams & Premieren**: Überwacht aktive Übertragungen im Hintergrund und startet den Download automatisch nach Ende.
- **Kanäle, Playlists & Shows**: Schnelle 50-Einträge-Vorschau, virtualisierte Paginierung sowie Einzel- und Stapelmodus.
- **Warteschlange, Staging & saubere Logs**: Isoliertes `%TEMP%`-Staging, **Pause / Fortsetzen**, **Jetzt laden** sowie **Protokoll** als **eigener OS-Prozess** (`assets/journal.ico`), Filter **Alle / Fehler / Warnungen**, **Exportieren**-Menü (`.log` / `.txt`) und bereinigte Logs.
- **Geführte Tool-Verwaltung**: Installation und stille Hintergrund-Updates über **Einstellungen**.
- **9 UI-Sprachen**: Direktes Umschalten ohne Neustart zwischen English, Українська, Español, Português (BR), हिन्दी, Bahasa Indonesia, Türkçe, Polski und Deutsch.

<details>
<summary>Technische Details</summary>

- **Umgebung**: Prüft zuerst den Programmordner und dann den System-`PATH`.
- **Zwischenablageverlauf**: WinRT (`winrt-Windows.ApplicationModel.DataTransfer`) für `Win + V`.
- **MKV & MP4**: `--audio-multistreams`, `--embed-subs`, `--embed-chapters`, `--embed-thumbnail`, ISO-639-2-Tags und `Autonym - [OS-localized]`-Titel.
- **Zweistufige Lokalisierung**: Tier 1 (`og:title` / `Accept-Language`) und Tier 2 (`deep-translator` / `GoogleTranslator`, 60s-Circuit-Breaker).
- **Anonyme Strategie**: `tv,visionos`, 16 Threads; bei HTTP `403` / Exit `22` nativer `yt-dlp`-Retry vor `cookies.txt` (8 Threads, kein stilles 360p-Downgrade).
- **Eigenständiges Protokoll-Fenster**: `--journal-viewer <log_file> --parent-pid <pid>`, `AppUserModelID` (`YTSniper.Journal`), `150 ms`-Tailing, `500 ms`-Watchdog, `lmargin2=24`, `%USERPROFILE%`-Kürzung nur zur Anzeige, Filter **Alle / Fehler / Warnungen**, **Exportieren** (`.log` / `.txt`) und 3-stufiges **Logs leeren** (`Logs leeren` → `Bestätigen` → `Geleert!`).

</details>

## Voraussetzungen

- **Windows 10 / 11**, **Python 3.10+** und Pakete aus [`requirements.txt`](../requirements.txt).
- **Erforderlich:** `yt-dlp`, `ffmpeg`, `ffprobe`. **Optional:** `aria2c`, `deno`.

Die benötigten und optionalen CLI-Tools (`yt-dlp`, `ffmpeg`, `ffprobe`, `aria2c`, `deno`) können **entweder vor dem Start** (per `winget` oder portabler `.exe`) **oder direkt in der App** über **Einstellungen → Komponenten → Installieren** installiert werden.

```powershell
winget install --id yt-dlp.yt-dlp -e
winget install --id Gyan.FFmpeg -e
winget install --id aria2.aria2 -e
winget install --id DenoLand.Deno -e
```

## Installation & Start

<a href="https://nublosta.itch.io/yt-sniper"><img src="../docs/buttons/itchio.png" alt="Verfügbar auf itch.io" width="210"></a>

Lade die fertige Windows-Datei auf itch.io herunter (kein Python nötig) oder richte sie unten manuell aus dem Quellcode ein.

### Vorgefertigte Binary (Empfohlen)

- Einfach `YT-Sniper.exe` herunterladen und starten — kein Klonen, kein Python und kein `.venv` nötig.
- Zum Herunterladen von Videos installiere die CLI-Tools (`yt-dlp`, `ffmpeg`, `ffprobe` sowie optional `aria2c` / `deno`) in der App über **Einstellungen → Komponenten → Installieren** oder lege sie neben `YT-Sniper.exe` / in `PATH` ab.

### Aus dem Quellcode (Manuelle Einrichtung)

```powershell
git clone https://github.com/nublosta/YT-Sniper.git
cd YT-Sniper
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

### Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Eigenständige `.exe` erstellen (optional)

Mit `build.bat` wird eine ~16.6 MB große `YT-Sniper.exe` erstellt (`--noupx`, ungenutzte Module wie `PIL._avif`, `PIL._imagingft`, `setuptools` und `_pyrepl` ausgeschlossen):

```cmd
build.bat
```

## Verwendung

1. Prüfe den Status **Bereit** oder öffne **Einstellungen**.
2. Füge einen YouTube-Link ein und klicke auf **Einfügen & Abrufen**.
3. Wähle Qualität, Audiospuren, Untertitel und Optionen.
4. Klicke auf **Herunterladen** (oder **Zur Warteschlange**, **Nächstes**, **Nach Ende herunterladen**).
5. Verwalte Aufträge mit **Pause / Fortsetzen**, **Jetzt laden**, **Ordner öffnen**, **Alle abbrechen**, **Leeren** und **Protokoll**.

## Tastenkürzel

| Kürzel | Kontext | Aktion |
| --- | --- | --- |
| `Enter` | URL-Feld | Metadaten abrufen |
| `Ctrl+Shift+V` | Hauptfenster | Einfügen & Abrufen |
| `Ctrl+Enter` | Hauptfenster | Herunterladen / Zur Warteschlange |
| `Ctrl+A` | Liste | Alle auswählen / abwählen |
| `Ctrl+L` | Hauptfenster | **Protokoll** öffnen |
| `Ctrl+T` | Hauptfenster | **Einstellungen** öffnen |
| `Space` | Zeile / Element | Auswahl umschalten / aktivieren |
| `Esc` | Aktiver Dialog | Schließen |

## StreamGrab Bridge & Cookies

Unterstützt die **StreamGrab**-Erweiterung über `%LOCALAPPDATA%\YT-Sniper\bridge.json` und IPC `%LOCALAPPDATA%\YT-Sniper\ipc.json`. Für private oder altersbeschränkte Videos siehe [`example.cookies.txt`](../example.cookies.txt); gib deine `cookies.txt` niemals weiter.

## Tools aktualisieren

- **Automatisch (`Einstellungen → Komponenten`):** `yt-dlp` bei jedem Start, `ffmpeg / ffprobe` alle 10 Tage, `aria2c`/`deno` alle 30 Tage bei Aktivierung.
- **Manuell:** `winget upgrade yt-dlp.yt-dlp` oder `yt-dlp -U`.
