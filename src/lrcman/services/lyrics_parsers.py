"""Parsers normalizing multi-provider lyrics formats into LyricsDocument."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from typing import Any

import yaml

from lrcman.core.models import (
    LyricsDocument,
    LyricsLine,
    LyricsWord,
    SyncLevel,
)

_LRC_TIME_TAG_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_ELRC_WORD_TAG_RE = re.compile(r"<(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?>")
_LRC_META_TAG_RE = re.compile(r"^\[[a-zA-Z]+:.*\]$")

_YRC_LINE_RE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_YRC_WORD_RE = re.compile(r"\((\d+),(\d+)(?:,\d+)?\)([^(]*)")

_QRC_LINE_RE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_QRC_WORD_RE = re.compile(r"(.*?)\((\d+),(\d+)\)")

_TTML_TIME_RE = re.compile(
    r"^(?:(?P<h>\d+):)?(?:(?P<m>\d+):)?(?P<s>\d+)(?:\.(?P<frac>\d+))?$"
)


def _fraction_to_ms(frac: str | None) -> int:
    """Convert a 1-3 digit decimal fraction of a second into milliseconds."""
    if not frac:
        return 0
    if len(frac) == 1:
        return int(frac) * 100
    if len(frac) == 2:
        return int(frac) * 10
    return int(frac[:3])


def parse_timestamp_ms(value: str | None) -> int | None:
    """Parse LRC or TTML timestamp strings into integer milliseconds."""
    if not value:
        return None
    text = value.strip()
    if text.endswith("ms"):
        try:
            return int(round(float(text[:-2])))
        except ValueError:
            return None
    if text.endswith("s"):
        try:
            return int(round(float(text[:-1]) * 1000))
        except ValueError:
            return None

    match = _TTML_TIME_RE.match(text)
    if not match:
        return None

    hours = int(match.group("h")) if match.group("h") is not None else 0
    minutes = int(match.group("m")) if match.group("m") is not None else 0
    # When only one colon is present (MM:SS.fff), regex captures MM in group 'h'.
    if match.group("h") is not None and match.group("m") is None:
        minutes = hours
        hours = 0
    seconds = int(match.group("s"))
    millis = _fraction_to_ms(match.group("frac"))
    return ((hours * 3600) + (minutes * 60) + seconds) * 1000 + millis


def _lrc_match_to_ms(minutes: str, seconds: str, frac: str | None) -> int:
    """Convert matched LRC timestamp groups into integer milliseconds."""
    return (int(minutes) * 60 + int(seconds)) * 1000 + _fraction_to_ms(frac)


def parse_plain(
    text: str,
    *,
    source_provider: str = "",
    raw_format: str = "plain",
) -> LyricsDocument:
    """Parse unsynchronized plain text lyrics into a LyricsDocument."""
    cleaned = text.strip()
    if not cleaned:
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=source_provider,
            raw_format=raw_format,
        )
    lines = tuple(LyricsLine(text=line) for line in cleaned.splitlines())
    return LyricsDocument(
        sync_level=SyncLevel.PLAIN,
        lines=lines,
        plain_text=cleaned,
        raw_content=text,
        raw_format=raw_format,
        source_provider=source_provider,
    )


def _parse_elrc_words(body: str) -> tuple[str, tuple[LyricsWord, ...]]:
    """Extract Enhanced LRC <mm:ss.xx> word tokens from a line body."""
    matches = list(_ELRC_WORD_TAG_RE.finditer(body))
    if not matches:
        return body.strip(), ()

    words: list[LyricsWord] = []
    for idx, match in enumerate(matches):
        start_ms = _lrc_match_to_ms(match.group(1), match.group(2), match.group(3))
        text_start = match.end()
        text_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        segment = body[text_start:text_end]
        next_start = (
            _lrc_match_to_ms(
                matches[idx + 1].group(1),
                matches[idx + 1].group(2),
                matches[idx + 1].group(3),
            )
            if idx + 1 < len(matches)
            else None
        )
        if segment:
            words.append(
                LyricsWord(start_ms=start_ms, end_ms=next_start, text=segment)
            )

    if not words:
        return body.strip(), ()

    full_text = "".join(w.text for w in words).strip()
    return full_text, tuple(words)


def parse_lrc(
    text: str,
    *,
    source_provider: str = "",
    translation_lrc: str = "",
    romanization_lrc: str = "",
) -> LyricsDocument:
    """Parse standard LRC or Enhanced LRC (ELRC) into a LyricsDocument."""
    if not text or not text.strip():
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=source_provider,
            raw_format="lrc",
        )

    trans_map = _extract_lrc_time_map(translation_lrc) if translation_lrc else {}
    roma_map = _extract_lrc_time_map(romanization_lrc) if romanization_lrc else {}

    timed_entries: list[tuple[int, str, tuple[LyricsWord, ...]]] = []
    any_word_sync = False

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        tags = list(_LRC_TIME_TAG_RE.finditer(stripped))
        if not tags:
            continue
        # Ensure all timestamp tags are leading tags before line body.
        last_tag_end = tags[-1].end()
        body = stripped[last_tag_end:].lstrip()
        plain_body, words = _parse_elrc_words(body)
        if words:
            any_word_sync = True
        for tag in tags:
            start_ms = _lrc_match_to_ms(tag.group(1), tag.group(2), tag.group(3))
            timed_entries.append((start_ms, plain_body, words))

    if not timed_entries:
        # Strip metadata header lines like [ar:Artist] before plain fallback.
        plain_lines = [
            line.strip()
            for line in text.splitlines()
            if line.strip() and not _LRC_META_TAG_RE.match(line.strip())
        ]
        return parse_plain(
            "\n".join(plain_lines),
            source_provider=source_provider,
            raw_format="plain",
        )

    timed_entries.sort(key=lambda item: item[0])
    lines: list[LyricsLine] = []
    for idx, (start_ms, line_text, words) in enumerate(timed_entries):
        end_ms = timed_entries[idx + 1][0] if idx + 1 < len(timed_entries) else None
        lines.append(
            LyricsLine(
                text=line_text,
                start_ms=start_ms,
                end_ms=end_ms,
                words=words,
                translation=_nearest_timestamp_text(trans_map, start_ms),
                romanization=_nearest_timestamp_text(roma_map, start_ms),
            )
        )

    plain_text = "\n".join(line.text for line in lines if line.text)
    sync_level = SyncLevel.WORD if any_word_sync else SyncLevel.LINE
    return LyricsDocument(
        sync_level=sync_level,
        lines=tuple(lines),
        plain_text=plain_text,
        raw_content=text,
        raw_format="elrc" if any_word_sync else "lrc",
        source_provider=source_provider,
    )


def _extract_lrc_time_map(lrc_text: str) -> dict[int, str]:
    """Build a mapping from line start_ms to text for auxiliary LRC tracks."""
    result: dict[int, str] = {}
    for raw_line in lrc_text.splitlines():
        stripped = raw_line.strip()
        tags = list(_LRC_TIME_TAG_RE.finditer(stripped))
        if not tags:
            continue
        body = stripped[tags[-1].end() :].strip()
        if not body:
            continue
        for tag in tags:
            ms = _lrc_match_to_ms(tag.group(1), tag.group(2), tag.group(3))
            result[ms] = body
    return result


def _nearest_timestamp_text(
    time_map: dict[int, str],
    target_ms: int,
    *,
    tolerance_ms: int = 250,
) -> str | None:
    """Find auxiliary text whose timestamp matches target_ms within tolerance."""
    if not time_map:
        return None
    if target_ms in time_map:
        return time_map[target_ms]
    best_ms: int | None = None
    best_diff = tolerance_ms + 1
    for ts in time_map:
        diff = abs(ts - target_ms)
        if diff < best_diff:
            best_diff = diff
            best_ms = ts
    return time_map[best_ms] if best_ms is not None else None


def parse_lyricsfile_yaml(
    yaml_text: str,
    *,
    source_provider: str = "lrclib",
) -> LyricsDocument:
    """Parse an LRCLIB v2 YAML lyricsfile into a LyricsDocument."""
    if not yaml_text or not yaml_text.strip():
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=source_provider,
            raw_format="lyricsfile",
        )

    data = yaml.safe_load(yaml_text)
    if not isinstance(data, dict):
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=source_provider,
            raw_format="lyricsfile",
        )

    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    language = metadata.get("language")
    raw_lines = data.get("lines")

    parsed_lines: list[LyricsLine] = []
    any_word_sync = False
    any_line_sync = False

    if isinstance(raw_lines, list):
        for entry in raw_lines:
            if not isinstance(entry, dict):
                continue
            line_text = str(entry.get("text", ""))
            start_ms = _to_optional_int(entry.get("start_ms"))
            end_ms = _to_optional_int(entry.get("end_ms"))
            if start_ms is not None:
                any_line_sync = True

            raw_words = entry.get("words")
            words: list[LyricsWord] = []
            if isinstance(raw_words, list):
                for w in raw_words:
                    if not isinstance(w, dict):
                        continue
                    w_start = _to_optional_int(w.get("start_ms"))
                    w_text = str(w.get("text", ""))
                    if w_start is None or not w_text:
                        continue
                    w_end = _to_optional_int(w.get("end_ms"))
                    words.append(
                        LyricsWord(start_ms=w_start, end_ms=w_end, text=w_text)
                    )
            if words:
                any_word_sync = True
                # Fill missing word end_ms from subsequent word or line end_ms.
                filled_words: list[LyricsWord] = []
                for idx, word in enumerate(words):
                    inferred_end = word.end_ms
                    if inferred_end is None:
                        if idx + 1 < len(words):
                            inferred_end = words[idx + 1].start_ms
                        else:
                            inferred_end = end_ms
                    filled_words.append(
                        LyricsWord(
                            start_ms=word.start_ms,
                            end_ms=inferred_end,
                            text=word.text,
                        )
                    )
                words = filled_words

            parsed_lines.append(
                LyricsLine(
                    text=line_text,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    words=tuple(words),
                )
            )

    plain_field = str(data.get("plain") or "").strip()
    if parsed_lines:
        plain_text = plain_field or "\n".join(
            line.text for line in parsed_lines if line.text
        )
        if any_word_sync:
            sync_level = SyncLevel.WORD
        elif any_line_sync:
            sync_level = SyncLevel.LINE
        else:
            sync_level = SyncLevel.PLAIN
        return LyricsDocument(
            sync_level=sync_level,
            lines=tuple(parsed_lines),
            plain_text=plain_text,
            raw_content=yaml_text,
            raw_format="lyricsfile",
            source_provider=source_provider,
            language=str(language) if language else None,
        )

    if plain_field:
        doc = parse_plain(
            plain_field,
            source_provider=source_provider,
            raw_format="lyricsfile",
        )
        return LyricsDocument(
            sync_level=doc.sync_level,
            lines=doc.lines,
            plain_text=doc.plain_text,
            raw_content=yaml_text,
            raw_format="lyricsfile",
            source_provider=source_provider,
            language=str(language) if language else None,
        )

    return LyricsDocument(
        sync_level=SyncLevel.NONE,
        raw_content=yaml_text,
        raw_format="lyricsfile",
        source_provider=source_provider,
    )


def _local_tag(tag: str) -> str:
    """Strip XML namespace prefix from an ElementTree tag name."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _get_role_attr(elem: ET.Element) -> str:
    """Read ttm:role attribute regardless of namespace URI."""
    for key, val in elem.attrib.items():
        if _local_tag(key) == "role":
            return val
    return ""


