<div align="center">
  <img src="../assets/icon.png" alt="YT-Sniper" width="96">
  <h1>YT-Sniper</h1>
  <p><a href="https://github.com/yt-dlp/yt-dlp">yt-dlp</a> ve <a href="https://ffmpeg.org/">ffmpeg</a> için Koyu ve Açık tema destekli modern Windows masaüstü arayüzü (isteğe bağlı <a href="https://aria2.github.io/">aria2c</a> hızlandırması ile).</p>

  <p>
    <a href="../README.md">English</a> |
    <a href="ReadMe_uk.md">Українська</a> |
    <a href="ReadMe_es.md">Español</a> |
    <a href="ReadMe_pt-BR.md">Português (BR)</a> |
    <a href="ReadMe_hi.md">हिन्दी</a> |
    <a href="ReadMe_id.md">Bahasa Indonesia</a> |
    Türkçe |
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

Python ve `CustomTkinter` ile geliştirilmiştir.

<img src="../docs/screenshots/tr/main.png" alt="YT-Sniper ana penceresi" width="760">

*Demo meta verileriyle oluşturulmuş önizleme.*

<details>
<summary>Daha fazla ekran görüntüsü</summary>

<table>
  <tr>
    <td align="center"><img src="../docs/screenshots/tr/audio-dropdown.png" alt="Ses izleri açılır listesi" width="420"><br><sub>Ses izleri açılır listesi</sub></td>
    <td align="center"><img src="../docs/screenshots/tr/settings-general.png" alt="Ayarlar — Genel" width="380"><br><sub>Ayarlar — Genel</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="../docs/screenshots/tr/settings-downloads.png" alt="Ayarlar — İndirmeler" width="380"><br><sub>Ayarlar — İndirmeler</sub></td>
    <td align="center"><img src="../docs/screenshots/tr/settings-components.png" alt="Ayarlar — Bileşenler" width="380"><br><sub>Ayarlar — Bileşenler</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="2"><img src="../docs/screenshots/tr/settings-bridge.png" alt="Ayarlar — Köprü" width="380"><br><sub>Ayarlar — Köprü</sub></td>
  </tr>
</table>

</details>

### Açık ve Koyu Tema

Üst çubuktan açık ve koyu temalar arasında kolayca geçiş yapın veya Windows uygulama temasını otomatik olarak izleyin.

<img src="../docs/screenshots/theme-wipe.gif" alt="YT-Sniper Açık ve Koyu tema geçişi" width="760">

## Genel Bakış ve Özellikler

- **Modern Arayüz (Koyu ve Açık Tema)**: **Koyu ve Açık temalı** `CustomTkinter` arayüzü (üst çubuktan veya **Ayarlar** içinden anında geçiş ve isteğe bağlı Windows teması eşitlemesi), aşağı açılan listeler, temaya uyumlu titreşimsiz Win32 açılış ekranı ve Windows tek örnek koruması.
- **Otomatik Ortam Algılama**: `yt-dlp`, `ffmpeg`, `ffprobe` ve isteğe bağlı `aria2c` / `deno` araçlarını otomatik algılar (**Hazır**).
- **Akıllı URL Girişi ve Pano**: Panodan otomatik URL algılama ve **Yapıştır ve Getir** için Windows Pano Geçmişi (`Win + V`) yedeği.
- **Çok İzli Ses ve Altyazılar**: `(Original)` ve `(AI)` rozetli çoklu ses izi seçimi, zengin MKV meta verileri veya diğer cihazlar için steril MP4 modu.
- **Akıllı Başlık Yerelleştirme**: Etkin arayüz diline başlık çevirisi, anlık önbellek ve Tier 1 ön getirme.
- **SponsorBlock Entegrasyonu**: Sponsorlu ve öz-tanıtım bölümlerini tek tıkla otomatik kaldırır.
- **Önce Anonim İndirme**: Herkese açık videoları 16 iş parçacığına kadar anonim indirir; yalnızca kısıtlı videolarda `cookies.txt` (8 iş parçacığı) kullanır.
- **Canlı Yayınlar ve Prömiyerler**: Aktif yayınları arka planda izler ve bitince otomatik indirmeye başlar.
- **Kanallar, Oynatma Listeleri ve Diziler**: 50 öğelik hızlı önizleme, sanallaştırılmış sayfalama ve tek tek / toplu modlar.
- **Kuyruk, Hazırlama ve Temiz Loglar**: İzole `%TEMP%` staging, **Duraklat / Devam et**, **Şimdi indir**, ve **ayrı bir OS sürecinde** çalışan **Günlük** penceresi (`assets/journal.ico`), **Tümü / Hatalar / Uyarılar** filtreleri, **Dışa aktar** (`.log` / `.txt`) menüsü ve gizlilik için sansürlenmiş loglar.
- **Rehberli Araç Yönetimi**: **Ayarlar** üzerinden kurulum ve sessiz arka plan güncellemeleri.
- **9 Arayüz Dili**: Yeniden başlatmadan English, Українська, Español, Português (BR), हिन्दी, Bahasa Indonesia, Türkçe, Polski ve Deutsch arasında geçiş.

<details>
<summary>Teknik detaylar</summary>

