"""Unit tests for 5-format audio metadata extraction and automatic lyrics search."""

from __future__ import annotations

from pathlib import Path
import struct

from mutagen.flac import FLAC
from mutagen.id3 import ID3, Encoding, SYLT, TALB, TIT2, TPE1, TSRC, USLT
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis
import pytest

from lrcman.core.models import (
    LyricsCandidate,
    LyricsDocument,
    SyncLevel,
    TrackQuery,
)
from lrcman.services import (
    AudioMetadataError,
    LyricsSearchService,
    UnsupportedAudioFormatError,
    parse_filename_fallback,
    read_audio_metadata,
    scan_audio_files,
)
from lrcman.services.providers.base import LyricsProvider, ProviderCapability
from lrcman.services.providers.registry import ProviderRegistry


def _ogg_crc32(data: bytes) -> int:
    """Compute Ogg CRC-32 (polynomial 0x04C11DB7, non-reflected, init 0)."""
    crc = 0
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            if crc & 0x80000000:
                crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFFFF
    return crc


def _build_ogg_page(
    payload: bytes,
    *,
    header_type: int,
    granule_pos: int,
    serial: int,
    seq_no: int,
) -> bytes:
    """Construct a valid single-packet Ogg page with checksum."""
    segments: list[int] = []
    remaining = len(payload)
    while remaining >= 255:
        segments.append(255)
        remaining -= 255
    segments.append(remaining)
    seg_table = bytes(segments)

    header_no_crc = struct.pack(
        "<4sBBqIIIB",
        b"OggS",
        0,
        header_type,
        granule_pos,
        serial,
        seq_no,
        0,
        len(segments),
    )
    page_no_crc = header_no_crc + seg_table + payload
    crc = _ogg_crc32(page_no_crc)
    header = struct.pack(
        "<4sBBqIIIB",
        b"OggS",
        0,
        header_type,
        granule_pos,
        serial,
        seq_no,
        crc,
        len(segments),
    )
    return header + seg_table + payload


def _create_mp3(path: Path, *, with_tags: bool = True) -> None:
    # 10 valid MPEG-1 Layer III 128 kbps 44.1 kHz frames (~0.26s).
    frame = b"\xff\xfb\x90\x00" + (b"\x00" * 413)
    path.write_bytes(frame * 10)
    if with_tags:
        tags = ID3()
        tags.add(TIT2(encoding=Encoding.UTF8, text=["Blinding Lights"]))
        tags.add(TPE1(encoding=Encoding.UTF8, text=["The Weeknd"]))
        tags.add(TALB(encoding=Encoding.UTF8, text=["After Hours"]))
        tags.add(TSRC(encoding=Encoding.UTF8, text=["USUG11904206"]))
        tags.add(
            USLT(
                encoding=Encoding.UTF8,
                lang="eng",
                desc="",
                text="[00:12.30] <00:12.30>Hello <00:12.80>world",
            )
        )
        tags.add(
            SYLT(
                encoding=Encoding.UTF8,
                lang="eng",
                format=2,
                type=1,
                desc="",
                text=[("Hello world", 12300)],
            )
        )
        tags.save(path)


def _create_flac(path: Path) -> None:
    # 44100 Hz, 2 channels, 16 bps, 8,820,000 samples (= 200.0 seconds).
    sample_rate = 44100
    channels = 2
    bps = 16
    total_samples = 8_820_000
    packed = (
        (sample_rate << 44)
        | ((channels - 1) << 41)
        | ((bps - 1) << 36)
        | total_samples
    )
    streaminfo = (
        struct.pack(">HH", 4096, 4096)
        + b"\x00\x00\x00"
        + b"\x00\x00\x00"
        + packed.to_bytes(8, "big")
        + (b"\x00" * 16)
    )
    header = b"fLaC" + bytes([0x80, 0x00, 0x00, len(streaminfo)]) + streaminfo
    path.write_bytes(header)

    audio = FLAC(path)
    audio["title"] = ["Idol"]
    audio["artist"] = ["YOASOBI"]
    audio["album"] = ["THE BOOK 3"]
    audio["isrc"] = ["JPU902301234"]
    audio["lyrics"] = ["[00:01.00]Line synced"]
    audio.save()