def parse_ttml(
    xml_text: str,
    *,
    source_provider: str = "amll_ttml",
) -> LyricsDocument:
    """Parse W3C / Apple Music / AMLL TTML XML into a LyricsDocument."""
    if not xml_text or not xml_text.strip():
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=source_provider,
            raw_format="ttml",
        )

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            raw_content=xml_text,
            raw_format="ttml",
            source_provider=source_provider,
        )

    lines: list[LyricsLine] = []
    any_word_sync = False
    any_line_sync = False

    for elem in root.iter():
        if _local_tag(elem.tag) != "p":
            continue
        p_start = parse_timestamp_ms(elem.attrib.get("begin"))
        p_end = parse_timestamp_ms(elem.attrib.get("end"))
        if p_start is not None:
            any_line_sync = True

        words: list[LyricsWord] = []
        translations: list[str] = []
        romanizations: list[str] = []
        text_parts: list[str] = []

        if elem.text:
            text_parts.append(elem.text)

        for child in elem:
            if _local_tag(child.tag) != "span":
                continue
            role = _get_role_attr(child)
            child_text = "".join(child.itertext())
            if role == "x-translation":
                if child_text.strip():
                    translations.append(child_text.strip())
                continue
            if role == "x-roman":
                if child_text.strip():
                    romanizations.append(child_text.strip())
                continue

            tail = child.tail or ""
            span_start = parse_timestamp_ms(child.attrib.get("begin"))
            span_end = parse_timestamp_ms(child.attrib.get("end"))

            # Preserve inline inter-word spacing without capturing XML indentation newlines.
            inline_space = (
                " "
                if (tail and tail.strip() == "" and "\n" not in tail and "\r" not in tail)
                else ""
            )
            combined_word = child_text + inline_space
            if span_start is not None and combined_word:
                words.append(
                    LyricsWord(
                        start_ms=span_start,
                        end_ms=span_end,
                        text=combined_word,
                    )
                )
            text_parts.append(child_text)
            if inline_space:
                text_parts.append(inline_space)
            elif tail.strip():
                text_parts.append(tail)

        if words:
            any_word_sync = True
            line_text = "".join(text_parts).strip()
            if not line_text:
                line_text = "".join(w.text for w in words).strip()
            if p_start is None:
                p_start = words[0].start_ms
                any_line_sync = True
            if p_end is None:
                p_end = words[-1].end_ms
        else:
            line_text = "".join(text_parts).strip()

        if not line_text and not words:
            continue

        lines.append(
            LyricsLine(
                text=line_text,
                start_ms=p_start,
                end_ms=p_end,
                words=tuple(words),
                translation=" ".join(translations) if translations else None,
                romanization=" ".join(romanizations) if romanizations else None,
            )
        )

    if not lines:
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            raw_content=xml_text,
            raw_format="ttml",
            source_provider=source_provider,
        )

    if any_word_sync:
        sync_level = SyncLevel.WORD
    elif any_line_sync:
        sync_level = SyncLevel.LINE
    else:
        sync_level = SyncLevel.PLAIN

    plain_text = "\n".join(line.text for line in lines if line.text)
    return LyricsDocument(
        sync_level=sync_level,
        lines=tuple(lines),
        plain_text=plain_text,
        raw_content=xml_text,
        raw_format="ttml",
        source_provider=source_provider,
    )


