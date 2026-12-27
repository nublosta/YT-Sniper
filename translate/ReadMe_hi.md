<div align="center">
  <img src="../assets/icon.png" alt="YT-Sniper" width="96">
  <h1>YT-Sniper</h1>
  <p><a href="https://github.com/yt-dlp/yt-dlp">yt-dlp</a> और <a href="https://ffmpeg.org/">ffmpeg</a> के लिए डार्क और लाइट थीम वाला आधुनिक Windows डेस्कटॉप इंटरफ़ेस (वैकल्पिक <a href="https://aria2.github.io/">aria2c</a> त्वरण के साथ)।</p>

  <p>
    <a href="../README.md">English</a> |
    <a href="ReadMe_uk.md">Українська</a> |
    <a href="ReadMe_es.md">Español</a> |
    <a href="ReadMe_pt-BR.md">Português (BR)</a> |
    हिन्दी |
    <a href="ReadMe_id.md">Bahasa Indonesia</a> |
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

Python और `CustomTkinter` के साथ निर्मित।

<img src="../docs/screenshots/hi/main.png" alt="YT-Sniper मुख्य विंडो" width="760">

*डेमो मेटाडेटा के साथ रेंडर किया गया पूर्वावलोकन।*

<details>
<summary>और स्क्रीनशॉट</summary>

<table>
  <tr>
    <td align="center"><img src="../docs/screenshots/hi/audio-dropdown.png" alt="ऑडियो ट्रैक ड्रॉपडाउन" width="420"><br><sub>ऑडियो ट्रैक ड्रॉपडाउन</sub></td>
    <td align="center"><img src="../docs/screenshots/hi/settings-general.png" alt="सेटिंग्स — सामान्य" width="380"><br><sub>सेटिंग्स — सामान्य</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="../docs/screenshots/hi/settings-downloads.png" alt="सेटिंग्स — डाउनलोड" width="380"><br><sub>सेटिंग्स — डाउनलोड</sub></td>
    <td align="center"><img src="../docs/screenshots/hi/settings-components.png" alt="सेटिंग्स — घटक" width="380"><br><sub>सेटिंग्स — घटक</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="2"><img src="../docs/screenshots/hi/settings-bridge.png" alt="सेटिंग्स — ब्रिज" width="380"><br><sub>सेटिंग्स — ब्रिज</sub></td>
  </tr>
</table>

</details>

### लाइट और डार्क थीम

शीर्ष बार से लाइट और डार्क थीम के बीच तुरंत बदलें या स्वचालित रूप से Windows ऐप थीम का पालन करें।

<img src="../docs/screenshots/theme-wipe.gif" alt="YT-Sniper लाइट और डार्क थीम ट्रांज़िशन" width="760">

## अवलोकन और विशेषताएँ

