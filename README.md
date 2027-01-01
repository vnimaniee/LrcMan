# LrcMan

**LrcMan** is a desktop GUI tool for discovering, previewing, editing, and applying synchronized lyrics to local audio files. Built with Python, PySide6, and Mutagen, it supports word-level karaoke sync, line-level sync, and plain lyrics across multiple free lyrics providers and audio formats.

---

## Features

- **Audio Library & Metadata Support**
  - Supports **MP3** (`.mp3`), **FLAC** (`.flac`), **M4A** (`.m4a`), **OGG Vorbis** (`.ogg`), and **Opus** (`.opus`).
  - Drag-and-drop files or folders with automatic metadata extraction (and `Artist - Title` filename fallback when tags are missing).
  - Detects existing embedded and sidecar lyrics, displayed as compact status badges with detailed hover tooltips.
  - Supports single or multi-row removal from the track list.

- **Multi-Provider Lyrics Discovery**
  - Searches five built-in providers concurrently with no API keys or accounts required:
    - **LRCLIB** (API v2 word sync, LRC, plain)
    - **AMLL TTML DB** (syllable/word TTML with translations and romanizations)
    - **NetEase Cloud Music** (YRC word sync, LRC, translations, romanizations)
    - **QQ Music** (decrypted QRC word sync, LRC)
    - **Musixmatch** (RichSync word sync, subtitles, plain, with decoy/rate-limit isolation)
  - Smart tiered fallback (`Word -> Line -> Plain`) that stops early only on strong query matches so loose word-synced results never block exact line-synced or plain matches.
  - Dedicated **Lyrics Search** window with both structured fields (Artist, Title, Album, Duration, ISRC) and free-text query mode.
  - Extensible `LyricsProvider` registry for adding new sources without modifying UI or search orchestration code.

- **Load Existing or Local Lyrics**
  - Load a track's existing embedded or sidecar lyrics directly into the preview/editor without running an online search.
  - Import external local `.ttml`, `.elrc`, `.lrc`, or `.txt` files for any selected track.

- **Real-Time Audio Synced Preview**
  - Player-style synced lyrics viewer available in **both** the main window and the search window.
  - Plays the local audio track with live word-by-word karaoke highlighting and click-to-seek navigation (by line, or by word for word-synced lyrics) and `Space` to play/pause while the lyrics have focus, so you can verify sync accuracy before loading or applying.
  - Inspect converted `LRC`, `ELRC`, `TTML`, and `Existing` text tabs with an optional word-wrap toggle.

- **Dedicated Lyrics Editor**
  - **Visual Editor (Primary)**: global timestamp offset shifting (`+/- ms`), chronological sorting, inline editing of line/word timestamps, lyrics, translations, and romanizations, playback-linked time stamping, optional selection of the line being played, automatic line-to-word splitting, bulk removal of translations/romanizations, and Undo/Redo.
  - **Source Text Editor (Advanced)**: lossless `TTML` editing (plus `ELRC` and `LRC`) with XML validation and one-click removal of formatting newlines between `<span>` elements inside `<p>` tags.
  - Asks before unsaved edits are lost, whether you close the editor, remove its track, or exit.

- **Automatic Line and Word Sync (Korean, Japanese, and English)**
  - Finds the timestamps of lyrics by analyzing the song. In the editor, **Auto-Sync Lines...** gives plain lyrics a start time for every line, and **Auto-Sync Words...** turns plain or line-synced lyrics into word-synced lyrics.
  - Runs entirely on your computer's CPU; no music or lyrics are uploaded. The model (about 720 MB) is downloaded from its original source on first use and can be deleted again in the same window.
  - Copes with lyrics whose line times are shifted and with lines that are not sung, such as section labels and credits. Highlights lines that should be checked by ear, and lines whose time could only be guessed.
  - Extensible `AlignmentEngine` registry for adding or replacing models without modifying the editor.