def parse_yrc(
    yrc_text: str,
    *,
    translation_lrc: str = "",
    romanization_lrc: str = "",
    source_provider: str = "netease",
) -> LyricsDocument:
    """Parse NetEase YRC word-synced lyrics into a LyricsDocument."""
    if not yrc_text or not yrc_text.strip():
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=source_provider,
            raw_format="yrc",
        )

    trans_map = _extract_lrc_time_map(translation_lrc) if translation_lrc else {}
    roma_map = _extract_lrc_time_map(romanization_lrc) if romanization_lrc else {}

    lines: list[LyricsLine] = []
    any_word_sync = False

    for raw_line in yrc_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("{"):
            continue
        match = _YRC_LINE_RE.match(stripped)
        if not match:
            continue

        line_start = int(match.group(1))
        line_dur = int(match.group(2))
        line_end = line_start + line_dur
        body = match.group(3)

        words: list[LyricsWord] = []
        for w_start_s, w_dur_s, w_text in _YRC_WORD_RE.findall(body):
            if not w_text:
                continue
            w_start = int(w_start_s)
            w_dur = int(w_dur_s)
            words.append(
                LyricsWord(
                    start_ms=w_start,
                    end_ms=w_start + w_dur,
                    text=w_text,
                )
            )

        if words:
            any_word_sync = True
            line_text = "".join(w.text for w in words).strip()
        else:
            line_text = body.strip()

        if not line_text and not words:
            continue

        lines.append(
            LyricsLine(
                text=line_text,
                start_ms=line_start,
                end_ms=line_end,
                words=tuple(words),
                translation=_nearest_timestamp_text(trans_map, line_start),
                romanization=_nearest_timestamp_text(roma_map, line_start),
            )
        )

    if not lines:
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            raw_content=yrc_text,
            raw_format="yrc",
            source_provider=source_provider,
        )

    plain_text = "\n".join(line.text for line in lines if line.text)
    return LyricsDocument(
        sync_level=SyncLevel.WORD if any_word_sync else SyncLevel.LINE,
        lines=tuple(lines),
        plain_text=plain_text,
        raw_content=yrc_text,
        raw_format="yrc",
        source_provider=source_provider,
    )


