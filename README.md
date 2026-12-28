# limer

A local movie analyzer for LimeTorrents that filters out low-quality releases, unwanted countries/languages, and poorly rated titles, enriches the remaining movies with fresh **IMDb** and **Rotten Tomatoes** ratings (highlighting the **Audience Score** with critics tucked neatly in parentheses), adds direct **YouTube trailer** links, groups duplicate releases into nested sub-tables, and includes an optional local **BitTorrent video preview** player with arbitrary-position seeking.

No external servers, API keys, or cloud services — everything runs locally on your machine.

## Screenshots

### Filtered Movie Report (`report.html`)
Nested torrent release tables with IMDb scores, Rotten Tomatoes Audience Scores (critics tucked small in parentheses), YouTube trailer links, and instant client-side filters.

![limer filtered movie report with IMDb, Rotten Tomatoes audience scores, and nested torrent tables](docs/report-preview.jpg)

### Live BitTorrent Preview Player (`/watch`)
Stream directly from the magnet swarm with automatic codec probing (`ffprobe`), hardware-accelerated H.264/AAC transcoding when needed, arbitrary timestamp seeking, and one-click IINA/VLC launch.

![limer built-in BitTorrent streaming preview player with seeking](docs/player-preview.jpg)

## Features

- **LimeTorrents Top Movies scraping**: parses `https://www.limetorrents.fun/cat_top/16/Movies/` and recovers truncated release names from `.torrent?title=...` query parameters.
- **Smart noise filtering**:
  - drops camera/screener releases (`CAM`, `CAMRip`, `HDCAM`, `TS`, `HDTS`, `Telesync`, `TC`, `Telecine`, `SCR`, `DVDScr`, `Screener`, `PreDVD`, `Workprint`, etc.) — checked only against the release tags after the title/year so legitimate titles like *Scream* or *Cam* are never dropped;
  - excludes configured countries and languages (by default: India and Indian languages, including bracketed multi-audio tags like `[Tel Tam Hin]`);
  - removes accidental TV episodes (`S01E01`, `S01 EP01`);
  - enforces minimum rating thresholds (default: hides movies with `IMDb < 6.0` or `RT Audience < 75%`).
- **Ratings & metadata**:
  - fresh ratings and vote counts from IMDb's official daily dataset (`title.ratings.tsv.gz`);
  - Rotten Tomatoes **Audience Score** (Popcornmeter) as primary rating, with **Critics Score** (Tomatometer) shown small in parentheses underneath;
  - release date, country, genres, runtime, synopsis, clickable poster (opens full-size backdrop/poster lightbox), and direct **YouTube trailer** link (from Cinemeta, falling back to YouTube search when unavailable).
- **Duplicate grouping**:
  - merges all torrents of the same movie (including working titles resolved to the same IMDb ID) into one row;
  - displays a nested sub-table inside each row with quality badges, file size, seeders, leechers, **Watch** preview, `.torrent`, `Magnet`, and one-click copy-magnet buttons.
- **Self-contained HTML report (`report.html`)**:
  - sortable columns, instant client-side filters (search, min IMDb, min RT Audience, min year, `4K`/`1080p+`), and Auto/Light/Dark theme toggle;
  - collapsible **Filtered out** audit table at the bottom listing every excluded torrent and the exact reason.
- **Optional live BitTorrent preview player**:
  - clicking **▶ Watch** opens a local browser player (`http://127.0.0.1:8787/watch?...`) powered by `WebTorrent`, streaming directly from the magnet swarm with arbitrary timeline seeking;
  - automatic mode detection via `ffprobe`:
    - **Direct stream** for browser-native MP4/WebM (H.264/AAC);
    - **Remux (AAC)** for H.264 in MKV or with AC3/EAC3/DTS audio;
    - **Transcode (H.264)** for HEVC/x265 (uses hardware `h264_videotoolbox` on macOS with automatic `libx264` fallback);
  - keyboard shortcuts (`Space` play/pause, `←`/`→` −10s/+30s, `M` mute, `F` fullscreen), direct `HH:MM:SS` timestamp jump, playback speed selector, and multi-file switcher;
  - one-click **IINA** / **VLC** launch buttons when installed;
  - automatic cleanup of temporary torrent chunks on stop, `Ctrl+C`, or after `idle_cleanup_minutes` of inactivity (default: `10`).

## Prerequisites

### Required (HTML report generation only)

- **Python 3.10+** — uses **standard library modules only**; no `pip install` needed.

### Optional (live BitTorrent video preview)