- **आधुनिक डार्क और लाइट UI**: **डार्क और लाइट थीम** (शीर्ष पट्टी या **सेटिंग्स** से लाइव बदलाव और वैकल्पिक स्वचालित Windows थीम सिंक), नीचे खुलने वाले ड्रॉपडाउन, बिना झिलमिलाहट वाला थीम-अनुकूल Win32 स्प्लैश और Windows सिंगल-इंस्टेंस सुरक्षा।
- **स्वचालित परिवेश पहचान**: `yt-dlp`, `ffmpeg`, `ffprobe` और वैकल्पिक `aria2c` / `deno` को स्वतः पहचानकर स्थिति बैज (**तैयार**) दिखाता है।
- **स्मार्ट URL इनपुट और क्लिपबोर्ड**: क्लिपबोर्ड से URL स्वतः पहचानता है और **पेस्ट करें और लाएं** में Windows क्लिपबोर्ड इतिहास (`Win + V`) फ़ॉलबैक का समर्थन करता है।
- **मल्टी-ट्रैक ऑडियो और सबटाइटल**: `(Original)` और `(AI)` बैज के साथ बहु-चयन ऑडियो ट्रैक, समृद्ध MKV मेटाडेटा, या अन्य डिवाइस के लिए स्टराइल MP4 मोड।
- **शीर्षक स्थानीयकरण**: सक्रिय UI भाषा में शीर्षक अनुवाद, त्वरित कैशिंग और Tier 1 प्रीफ़ेचिंग।
- **SponsorBlock एकीकरण**: प्रायोजित और स्व-प्रचार खंडों को स्वतः हटाने का टॉगल।
- **अनाम डाउनलोड प्राथमिकता**: सार्वजनिक वीडियो को 16 थ्रेड्स तक अनाम रूप से डाउनलोड करता है और प्रतिबंध होने पर ही `cookies.txt` (8 थ्रेड्स) का उपयोग करता है।
- **लाइव स्ट्रीम और प्रीमियर**: सक्रिय प्रसारणों की पृष्ठभूमि में निगरानी करता है और समाप्त होते ही डाउनलोड शुरू करता है।
- **चैनल, प्लेलिस्ट और शो**: 50-आइटम प्रीव्यू, वर्चुअलाइज़्ड पेजिनेशन और अलग-अलग / बैच डाउनलोड मोड।
- **कतार, स्टेजिंग और साफ़ लॉग**: `%TEMP%` स्टेजिंग, **रोकें / जारी रखें**, **अभी डाउनलोड करें**, और एक **अलग OS प्रक्रिया** में चलने वाली **लॉग** विंडो (`assets/journal.ico`), **सभी / त्रुटियाँ / चेतावनियाँ** फ़िल्टर पिल और **निर्यात करें** (`.log` / `.txt`) मेनू के साथ।
- **निर्देशित टूल प्रबंधन**: **सेटिंग्स** से `yt-dlp`, `ffmpeg / ffprobe`, `aria2c` और `deno` की स्थापना और पृष्ठभूमि ऑटो-अपडेट।
- **9 भाषाएँ**: बिना पुनः प्रारंभ किए English, Українська, Español, Português (BR), हिन्दी, Bahasa Indonesia, Türkçe, Polski और Deutsch के बीच स्विच करें।

<details>
<summary>तकनीकी विवरण</summary>

- **परिवेश जांच**: पहले ऐप फ़ोल्डर और फिर सिस्टम `PATH` में टूल खोजता है।
- **क्लिपबोर्ड इतिहास**: WinRT (`winrt-Windows.ApplicationModel.DataTransfer`) के माध्यम से `Win + V` फ़ॉलबैक।
- **MKV और MP4**: `--audio-multistreams`, `--embed-subs`, `--embed-chapters`, `--embed-thumbnail` और `Autonym - [OS-localized]` ट्रैक शीर्षक; MP4 में स्टराइल आउटपुट और `srt`/`mov_text` सबटाइटल।
- **दो-स्तरीय अनुवाद**: Tier 1 (`og:title` / `Accept-Language`) और Tier 2 (`deep-translator` / `GoogleTranslator`, 60s circuit breaker)।
- **अनाम रणनीति**: `tv,visionos`, 16 थ्रेड्स; HTTP `403` / exit `22` पर पहले `yt-dlp` नेटिव रीट्राई और फिर `cookies.txt` (8 थ्रेड्स, 360p डाउनग्रेड नहीं)।
- **अलग लॉग विंडो**: `--journal-viewer <log_file> --parent-pid <pid>`, `AppUserModelID` (`YTSniper.Journal`), `150 ms` टेलिंग, `500 ms` watchdog, `lmargin2=24`, प्रदर्शन के लिए `%USERPROFILE%` संक्षेपण, **सभी / त्रुटियाँ / चेतावनियाँ** फ़िल्टर, **निर्यात करें** (`.log` / `.txt`) और 3-चरणीय **लॉग साफ़ करें** (`लॉग साफ़ करें` → `पुष्टि करें` → `साफ़ हो गया!`)।

</details>

## आवश्यकताएँ

- **Windows 10 / 11**, **Python 3.10+** और [`requirements.txt`](../requirements.txt) पैकेज।
- **आवश्यक:** `yt-dlp`, `ffmpeg`, `ffprobe`। **वैकल्पिक:** `aria2c`, `deno`।

आवश्यक और वैकल्पिक CLI टूल (`yt-dlp`, `ffmpeg`, `ffprobe`, `aria2c`, `deno`) आप **लॉन्च से पहले** (`winget` या पोर्टेबल `.exe` द्वारा) **या ऐप के अंदर से सीधे** **सेटिंग्स → घटक → इंस्टॉल करें** के माध्यम से इंस्टॉल कर सकते हैं।