def _extract_qrc_content(qrc_text: str) -> str:
    """Extract LyricContent attribute from QRC XML wrapper if present."""
    stripped = qrc_text.strip()
    if "<QrcInfos" in stripped or "LyricContent=" in stripped:
        # Match up to the closing attribute quote before the tag end to tolerate
        # unescaped double quotes that QQ Music frequently leaves inside lyrics.
        match = re.search(
            r'LyricContent="(.*)"\s*/?>', stripped, flags=re.DOTALL
        )
        if match:
            content = match.group(1)
            return (
                content.replace("&quot;", '"')
                .replace("&apos;", "'")
                .replace("&lt;", "<")
                .replace("&gt;", ">")
                .replace("&amp;", "&")
            )
    return stripped


def parse_qrc(
    qrc_text: str,
    *,
    translation_lrc: str = "",
    romanization_lrc: str = "",
    source_provider: str = "qqmusic",
) -> LyricsDocument:
    """Parse decrypted QQ Music QRC XML/text into a LyricsDocument."""
    if not qrc_text or not qrc_text.strip():
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=source_provider,
            raw_format="qrc",
        )

    content = _extract_qrc_content(qrc_text)
    trans_map = _extract_lrc_time_map(translation_lrc) if translation_lrc else {}
    roma_map = _extract_lrc_time_map(romanization_lrc) if romanization_lrc else {}

    lines: list[LyricsLine] = []
    any_word_sync = False

    for raw_line in content.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        match = _QRC_LINE_RE.match(stripped)
        if not match:
            continue
        line_start = int(match.group(1))
        line_dur = int(match.group(2))
        line_end = line_start + line_dur
        body = match.group(3)

        words: list[LyricsWord] = []
        for w_text, w_start_s, w_dur_s in _QRC_WORD_RE.findall(body):
            if not w_text:
                continue
            w_start = int(w_start_s)
            w_dur = int(w_dur_s)
            words.append(
                LyricsWord(
                    start_ms=w_start,
                    end_ms=w_start + w_dur,
                    text=w_text,
                )
            )

        if words:
            any_word_sync = True
            line_text = "".join(w.text for w in words).strip()
        else:
            line_text = body.strip()

        if not line_text and not words:
            continue

        lines.append(
            LyricsLine(
                text=line_text,
                start_ms=line_start,
                end_ms=line_end,
                words=tuple(words),
                translation=_nearest_timestamp_text(trans_map, line_start),
                romanization=_nearest_timestamp_text(roma_map, line_start),
            )
        )

    if lines:
        plain_text = "\n".join(line.text for line in lines if line.text)
        return LyricsDocument(
            sync_level=SyncLevel.WORD if any_word_sync else SyncLevel.LINE,
            lines=tuple(lines),
            plain_text=plain_text,
            raw_content=content,
            raw_format="qrc",
            source_provider=source_provider,
        )

    # Fall back to standard LRC parsing if QRC endpoint returned LRC content.
    return parse_lrc(
        content,
        source_provider=source_provider,
        translation_lrc=translation_lrc,
        romanization_lrc=romanization_lrc,
    )


