<div align="center">
  <img src="../assets/icon.png" alt="YT-Sniper" width="96">
  <h1>YT-Sniper</h1>
  <p>Uma interface desktop moderna para Windows para <a href="https://github.com/yt-dlp/yt-dlp">yt-dlp</a> e <a href="https://ffmpeg.org/">ffmpeg</a> (com aceleração opcional <a href="https://aria2.github.io/">aria2c</a>), com suporte a temas claro e escuro.</p>

  <p>
    <a href="../README.md">English</a> |
    <a href="ReadMe_uk.md">Українська</a> |
    <a href="ReadMe_es.md">Español</a> |
    Português (BR) |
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

Desenvolvido com Python e `CustomTkinter`.

<img src="../docs/screenshots/pt_BR/main.png" alt="Janela principal do YT-Sniper" width="760">

*Prévia renderizada com metadados de demonstração.*

<details>
<summary>Mais capturas de tela</summary>

<table>
  <tr>
    <td align="center"><img src="../docs/screenshots/pt_BR/audio-dropdown.png" alt="Seletor de faixas de áudio" width="420"><br><sub>Seletor de faixas de áudio</sub></td>
    <td align="center"><img src="../docs/screenshots/pt_BR/settings-general.png" alt="Configurações — Geral" width="380"><br><sub>Configurações — Geral</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="../docs/screenshots/pt_BR/settings-downloads.png" alt="Configurações — Downloads" width="380"><br><sub>Configurações — Downloads</sub></td>
    <td align="center"><img src="../docs/screenshots/pt_BR/settings-components.png" alt="Configurações — Componentes" width="380"><br><sub>Configurações — Componentes</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="2"><img src="../docs/screenshots/pt_BR/settings-bridge.png" alt="Configurações — Ponte" width="380"><br><sub>Configurações — Ponte</sub></td>
  </tr>
</table>

</details>

### Tema claro e escuro

Alterne facilmente entre os temas claro e escuro na barra superior ou acompanhe automaticamente o tema do Windows.

<img src="../docs/screenshots/theme-wipe.gif" alt="Transição entre tema claro e escuro no YT-Sniper" width="760">

## Visão geral e recursos

- **Interface moderna (claro e escuro)**: UI em `CustomTkinter` com **temas claro e escuro** (alternância ao vivo pelo botão na barra superior ou em **Configurações**, com opção de seguir o tema do Windows), menus suspensos que abrem para baixo, splash Win32 adaptativa ao tema sem cintilação e proteção de instância única.
- **Detecção automática do ambiente**: Detecta `yt-dlp`, `ffmpeg`, `ffprobe` e `aria2c` / `deno` opcionais com indicador de status compacto (**Pronto** / modo limitado / críticos ausentes).
- **Entrada de URL inteligente e área de transferência**: Detecção automática de URLs, fallback no histórico do Windows (`Win + V`) em **Colar e buscar**, fila de múltiplas URLs e menus de contexto adaptativos ao tema.
- **Áudio multifaixa e legendas**: Seleção múltipla de faixas de áudio (`(Original)` e `(AI)`) e legendas embutidas com metadados MKV completos ou modo MP4 estéril compatível com outros dispositivos.
- **Localização inteligente de títulos**: Traduz opcionalmente os títulos para o idioma ativo da UI com cache instantâneo, pré-busca Tier 1 e fallback silencioso.
- **Integração SponsorBlock**: Remove automaticamente segmentos patrocinados e de autopromoção com um clique.
- **Downloads anônimos primeiro**: Baixa vídeos públicos anonimamente em até 16 threads, usando `cookies.txt` (8 threads) apenas quando houver restrição.
- **Lives e estreias**: Monitora transmissões e estreias em segundo plano e inicia o download automaticamente ao terminarem.
- **Canais, playlists e séries do YouTube**: Descoberta rápida com abas de vídeos / shorts / lives, prévia de 50 itens com opção de mostrar tudo, paginação virtualizada e modos individual / em lote.
- **Fila, staging e logs limpos**: Staging isolado em `%TEMP%`, verificação de espaço, **Pausar / Retomar**, **Baixar agora**, nova tentativa, diagnósticos claros e janela **Log** em um **processo independente do SO** com ícone próprio (`assets/journal.ico`), filtros **Todos / Erros / Avisos**, menu **Exportar** (`.log` / `.txt`) e logs redigidos.
- **Gerenciamento guiado de ferramentas**: Instalação e atualizações silenciosas em segundo plano para `yt-dlp`, `ffmpeg / ffprobe`, `aria2c` e `deno` em **Configurações**.
- **9 idiomas em tempo real**: Alternância sem reiniciar entre English, Українська, Español, Português (BR), हिन्दी, Bahasa Indonesia, Türkçe, Polski e Deutsch.