def _mp4_box(box_type: bytes, body: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(body), box_type) + body


def _create_m4a(path: Path) -> None:
    ftyp = _mp4_box(b"ftyp", b"M4A " + struct.pack(">I", 0) + b"M4A isommp42")
    # mvhd version 0: timescale=1000, duration=200000 (200s).
    mvhd_body = (
        struct.pack(">IIIIII", 0, 0, 0, 1000, 200_000, 0x00010000)
        + struct.pack(">H", 0x0100)
        + (b"\x00" * 10)
        + struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
        + (b"\x00" * 24)
        + struct.pack(">I", 2)
    )
    mvhd = _mp4_box(b"mvhd", mvhd_body)

    tkhd_body = (
        struct.pack(">IIIIII", 0x00000003, 0, 0, 1, 0, 200_000)
        + (b"\x00" * 8)
        + struct.pack(">HHHH", 0, 0, 0x0100, 0)
        + struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
        + struct.pack(">II", 0, 0)
    )
    tkhd = _mp4_box(b"tkhd", tkhd_body)

    mdhd = _mp4_box(
        b"mdhd", struct.pack(">IIIIIIHH", 0, 0, 0, 44100, 8_820_000, 0, 0, 0)
    )
    hdlr = _mp4_box(
        b"hdlr", struct.pack(">II4sIII", 0, 0, b"soun", 0, 0, 0) + b"SoundHandler\x00"
    )
    smhd = _mp4_box(b"smhd", struct.pack(">IHH", 0, 0, 0))
    mp4a_body = (
        (b"\x00" * 6)
        + struct.pack(">H", 1)
        + (b"\x00" * 8)
        + struct.pack(">HH", 2, 16)
        + struct.pack(">HH", 0, 0)
        + struct.pack(">I", 44100 << 16)
        + _mp4_box(b"free", b"")
    )
    mp4a = _mp4_box(b"mp4a", mp4a_body)
    stsd = _mp4_box(b"stsd", struct.pack(">II", 0, 1) + mp4a)
    stts = _mp4_box(b"stts", struct.pack(">II", 0, 0))
    stsc = _mp4_box(b"stsc", struct.pack(">II", 0, 0))
    stsz = _mp4_box(b"stsz", struct.pack(">III", 0, 0, 0))
    stco = _mp4_box(b"stco", struct.pack(">II", 0, 0))
    stbl = _mp4_box(b"stbl", stsd + stts + stsc + stsz + stco)
    minf = _mp4_box(b"minf", smhd + stbl)
    mdia = _mp4_box(b"mdia", mdhd + hdlr + minf)
    trak = _mp4_box(b"trak", tkhd + mdia)
    moov = _mp4_box(b"moov", mvhd + trak)

    path.write_bytes(ftyp + moov)
    audio = MP4(path)
    audio["\xa9nam"] = ["M4A Track"]
    audio["\xa9ART"] = ["M4A Artist"]
    audio["\xa9alb"] = ["M4A Album"]
    audio["\xa9lyr"] = ["Just plain lyrics"]
    audio.save()


def _create_ogg_vorbis(path: Path) -> None:
    ident = (
        b"\x01vorbis"
        + struct.pack("<IBIiiiBB", 0, 2, 44100, 0, 128000, 0, 0xB8, 1)
    )
    vendor = b"lrcman-test"
    comments = (
        b"\x03vorbis"
        + struct.pack("<I", len(vendor))
        + vendor
        + struct.pack("<I", 0)
        + b"\x01"
    )
    setup = b"\x05vorbis\x00"
    serial = 12345
    pages = (
        _build_ogg_page(ident, header_type=2, granule_pos=0, serial=serial, seq_no=0)
        + _build_ogg_page(comments, header_type=0, granule_pos=0, serial=serial, seq_no=1)
        + _build_ogg_page(setup, header_type=4, granule_pos=8_820_000, serial=serial, seq_no=2)
    )
    path.write_bytes(pages)

    audio = OggVorbis(path)
    audio["title"] = ["Ogg Song"]
    audio["artist"] = ["Ogg Artist"]
    audio["album"] = ["Ogg Album"]
    audio["lyrics"] = ["[00:02.00]Ogg line"]
    audio.save()


