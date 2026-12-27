<div align="center">
  <img src="../assets/icon.png" alt="YT-Sniper" width="96">
  <h1>YT-Sniper</h1>
  <p>Una interfaz de escritorio moderna para Windows para <a href="https://github.com/yt-dlp/yt-dlp">yt-dlp</a> y <a href="https://ffmpeg.org/">ffmpeg</a> (con aceleración opcional <a href="https://aria2.github.io/">aria2c</a>), compatible con tema claro y oscuro.</p>

  <p>
    <a href="../README.md">English</a> |
    <a href="ReadMe_uk.md">Українська</a> |
    Español |
    <a href="ReadMe_pt-BR.md">Português (BR)</a> |
    <a href="ReadMe_hi.md">हिन्दी</a> |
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

Desarrollado con Python y `CustomTkinter`.

<img src="../docs/screenshots/es/main.png" alt="Ventana principal de YT-Sniper" width="760">

*Vista previa renderizada con metadatos de demostración.*

<details>
<summary>Más capturas de pantalla</summary>

<table>
  <tr>
    <td align="center"><img src="../docs/screenshots/es/audio-dropdown.png" alt="Selector de pistas de audio" width="420"><br><sub>Selector de pistas de audio</sub></td>
    <td align="center"><img src="../docs/screenshots/es/settings-general.png" alt="Configuración — General" width="380"><br><sub>Configuración — General</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="../docs/screenshots/es/settings-downloads.png" alt="Configuración — Descargas" width="380"><br><sub>Configuración — Descargas</sub></td>
    <td align="center"><img src="../docs/screenshots/es/settings-components.png" alt="Configuración — Componentes" width="380"><br><sub>Configuración — Componentes</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="2"><img src="../docs/screenshots/es/settings-bridge.png" alt="Configuración — Puente" width="380"><br><sub>Configuración — Puente</sub></td>
  </tr>
</table>

</details>

### Tema claro y oscuro

Cambia fácilmente entre los temas claro y oscuro desde la barra superior o sigue el tema de Windows automáticamente.

<img src="../docs/screenshots/theme-wipe.gif" alt="Transición entre tema claro y oscuro en YT-Sniper" width="760">

## Resumen y características

- **Interfaz moderna (tema claro y oscuro)**: Interfaz `CustomTkinter` con **temas claro y oscuro** (cambio en vivo desde la barra superior o **Configuración**, con sincronización automática opcional con Windows), listas desplegables que se abren hacia abajo, pantalla de inicio Win32 adaptativa al tema sin parpadeos y protección de instancia única.
- **Detección automática del entorno**: Detecta `yt-dlp`, `ffmpeg`, `ffprobe` y `aria2c` / `deno` opcionales con un indicador compacto (**Listo** / modo limitado / faltan críticos).
- **Entrada de URL inteligente y portapapeles**: Autodetección de URL desde el portapapeles, respaldo en el historial de Windows (`Win + V`) al pulsar **Pegar y obtener**, cola de múltiples URL, validación y menús contextuales adaptativos al tema.
- **Audio multipista y subtítulos**: Selección múltiple de pistas de audio (con insignias `(Original)` y `(AI)`) y subtítulos integrados con metadatos MKV completos o modo MP4 estéril compatible con dispositivos externos.
- **Localización inteligente de títulos**: Traduce opcionalmente los títulos al idioma activo de la interfaz con caché instantánea, precarga Tier 1 y respaldo silencioso.
- **Integración con SponsorBlock**: Interruptor de un clic para omitir automáticamente segmentos patrocinados y de autopromoción.
- **Descargas anónimas primero**: Descarga vídeos públicos de forma anónima hasta en 16 hilos, recurriendo a `cookies.txt` (8 hilos) solo cuando hay restricciones.
- **Directos y estrenos**: Supervisa emisiones activas y estrenos en segundo plano e inicia la descarga automáticamente al finalizar.
- **Canales, listas y programas de YouTube**: Exploración rápida con pestañas **Vídeos / Shorts / Directos**, vista previa de 50 elementos con **Mostrar todo**, paginación virtualizada y modos individual / por lotes.
- **Cola, staging y registros limpios**: Staging aislado en `%TEMP%`, comprobación de espacio, **Pausa / Reanudar**, **Descargar ahora**, reintento, diagnósticos legibles y ventana **Registro** en un **proceso independiente del SO** con su propio icono (`assets/journal.ico`), filtros **Todos / Errores / Advertencias**, menú **Exportar** (`.log` / `.txt`) y logs redactados seguros.
- **Gestión guiada de herramientas**: Instalación y actualizaciones silenciosas en segundo plano para `yt-dlp`, `ffmpeg / ffprobe`, `aria2c` y `deno` desde **Configuración**.
- **9 idiomas en tiempo de ejecución**: Cambio instantáneo sin reiniciar entre English, Українська, Español, Português (BR), हिन्दी, Bahasa Indonesia, Türkçe, Polski y Deutsch.

