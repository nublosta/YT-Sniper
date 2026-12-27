<div align="center">
  <img src="../assets/icon.png" alt="YT-Sniper" width="96">
  <h1>YT-Sniper</h1>
  <p>Nowoczesna aplikacja desktopowa dla Windows do obsługi <a href="https://github.com/yt-dlp/yt-dlp">yt-dlp</a> i <a href="https://ffmpeg.org/">ffmpeg</a> (z opcjonalnym przyspieszeniem <a href="https://aria2.github.io/">aria2c</a>), z obsługą motywu Ciemnego i Jasnego.</p>

  <p>
    <a href="../README.md">English</a> |
    <a href="ReadMe_uk.md">Українська</a> |
    <a href="ReadMe_es.md">Español</a> |
    <a href="ReadMe_pt-BR.md">Português (BR)</a> |
    <a href="ReadMe_hi.md">हिन्दी</a> |
    <a href="ReadMe_id.md">Bahasa Indonesia</a> |
    <a href="ReadMe_tr.md">Türkçe</a> |
    Polski |
    <a href="ReadMe_de.md">Deutsch</a>
  </p>

  <p>
    <img src="https://img.shields.io/badge/version-v3.0.0-blue" alt="Version">
    <img src="https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6" alt="Platform">
    <img src="https://img.shields.io/badge/python-3.10%2B-3776AB" alt="Python">
    <img src="https://img.shields.io/badge/tests-41%2B%20passing-brightgreen" alt="Tests">
  </p>
</div>

Zbudowano w Pythonie z wykorzystaniem `CustomTkinter`.

<img src="../docs/screenshots/pl/main.png" alt="Główne okno YT-Sniper" width="760">

*Podgląd wyrenderowany z przykładowymi metadanymi.*

<details>
<summary>Więcej zrzutów ekranu</summary>

<table>
  <tr>
    <td align="center"><img src="../docs/screenshots/pl/audio-dropdown.png" alt="Lista ścieżek audio" width="420"><br><sub>Lista ścieżek audio</sub></td>
    <td align="center"><img src="../docs/screenshots/pl/settings-general.png" alt="Ustawienia — Ogólne" width="380"><br><sub>Ustawienia — Ogólne</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="../docs/screenshots/pl/settings-downloads.png" alt="Ustawienia — Pobieranie" width="380"><br><sub>Ustawienia — Pobieranie</sub></td>
    <td align="center"><img src="../docs/screenshots/pl/settings-components.png" alt="Ustawienia — Komponenty" width="380"><br><sub>Ustawienia — Komponenty</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="2"><img src="../docs/screenshots/pl/settings-bridge.png" alt="Ustawienia — Mostek" width="380"><br><sub>Ustawienia — Mostek</sub></td>
  </tr>
</table>

</details>

### Jasny i ciemny motyw

Przełączaj się płynnie między jasnym i ciemnym motywem z górnego paska lub automatycznie dopasuj do motywu Windows.

<img src="../docs/screenshots/theme-wipe.gif" alt="Przejście między jasnym i ciemnym motywem YT-Sniper" width="760">

## Przegląd i funkcje

- **Nowoczesny interfejs (Ciemny i Jasny motyw)**: `CustomTkinter` z **motywem ciemnym i jasnym** (przełączanie na żywo z górnego paska lub **Ustawień**, opcjonalna synchronizacja z motywem Windows), listami rozwijanymi otwieranymi w dół i ekranem startowym Win32 bez migotania.
- **Automatyczne wykrywanie środowiska**: Wykrywa `yt-dlp`, `ffmpeg`, `ffprobe` oraz opcjonalne `aria2c` / `deno` (**Gotowy**).
- **Inteligentne pole URL i schowek**: Autowykrywanie URL ze schowka oraz fallback do historii schowka Windows (`Win + V`) pod przyciskiem **Wklej i wczytaj**.
- **Wiele ścieżek audio i napisy**: Wybór wielu ścieżek audio (`(Original)` i `(AI)`) oraz wbudowanych napisów z bogatymi metadanymi MKV lub sterylnym trybem MP4.
- **Lokalizacja tytułów**: Opcjonalne tłumaczenie tytułów na aktywny język interfejsu z pamięcią podręczną i prefetchingiem Tier 1.
- **Integracja SponsorBlock**: Automatyczne usuwanie segmentów sponsorowanych i autopromocji jednym kliknięciem.
- **Anonimowe pobieranie w pierwszej kolejności**: Publiczne filmy pobierane są anonimowo do 16 wątków; `cookies.txt` (8 wątków) używane jest tylko w razie ograniczeń.
- **Transmisje na żywo i premiery**: Monitorowanie w tle i automatyczne rozpoczęcie pobierania po zakończeniu.
- **Kanały, playlisty i seriale YouTube**: Podgląd 50 elementów, wirtualizowana paginacja oraz tryby pojedynczy i zbiorczy.
- **Kolejka, staging i czyste logi**: Izolowany `%TEMP%`, **Pauza / Wznów**, **Pobierz teraz** oraz **Dziennik** w **osobnym procesie OS** (`assets/journal.ico`), filtry **Wszystkie / Błędy / Ostrzeżenia**, menu **Eksportuj** (`.log` / `.txt`) i zanonimizowane logi.
- **Zarządzanie narzędziami**: Instalacja i ciche automatyczne aktualizacje w **Ustawieniach**.
- **9 języków interfejsu**: Przełączanie na żywo bez restartu między English, Українська, Español, Português (BR), हिन्दी, Bahasa Indonesia, Türkçe, Polski i Deutsch.

<details>
<summary>Szczegóły techniczne</summary>