- **Node.js 18+** and **npm** — runs the local streaming server (`server/index.mjs`) and installs `webtorrent` (via `npm install --omit=optional`, skipping the optional native `utp-native` build).
- **FFmpeg** and **FFprobe** — probes media codecs, remuxes MKV/AC3/EAC3 audio to AAC, and transcodes HEVC to H.264 (`h264_videotoolbox` on macOS, `libx264` elsewhere).
- **IINA** (macOS) and/or **VLC** — optional, for opening the stream in an external desktop player.

### Installing Prerequisites

**macOS (Homebrew):**

```bash
brew install python node ffmpeg
# Optional external video players:
brew install --cask iina vlc
```

**Linux (Ubuntu / Debian):**

```bash
sudo apt update
sudo apt install -y python3 nodejs npm ffmpeg
# Optional:
sudo apt install -y vlc
```

## Setup & Usage

```bash
git clone https://github.com/sla-000/limer.git
cd limer

# Optional — one-time install for live video preview:
cd server && npm install --omit=optional && cd ..
```

### Default Mode (report + live preview server)

```bash
python3 analyze.py
```

This scrapes and filters the movie list, builds `report.html`, starts the local streaming server at `http://127.0.0.1:8787/`, opens the report in your browser, and **stays running in the foreground**. Press **Ctrl+C** to gracefully stop the server, clean up temporary files, and return to your shell.

### Report Only (no Node.js / FFmpeg required)

```bash
python3 analyze.py --no-serve
```

### CLI Flags

| Flag | Description |
| --- | --- |
| `--no-open` | Do not automatically open the report in the browser. |
| `--no-serve` | Do not start the local streaming server (generate `report.html` only). |
| `--refresh-cache` | Force-refresh cached IMDb ratings and movie metadata. |
| `--output FILE` | Write the HTML report to a custom path. |
| `--url URL` | Analyze a different LimeTorrents listing URL. |
| `--config FILE` | Use an alternative configuration file. |

## Configuration (`config.json`)

| Key | Description |
| --- | --- |
| `url` | LimeTorrents listing URL to scrape. |
| `output_html` | Output HTML filename/path (default: `report.html`). |
| `open_browser` | Automatically open the report after generation (`true`/`false`). |
| `cache_ttl_hours` | Cache lifetime inside `.cache/` (default: `24` hours). |
| `max_workers` | Thread count for concurrent metadata lookups (default: `6`). |
| `excluded_countries` | Countries to exclude (default: `["India"]`). |
| `exclude_country_mode` | `"primary"` excludes when the primary/sole country matches; `"any"` excludes on any co-production match. |
| `excluded_languages` | Language keywords rejected directly from release names (`Telugu`, `Tamil`, `Hindi`, `Malayalam`, etc.). |
| `excluded_language_abbrevs` | Short tags matched only inside `[...]` brackets (e.g. `[Tel Tam Hin]`) to avoid false positives in normal titles. |
| `excluded_quality_tags` | Low-quality/cam tags (`CAM`, `CAMRip`, `HDCAM`, `TS`, `HDTS`, `Telesync`, `TC`, `Telecine`, `SCR`, `DVDScr`, `Screener`, `PreDVD`, `Workprint`, etc.). |
| `exclude_tv_episodes` | Skip accidental TV episode uploads (`S01E01`, `S01 EP01`). |
| `min_year` | Minimum release year (`null` for no limit). |
| `min_imdb_rating` | Minimum IMDb rating (default: `6.0`). |
| `min_rt_audience` | Minimum Rotten Tomatoes Audience Score in % (default: `75`). |
| `stream_server` | Local preview server settings (`host`, `port`, `auto_start`, `idle_cleanup_minutes`). |

## Project Structure

```text
limer/
├── analyze.py            # CLI entrypoint and foreground streaming server lifecycle
├── scraper.py            # LimeTorrents parser, quality extraction, and pre-filter
├── metadata.py           # IMDb dataset/suggest, Cinemeta, RT scores, YouTube trailers
├── report.py             # Self-contained report.html generator
├── config.json           # Filters, rating thresholds, and streaming server settings
├── test_analyzer.py      # Python unit tests
└── server/
    ├── index.mjs         # Local HTTP Range + WebTorrent + FFmpeg streaming server
    ├── player.html       # Built-in web player with seeking and mode switcher
    ├── package.json      # Node.js dependencies (webtorrent)
    ├── package-lock.json
    └── test_server.mjs   # Server, FFmpeg transcode, and live torrent smoke tests
```

## Tests

```bash
# Python unit tests:
python3 -m unittest test_analyzer.py -v

# Node.js streaming server tests (HTTP, FFmpeg HEVC+AC3 -> MP4, live swarm):
node server/test_server.mjs
```

## Notes

- Designed strictly for personal local use. The streaming server binds exclusively to `127.0.0.1`.
- `WebTorrent` runs with `{ lsd: false, utp: false }` so it does not conflict with desktop BitTorrent clients (such as Transmission) on UDP port `6771`.