<details>
<summary>Bajo el capó / Detalles técnicos</summary>

- **Entorno e indicador**: Comprueba primero la carpeta de la app y luego el `PATH` del sistema para `yt-dlp`, `ffmpeg`, `ffprobe`, `aria2c` y `deno`.
- **Entrada de URL y portapapeles**: **Pegar y obtener** consulta el historial de Windows (`Win + V`) vía WinRT (`winrt-Windows.ApplicationModel.DataTransfer`) cuando el portapapeles activo no contiene una URL válida.
- **Audio multipista y subtítulos**: Usa `--audio-multistreams` y `--embed-subs`, conserva etiquetas ISO 639-2 y nombres `Autonym - [OS-localized]` en MKV, y añade `--embed-chapters` y `--embed-thumbnail` cuando los metadatos están activos. En MP4 genera archivos estériles con subtítulos `srt`/`mov_text`.
- **Localización en dos niveles**: **Tier 1** obtiene `og:title`/`og:image` mediante HTTP GET con `Accept-Language`; **Tier 2** usa `deep-translator` (`GoogleTranslator`) con circuit breaker de 60 s.
- **Estrategia anónima y respaldo con Cookies**: Usa `tv,visionos` hasta en **16 hilos**. Ante HTTP `403` / exit `22` de `aria2c` reduce a `4` conexiones y reintenta con `yt-dlp` nativo antes de usar `cookies.txt` (**8 hilos**, sin degradación silenciosa a 360p).
- **Directos y estrenos**: Consulta `live_status` en segundo plano para `is_live` / `is_upcoming`, recorta la marca `YYYY-MM-DD HH:MM` y descarga al finalizar (`post_live` / `was_live`).
- **Canales, listas y programas**: `--flat-playlist --playlist-end 50`, botón **Mostrar todo**, `ttk.Treeview` virtualizado, salto de página editable y localización por página con separador `"-" * 60` y resumen `[translate] Summary:`.
- **Staging y cola**: `%TEMP%\YT-Sniper\<job_id>` hacia `%USERPROFILE%\Downloads` por defecto.
- **Ventana Registro independiente**: Proceso separado (`--journal-viewer <log_file> --parent-pid <pid>`) con `AppUserModelID` (`YTSniper.Journal`), `assets/journal.ico`, lectura cada `150 ms`, watchdog de `500 ms`, filtros **Todos / Errores / Advertencias** (anillos de enfoque adaptativos al tema: `#FFFFFF` en oscuro, `#18181B` en claro), sangría `lmargin2=24`, acortamiento `%USERPROFILE%` solo en pantalla, **Exportar** (`.log` / `.txt`), portapapeles Win32 `CF_UNICODETEXT` y confirmación en 3 estados para **Limpiar logs** (`Limpiar logs` → `Confirmar` → `¡Limpiado!`).

</details>

## Requisitos previos

### Dependencias Python
- **Windows 10 / 11**, **Python 3.10+**
- Instaladas mediante [`requirements.txt`](../requirements.txt): `customtkinter`, `pillow`, `requests`, `deep-translator` y `pyinstaller`.

### Herramientas CLI externas
- **Obligatorias:** **`yt-dlp`**, **`ffmpeg`** y **`ffprobe`**
- **Opcionales:** **`aria2c`** y **`deno`**