- **Flexible Lyrics Application**
  - Save UTF-8 sidecar files (`.ttml`, `.elrc`, `.lrc`) and/or embed lyrics directly into audio tags (`MP3` `USLT` + `SYLT`, `FLAC`/`OGG`/`Opus` `LYRICS`, `M4A` `\xa9lyr`).
  - Displays an overwrite confirmation prompt whenever existing embedded lyrics or a target sidecar file would be replaced.

- **Appearance**
  - Light, dark, and automatic (system) themes, plus an accent color that follows the system by default or can be set to a preset or custom color (**View > Color**).

- **Internationalization & Debug Logging**
  - Supports **English** (default/fallback) and **Korean**, with automatic OS locale detection, live GUI language switching, and extensible JSON translation catalogs.
  - Built-in debug logging accessible via the **Debug** menu (toggle, live log viewer dialog, open log folder) or CLI flags (`--debug`, `--log-file`).

---

## Running from Source

### Prerequisites

- Python 3.11+ (developed and verified on Python 3.15 on Windows)

### Setup (Windows PowerShell)

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv

# 2. Install runtime dependencies (or requirements-dev.txt for testing & building)
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Install lrcman in editable mode
.venv\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e .
```

### Launch the Application

```powershell
.venv\Scripts\python.exe -m lrcman
```

#### CLI Options

- `--debug`: Enable verbose debug logging to stderr and a rotating UTF-8 log file (`%APPDATA%\lrcman\logs\lrcman.log` on Windows).
- `--log-file <path>`: Write debug logs to a custom file path (implies `--debug`).
- `--smoke-test`: Launch the main window briefly, check the bundled inference libraries, and exit for automated verification.

---

## Running Tests

Install development dependencies first:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Run the unit and UI test suite (`pytest` + `pytest-qt`) in headless offscreen mode:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.venv\Scripts\python.exe -m pytest -v
```

---

## Building a Standalone Executable

LrcMan uses PyInstaller (`lrcman.spec`) to produce a self-contained single-file GUI executable (`dist/LrcMan.exe`) that runs without an external Python installation.

```powershell
# Ensure dev/build dependencies are installed
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# Build dist\LrcMan.exe
powershell -ExecutionPolicy Bypass -File scripts\build.ps1

# Optional: verify the built executable with a headless smoke test
$env:QT_QPA_PLATFORM='offscreen'
.\dist\LrcMan.exe --smoke-test
```

To regenerate the bundled multi-resolution icon files (`src/lrcman/resources/icons/lrcman.ico` and `lrcman.png`):

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.venv\Scripts\python.exe scripts\generate_icon.py
```

---

## Project Structure

```text
lrcman/
├── lrcman.spec               # PyInstaller single-file build specification
├── pyproject.toml            # Package metadata and pytest configuration
├── requirements.txt          # Runtime dependencies
├── requirements-dev.txt      # Development, test, and build dependencies
├── THIRD_PARTY_NOTICES.md    # Licenses of the work behind automatic word sync
├── scripts/
│   ├── build.ps1             # PyInstaller build script
│   └── generate_icon.py      # Multi-resolution icon generator
├── src/lrcman/
│   ├── __main__.py           # Application entry point
│   ├── core/                 # Domain models, settings, paths, logging config
│   ├── i18n/                 # Locale detection and translation loader
│   ├── services/             # Metadata reader, parsers, search, editor, apply, providers/, alignment/
│   ├── ui/                   # PySide6 windows, preview player, editor, log viewer, workers
│   └── resources/            # Localization JSON catalogs and app icons
└── tests/                    # Unit and pytest-qt UI tests
```

---

## Third-Party Work

Automatic word sync builds on [VocaLRC](https://github.com/Backas03/VocaLRC), OpenAI's Whisper, [OpenVINO](https://github.com/openvinotoolkit/openvino), and [Sudachi](https://github.com/WorksApplications/Sudachi). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for details and licenses.

---

## AI Disclosure

Generative AI tools were used to assist in designing, implementing, and testing parts of this project.
