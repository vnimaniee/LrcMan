# AGENTS.md — LrcMan (`lrcman`)

이 문서는 `LrcMan` (`lrcman`) 프로젝트에서 AI 에이전트가 개발, 테스트, 빌드를 수행할 때 반드시 참고해야 하는 프로젝트 규칙 및 아키텍처 가이드입니다.

---

## 1. 프로젝트 개요

- **앱 표시 이름 / 실행 파일명**: `LrcMan` (창 제목 `LrcMan v{version}`, 빌드 산출물 `dist/LrcMan-v<version>.exe`)
- **패키지명 / 버전 기준점**: `lrcman` (`src/lrcman`, `.venv`에 editable 설치). 버전은 `src/lrcman/__init__.py`의 `__version__`을 단일 기준점으로 사용하며 `pyproject.toml`(`dynamic = ["version"]`), 창 제목, `lrcman.spec` 실행 파일명 등이 모두 자동 연동된다 (변경 방법은 4장의 **버전 변경 절차** 참고).
- **목적**: 음악 파일의 가사를 **탐색(Search/Discover)**, **확인(Preview/Verify)**, **편집(Edit)**, **적용(Apply)**하는 데스크톱 GUI 툴.
- **주요 워크플로우**:
  1. 오디오 파일 또는 디렉토리 불러오기, 메타데이터/기존 가사 상태 확인(컴팩트 아이콘 배지 + 툴팁), 개별/다중 항목 삭제
  2. 가사 불러오기:
     - 트랙 더블클릭 시 열리는 별도 **가사 탐색 창**(`LyricsSearchDialog`)에서 구조화 쿼리(아티스트/제목/앨범/트랙 길이/ISRC) 또는 자유 검색 쿼리로 다중 소스 탐색
     - 탐색 없이 트랙의 **기존 임베디드/사이드카 가사 불러오기** 또는 **로컬 가사 파일 불러오기**(`.ttml`/`.elrc`/`.lrc`/`.txt`)
  3. **실시간 오디오 재생 연동 싱크 미리보기**(`LyricsPlayerWidget`: 메인 창 및 탐색 창 모두 지원, 단어 단위 카라오케 하이라이트, 줄/단어 클릭 시크, 가사 영역 포커스 시 `Space` 재생/일시정지, `LRC`/`ELRC`/`TTML`/`기존 가사` 탭, 자동 줄바꿈 토글)
  4. 별도 **가사 편집 창**(`LyricsEditorDialog`): 시각적 편집(전체 싱크 이동, 줄/단어 타임스탬프·텍스트 편집, 현재 재생 시각 찍기, 재생 위치의 줄/단어 강조 및 자동 스크롤, 재생 중인 줄 자동 선택(별도 옵션이며 기본은 꺼짐, 표에 입력하는 동안에는 선택을 옮기지 않음), 단어 자동 분할, 음악을 분석하는 **줄/단어 싱크 자동 맞춤**(일반 텍스트 → 줄/단어 단위, 줄 단위 → 단어 단위, 한국어/일본어/영어), 번역/발음 일괄 삭제, Undo/Redo) 및 고급 소스 텍스트 편집(`TTML`/`ELRC`/`LRC`, TTML `<span>` 줄바꿈 제거)
  5. 음악 파일에 가사 적용: 사이드카 파일(`.ttml`/`.elrc`/`.lrc`) 저장 및/또는 오디오 태그 임베딩(기존 가사/파일 존재 시 덮어쓰기 확인 경고 표시)

---

## 2. 개발 환경 및 의존성 관리

- **가상환경**: 반드시 프로젝트 루트의 `.venv`를 사용한다. 전역(시스템) Python을 사용하지 않는다.
  - Python 실행 (Windows): `.venv\Scripts\python.exe`
  - 앱 실행 (Windows): `.venv\Scripts\python.exe -m lrcman` (CLI 옵션: `--debug`, `--log-file <path>`, `--smoke-test`)
  - 패키지 설치 (Windows): `.venv\Scripts\python.exe -m pip install <package>`
  - editable 재설치 (오프라인 가능): `.venv\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e .`
- **의존성 관리**: 런타임 의존성과 개발/테스트/빌드 의존성을 분리하여 관리한다.
  - `requirements.txt`: 런타임 의존성 (`PySide6==6.12.1`, `mutagen==1.48.1`, `httpx==0.29.0`, `PyYAML==6.0.5`, `numpy==2.5.5`, `openvino==2026.5.1`, `sudachipy==0.7.0`)
    - `numpy`는 `openvino`가 요구하는 범위(`<2.6`) 안에서만 올린다. Python 3.11에는 `numpy 2.5`가 없어 환경 마커로 `2.4.6`을 지정한다.
  - `requirements-dev.txt`: 개발·테스트·빌드 전용 의존성 (`-r requirements.txt` 포함, `pytest==9.2.0`, `pytest-qt==4.5.0`, `pyinstaller==6.22.3`)
  - 패키지를 추가·업그레이드·제거할 때는 역할에 맞는 파일(`requirements.txt` 또는 `requirements-dev.txt`)을 반드시 함께 갱신한다.