def _create_ogg_opus(path: Path) -> None:
    opus_head = struct.pack("<8sBBHIhB", b"OpusHead", 1, 2, 312, 48000, 0, 0)
    vendor = b"lrcman-test"
    opus_tags = (
        b"OpusTags"
        + struct.pack("<I", len(vendor))
        + vendor
        + struct.pack("<I", 0)
    )
    serial = 67890
    # (9,600,312 - 312) / 48,000 = 200.0 seconds.
    pages = (
        _build_ogg_page(opus_head, header_type=2, granule_pos=0, serial=serial, seq_no=0)
        + _build_ogg_page(opus_tags, header_type=0, granule_pos=0, serial=serial, seq_no=1)
        + _build_ogg_page(b"\x00", header_type=4, granule_pos=9_600_312, serial=serial, seq_no=2)
    )
    path.write_bytes(pages)

    audio = OggOpus(path)
    audio["title"] = ["Opus Song"]
    audio["artist"] = ["Opus Artist"]
    audio["album"] = ["Opus Album"]
    audio["unsyncedlyrics"] = ["Plain opus lyrics"]
    audio.save()


def test_read_audio_metadata_all_five_formats(tmp_path: Path) -> None:
    mp3_path = tmp_path / "track.mp3"
    flac_path = tmp_path / "track.flac"
    m4a_path = tmp_path / "track.m4a"
    ogg_path = tmp_path / "track.ogg"
    opus_path = tmp_path / "track.opus"

    _create_mp3(mp3_path)
    _create_flac(flac_path)
    _create_m4a(m4a_path)
    _create_ogg_vorbis(ogg_path)
    _create_ogg_opus(opus_path)

    # Create a sidecar file next to the MP3 track.
    sidecar_ttml = mp3_path.with_suffix(".ttml")
    sidecar_ttml.write_text("<tt/>", encoding="utf-8")

    mp3_meta = read_audio_metadata(mp3_path)
    assert mp3_meta.audio_format == "mp3"
    assert mp3_meta.title == "Blinding Lights"
    assert mp3_meta.artist == "The Weeknd"
    assert mp3_meta.album == "After Hours"
    assert mp3_meta.isrc == "USUG11904206"
    assert mp3_meta.duration_ms is not None and mp3_meta.duration_ms > 0
    assert mp3_meta.has_embedded_lyrics is True
    assert mp3_meta.embedded_lyrics_sync_level == SyncLevel.WORD
    assert mp3_meta.sidecar_paths == (sidecar_ttml,)

    flac_meta = read_audio_metadata(flac_path)
    assert flac_meta.audio_format == "flac"
    assert flac_meta.title == "Idol"
    assert flac_meta.artist == "YOASOBI"
    assert flac_meta.album == "THE BOOK 3"
    assert flac_meta.isrc == "JPU902301234"
    assert flac_meta.duration_ms == 200_000
    assert flac_meta.embedded_lyrics_sync_level == SyncLevel.LINE

    m4a_meta = read_audio_metadata(m4a_path)
    assert m4a_meta.audio_format == "m4a"
    assert m4a_meta.title == "M4A Track"
    assert m4a_meta.artist == "M4A Artist"
    assert m4a_meta.album == "M4A Album"
    assert m4a_meta.duration_ms == 200_000
    assert m4a_meta.embedded_lyrics_sync_level == SyncLevel.PLAIN

    ogg_meta = read_audio_metadata(ogg_path)
    assert ogg_meta.audio_format == "ogg"
    assert ogg_meta.title == "Ogg Song"
    assert ogg_meta.artist == "Ogg Artist"
    assert ogg_meta.duration_ms == 200_000
    assert ogg_meta.embedded_lyrics_sync_level == SyncLevel.LINE

    opus_meta = read_audio_metadata(opus_path)
    assert opus_meta.audio_format == "opus"
    assert opus_meta.title == "Opus Song"
    assert opus_meta.artist == "Opus Artist"
    assert opus_meta.duration_ms == 200_000
    assert opus_meta.embedded_lyrics_sync_level == SyncLevel.PLAIN


