<div align="center">
  <img src="../assets/icon.png" alt="YT-Sniper" width="96">
  <h1>YT-Sniper</h1>
  <p>Antarmuka desktop Windows modern untuk <a href="https://github.com/yt-dlp/yt-dlp">yt-dlp</a> dan <a href="https://ffmpeg.org/">ffmpeg</a> (dengan akselerasi opsional <a href="https://aria2.github.io/">aria2c</a>), mendukung tema Gelap &amp; Terang.</p>

  <p>
    <a href="../README.md">English</a> |
    <a href="ReadMe_uk.md">Українська</a> |
    <a href="ReadMe_es.md">Español</a> |
    <a href="ReadMe_pt-BR.md">Português (BR)</a> |
    <a href="ReadMe_hi.md">हिन्दी</a> |
    Bahasa Indonesia |
    <a href="ReadMe_tr.md">Türkçe</a> |
    <a href="ReadMe_pl.md">Polski</a> |
    <a href="ReadMe_de.md">Deutsch</a>
  </p>

  <p>
    <img src="https://img.shields.io/badge/version-v3.0.0-blue" alt="Version">
    <img src="https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6" alt="Platform">
    <img src="https://img.shields.io/badge/python-3.10%2B-3776AB" alt="Python">
    <img src="https://img.shields.io/badge/tests-41%2B%20passing-brightgreen" alt="Tests">
  </p>
</div>

Dibangun dengan Python dan `CustomTkinter`.

<img src="../docs/screenshots/id/main.png" alt="Jendela utama YT-Sniper" width="760">

*Pratinjau dirender dengan metadata demo.*

<details>
<summary>Tangkapan layar lainnya</summary>

<table>
  <tr>
    <td align="center"><img src="../docs/screenshots/id/audio-dropdown.png" alt="Dropdown trek audio" width="420"><br><sub>Dropdown trek audio</sub></td>
    <td align="center"><img src="../docs/screenshots/id/settings-general.png" alt="Pengaturan — Umum" width="380"><br><sub>Pengaturan — Umum</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="../docs/screenshots/id/settings-downloads.png" alt="Pengaturan — Unduhan" width="380"><br><sub>Pengaturan — Unduhan</sub></td>
    <td align="center"><img src="../docs/screenshots/id/settings-components.png" alt="Pengaturan — Komponen" width="380"><br><sub>Pengaturan — Komponen</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="2"><img src="../docs/screenshots/id/settings-bridge.png" alt="Pengaturan — Jembatan" width="380"><br><sub>Pengaturan — Jembatan</sub></td>
  </tr>
</table>

</details>

### Tema Terang & Gelap

Beralih dengan mudah antara tema Terang dan Gelap dari bilah atas atau ikuti tema aplikasi Windows secara otomatis.

<img src="../docs/screenshots/theme-wipe.gif" alt="Transisi tema Terang & Gelap YT-Sniper" width="760">

## Ringkasan & Fitur

- **UI Modern (Tema Gelap & Terang)**: Antarmuka `CustomTkinter` dengan **tema Gelap & Terang** (beralih langsung lewat tombol di bilah atas atau **Pengaturan**, dengan opsi mengikuti tema Windows), dropdown yang membuka ke bawah, splash Win32 adaptif tema bebas kedip, dan penjaga single-instance.
- **Deteksi Lingkungan Otomatis**: Mendeteksi `yt-dlp`, `ffmpeg`, `ffprobe`, serta `aria2c` / `deno` opsional secara otomatis (**Siap**).
- **Input URL Cerdas & Clipboard**: Deteksi otomatis URL dari clipboard serta fallback ke Riwayat Clipboard Windows (`Win + V`) pada tombol **Tempel & Ambil**.
- **Audio Multi-Trek & Subtitel**: Multi-pilih trek audio (`(Original)` dan `(AI)`) dan subtitel tertanam dengan metadata MKV lengkap atau mode MP4 steril untuk perangkat non-PC.
- **Pelokalan Judul**: Menerjemahkan judul video ke bahasa UI aktif dengan cache instan, prefetch Tier 1, dan fallback senyap.
- **Integrasi SponsorBlock**: Hapus segmen sponsor dan promosi diri secara otomatis dalam satu klik.
- **Unduhan Anonim Terlebih Dahulu**: Mengunduh video publik secara anonim hingga 16 thread, dan beralih ke `cookies.txt` (8 thread) hanya jika dibatasi.
- **Live Stream & Premiere**: Memantau siaran aktif di latar belakang dan otomatis mulai mengunduh saat selesai.
- **Channel, Playlist & Show YouTube**: Penemuan cepat 50 item dengan opsi tampilkan semua, paginasi virtual, dan mode satu per satu / sekaligus.
- **Antrean, Staging & Log Bersih**: Staging terisolasi di `%TEMP%`, **Jeda / Lanjutkan**, **Unduh sekarang**, serta jendela **Log** dalam **proses OS terpisah** (`assets/journal.ico`), filter **Semua / Error / Peringatan**, menu **Ekspor** (`.log` / `.txt`), dan log tersensor.
- **Manajemen Alat Terpandu**: Instalasi dan pembaruan otomatis di latar belakang melalui **Pengaturan**.
- **9 Bahasa Runtime**: Beralih langsung tanpa restart antara English, Українська, Español, Português (BR), हिन्दी, Bahasa Indonesia, Türkçe, Polski, dan Deutsch.

<details>
<summary>Detail teknis</summary>

