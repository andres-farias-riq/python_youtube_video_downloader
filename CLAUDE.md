# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Setup & running

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

Requires `ffmpeg` on the system (`brew install ffmpeg` on Mac) — every mode uses it for merging or MP3 conversion. There are no tests and no linter configured.

## Architecture

Small interactive CLI (Questionary menus, Spanish UI strings/identifiers) built on `yt-dlp`. Almost everything lives in `main.py`:

- **`main.py`** — menu loop in `__main__`, plus `inicia_proceso_descarga(link, job, loop, parent_dir)`, which first calls `get_info` (metadata only) and then downloads according to `job`. Merging and MP3 conversion are delegated to `yt-dlp`/ffmpeg.
- **`config.py`** — one constant, `RUTA_DESCARGAS` (hardcoded absolute path; edit it per machine). The folder is not created automatically and the log file is written there, so it must exist before launch.
- **`conf_management.py`** — thin wrapper exposing `get_ruta_descargas()`; `main.py` imports it as `cfg`.

### Download modes (`job`)

1. `fast` (default, labelled "Máxima calidad") — best video + best audio with no resolution cap, merged to MP4 (YouTube no longer serves combined streams). Saved to `<RUTA_DESCARGAS>/video/`.
2. `quality` — lists unique resolutions from `info['formats']`, downloads the chosen `format_id` + `bestaudio`, merged to MP4. Saved to `video/`.
3. `audio` — best audio converted to MP3 192kbps. Saved to `audio/`.

Input is a single URL, a pasted multi-line list of URLs, or a text file with one URL per line. Multiple links go through `descarga_lote`, which downloads sequentially (`quality` then skips the prompt and takes the highest resolution), prints an OK/ERROR report and offers to retry the failed ones until all succeed or the user declines. `inicia_proceso_descarga` returns `(ok, error_reason)` for this.

### Non-obvious details

- `YTDLP_BASE_OPTS` is spread into every `YoutubeDL` call: `noplaylist=True` (a `?list=` URL downloads only that video), a Node `js_runtimes` entry found by `_js_runtimes()` (highest `~/.nvm` version, else `node` on PATH) and `remote_components={'ejs:github'}`. YouTube extraction needs a JS runtime, so Node must be installed.
- `requirements.txt` pins `yt-dlp>=2026.11.23`: site extractors (notably ok.ru) break often, so upgrade `yt-dlp` first when a site starts failing with "Unable to extract".
- Direct file links (`info['direct']` from `get_info`, set by the `generic` extractor) don't use `%(title)s`, which would be the URL's last segment (often a huge token). A single link prompts for a name (`pide_nombre`); batch uses `video-<hash of URL>`. Applies to all three modes.
- Resume: the same name continues the existing `.part`, even from a different URL (single link asks first, since a different file would corrupt it). Batch names depend on the URL, so a new token means a new file. A server that ignores `Range` makes yt-dlp restart from zero, overwriting the `.part`.
- `retries`/`fragment_retries` are 20 with exponential sleep capped at 30 s. yt-dlp counts HTTP retries as a total per file, so `ReintentosConAvance` replaces `yt_dlp.downloader.http.RetryManager` to reset the counter (and the backoff) whenever the download gains ≥1 MB over its high-water mark: it gives up only after 20 consecutive attempts without progress. It relies on yt-dlp internals; re-check after upgrading. Don't add `http_chunk_size`: it doesn't help servers without `Range`.
- Direct formats have no `height`, so `quality` falls back to `best`.
- Never print or log full URLs: use `abrevia()`. The local `YoutubeDL` subclass filters yt-dlp's own output and `FormatterAbreviado` filters the log; always use that subclass, not `yt_dlp.YoutubeDL`.
- Logs go to `<RUTA_DESCARGAS>/downloader.log` (DEBUG level, set up in `setup_logging`); download errors shown to the user point there.
- `README.md` is outdated (still describes pytube/moviepy); trust the code and this file instead. `AGENTS.md` is an untracked duplicate of this file for other agents — keep them in sync if you change either.