def test_filename_fallback_when_tags_are_missing(tmp_path: Path) -> None:
    assert parse_filename_fallback("01 - The Weeknd - Blinding Lights") == (
        "The Weeknd",
        "Blinding Lights",
    )
    assert parse_filename_fallback("03. Only Title") == ("", "Only Title")

    untagged_mp3 = tmp_path / "02 - YOASOBI - Idol.mp3"
    _create_mp3(untagged_mp3, with_tags=False)

    track = read_audio_metadata(untagged_mp3)
    assert track.title == "Idol"
    assert track.artist == "YOASOBI"
    assert track.has_embedded_lyrics is False


def test_scan_audio_files_and_errors(tmp_path: Path) -> None:
    sub = tmp_path / "nested"
    sub.mkdir()
    mp3 = tmp_path / "a.mp3"
    flac = sub / "b.flac"
    wav = tmp_path / "ignored.wav"
    _create_mp3(mp3)
    _create_flac(flac)
    wav.write_bytes(b"RIFF")

    recursive_files = scan_audio_files([tmp_path], recursive=True)
    assert recursive_files == [mp3.resolve(), flac.resolve()]

    shallow_files = scan_audio_files([tmp_path], recursive=False)
    assert shallow_files == [mp3.resolve()]

    with pytest.raises(UnsupportedAudioFormatError):
        read_audio_metadata(wav)

    with pytest.raises(AudioMetadataError):
        read_audio_metadata(tmp_path / "missing.mp3")


class _CaptureProvider(LyricsProvider):
    """Stub provider capturing the TrackQuery produced from an audio file."""

    provider_id = "capture"
    display_name_key = "provider.capture"
    capabilities = ProviderCapability(
        supports_word_sync=True,
        supports_line_sync=True,
        supports_plain=True,
    )

    def __init__(self) -> None:
        self.received_queries: list[tuple[TrackQuery, SyncLevel | None]] = []

    def search(
        self,
        query: TrackQuery,
        *,
        limit: int = 10,
        target_sync_level: SyncLevel | None = None,
    ) -> list[LyricsCandidate]:
        self.received_queries.append((query, target_sync_level))
        if target_sync_level == SyncLevel.LINE:
            return [
                LyricsCandidate(
                    provider_id=self.provider_id,
                    candidate_id="line-1",
                    title=query.title,
                    artist=query.artist,
                    album=query.album,
                    duration_ms=query.duration_ms,
                    sync_level=SyncLevel.LINE,
                )
            ]
        return []

    def fetch(self, candidate: LyricsCandidate) -> LyricsDocument:
        return LyricsDocument(sync_level=candidate.sync_level)


def test_search_for_file_extracts_metadata_and_runs_tiered_fallback(
    tmp_path: Path,
) -> None:
    flac_path = tmp_path / "idol.flac"
    _create_flac(flac_path)

    provider = _CaptureProvider()
    service = LyricsSearchService(ProviderRegistry([provider]))

    result = service.search_for_file(flac_path)

    assert result.track.title == "Idol"
    assert result.track.artist == "YOASOBI"
    assert result.query == TrackQuery(
        title="Idol",
        artist="YOASOBI",
        album="THE BOOK 3",
        duration_ms=200_000,
        isrc="JPU902301234",
    )
    assert result.response.matched_sync_level == SyncLevel.LINE
    assert result.response.attempted_levels == (SyncLevel.WORD, SyncLevel.LINE)
    assert result.best_candidate is not None
    assert result.best_candidate.candidate_id == "line-1"
    assert [lvl for _, lvl in provider.received_queries] == [
        SyncLevel.WORD,
        SyncLevel.LINE,
    ]