- **Środowisko**: Najpierw folder aplikacji, następnie systemowy `PATH`.
- **Historia schowka**: Fallback `Win + V` przez WinRT (`winrt-Windows.ApplicationModel.DataTransfer`).
- **MKV i MP4**: `--audio-multistreams`, `--embed-subs`, `--embed-chapters`, `--embed-thumbnail`, tagi ISO 639-2 i tytuły `Autonym - [OS-localized]`.
- **Dwupoziomowa lokalizacja**: Tier 1 (`og:title` / `Accept-Language`) oraz Tier 2 (`deep-translator` / `GoogleTranslator`, circuit breaker 60s).
- **Strategia anonimowa**: `tv,visionos`, 16 wątków; przy HTTP `403` / exit `22` ponawia natywnym `yt-dlp` przed `cookies.txt` (8 wątków, bez cichego spadku do 360p).
- **Samodzielne okno Dziennika**: `--journal-viewer <log_file> --parent-pid <pid>`, `AppUserModelID` (`YTSniper.Journal`), tailing `150 ms`, watchdog `500 ms`, `lmargin2=24`, skracanie `%USERPROFILE%` tylko do wyświetlania, filtry **Wszystkie / Błędy / Ostrzeżenia**, **Eksportuj** (`.log` / `.txt`) i 3-etapowe potwierdzenie **Wyczyść logi** (`Wyczyść logi` → `Potwierdź` → `Wyczyszczono!`).

</details>

## Wymagania

- **Windows 10 / 11**, **Python 3.10+** oraz pakiety z [`requirements.txt`](../requirements.txt).
- **Wymagane:** `yt-dlp`, `ffmpeg`, `ffprobe`. **Opcjonalne:** `aria2c`, `deno`.

Wymagane i opcjonalne narzędzia CLI (`yt-dlp`, `ffmpeg`, `ffprobe`, `aria2c`, `deno`) możesz zainstalować **przed uruchomieniem** (przez `winget` lub przenośne pliki `.exe`) **albo bezpośrednio w aplikacji** przez **Ustawienia → Komponenty → Zainstaluj**.

```powershell
winget install --id yt-dlp.yt-dlp -e
winget install --id Gyan.FFmpeg -e
winget install --id aria2.aria2 -e
winget install --id DenoLand.Deno -e
```

## Instalacja i uruchamianie

<a href="https://nublosta.itch.io/yt-sniper"><img src="../docs/buttons/itchio.png" alt="Dostępne na itch.io" width="210"></a>

Pobierz gotową wersję dla Windows z itch.io (bez Pythona) lub skonfiguruj ręcznie ze źródeł poniżej.

### Gotowy plik binarny (zalecane)

- Wystarczy pobrać i uruchomić `YT-Sniper.exe` — bez klonowania, Pythona czy `.venv`.
- Aby pobierać wideo, zainstaluj narzędzia CLI (`yt-dlp`, `ffmpeg`, `ffprobe` oraz opcjonalne `aria2c` / `deno`) w aplikacji przez **Ustawienia → Komponenty → Zainstaluj** lub umieść je obok `YT-Sniper.exe` / w `PATH`.

### Ze źródeł (konfiguracja ręczna)

```powershell
git clone https://github.com/nublosta/YT-Sniper.git
cd YT-Sniper
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

### Testy

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Budowanie pliku `.exe` (opcjonalne)

Uruchom `build.bat`, aby zbudować ~16.6 MB `YT-Sniper.exe` z `--noupx` i wykluczeniem nieużywanych modułów (`PIL._avif`, `PIL._imagingft`, `setuptools`, `_pyrepl`):

```cmd
build.bat
```

## Użycie

1. Sprawdź status **Gotowy** lub otwórz **Ustawienia**.
2. Wklej link YouTube i kliknij **Wklej i wczytaj**.
3. Wybierz jakość, ścieżki audio, napisy i opcje.
4. Kliknij **Pobierz** (lub **Dodaj do kolejki**, **Następny**, **Pobierz po zakończeniu**).
5. Zarządzaj kolejką przez **Pauza / Wznów**, **Pobierz teraz**, **Otwórz folder**, **Anuluj wszystko**, **Wyczyść** i **Dziennik**.

## Skróty klawiszowe

| Skrót | Kontekst | Akcja |
| --- | --- | --- |
| `Enter` | Pole URL | Pobierz metadane |
| `Ctrl+Shift+V` | Główne okno | Wklej i wczytaj |
| `Ctrl+Enter` | Główne okno | Pobierz / Dodaj do kolejki |
| `Ctrl+A` | Lista | Zaznacz / odznacz wszystko |
| `Ctrl+L` | Główne okno | Otwórz **Dziennik** |
| `Ctrl+T` | Główne okno | Otwórz **Ustawienia** |
| `Space` | Wiersz / kontrolka | Przełącz zaznaczenie / aktywuj |
| `Esc` | Aktywne okno dialogowe | Zamknij okno |

## Integracja StreamGrab Bridge i Cookies

Obsługuje rozszerzenie **StreamGrab** przez `%LOCALAPPDATA%\YT-Sniper\bridge.json` oraz IPC `%LOCALAPPDATA%\YT-Sniper\ipc.json`. Dla filmów prywatnych lub z ograniczeniem wiekowym zobacz [`example.cookies.txt`](../example.cookies.txt) i nigdy nie udostępniaj `cookies.txt`.

## Aktualizacja narzędzi

- **Automatycznie (`Ustawienia → Komponenty`):** `yt-dlp` przy każdym starcie, `ffmpeg / ffprobe` co 10 dni, `aria2c`/`deno` co 30 dni po włączeniu.
- **Ręcznie:** `winget upgrade yt-dlp.yt-dlp` lub `yt-dlp -U`.