- **Ortam algılama**: Önce uygulama klasörünü, ardından sistem `PATH` yolunu kontrol eder.
- **Pano geçmişi**: WinRT (`winrt-Windows.ApplicationModel.DataTransfer`) üzerinden `Win + V` yedeği.
- **MKV ve MP4**: `--audio-multistreams`, `--embed-subs`, `--embed-chapters`, `--embed-thumbnail`, ISO 639-2 etiketleri ve `Autonym - [OS-localized]` başlıkları.
- **İki aşamalı yerelleştirme**: Tier 1 (`og:title` / `Accept-Language`) ve Tier 2 (`deep-translator` / `GoogleTranslator`, 60s circuit breaker).
- **Anonim strateji**: `tv,visionos`, 16 iş parçacığı; HTTP `403` / exit `22` durumunda `cookies.txt` öncesinde yerel `yt-dlp` denemesi (360p düşürme yok).
- **Bağımsız Günlük Penceresi**: `--journal-viewer <log_file> --parent-pid <pid>`, `AppUserModelID` (`YTSniper.Journal`), `150 ms` izleme, `500 ms` watchdog, `lmargin2=24`, yalnızca görünümde `%USERPROFILE%` kısaltması, **Tümü / Hatalar / Uyarılar** filtreleri, **Dışa aktar** (`.log` / `.txt`) ve 3 aşamalı **Logları Temizle** (`Logları Temizle` → `Onayla` → `Temizlendi!`).

</details>

## Gereksinimler

- **Windows 10 / 11**, **Python 3.10+** ve [`requirements.txt`](../requirements.txt).
- **Zorunlu:** `yt-dlp`, `ffmpeg`, `ffprobe`. **İsteğe bağlı:** `aria2c`, `deno`.

Gerekli ve isteğe bağlı CLI araçlarını (`yt-dlp`, `ffmpeg`, `ffprobe`, `aria2c`, `deno`) **uygulamayı açmadan önce** (`winget` veya taşınabilir `.exe` dosyalarıyla) **ya da açtıktan sonra doğrudan uygulama içinden** **Ayarlar → Bileşenler → Yükle** yoluyla kurabilirsiniz.

```powershell
winget install --id yt-dlp.yt-dlp -e
winget install --id Gyan.FFmpeg -e
winget install --id aria2.aria2 -e
winget install --id DenoLand.Deno -e
```

## Kurulum ve Çalıştırma

<a href="https://nublosta.itch.io/yt-sniper"><img src="../docs/buttons/itchio.png" alt="itch.io'da mevcut" width="210"></a>

itch.io'dan hazır Windows çalıştırılabilir dosyasını indirin (Python gerekmez) veya aşağıdan kaynak koddan manuel olarak kurun.

### Hazır İkili Dosya (Önerilen)

- `YT-Sniper.exe` dosyasını indirip doğrudan çalıştırın — klonlama, Python veya `.venv` gerekmez.
- Video indirmek için CLI araçlarını (`yt-dlp`, `ffmpeg`, `ffprobe` ve isteğe bağlı `aria2c` / `deno`) uygulama içinden **Ayarlar → Bileşenler → Yükle** yoluyla kurun veya `YT-Sniper.exe` yanına / `PATH` içine yerleştirin.

### Kaynak Koddan (Manuel Kurulum)

```powershell
git clone https://github.com/nublosta/YT-Sniper.git
cd YT-Sniper
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

### Testler

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Bağımsız `.exe` Oluşturma (İsteğe Bağlı)

`build.bat` ile `--noupx` ve gereksiz modül dışlamaları (`PIL._avif`, `PIL._imagingft`, `setuptools`, `_pyrepl`) sayesinde ~16.6 MB `YT-Sniper.exe` oluşturun:

```cmd
build.bat
```

## Kullanım

1. Üst durum göstergesinin **Hazır** olduğunu doğrulayın veya **Ayarlar** penceresini açın.
2. YouTube bağlantısını yapıştırıp **Yapıştır ve Getir**'e tıklayın.
3. Kalite, ses izleri, altyazılar ve seçenekleri belirleyin.
4. **İndir** (veya **Kuyruğa Ekle**, **Sonraki**, **Bitince indir**) tıklayın.
5. **Duraklat / Devam et**, **Şimdi indir**, **Klasörü Aç**, **Tümünü İptal Et**, **Temizle** ve **Günlük** ile yönetin.

## Klavye Kısayolları

| Kısayol | Bağlam | İşlem |
| --- | --- | --- |
| `Enter` | URL alanı | Meta verileri getir |
| `Ctrl+Shift+V` | Ana pencere | Yapıştır ve Getir |
| `Ctrl+Enter` | Ana pencere | İndir / Kuyruğa Ekle |
| `Ctrl+A` | Liste | Tümünü seç / kaldır |
| `Ctrl+L` | Ana pencere | **Günlük** penceresini aç |
| `Ctrl+T` | Ana pencere | **Ayarlar** penceresini aç |
| `Space` | Satır / kontrol | Seçimi değiştir / etkinleştir |
| `Esc` | Etkin diyalog | Kapat |

## StreamGrab Bridge ve Cookies

**StreamGrab** uzantısıyla `%LOCALAPPDATA%\YT-Sniper\bridge.json` ve IPC `%LOCALAPPDATA%\YT-Sniper\ipc.json` üzerinden tek tıkla çalışır. Gizli veya yaş kısıtlamalı videolar için [`example.cookies.txt`](../example.cookies.txt) dosyasına bakın ve `cookies.txt` dosyanızı asla paylaşmayın.

## Araç Güncellemeleri

- **Otomatik (`Ayarlar → Bileşenler`):** `yt-dlp` her açılışta, `ffmpeg / ffprobe` 10 günde bir, `aria2c`/`deno` etkinse 30 günde bir.
- **Manuel:** `winget upgrade yt-dlp.yt-dlp` veya `yt-dlp -U`.