def parse_richsync(
    richsync_body: str | list[dict[str, Any]],
    *,
    source_provider: str = "musixmatch",
) -> LyricsDocument:
    """Parse Musixmatch RichSync JSON into a word-synced LyricsDocument."""
    if isinstance(richsync_body, str):
        raw_text = richsync_body
        if not raw_text.strip():
            return LyricsDocument(
                sync_level=SyncLevel.NONE,
                source_provider=source_provider,
                raw_format="richsync",
            )
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError:
            return LyricsDocument(
                sync_level=SyncLevel.NONE,
                raw_content=raw_text,
                raw_format="richsync",
                source_provider=source_provider,
            )
    else:
        payload = richsync_body
        raw_text = json.dumps(payload, ensure_ascii=False)

    if not isinstance(payload, list):
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            raw_content=raw_text,
            raw_format="richsync",
            source_provider=source_provider,
        )

    lines: list[LyricsLine] = []
    any_word_sync = False

    for entry in payload:
        if not isinstance(entry, dict):
            continue
        ts = entry.get("ts")
        te = entry.get("te")
        line_start = int(round(float(ts) * 1000)) if ts is not None else None
        line_end = int(round(float(te) * 1000)) if te is not None else None
        line_text = str(entry.get("x", "")).strip()

        tokens = entry.get("l")
        words: list[LyricsWord] = []
        if isinstance(tokens, list) and line_start is not None:
            raw_words: list[tuple[int, str]] = []
            for tok in tokens:
                if not isinstance(tok, dict):
                    continue
                char_text = str(tok.get("c", ""))
                offset_s = tok.get("o", 0.0)
                if not char_text:
                    continue
                word_start = line_start + int(round(float(offset_s) * 1000))
                raw_words.append((word_start, char_text))

            for idx, (w_start, w_text) in enumerate(raw_words):
                w_end = (
                    raw_words[idx + 1][0]
                    if idx + 1 < len(raw_words)
                    else line_end
                )
                words.append(
                    LyricsWord(start_ms=w_start, end_ms=w_end, text=w_text)
                )

        if words:
            any_word_sync = True
            if not line_text:
                line_text = "".join(w.text for w in words).strip()

        if not line_text and not words:
            continue

        lines.append(
            LyricsLine(
                text=line_text,
                start_ms=line_start,
                end_ms=line_end,
                words=tuple(words),
            )
        )

    if not lines:
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            raw_content=raw_text,
            raw_format="richsync",
            source_provider=source_provider,
        )

    plain_text = "\n".join(line.text for line in lines if line.text)
    return LyricsDocument(
        sync_level=SyncLevel.WORD if any_word_sync else SyncLevel.LINE,
        lines=tuple(lines),
        plain_text=plain_text,
        raw_content=raw_text,
        raw_format="richsync",
        source_provider=source_provider,
    )


def _to_optional_int(value: Any) -> int | None:
    """Safely convert numeric values to int or return None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None