- **Lingkungan**: Memeriksa folder aplikasi terlebih dahulu lalu `PATH` sistem.
- **Riwayat Clipboard**: Menggunakan WinRT (`winrt-Windows.ApplicationModel.DataTransfer`) untuk `Win + V`.
- **MKV & MP4**: `--audio-multistreams`, `--embed-subs`, `--embed-chapters`, `--embed-thumbnail`, tag ISO 639-2 dan judul `Autonym - [OS-localized]`.
- **Pelokalan 2 tingkat**: Tier 1 (`og:title` / `Accept-Language`) dan Tier 2 (`deep-translator` / `GoogleTranslator`, circuit breaker 60s).
- **Strategi anonim**: `tv,visionos` hingga 16 thread; pada HTTP `403` / exit `22` `aria2c` mencoba `yt-dlp` native sebelum `cookies.txt` (8 thread, tanpa downgrade diam-diam ke 360p).
- **Jendela Log Terpisah**: `--journal-viewer <log_file> --parent-pid <pid>`, `AppUserModelID` (`YTSniper.Journal`), tailing `150 ms`, watchdog `500 ms`, `lmargin2=24`, pemendekan `%USERPROFILE%` untuk tampilan saja, filter **Semua / Error / Peringatan**, **Ekspor** (`.log` / `.txt`), dan konfirmasi 3 tahap **Hapus Log** (`Hapus Log` → `Konfirmasi` → `Dibersihkan!`).

</details>

## Prasyarat

- **Windows 10 / 11**, **Python 3.10+**, dan paket dari [`requirements.txt`](../requirements.txt).
- **Wajib:** `yt-dlp`, `ffmpeg`, `ffprobe`. **Opsional:** `aria2c`, `deno`.

Alat CLI wajib dan opsional (`yt-dlp`, `ffmpeg`, `ffprobe`, `aria2c`, `deno`) dapat dipasang **sebelum membuka aplikasi** (melalui `winget` atau file `.exe` portabel) **atau langsung di dalam aplikasi** melalui **Pengaturan → Komponen → Instal**.

```powershell
winget install --id yt-dlp.yt-dlp -e
winget install --id Gyan.FFmpeg -e
winget install --id aria2.aria2 -e
winget install --id DenoLand.Deno -e
```

## Instalasi & Build

<a href="https://nublosta.itch.io/yt-sniper"><img src="../docs/buttons/itchio.png" alt="Tersedia di itch.io" width="210"></a>

Unduh file biner Windows siap pakai di itch.io (tanpa perlu Python), atau siapkan secara manual dari kode sumber di bawah.

### Biner Siap Pakai (Direkomendasikan)

- Cukup unduh dan jalankan `YT-Sniper.exe` — tidak perlu clone repositori, Python, atau `.venv`.
- Untuk mengunduh video, pasang alat CLI (`yt-dlp`, `ffmpeg`, `ffprobe`, serta `aria2c` / `deno` opsional) langsung di aplikasi melalui **Pengaturan → Komponen → Instal**, atau letakkan di samping `YT-Sniper.exe` / di `PATH`.

### Dari Kode Sumber (Pengaturan Manual)

```powershell
git clone https://github.com/nublosta/YT-Sniper.git
cd YT-Sniper
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

### Menjalankan Tes

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Membuat `.exe` Mandiri (Opsional)

Jalankan `build.bat` untuk membangun `YT-Sniper.exe` (~16.6 MB dengan `--noupx` dan pengecualian modul tidak terpakai seperti `PIL._avif`, `PIL._imagingft`, `setuptools`, dan `_pyrepl`):

```cmd
build.bat
```

## Penggunaan

1. Pastikan indikator status menunjukkan **Siap** atau buka **Pengaturan**.
2. Tempel URL YouTube lalu klik **Tempel & Ambil**.
3. Pilih kualitas, trek audio, subtitel, dan opsi tambahan.
4. Klik **Unduh** (atau **Tambah ke Antrean**, **Berikutnya**, **Unduh setelah selesai**).
5. Kelola antrean dengan **Jeda / Lanjutkan**, **Unduh sekarang**, **Buka Folder**, **Batalkan Semua**, **Bersihkan**, dan buka **Log**.

## Pintasan Keyboard

| Pintasan | Konteks | Aksi |
| --- | --- | --- |
| `Enter` | Kolom URL | Ambil metadata |
| `Ctrl+Shift+V` | Jendela utama | Tempel & Ambil |
| `Ctrl+Enter` | Jendela utama | Unduh / Tambah ke Antrean |
| `Ctrl+A` | Daftar video | Pilih / batalkan semua |
| `Ctrl+L` | Jendela utama | Buka **Log** |
| `Ctrl+T` | Jendela utama | Buka **Pengaturan** |
| `Space` | Baris / kontrol | Ubah pilihan / aktifkan |
| `Esc` | Dialog aktif | Tutup dialog |

## Integrasi StreamGrab Bridge & Cookies

Mendukung ekstensi **StreamGrab** melalui `%LOCALAPPDATA%\YT-Sniper\bridge.json` dan IPC `%LOCALAPPDATA%\YT-Sniper\ipc.json`. Untuk video privat atau terbatas usia, lihat [`example.cookies.txt`](../example.cookies.txt) dan jangan pernah membagikan `cookies.txt`.

## Pembaruan Alat

- **Otomatis (`Pengaturan → Komponen`):** `yt-dlp` setiap mulai, `ffmpeg / ffprobe` setiap 10 hari, `aria2c`/`deno` setiap 30 hari saat diaktifkan.
- **Manual:** `winget upgrade yt-dlp.yt-dlp` atau `yt-dlp -U`.