```powershell
winget install --id yt-dlp.yt-dlp -e
winget install --id Gyan.FFmpeg -e
winget install --id aria2.aria2 -e
winget install --id DenoLand.Deno -e
```

## स्थापना और उपयोग

<a href="https://nublosta.itch.io/yt-sniper"><img src="../docs/buttons/itchio.png" alt="itch.io पर उपलब्ध" width="210"></a>

itch.io से तैयार Windows बाइनरी डाउनलोड करें (Python की आवश्यकता नहीं है) या नीचे सोर्स कोड से मैन्युअल रूप से सेटअप करें।

### तैयार बाइनरी (अनुशंसित)

- `YT-Sniper.exe` को सीधे डाउनलोड करके चलाएँ — क्लोनिंग, Python या `.venv` की ज़रूरत नहीं है।
- वीडियो डाउनलोड करने के लिए CLI टूल्स (`yt-dlp`, `ffmpeg`, `ffprobe` और वैकल्पिक `aria2c` / `deno`) ऐप के अंदर **सेटिंग्स → घटक → इंस्टॉल करें** से इंस्टॉल करें या उन्हें `YT-Sniper.exe` के साथ / `PATH` पर रखें।

### सोर्स कोड से (मैन्युअल सेटअप)

```powershell
git clone https://github.com/nublosta/YT-Sniper.git
cd YT-Sniper
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

### परीक्षण

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### स्टैंडअलोन `.exe` बनाना (वैकल्पिक)

`build.bat` चलाकर `--noupx` और अनावश्यक मॉड्यूल (`PIL._avif`, `PIL._imagingft`, `setuptools`, `_pyrepl`) को बाहर रखते हुए ~16.6 MB `YT-Sniper.exe` बनाएं:

```cmd
build.bat
```

## उपयोग

1. शीर्ष स्थिति बैज (**तैयार**) देखें या **सेटिंग्स** खोलें।
2. YouTube लिंक पेस्ट कर **पेस्ट करें और लाएं** दबाएँ।
3. गुणवत्ता, ऑडियो ट्रैक, सबटाइटल और विकल्प चुनें।
4. **डाउनलोड** (या **कतार में जोड़ें**, **अगला**, **समाप्त होने पर डाउनलोड करें**) दबाएँ।
5. **रोकें / जारी रखें**, **अभी डाउनलोड करें**, **फ़ोल्डर खोलें**, **सभी रद्द करें**, **साफ़ करें** और **लॉग** का उपयोग करें।

## कीबोर्ड शॉर्टकट

| शॉर्टकट | संदर्भ | क्रिया |
| --- | --- | --- |
| `Enter` | URL फ़ील्ड | मेटाडेटा लाएँ |
| `Ctrl+Shift+V` | मुख्य विंडो | पेस्ट करें और लाएं |
| `Ctrl+Enter` | मुख्य विंडो | डाउनलोड / कतार में जोड़ें |
| `Ctrl+A` | सूची | सभी चुनें / हटाएँ |
| `Ctrl+L` | मुख्य विंडो | **लॉग** खोलें |
| `Ctrl+T` | मुख्य विंडो | **सेटिंग्स** खोलें |
| `Space` | पंक्ति / बटन | चयन बदलें / सक्रिय करें |
| `Esc` | संवाद | संवाद बंद करें |

## StreamGrab Bridge और Cookies

**StreamGrab** एक्सटेंशन के साथ `%LOCALAPPDATA%\YT-Sniper\bridge.json` और IPC `%LOCALAPPDATA%\YT-Sniper\ipc.json` से एक-क्लिक लॉन्च। निजी या आयु-प्रतिबंधित वीडियो के लिए [`example.cookies.txt`](../example.cookies.txt) देखें और `cookies.txt` कभी साझा न करें।

## अपडेट करना

- **स्वचालित (`सेटिंग्स → घटक`):** `yt-dlp` हर लॉन्च पर, `ffmpeg / ffprobe` हर 10 दिन में, `aria2c`/`deno` हर 30 दिन में।
- **मैनुअल:** `winget upgrade yt-dlp.yt-dlp` या `yt-dlp -U`।