<details>
<summary>Por baixo dos panos / Detalhes técnicos</summary>

- **Ambiente**: Verifica a pasta do app e depois o `PATH` do sistema para `yt-dlp`, `ffmpeg`, `ffprobe`, `aria2c` e `deno`.
- **Área de transferência**: **Colar e buscar** usa o histórico do Windows (`Win + V`) via WinRT (`winrt-Windows.ApplicationModel.DataTransfer`) quando não há URL válida ativa.
- **Áudio e legendas**: Usa `--audio-multistreams` e `--embed-subs`, preserva tags ISO 639-2 e títulos `Autonym - [OS-localized]` em MKV, além de `--embed-chapters` e `--embed-thumbnail`. Em MP4 gera saída estéril com legendas `srt`/`mov_text`.
- **Localização em duas camadas**: **Tier 1** (`og:title`/`og:image` via `Accept-Language`) e **Tier 2** (`deep-translator` / `GoogleTranslator` com circuit breaker de 60 s).
- **Estratégia anônima e Cookies**: Usa `tv,visionos` até **16 threads**. Em HTTP `403` / exit `22` do `aria2c` reduz para `4` conexões e tenta `yt-dlp` nativo antes de usar `cookies.txt` (**8 threads**, sem downgrade silencioso para 360p).
- **Lives e estreias**: Consulta `live_status` em segundo plano (`is_live` / `is_upcoming`), remove `YYYY-MM-DD HH:MM` e baixa ao concluir (`post_live` / `was_live`).
- **Canais e playlists**: `--flat-playlist --playlist-end 50`, `ttk.Treeview` virtualizado, salto de página editável e localização por página com separador `"-" * 60` e `[translate] Summary:`.
- **Staging e fila**: `%TEMP%\YT-Sniper\<job_id>` movido para `%USERPROFILE%\Downloads`.
- **Janela Log independente**: Processo separado (`--journal-viewer <log_file> --parent-pid <pid>`), `AppUserModelID` (`YTSniper.Journal`), `assets/journal.ico`, leitura a cada `150 ms`, watchdog `500 ms`, filtros **Todos / Erros / Avisos** (anéis de foco adaptativos ao tema: `#FFFFFF` no escuro, `#18181B` no claro), recuo `lmargin2=24`, encurtamento `%USERPROFILE%` apenas na exibição, **Exportar** (`.log` / `.txt`), Win32 `CF_UNICODETEXT` e confirmação em 3 estados em **Limpar logs** (`Limpar logs` → `Confirmar` → `Limpo!`).

</details>

## Pré-requisitos

- **Windows 10 / 11**, **Python 3.10+** e dependências de [`requirements.txt`](../requirements.txt).
- **Obrigatórios:** `yt-dlp`, `ffmpeg`, `ffprobe`. **Opcionais:** `aria2c`, `deno`.

Você pode instalar as ferramentas obrigatórias e opcionais (`yt-dlp`, `ffmpeg`, `ffprobe`, `aria2c`, `deno`) **antes de iniciar** (via `winget` ou binários portáteis `.exe`) **ou diretamente no app** após abrir em **Configurações → Componentes → Instalar**.