Puedes instalar las herramientas necesarias y opcionales (`yt-dlp`, `ffmpeg`, `ffprobe`, `aria2c`, `deno`) **antes de iniciar** (mediante `winget` o binarios portátiles `.exe`) **o directamente dentro de la app** tras abrirla desde **Configuración → Componentes → Instalar**.

```powershell
winget install --id yt-dlp.yt-dlp -e
winget install --id Gyan.FFmpeg -e
winget install --id aria2.aria2 -e
winget install --id DenoLand.Deno -e
```

## Instalación y ejecución

<a href="https://nublosta.itch.io/yt-sniper"><img src="../docs/buttons/itchio.png" alt="Disponible en itch.io" width="210"></a>

Descarga el ejecutable compilado para Windows en itch.io (no requiere Python) o configúralo manualmente desde el código fuente más abajo.

### Binario precompilado (recomendado)

- Solo descarga y ejecuta `YT-Sniper.exe` — no necesitas clonar el repositorio, instalar Python ni crear un `.venv`.
- Para descargar videos, instala las herramientas CLI (`yt-dlp`, `ffmpeg`, `ffprobe` y las opcionales `aria2c` / `deno`) desde la app en **Configuración → Componentes → Instalar**, o colócalas junto a `YT-Sniper.exe` / en el `PATH`.

### Desde el código fuente (configuración manual)

```powershell
git clone https://github.com/nublosta/YT-Sniper.git
cd YT-Sniper
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

### Pruebas

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Compilar ejecutable independiente (opcional)

Ejecuta `build.bat` para generar `YT-Sniper.exe` (~16.6 MB con `--noupx` y exclusión de módulos no usados como `PIL._avif`, `PIL._imagingft`, `setuptools` y `_pyrepl`):

```cmd
build.bat
```

## Uso

1. Confirma que el indicador superior muestre **Listo** o abre **Configuración**.
2. Pega un enlace de YouTube y pulsa **Pegar y obtener**.
3. Selecciona calidad, pistas de audio, subtítulos y opciones deseadas.
4. Pulsa **Descargar** (o **Añadir a la cola**, **Siguiente**, **Descargar al finalizar**).
5. Gestiona la cola con **Pausa / Reanudar**, **Descargar ahora**, **Abrir carpeta**, **Cancelar todo**, **Limpiar** y abre **Registro**.
6. Pulsa **Cancelar** en cualquier momento para detener los procesos y limpiar archivos temporales.

## Atajos de teclado

| Atajo | Contexto | Acción |
| --- | --- | --- |
| `Enter` | Campo URL | Obtener metadatos |
| `Ctrl+Shift+V` | Ventana principal | Pegar y obtener |
| `Ctrl+Enter` | Ventana principal | Descargar / Añadir a la cola |
| `Ctrl+A` | Lista de canal / playlist | Seleccionar / deseleccionar todo |
| `Ctrl+L` | Ventana principal | Abrir **Registro** |
| `Ctrl+T` | Ventana principal | Abrir **Configuración** |
| `Space` | Fila / control | Alternar selección o activar |
| `Esc` | Diálogo activo | Cerrar diálogo |

## Integración StreamGrab Bridge

Compatible con la extensión **StreamGrab** mediante `%LOCALAPPDATA%\YT-Sniper\bridge.json` (solo se crea o repara si falta, está dañado o apunta a un ejecutable eliminado) y reenvío IPC `--fetch` vía `%LOCALAPPDATA%\YT-Sniper\ipc.json`.

## Configuración opcional de Cookies

YT-Sniper funciona de forma anónima por defecto. Para vídeos privados, para miembros o con restricción de edad, consulta [`example.cookies.txt`](../example.cookies.txt) y carga `cookies.txt` desde **Configuración**.

> **Nota de seguridad:** Nunca compartas ni subas tu archivo `cookies.txt`.

## Actualización de herramientas y `yt-dlp`

- **Automático (`Configuración`):** `yt-dlp` en cada inicio, `ffmpeg / ffprobe` cada 10 días, `aria2c` y `deno` cada 30 días cuando están activos.
- **Manual:** `winget upgrade yt-dlp.yt-dlp` o `yt-dlp -U`.
