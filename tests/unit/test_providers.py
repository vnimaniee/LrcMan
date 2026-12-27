"""Unit tests for all 5 primary lyrics providers using mocked HTTP transports."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from lrcman.core.models import SyncLevel, TrackQuery
from lrcman.services import create_default_lyrics_service
from lrcman.services.providers import (
    AmllTtmlProvider,
    LrclibProvider,
    MusixmatchProvider,
    NetEaseProvider,
    ProviderRateLimitError,
    QQMusicProvider,
)
from lrcman.services.providers.qrc_crypto import encrypt_qrc_hex


def test_lrclib_provider_search_tiers_caching_and_fetch() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/api/v2/search":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 101,
                        "trackName": "Test Song",
                        "artistName": "Test Artist",
                        "albumName": "Album",
                        "duration": 200.0,
                        "instrumental": False,
                        "hasWordSync": False,
                        "hasSyncedLyrics": True,
                        "hasPlainLyrics": True,
                        "hasLyricsfile": True,
                    },
                    {
                        "id": 102,
                        "trackName": "Test Song",
                        "artistName": "Test Artist",
                        "albumName": "Album",
                        "duration": 200.0,
                        "instrumental": False,
                        "hasWordSync": True,
                        "hasSyncedLyrics": True,
                        "hasPlainLyrics": True,
                        "hasLyricsfile": True,
                    },
                ],
            )
        if request.url.path == "/api/get/102":
            return httpx.Response(
                200,
                json={
                    "id": 102,
                    "lyricsfile": (
                        "version: '1.0'\n"
                        "lines:\n"
                        "  - text: Hello world\n"
                        "    start_ms: 1000\n"
                        "    end_ms: 2000\n"
                        "    words:\n"
                        "      - text: 'Hello '\n"
                        "        start_ms: 1000\n"
                        "      - text: world\n"
                        "        start_ms: 1500\n"
                    ),
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = LrclibProvider(http_client=client)
    query = TrackQuery(title="Test Song", artist="Test Artist")

    word_results = provider.search(query, target_sync_level=SyncLevel.WORD)
    line_results = provider.search(query, target_sync_level=SyncLevel.LINE)
    plain_results = provider.search(query, target_sync_level=SyncLevel.PLAIN)

    assert [c.candidate_id for c in word_results] == ["102"]
    assert [c.candidate_id for c in line_results] == ["101", "102"]
    assert [c.candidate_id for c in plain_results] == ["101", "102"]
    # v2/search should only have been invoked once thanks to per-query caching.
    assert calls.count("/api/v2/search") == 1

    # Clearing search cache forces a fresh request on the next search.
    provider.clear_search_cache()
    provider.search(query, target_sync_level=SyncLevel.WORD)
    assert calls.count("/api/v2/search") == 2

    doc = provider.fetch(word_results[0])
    assert doc.sync_level == SyncLevel.WORD
    assert doc.lines[0].words[0].text == "Hello "
    client.close()


def test_amll_ttml_provider_word_only_and_fetch() -> None:
    index_body = "\n".join(
        [
            json.dumps(
                {
                    "metadata": [
                        ["album", ["Idol"]],
                        ["artists", ["YOASOBI"]],
                        ["musicName", ["Idol"]],
                    ],
                    "rawLyricFile": "100-idol.ttml",
                }
            ),
            json.dumps(
                {
                    "metadata": [
                        ["album", ["Idol"]],
                        ["artists", ["YOASOBI"]],
                        ["musicName", ["Idol"]],
                    ],
                    "rawLyricFile": "200-idol.ttml",
                }
            ),
        ]
    )
    ttml_body = (
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p begin="00:00.500" end="00:01.500">'
        '<span begin="00:00.500" end="00:01.000">Muteki</span>'
        "</p></div></body></tt>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("raw-lyrics-index.jsonl"):
            return httpx.Response(200, text=index_body)
        if request.url.path.endswith("200-idol.ttml"):
            return httpx.Response(200, text=ttml_body)
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = AmllTtmlProvider(http_client=client)
    query = TrackQuery(title="Idol", artist="YOASOBI")

    assert provider.search(query, target_sync_level=SyncLevel.LINE) == []
    results = provider.search(query, target_sync_level=SyncLevel.WORD)
    assert len(results) == 2
    # Newer submission (higher line index) is prioritized.
    assert results[0].candidate_id == "200-idol.ttml"

    # Free-text queries containing both artist and title also match accurately.
    free_results = provider.search(
        TrackQuery.from_search_text("Idol YOASOBI"),
        target_sync_level=SyncLevel.WORD,
    )
    assert len(free_results) == 2
    assert free_results[0].candidate_id == "200-idol.ttml"

    doc = provider.fetch(results[0])
    assert doc.sync_level == SyncLevel.WORD
    assert doc.lines[0].text == "Muteki"
    client.close()


def test_netease_provider_yrc_and_lrc_fallback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/cloudsearch/pc":
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "result": {
                        "songs": [
                            {
                                "id": 555,
                                "name": "Song A",
                                "ar": [{"name": "Artist A"}],
                                "al": {"name": "Album A"},
                                "dt": 180000,
                            }
                        ]
                    },
                },
            )
        if request.url.path == "/api/song/lyric/v1":
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "lrc": {"lyric": "[00:01.00]Line sync only"},
                    "yrc": {"lyric": ""},
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = NetEaseProvider(http_client=client)
    query = TrackQuery(title="Song A", artist="Artist A")

    assert provider.search(query, target_sync_level=SyncLevel.WORD) == []
    line_candidates = provider.search(query, target_sync_level=SyncLevel.LINE)
    assert len(line_candidates) == 1
    assert line_candidates[0].sync_level == SyncLevel.LINE
    assert line_candidates[0].document is not None
    assert line_candidates[0].document.lines[0].text == "Line sync only"
    client.close()


def test_qqmusic_provider_decrypts_qrc_word_and_falls_back_to_lrc() -> None:
    qrc_xml = (
        '<QrcInfos><LyricInfo><Lyric_1 LyricType="1" '
        'LyricContent="[1000,1500]Hi (1000,500)there(1500,1000)"/>'
        "</LyricInfo></QrcInfos>"
    )
    encrypted_hex = encrypt_qrc_hex(qrc_xml)
    lrc_b64 = base64.b64encode(b"[00:01.00]Fallback line").decode("ascii")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/musicu.fcg":
            body = json.loads(request.content.decode("utf-8"))
            method = body["req_1"]["method"]
            if method == "DoSearchForQQMusicDesktop":
                return httpx.Response(
                    200,
                    json={
                        "req_1": {
                            "data": {
                                "body": {
                                    "song": {
                                        "list": [
                                            {
                                                "id": 999,
                                                "mid": "001MID",
                                                "name": "QRC Song",
                                                "singer": [{"name": "QQ Artist"}],
                                                "album": {"name": "QQ Album"},
                                                "interval": 210,
                                            }
                                        ]
                                    }
                                }
                            }
                        }
                    },
                )
            if method == "GetPlayLyricInfo":
                return httpx.Response(
                    200,
                    json={"req_1": {"data": {"lyric": encrypted_hex}}},
                )
        if request.url.path.endswith("fcg_query_lyric_new.fcg"):
            return httpx.Response(200, json={"lyric": lrc_b64})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = QQMusicProvider(http_client=client)
    query = TrackQuery(title="QRC Song", artist="QQ Artist")

    word_candidates = provider.search(query, target_sync_level=SyncLevel.WORD)
    assert len(word_candidates) == 1
    assert word_candidates[0].document is not None
    assert word_candidates[0].document.sync_level == SyncLevel.WORD
    assert word_candidates[0].document.lines[0].text == "Hi there"

    line_candidates = provider.search(query, target_sync_level=SyncLevel.LINE)
    assert len(line_candidates) == 1
    assert line_candidates[0].document is not None
    assert line_candidates[0].document.lines[0].text == "Fallback line"
    client.close()


def test_musixmatch_provider_richsync_decoy_and_rate_limit_isolation() -> None:
    richsync_body = json.dumps(
        [
            {
                "ts": 5.0,
                "te": 7.0,
                "l": [{"c": "Word", "o": 0.0}, {"c": "Sync", "o": 1.0}],
                "x": "WordSync",
            }
        ]
    )

    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token.get"):
            return httpx.Response(
                200,
                json={
                    "message": {
                        "header": {"status_code": 200},
                        "body": {"user_token": "valid-token-123"},
                    }
                },
            )
        if request.url.path.endswith("/macro.subtitles.get"):
            return httpx.Response(
                200,
                json={
                    "message": {
                        "header": {"status_code": 200},
                        "body": {
                            "macro_calls": {
                                "matcher.track.get": {
                                    "message": {
                                        "header": {"status_code": 200},
                                        "body": {
                                            "track": {
                                                "track_id": 777,
                                                "commontrack_id": 888,
                                                "track_name": "MXM Song",
                                                "artist_name": "MXM Artist",
                                                "album_name": "MXM Album",
                                                "track_length": 195,
                                                "has_richsync": 1,
                                            }
                                        },
                                    }
                                },
                                "track.richsync.get": {
                                    "message": {
                                        "header": {"status_code": 200},
                                        "body": {
                                            "richsync": {
                                                "richsync_body": richsync_body
                                            }
                                        },
                                    }
                                },
                                "track.subtitles.get": {
                                    "message": {
                                        "header": {"status_code": 200},
                                        "body": {
                                            "subtitle_list": [
                                                {
                                                    "subtitle": {
                                                        "subtitle_body": "[00:05.00]Line Sync"
                                                    }
                                                }
                                            ]
                                        },
                                    }
                                },
                                "track.lyrics.get": {
                                    "message": {
                                        "header": {"status_code": 200},
                                        "body": {
                                            "lyrics": {"lyrics_body": "Plain text"}
                                        },
                                    }
                                },
                            }
                        },
                    }
                },
            )
        return httpx.Response(404)

    ok_client = httpx.Client(transport=httpx.MockTransport(ok_handler))
    provider = MusixmatchProvider(http_client=ok_client)
    q = TrackQuery(title="MXM Song", artist="MXM Artist")

    word_res = provider.search(q, target_sync_level=SyncLevel.WORD)
    line_res = provider.search(q, target_sync_level=SyncLevel.LINE)
    plain_res = provider.search(q, target_sync_level=SyncLevel.PLAIN)
    assert len(word_res) == 1 and word_res[0].document is not None
    assert word_res[0].document.sync_level == SyncLevel.WORD
    assert len(line_res) == 1 and line_res[0].document is not None
    assert line_res[0].document.lines[0].text == "Line Sync"
    assert len(plain_res) == 1 and plain_res[0].document is not None
    assert plain_res[0].document.plain_text == "Plain text"
    ok_client.close()

    def decoy_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token.get"):
            return httpx.Response(
                200,
                json={
                    "message": {
                        "header": {"status_code": 200},
                        "body": {"user_token": "valid-token-123"},
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "message": {
                    "header": {"status_code": 200},
                    "body": {
                        "macro_calls": {
                            "matcher.track.get": {
                                "message": {
                                    "header": {"status_code": 200},
                                    "body": {
                                        "track": {
                                            "track_id": 1,
                                            "track_name": "NOKIA",
                                            "artist_name": "Unrelated Decoy",
                                        }
                                    },
                                }
                            }
                        }
                    },
                }
            },
        )

    decoy_client = httpx.Client(transport=httpx.MockTransport(decoy_handler))
    decoy_provider = MusixmatchProvider(http_client=decoy_client)
    with pytest.raises(ProviderRateLimitError):
        decoy_provider.search(q, target_sync_level=SyncLevel.WORD)
    decoy_client.close()

    def captcha_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {
                    "header": {"status_code": 401, "hint": "captcha"},
                    "body": {},
                }
            },
        )

    blocked_client = httpx.Client(transport=httpx.MockTransport(captcha_handler))
    blocked_provider = MusixmatchProvider(http_client=blocked_client)
    with pytest.raises(ProviderRateLimitError):
        blocked_provider.search(q, target_sync_level=SyncLevel.WORD)
    blocked_client.close()


def test_default_factory_registers_all_five_primary_providers() -> None:
    with create_default_lyrics_service() as service:
        provider_ids = [
            p.provider_id for p in service.registry.list_providers()
        ]
    assert provider_ids == [
        "lrclib",
        "amll_ttml",
        "netease",
        "qqmusic",
        "musixmatch",
    ]