```powershell
winget install --id yt-dlp.yt-dlp -e
winget install --id Gyan.FFmpeg -e
winget install --id aria2.aria2 -e
winget install --id DenoLand.Deno -e
```

## Instalação e execução

<a href="https://nublosta.itch.io/yt-sniper"><img src="../docs/buttons/itchio.png" alt="Disponível no itch.io" width="210"></a>

Baixe o binário pronto para Windows no itch.io (sem precisar de Python) ou configure manualmente a partir do código-fonte abaixo.

### Binário pré-compilado (recomendado)

- Basta baixar e executar `YT-Sniper.exe` — não é necessário clonar o repositório, ter Python ou `.venv`.
- Para baixar vídeos, instale as ferramentas CLI (`yt-dlp`, `ffmpeg`, `ffprobe` e as opcionais `aria2c` / `deno`) pelo app em **Configurações → Componentes → Instalar**, ou coloque-as ao lado de `YT-Sniper.exe` / no `PATH`.

### A partir do código-fonte (configuração manual)

```powershell
git clone https://github.com/nublosta/YT-Sniper.git
cd YT-Sniper
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

### Testes

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Compilar executável independente (opcional)

Execute `build.bat` para gerar `YT-Sniper.exe` (~16.6 MB com `--noupx` e exclusão de módulos não usados como `PIL._avif`, `PIL._imagingft`, `setuptools` e `_pyrepl`):

```cmd
build.bat
```

## Uso

1. Confirme **Pronto** na barra superior ou abra **Configurações**.
2. Cole um link do YouTube e clique em **Colar e buscar**.
3. Escolha qualidade, faixas de áudio, legendas e opções desejadas.
4. Clique em **Baixar** (ou **Adicionar à fila**, **Próximo**, **Baixar ao terminar**).
5. Gerencie a fila com **Pausar / Retomar**, **Baixar agora**, **Abrir pasta**, **Cancelar tudo**, **Limpar** e acompanhe pelo **Log**.
6. Clique em **Cancelar** para encerrar processos e remover arquivos temporários imediatamente.

## Atalhos de teclado

| Atalho | Contexto | Ação |
| --- | --- | --- |
| `Enter` | Campo de URL | Buscar metadados |
| `Ctrl+Shift+V` | Janela principal | Colar e buscar |
| `Ctrl+Enter` | Janela principal | Baixar / Adicionar à fila |
| `Ctrl+A` | Lista de canal / playlist | Selecionar / desmarcar tudo |
| `Ctrl+L` | Janela principal | Abrir **Log** |
| `Ctrl+T` | Janela principal | Abrir **Configurações** |
| `Space` | Linha / controle | Alternar seleção ou ativar |
| `Esc` | Diálogo ativo | Fechar diálogo |

## Integração StreamGrab Bridge

Integração com a extensão **StreamGrab** via `%LOCALAPPDATA%\YT-Sniper\bridge.json` (preservando instalações válidas existentes) e IPC `--fetch` via `%LOCALAPPDATA%\YT-Sniper\ipc.json`.

## Configuração opcional de Cookies

Por padrão, o YT-Sniper opera anonimamente. Para vídeos privados, para membros ou com restrição de idade, veja [`example.cookies.txt`](../example.cookies.txt) e carregue `cookies.txt` em **Configurações**.

> **Nota de segurança:** Nunca compartilhe nem faça commit do seu `cookies.txt`.

## Atualizando ferramentas e `yt-dlp`

- **Automático (`Configurações`):** `yt-dlp` a cada inicialização, `ffmpeg / ffprobe` a cada 10 dias, `aria2c` e `deno` a cada 30 dias quando ativados.
- **Manual:** `winget upgrade yt-dlp.yt-dlp` ou `yt-dlp -U`.