- **호환성 주의**: `.venv`의 Python 버전(현재 기준 Python 3.15.3)에서 사용하는 라이브러리와 `PyInstaller`가 정상 동작하는지 설치 시 확인한다.

---

## 3. 국제화(i18n) 및 언어 정책

- **지원 언어**:
  - 기본 언어(Default / Fallback): **영어 (`en`)**
  - 추가 지원 언어: **한국어 (`ko`)**
- **자동 언어 선택**:
  - 최초 실행 시(또는 언어 설정이 "자동"일 때) OS의 시스템 locale을 감지하여 언어를 자동 선택한다.
  - 시스템 locale이 지원하는 언어 목록과 일치하지 않으면 **영어(`en`)로 fallback**한다.
  - 사용자가 GUI 설정에서 언어를 직접 전환할 수 있으며, 열려 있는 메인 창·탐색 창·편집 창·디버그 로그 창에 즉시 반영되고 재실행 시에도 유지된다.
- **다국어 확장성 원칙**:
  - UI에 표시되는 모든 문자열(메뉴, 버튼, 라벨, 대화상자, 오류/상태 메시지 등)을 소스 코드에 하드코딩하지 않는다.
  - 문자열은 번역 키(translation key)를 통해 조회하고, 언어별 리소스 파일(`src/lrcman/resources/locales/en.json`, `ko.json`)로 분리하여 관리한다.
  - 특정 언어 파일에 번역 키가 누락된 경우, 크래시하지 않고 영어(`en`) 문자열로 fallback한다.
  - 향후 일본어(`ja`) 등 새 언어를 추가할 때, UI 로직 수정 없이 새 번역 리소스 파일 추가 및 언어 메타데이터 등록만으로 확장 가능하도록 설계한다.
  - 새로운 UI 텍스트를 추가하거나 수정할 때는 현재 지원하는 모든 언어 파일(`en`, `ko`)을 함께 갱신한다.

---

## 4. 빌드 시스템 (PyInstaller) 및 릴리즈 CI

- **배포 목표**: `PyInstaller`를 사용하여 외부 Python 설치 없이 독립 실행 가능한 **단일 실행 파일(`dist/LrcMan-v<version>.exe`)**을 생성한다.
- **빌드 구성**:
  - 스펙 파일: `lrcman.spec` (`src/lrcman/__init__.py`의 `__version__`을 읽어 `name="LrcMan-v<version>"` 결정, `LRCMAN_VERSION` 환경변수로 오버라이드 가능, `icon="src/lrcman/resources/icons/lrcman.ico"`, `--onefile`, `console=False`)
  - 빌드 스크립트: `powershell -ExecutionPolicy Bypass -File scripts\build.ps1`
  - 아이콘 재생성 스크립트: `$env:QT_QPA_PLATFORM='offscreen'; .venv\Scripts\python.exe scripts\generate_icon.py`
- **GitHub Actions 자동 릴리즈 (`.github/workflows/release.yml`)**:
  - 태그 푸시(`push.tags: ["*"]`) 또는 `workflow_dispatch`로 실행된다.
  - `windows-latest` (Python 3.13)에서 `.venv` 구성 → `pytest -v` → `scripts\build.ps1` → `dist\LrcMan-v<version>.exe --smoke-test` → SHA-256 체크섬(`.sha256`) 생성 → Actions Artifact 및 GitHub Release 자동 업로드(커밋 메시지의 changelog를 본문에 포함)를 수행한다.
  - 새 버전 배포 절차는 아래 **버전 변경 절차**를 따른다.
- **번들 리소스 경로 처리**:
  - 번역 파일(`locales/`), 아이콘(`icons/lrcman.ico`, `lrcman.png`) 등 정적 리소스는 `lrcman.spec`의 `datas`로 포함한다.
  - 코드에서 리소스 파일에 접근할 때는 개발 환경과 PyInstaller 번들 환경(`sys._MEIPASS`) 모두에서 동작하는 `src/lrcman/core/paths.py`의 `get_resource_path()`를 사용한다.
  - 사용자 설정(`settings.json`), 디버그 로그(`logs/lrcman.log`), 내려받은 단어 싱크 모델(`models/<engine_id>/`)처럼 쓰기가 필요한 데이터는 OS 표준 사용자 설정 디렉토리(`%APPDATA%\lrcman\`)에 저장하며, 로그 경로 쓰기 불가 시 OS 임시 디렉토리로 자동 fallback한다.
- **빌드 검증**:
  - 빌드는 `.venv` 환경에서 실행하며, 산출물(`dist/`, `build/`)은 `.gitignore`에 포함하여 버전 관리에서 제외한다.
  - `PySide6` 번들링 시 사용하지 않는 대형 모듈(`PySide6.QtWebEngine*`, `PySide6.QtPdf*`, `PySide6.Qt3D*`, `PySide6.QtQuick*`, `PySide6.QtQml` 등)은 `lrcman.spec`의 `excludes`로 제외한다. (`PySide6.QtMultimedia`는 오디오 재생에 필요하므로 유지한다.)
  - `openvino`는 DLL을 파일명으로 직접 불러와 PyInstaller가 찾지 못하므로 필요한 것만 `lrcman.spec`의 `OPENVINO_BINARIES`에 적는다. GPU/NPU 플러그인 등 나머지는 약 200 MB이므로 넣지 않는다.
  - 새 패키지나 리소스를 추가한 뒤에는 단일 실행 파일 빌드 및 `--smoke-test` 실행으로 누락된 모듈이나 리소스 경로 오류가 없는지 검증한다. `--smoke-test`는 등록된 모든 단어 싱크 엔진의 `check_runtime()`도 실행하며, 실패하면 종료 코드 1을 반환한다.
  - 서드파티 코드를 옮겨 오거나 새 라이브러리·모델을 쓰면 `THIRD_PARTY_NOTICES.md`(실행 파일에도 포함됨)를 갱신한다.

### 버전 변경 절차

버전 형식은 `MAJOR.MINOR.PATCH`이며, `__version__`에는 `v`를 붙이지 않고 Git 태그에만 붙인다 (`0.2.0` / `v0.2.0`).

**직접 수정하는 곳은 한 군데뿐이다**: `src/lrcman/__init__.py`의 `__version__`

**자동 연동되는 곳 (직접 수정하지 않는다)**:

| 대상 | 연동 위치 |
| :--- | :--- |
| 패키지 메타데이터 | `pyproject.toml` (`version = {attr = "lrcman.__version__"}`) |
| 앱 버전 / 표시 이름 | `src/lrcman/__main__.py` |
| 메인 창 제목 | `src/lrcman/ui/main_window.py` (`app.title`) |
| LRCLIB User-Agent | `src/lrcman/services/providers/lrclib.py` |
| 실행 파일명 | `lrcman.spec` (`LRCMAN_VERSION` 환경변수가 있으면 그 값이 우선하므로 평소에는 설정하지 않는다) |
| CI 산출물명 | `.github/workflows/release.yml` |
| 창 제목 테스트 | `tests/ui/test_main_window.py` |

새 코드에서 앱 버전이 필요하면 숫자를 적지 말고 `from lrcman import __version__`을 사용하며, 연동 위치가 늘어나면 위 표도 갱신한다.

**순서**:

1. `__version__`을 새 버전으로 수정한다.
2. 이전 버전 번호가 남아 있지 않은지 확인한다: `git grep -nF "<이전 버전>"`. 앱 버전을 하드코딩한 곳이 나오면 숫자만 바꾸지 말고 `__version__`을 참조하도록 고친다 (의존성 버전이 우연히 일치한 경우는 제외).
3. 로컬 `.venv`의 패키지 메타데이터를 갱신한다 (editable 설치는 자동 갱신되지 않음): `.venv\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e .`
4. 전체 테스트를 실행한다.
5. 리소스·의존성·동적 임포트가 바뀌었다면 `scripts\build.ps1`로 빌드하고 `dist\LrcMan-v<version>.exe --smoke-test`를 확인한다.
6. 커밋한다. 제목은 `Release v<version>: <요약>`, 본문은 이전 버전 이후의 changelog를 영문 `Added` / `Changed` / `Fixed`로 정리한다.
   - CI가 태그된 커밋의 changelog를 `scripts/release_notes.py`로 추출해 GitHub Release 본문에 넣는다. `Added:`처럼 콜론으로 끝나는 제목 줄, `- `로 시작하는 항목, 2칸 들여쓴 이어지는 줄 형식을 지킨다.
   - 결과 미리 보기: `.venv\Scripts\python.exe scripts\release_notes.py build\release-notes.md`
7. `main`에 푸시한다.
8. 배포할 때만 주석 태그를 만들어 푸시한다: `git tag -a v<version> -m "Release v<version>"` → `git push origin v<version>`. 태그를 푸시하면 GitHub Release가 공개되므로 사용자가 배포를 요청한 경우에만 수행한다.
   - CI는 태그와 `__version__`의 일치 여부를 검사하지 않으므로, 태그를 만들기 전에 두 값이 같고 태그 대상이 릴리즈 커밋인지 확인한다.
9. Actions 실행이 성공했는지, GitHub Release에 `LrcMan-v<version>.exe`와 `.sha256`이 올라가고 본문에 changelog가 표시되는지 확인한다.

---

## 5. 아키텍처 및 기술 스택

### 확정 항목

- [x] **GUI 프레임워크**: **PySide6** (`PySide6 6.12.1`, Qt 6 + `QtMultimedia`)
  - `QMediaPlayer`는 실제 `play()` 호출 시점에만 지연 초기화(lazy init)하여 테스트 환경 안정성과 Windows 파일 잠금(`WinError 32`)을 방지한다.
  - 오디오 태그 저장 전, 창 전환(탐색 창/편집 창 열기) 전, 앱 종료 시 반드시 `release_media()`를 호출해 OS 파일 핸들을 해제한다.
  - `QDialog` 하위 창(`LyricsSearchDialog`, `LyricsEditorDialog`)과 내부 `LyricsPlayerWidget`의 `QPushButton`은 `setAutoDefault(False)` / `setDefault(False)`를 유지하여, `QLineEdit`에서 Enter 입력 시 의도치 않은 첫 번째 버튼(`초기화`, `실행 취소` 등)이 클릭되지 않도록 한다.
  - `MainWindow.closeEvent()`는 `confirm_on_close=True`이고 `self.isVisible()`일 때 종료 확인 대화상자를 표시한다 (`--smoke-test`에서는 `confirm_on_close=False` 전달; `pytest-qt` 테스트에서 `window.show()`를 호출할 경우 `QMessageBox.question`을 모킹하거나 `confirm_on_close=False`를 지정해야 종료 시 멈추지 않는다).
  - `LyricsEditorDialog`는 반영하지 않은 편집 내용이 있으면 닫기 전에 반영/버리기/취소를 묻는다 (`reject()`). 취소하면 창이 그대로 열려 있고 `close()`가 `False`를 반환한다. 앱 종료나 트랙 삭제처럼 `MainWindow`가 이미 확인을 받은 경우에는 다시 묻지 않도록 `discard_and_close()`로 닫는다. 테스트에서는 `tests/conftest.py`가 이 질문에 항상 "버리기"로 답한다.
  - `MainWindow`는 탐색 창·편집 창·디버그 로그 창이 닫히면 `finished` 핸들러에서 삭제하여 메모리에 쌓이지 않게 한다. 탐색 도중에 닫은 탐색 창은 결과를 트랙에 기록한 뒤 삭제한다 (`delete_when_idle()`).
  - 행 단위로 선택하는 표는 `RowTable`(`row_table.py`)을 사용한다. 앱은 현재 행(`currentRow()`)에 동작하지만 사용자에게는 선택된 행만 보이므로, `RowTable`이 현재 행을 항상 선택된 행 중 하나로 유지한다. 현재 행의 내용을 표시하는 처리는 `itemSelectionChanged`가 아니라 `current_row_changed`에 연결한다 (마우스로 끌어 선택하는 동안에는 `itemSelectionChanged`가 현재 행이 갱신되기 전에 발생한다).
  - Windows 한국어 IME 환경에서는 버튼 클릭 전 `clearFocus()`로 조합 중인 텍스트를 확정한 뒤 입력값을 읽는다.
  - 악센트 색상(`accent_color`: `auto` / 프리셋 ID / `#rrggbb`)은 `styles.py`의 `get_theme_palette()`가 가독성 대비를 보정해 파생한다. `auto`는 OS 악센트 색상을 사용하고 없으면 파란색으로 fallback한다. 강조 색이 필요한 UI는 색을 하드코딩하지 않고 팔레트 토큰을 사용한다.
- [x] **테스트 프레임워크**: **pytest + pytest-qt** (`pytest 9.2.0`, `pytest-qt 4.5.0`; `pyproject.toml`에 `pythonpath = ["src"]`, `qt_api = "pyside6"` 설정)
  - 테스트 실행 (Windows PowerShell): `$env:QT_QPA_PLATFORM='offscreen'; .venv\Scripts\python.exe -m pytest -v`
- [x] **가사 탐색 소스 및 프로바이더 아키텍처**: 확장 가능한 `LyricsProvider` 플러그인 구조
  - **1차 기본 프로바이더 (계정/API 키 불필요)**:
    1. **LRCLIB** (`lrclib`): API v2 단어 단위 싱크(`lyricsfile` YAML) + 줄 단위(`LRC`) + 일반 텍스트
    2. **AMLL TTML DB** (`amll_ttml`): 오픈소스 GitHub DB 기반 음절/단어 단위 싱크(`TTML`, 번역/발음 포함)
    3. **NetEase Cloud Music** (`netease`): 단어 단위 싱크(`YRC`) + 줄 단위(`LRC`) + 번역(`tlyric`)/발음(`romalrc`)
    4. **QQ Music** (`qqmusic`): `DoSearchForQQMusicDesktop`은 로그인/쿠키 없이 빈 응답을 반환하는 경우가 많아 `smartbox_new.fcg` fallback을 반드시 유지한다. QRC 복호화는 표준 DES가 아닌 Tencent 변형 3DES+zlib(`qrc_crypto.py`)을 사용한다.
    5. **Musixmatch** (`musixmatch`): `apic-desktop.musixmatch.com`은 디코이 트랙(`NOKIA`)을 반환하므로 반드시 `apic-appmobile.musixmatch.com` (`mac-ios-v2.0`, `macro.subtitles.get`) 및 디코이/레이트 리밋 격리 처리를 유지한다.
  - **통합 탐색 및 스마트 Fallback (`lyrics_search.py`)**:
    - 기본 모드(`auto`)는 `WORD -> LINE -> PLAIN` 순으로 병렬 탐색한다.
    - 상위 싱크 단계에서 쿼리와 강하게 일치하는 후보(`candidate_match_tier >= 2`, `is_strong_match`)가 있을 때만 조기 종료하며, 느슨한 후보만 나온 경우에는 이를 보존한 채 하위 싱크 단계까지 계속 탐색한다.
    - `ProviderRegistry`에 새 `LyricsProvider` 구현체를 등록하고 번역 키(`provider.<id>`)만 추가하면 UI/검색 오케스트레이터 수정 없이 신규 소스를 확장할 수 있다.
- [x] **오디오 메타데이터 라이브러리 및 지원 포맷**: **`mutagen`** (`mutagen 1.48.1`)
  - **지원 포맷 (5종)**: `MP3` (`.mp3`), `FLAC` (`.flac`), `M4A` (`.m4a`), `OGG Vorbis` (`.ogg`), `Opus` (`.opus`)
  - 태그 누락 시 파일명(`Artist - Title`) fallback 파싱 지원, 기존 임베디드(MP3 `USLT`/`SYLT`, Vorbis `LYRICS`/`UNSYNCEDLYRICS`, MP4 `\xa9lyr`) 및 사이드카(`.ttml`/`.elrc`/`.lrc`) 자동 감지.
- [x] **가사 변환, 편집 및 적용 (`lyrics_parsers.py`, `lyrics_editor.py`, `lyrics_apply.py`)**:
  - 모든 소스 포맷을 공통 `LyricsDocument` 모델로 정규화한 뒤 `TTML` / `ELRC` / `LRC` / 일반 텍스트로 자동 변환한다.
  - **TTML 원본 보존 및 직렬화 정책**:
    - AMLL DB, 로컬 `.ttml` 파일, 또는 편집기 소스 텍스트에서 불러온 TTML(`raw_format == "ttml"`)은 `raw_content`를 원본 그대로 유지한다.
    - 비-TTML 포맷에서 변환하거나 시각적 편집으로 새로 직렬화할 때는 플레이어 호환성을 위해 `<p>` 내부 `<span>`을 줄바꿈 없이 한 줄로 생성한다.
    - 편집 창의 `소스 텍스트 편집 (고급)` 탭(`TTML` 선택 시 표시)에서 `compact_ttml_p_spans()`를 통해 기존/붙여넣은 TTML의 `<p>` 내부 `<span>` 줄바꿈을 일괄 제거할 수 있다.
  - **적용 방식** (사이드카 저장 및/또는 태그 임베딩 선택 가능, 기존 대상 존재 시 덮어쓰기 확인 경고):
    - **사이드카 파일 (UTF-8)**: `.ttml`, `.elrc`, `.lrc` (`auto`는 `WORD` → `.elrc`, 그 외 `.lrc`)
    - **오디오 태그 임베딩 (`mutagen`)**: `MP3`(`USLT` + `SYLT`), `FLAC`/`OGG`/`Opus`(`LYRICS`), `M4A`(`\xa9lyr`)
- [x] **줄/단어 싱크 자동 맞춤 (`services/alignment/`, `word_sync_dialog.py`)**: 가사를 이미 알고 있으므로 음성 인식이 아니라 강제 정렬(forced alignment)로 줄과 단어의 시간을 찾는다.
  - **현재 범위**: 편집 창에서 일반 텍스트 가사를 줄 단위나 단어 단위로, 줄 단위 가사를 단어 단위로 변환한다. 줄 싱크와 단어 싱크는 같은 서비스와 창을 쓰고 `level`(`SyncLevel.LINE`/`WORD`)로 구분한다. 한국어/일본어/영어와 CPU 추론만 지원하며, 일괄 처리와 내장 GPU는 아직 지원하지 않는다.
  - **교체 가능한 엔진**: `AlignmentEngine`을 구현해 `create_default_engine_registry()`에 등록하고 번역 키(`display_name_key`)를 추가하면 다운로드, 편집 창, 설정은 수정 없이 동작한다. 먼저 등록한 엔진이 기본값이며, 사용자의 선택은 `settings.json`의 `word_sync_engine`에 저장한다. CTC 계열 모델은 `CtcModel`을 상속해 `score()`와 `tokens()`만 구현하면 된다.
  - **기본 엔진 VocaLRC (`vocalrc`)**: Whisper large-v3-turbo 인코더(OpenVINO int8) + VocaLRC align v1 헤드(`numpy`로 계산). PyTorch/ONNX Runtime은 사용하지 않는다.
  - **모델 파일은 실행 파일에 넣지 않는다**: 처음 사용할 때 원본 저장소에서 내려받아 `%APPDATA%\lrcman\models\<engine_id>\`에 저장한다(`model_store.py`: 이어받기, SHA-256 검증, 삭제). URL은 브랜치가 아닌 커밋에 고정하고 크기와 체크섬을 함께 적는다.
  - **일본어 (`japanese.py`)**: 띄어쓰기가 없고 한자의 읽는 법이 표기에 드러나지 않으므로 `sudachipy`로 단어를 나누고 읽는 법을 찾는다. 조동사·접미사·접속조사는 앞 단어에 붙여 한 단어로 본다. 사전(SudachiDict small, 42 MB, 압축 해제 시 115 MB)은 실행 파일에 넣지 않고 모델 파일의 하나로 내려받는다(`ModelFile.archive_member`: zip에서 필요한 파일만 꺼내 저장). 가나가 하나도 없는 가사의 한자는 중국어로 보고 읽지 않는다.
  - **단어 나누기**: 단어 경계는 `AlignmentModel.split()`이 정한다(기본은 공백 기준). 나눈 단어를 이으면 원래 줄과 같아야 한다.
  - **지연 로딩**: `numpy`, `openvino`, `sudachipy`는 정렬을 실행할 때만 임포트한다. 앱 시작 경로(`base`, `registry`, `vocalrc`, `phonemes`, `japanese`, `model_store`, `word_sync`)에서 임포트하지 않는다(테스트로 확인).
  - **OpenVINO 사용 통계 차단**: `import openvino`만 해도 Google Analytics로 사용 정보가 전송되므로 반드시 `openvino_runtime.create_core()`를 통해 사용하고, 스크립트에서 직접 임포트할 때는 먼저 `OPENVINO_TELEMETRY_OPTOUT=1`을 설정한다.
  - **줄 시간 처리**: 줄 시간이 있으면 느슨한 힌트로만 쓴다(구간을 벗어날 때의 감점에 상한을 둠). 다른 버전의 음원처럼 가사가 밀려 있으면 주변 줄의 중앙값으로 어긋난 정도를 추정해 다시 정렬한다.
  - **줄 안의 쉼 (`ctc.py`)**: 한 줄의 단어가 멀리 흩어지지 않도록 쉼이 길수록 감점한다. 다만 첫 단어를 부르고 몇 초 쉬는 노래가 있으므로 단어 사이의 쉼은 8초까지 감점에 상한을 둔다. "ㄱ"과 "ㅏ"처럼 끊어 부를 수 없는 소리 사이는 더 크게 감점한다(모델이 `can_pause()`로 알려 준다).
  - **반복되는 줄 (`ctc.py`)**: 같은 가사는 대개 같은 리듬으로 부르므로, 같은 줄끼리 단어 간격이 다르면 모든 줄에 가장 잘 맞는 리듬을 나머지 줄도 따르게 한다. 음성이 뚜렷이 다른 줄은 그대로 둔다.
  - **신뢰도 기준**: 모델별 `unsung_below`보다 안 맞는 줄(작사/작곡 표기, 번역 등)은 노래에 없는 줄로 보고 정렬에서 뺀다. 그대로 끼워 넣으면 주변 줄의 시간이 밀리기 때문이다. `doubtful_below`보다 낮은 줄은 편집 창에서 색과 안내로 표시한다. 잘 맞는 줄이 전체의 10%도 안 되면 다른 곡의 가사로 보고 오류로 끝낸다.
  - **노래에서 찾지 못한 줄**: 시각이 있으면 그대로 두고, 없으면 앞뒤 줄을 기준으로 어림잡은 시작 시각을 넣고 편집 창에 표시한다(시각이 없는 줄은 LRC/ELRC로 저장할 때 빠지기 때문이다). `[Chorus]` 같은 구간 표시, 빈 줄, 모델이 읽지 못하는 줄에는 시각을 넣지 않는다.
  - **테스트**: 모델과 네트워크 없이 `tests/alignment_fakes.py`의 가짜 엔진으로 실행한다.
- [x] **디버그 로깅 (`logging_config.py`, `log_dialog.py`)**:
  - GUI `디버그` 메뉴(`디버그 로깅 사용` 토글, `디버그 로그 보기...`, `로그 폴더 열기...`) 및 CLI(`--debug`, `--log-file`) 모두 지원.
  - UTF-8 롤링 파일(`lrcman.log`, 2MB x 3 백업) + 콘솔 stderr(연결 시) 기록, 설정 파일(`debug_logging`)에 상태 영속 저장.
- [x] **프로젝트 디렉토리 구조**: **`src/` 레이아웃**

```text
lrcman/
├── .github/
│   └── workflows/
│       └── release.yml             # 태그 푸시 시 테스트·PyInstaller 빌드·GitHub Release 자동화
├── AGENTS.md
├── README.md                       # 영문 프로젝트 소개, 실행·테스트·빌드 가이드
├── THIRD_PARTY_NOTICES.md          # 줄/단어 싱크 자동 맞춤에 쓰인 서드파티 코드·라이브러리·모델의 라이선스
├── pyproject.toml                  # 패키지 메타데이터(editable, dynamic version) 및 pytest/pytest-qt 설정
├── requirements.txt                # 런타임 의존성
├── requirements-dev.txt            # 개발·테스트·빌드 의존성
├── lrcman.spec                     # PyInstaller 단일 실행 파일(LrcMan-v<version>.exe) 빌드 스펙
├── scripts/
│   ├── build.ps1                   # PyInstaller 빌드 자동화 스크립트
│   ├── generate_icon.py            # 멀티 해상도 LrcMan 아이콘(.ico/.png) 생성 스크립트
│   └── release_notes.py            # 릴리즈 커밋 메시지의 changelog를 GitHub Release 본문으로 변환
├── src/
│   └── lrcman/
│       ├── __init__.py
│       ├── __main__.py             # 앱 진입점 (CLI 인자, 로깅, 앱 이름/아이콘 설정)
│       ├── core/
│       │   ├── logging_config.py   # 중앙 디버그 로깅 설정 및 롤링 파일 관리
│       │   ├── models.py           # 도메인 모델 (TrackQuery, AudioTrack, LyricsDocument 등)
│       │   ├── paths.py            # 개발/PyInstaller(_MEIPASS) 공용 리소스 경로 해석
│       │   └── settings.py         # 사용자 영속 설정 (settings.json)
│       ├── i18n/
│       │   └── translator.py       # 시스템 locale 감지, 번역 로더, en fallback
│       ├── services/
│       │   ├── audio_metadata.py   # 5종 오디오 메타데이터 추출 및 디렉토리 스캔
│       │   ├── lyrics_apply.py     # TTML/ELRC/LRC 직렬화, 사이드카 저장, 태그 임베딩
│       │   ├── lyrics_editor.py    # 문서 편집 연산(오프셋, 단어 분할, 번역/발음 삭제, round-trip)
│       │   ├── lyrics_parsers.py   # LRC/ELRC/YAML/TTML/YRC/QRC/RichSync/Plain 파서
│       │   ├── lyrics_search.py    # 다중 프로바이더 병렬 탐색 및 스마트 단계적 fallback
│       │   ├── alignment/          # 줄/단어 싱크 자동 맞춤
│       │   │   ├── base.py         # AlignmentEngine/AlignmentModel 인터페이스, 진행·취소, 예외
│       │   │   ├── registry.py     # 엔진 레지스트리 (첫 번째 엔진이 기본값)
│       │   │   ├── word_sync.py    # 문서 단위 정렬 서비스 (밀린 줄 시간 보정, 신뢰도 판정, 못 찾은 줄의 시각 어림)
│       │   │   ├── model_store.py  # 모델 다운로드(이어받기, SHA-256 검증)·삭제
│       │   │   ├── audio.py        # Qt 오디오 디코딩 및 16 kHz 모노 리샘플링
│       │   │   ├── ctc.py          # CTC 강제 정렬 (Viterbi), 반복되는 줄의 리듬 맞춤
│       │   │   ├── phonemes.py     # 한국어/영어 발음 변환
│       │   │   ├── japanese.py     # 일본어 단어 나누기 및 발음 변환 (Sudachi)
│       │   │   ├── openvino_runtime.py  # 사용 통계를 끈 OpenVINO 접근 및 동작 확인
│       │   │   ├── vocalrc.py      # VocaLRC 엔진 선언 (다운로드 파일 목록)
│       │   │   └── vocalrc_model.py     # VocaLRC 추론 (인코더 + numpy CTC 헤드)
│       │   └── providers/
│       │       ├── base.py         # LyricsProvider 추상 인터페이스 및 예외 계층
│       │       ├── registry.py     # 동적 프로바이더 레지스트리
│       │       ├── factory.py      # 기본 5개 프로바이더 등록 팩토리
│       │       ├── lrclib.py       # LRCLIB 프로바이더
│       │       ├── amll_ttml.py    # AMLL TTML DB 프로바이더
│       │       ├── netease.py      # NetEase Cloud Music 프로바이더
│       │       ├── qqmusic.py      # QQ Music 프로바이더
│       │       ├── qrc_crypto.py   # QQ Music QRC 3DES+zlib 복호화기
│       │       └── musixmatch.py   # Musixmatch 모바일 매크로 API 프로바이더
│       ├── ui/
│       │   ├── main_window.py      # Minimal Workspace 메인 윈도우 (좌측 아이콘 레일, 2패널, 테마 전환)
│       │   ├── search_dialog.py    # 별도 가사 탐색 창 (구조화/자유 쿼리 + 재생 미리보기)
│       │   ├── editor_dialog.py    # 별도 가사 편집 창 (시각적 편집 + 고급 소스 텍스트 편집)
│       │   ├── word_sync_dialog.py # 줄/단어 싱크 자동 맞춤 창 (대상 줄·모델 선택, 진행 표시)
│       │   ├── lyrics_preview.py   # 플레이어 스타일 싱크 렌더러(SyncedLyricsView, LyricsPlayerWidget)
│       │   ├── row_table.py        # 현재 행을 항상 선택된 행 중 하나로 유지하는 표 위젯
│       │   ├── log_dialog.py       # 모델리스 디버그 로그 뷰어 창
│       │   ├── icons.py            # HiDPI QPainter 모노크롬 벡터 아이콘 생성기
│       │   ├── workers.py          # Qt 스레드풀 비동기 워커 (Search/Batch/Fetch/WordSync)
│       │   └── styles.py           # 라이트/다크/자동 Minimal Workspace 테마 토큰 및 동적 QSS 생성기
│       └── resources/
│           ├── locales/            # en.json, ko.json
│           └── icons/              # lrcman.ico, lrcman.png
└── tests/
    ├── conftest.py
    ├── alignment_fakes.py          # 모델 없이 동작하는 테스트용 정렬 엔진
    ├── unit/                       # alignment_models, audio_metadata, i18n, logging, lyrics_apply/editor/parsers/search, model_store, providers, release_notes, settings, styles, word_sync
    └── ui/                         # test_main_window.py, test_editor_dialog.py, test_row_table.py, test_word_sync_dialog.py (pytest-qt)
```

---

## 6. 코드 작성 규칙

- **주석 언어**: 소스 코드의 모든 주석(인라인 주석, docstring 포함)은 **영문(English)**으로 작성한다.
- **이모지 금지**: 소스 코드(주석, 문자열, 로그 포함) 및 UI 텍스트에 **이모지(emoji)를 사용하지 않는다**.

---

## 7. 에이전트 작업 체크리스트

작업 시 아래 사항을 지속적으로 준수한다.

1. 모든 Python 명령어·테스트·빌드는 `.venv` 인터프리터로 실행한다.
2. 패키지 의존성 변경 시 역할에 맞게 `requirements.txt` 또는 `requirements-dev.txt`를 즉시 반영한다.
3. UI 문자열 추가/변경 시 하드코딩을 피하고 `en` 및 `ko` 번역 리소스를 동시에 업데이트한다.
4. 코드 주석은 영문으로 작성하고, 코드·주석·UI 텍스트에 이모지를 사용하지 않는다.
5. 정적 리소스나 동적 임포트가 추가되면 PyInstaller 단일 실행 파일(`dist/LrcMan-v<version>.exe`) 빌드 및 `--smoke-test` 호환성을 함께 고려한다.
6. 버전을 올릴 때는 4장의 **버전 변경 절차**를 순서대로 따른다.
7. 주요 기술 스택, 동작 정책, 디렉토리 구조가 변경되면 이 `AGENTS.md` 문서와 `README.md`를 최신 상태로 유지한다.
