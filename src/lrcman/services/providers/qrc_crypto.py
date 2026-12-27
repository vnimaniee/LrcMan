"""QQ Music QRC custom Triple-DES (ECB) + zlib decryption routine.

QQ Music uses a non-standard DES variant matching Tencent's legacy DES
implementation (custom byte-order bit extraction, modified sbox2/sbox4 entries,
and a -27 offset in the D-half key compression). Standard FIPS 46-3 DES
libraries cannot decrypt QRC payloads.
"""

from __future__ import annotations

import zlib

QRC_KEY = b"!@#)(*$%123ZXC!@!@#)(NHL"

DES_ENCRYPT = 0
DES_DECRYPT = 1

_SBOX1 = (
    14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7,
    0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8,
    4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0,
    15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13,
)
# Contains Tencent's non-standard value 15 at index 23.
_SBOX2 = (
    15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10,
    3, 13, 4, 7, 15, 2, 8, 15, 12, 0, 1, 10, 6, 9, 11, 5,
    0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15,
    13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9,
)
_SBOX3 = (
    10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8,
    13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1,
    13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7,
    1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12,
)
# Contains Tencent's non-standard value 10 at index 53.
_SBOX4 = (
    7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15,
    13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9,
    10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4,
    3, 15, 0, 6, 10, 10, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14,
)
_SBOX5 = (
    2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9,
    14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6,
    4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14,
    11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3,
)
_SBOX6 = (
    12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11,
    10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8,
    9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6,
    4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13,
)
_SBOX7 = (
    4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1,
    13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6,
    1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2,
    6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12,
)
_SBOX8 = (
    13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7,
    1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2,
    7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8,
    2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11,
)

_KEY_RND_SHIFT = (1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1)
_KEY_PERM_C = (
    56, 48, 40, 32, 24, 16, 8, 0, 57, 49, 41, 33, 25, 17,
    9, 1, 58, 50, 42, 34, 26, 18, 10, 2, 59, 51, 43, 35,
)
_KEY_PERM_D = (
    62, 54, 46, 38, 30, 22, 14, 6, 61, 53, 45, 37, 29, 21,
    13, 5, 60, 52, 44, 36, 28, 20, 12, 4, 27, 19, 11, 3,
)
_KEY_COMPRESSION = (
    13, 16, 10, 23, 0, 4, 2, 27, 14, 5, 20, 9,
    22, 18, 11, 3, 25, 7, 15, 6, 26, 19, 12, 1,
    40, 51, 30, 36, 46, 54, 29, 39, 50, 44, 32, 47,
    43, 48, 38, 55, 33, 52, 45, 41, 49, 35, 28, 31,
)
_IP0 = (
    57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
    61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7,
)
_IP1 = (
    56, 48, 40, 32, 24, 16, 8, 0, 58, 50, 42, 34, 26, 18, 10, 2,
    60, 52, 44, 36, 28, 20, 12, 4, 62, 54, 46, 38, 30, 22, 14, 6,
)
_PBOX = (
    15, 6, 19, 20, 28, 11, 27, 16, 0, 14, 22, 25, 4, 17, 30, 9,
    1, 7, 23, 13, 31, 26, 2, 8, 18, 12, 29, 5, 21, 10, 3, 24,
)
_INV_IP_ORDER = (3, 2, 1, 0, 7, 6, 5, 4)


def _bitnum(data: bytes, bit_pos: int, shift: int) -> int:
    byte_idx = (bit_pos // 32) * 4 + 3 - ((bit_pos % 32) // 8)
    return ((data[byte_idx] >> (7 - (bit_pos % 8))) & 0x01) << shift


def _bitnum_intr(val: int, bit_pos: int, shift: int) -> int:
    return ((val >> (31 - bit_pos)) & 0x01) << shift


def _bitnum_intl(val: int, bit_pos: int, shift: int) -> int:
    return (((val << bit_pos) & 0x80000000) >> shift) & 0xFFFFFFFF


def _sbox_bit(val: int) -> int:
    return (val & 0x20) | ((val & 0x1F) >> 1) | ((val & 0x01) << 4)


def _feistel(state: int, round_key: tuple[int, ...]) -> int:
    t1 = (
        _bitnum_intl(state, 31, 0)
        | ((state & 0xF0000000) >> 1)
        | _bitnum_intl(state, 4, 5)
        | _bitnum_intl(state, 3, 6)
        | ((state & 0x0F000000) >> 3)
        | _bitnum_intl(state, 8, 11)
        | _bitnum_intl(state, 7, 12)
        | ((state & 0x00F00000) >> 5)
        | _bitnum_intl(state, 12, 17)
        | _bitnum_intl(state, 11, 18)
        | ((state & 0x000F0000) >> 7)
        | _bitnum_intl(state, 16, 23)
    ) & 0xFFFFFFFF

    t2 = (
        _bitnum_intl(state, 15, 0)
        | (((state & 0x0000F000) << 15) & 0xFFFFFFFF)
        | _bitnum_intl(state, 20, 5)
        | _bitnum_intl(state, 19, 6)
        | (((state & 0x00000F00) << 13) & 0xFFFFFFFF)
        | _bitnum_intl(state, 24, 11)
        | _bitnum_intl(state, 23, 12)
        | (((state & 0x000000F0) << 11) & 0xFFFFFFFF)
        | _bitnum_intl(state, 28, 17)
        | _bitnum_intl(state, 27, 18)
        | (((state & 0x0000000F) << 9) & 0xFFFFFFFF)
        | _bitnum_intl(state, 0, 23)
    ) & 0xFFFFFFFF

    l0 = ((t1 >> 24) & 0xFF) ^ round_key[0]
    l1 = ((t1 >> 16) & 0xFF) ^ round_key[1]
    l2 = ((t1 >> 8) & 0xFF) ^ round_key[2]
    l3 = ((t2 >> 24) & 0xFF) ^ round_key[3]
    l4 = ((t2 >> 16) & 0xFF) ^ round_key[4]
    l5 = ((t2 >> 8) & 0xFF) ^ round_key[5]

    sub = (
        (_SBOX1[_sbox_bit(l0 >> 2)] << 28)
        | (_SBOX2[_sbox_bit(((l0 & 0x03) << 4) | (l1 >> 4))] << 24)
        | (_SBOX3[_sbox_bit(((l1 & 0x0F) << 2) | (l2 >> 6))] << 20)
        | (_SBOX4[_sbox_bit(l2 & 0x3F)] << 16)
        | (_SBOX5[_sbox_bit(l3 >> 2)] << 12)
        | (_SBOX6[_sbox_bit(((l3 & 0x03) << 4) | (l4 >> 4))] << 8)
        | (_SBOX7[_sbox_bit(((l4 & 0x0F) << 2) | (l5 >> 6))] << 4)
        | _SBOX8[_sbox_bit(l5 & 0x3F)]
    ) & 0xFFFFFFFF

    out = 0
    for out_shift, bit_pos in enumerate(_PBOX):
        out |= _bitnum_intl(sub, bit_pos, out_shift)
    return out & 0xFFFFFFFF


def _des_key_setup(key8: bytes, mode: int) -> tuple[tuple[int, ...], ...]:
    c_reg = 0
    for idx, bit_pos in enumerate(_KEY_PERM_C):
        c_reg |= _bitnum(key8, bit_pos, 31 - idx)
    d_reg = 0
    for idx, bit_pos in enumerate(_KEY_PERM_D):
        d_reg |= _bitnum(key8, bit_pos, 31 - idx)

    schedule: list[list[int]] = [[0] * 6 for _ in range(16)]
    for rnd in range(16):
        shift = _KEY_RND_SHIFT[rnd]
        c_reg = (((c_reg << shift) | (c_reg >> (28 - shift))) & 0xFFFFFFF0)
        d_reg = (((d_reg << shift) | (d_reg >> (28 - shift))) & 0xFFFFFFF0)
        target = 15 - rnd if mode == DES_DECRYPT else rnd
        row = schedule[target]
        for j in range(24):
            row[j // 8] |= _bitnum_intr(c_reg, _KEY_COMPRESSION[j], 7 - (j % 8))
        # Replicates QQ Music's off-by-one (-27 instead of -28) D-half bit index.
        for j in range(24, 48):
            row[j // 8] |= _bitnum_intr(
                d_reg, _KEY_COMPRESSION[j] - 27, 7 - (j % 8)
            )
    return tuple(tuple(row) for row in schedule)


def _des_crypt_block(block: bytes, schedule: tuple[tuple[int, ...], ...]) -> bytes:
    s0 = 0
    for idx, bit_pos in enumerate(_IP0):
        s0 |= _bitnum(block, bit_pos, 31 - idx)
    s1 = 0
    for idx, bit_pos in enumerate(_IP1):
        s1 |= _bitnum(block, bit_pos, 31 - idx)

    for rnd in range(15):
        s0, s1 = s1, (_feistel(s1, schedule[rnd]) ^ s0) & 0xFFFFFFFF
    s0 = (_feistel(s1, schedule[15]) ^ s0) & 0xFFFFFFFF

    out = bytearray(8)
    for row_idx, out_pos in enumerate(_INV_IP_ORDER):
        bit_base = 7 - row_idx
        out[out_pos] = (
            _bitnum_intr(s1, bit_base, 7)
            | _bitnum_intr(s0, bit_base, 6)
            | _bitnum_intr(s1, bit_base + 8, 5)
            | _bitnum_intr(s0, bit_base + 8, 4)
            | _bitnum_intr(s1, bit_base + 16, 3)
            | _bitnum_intr(s0, bit_base + 16, 2)
            | _bitnum_intr(s1, bit_base + 24, 1)
            | _bitnum_intr(s0, bit_base + 24, 0)
        )
    return bytes(out)


def _three_des_schedules(
    key: bytes, mode: int
) -> tuple[
    tuple[tuple[int, ...], ...],
    tuple[tuple[int, ...], ...],
    tuple[tuple[int, ...], ...],
]:
    if len(key) != 24:
        raise ValueError("QRC 3DES key must be exactly 24 bytes.")
    if mode == DES_ENCRYPT:
        return (
            _des_key_setup(key[0:8], DES_ENCRYPT),
            _des_key_setup(key[8:16], DES_DECRYPT),
            _des_key_setup(key[16:24], DES_ENCRYPT),
        )
    return (
        _des_key_setup(key[16:24], DES_DECRYPT),
        _des_key_setup(key[8:16], DES_ENCRYPT),
        _des_key_setup(key[0:8], DES_DECRYPT),
    )


_DECRYPT_SCHEDULES = _three_des_schedules(QRC_KEY, DES_DECRYPT)
_ENCRYPT_SCHEDULES = _three_des_schedules(QRC_KEY, DES_ENCRYPT)


def _three_des_crypt_bytes(
    data: bytes,
    schedules: tuple[
        tuple[tuple[int, ...], ...],
        tuple[tuple[int, ...], ...],
        tuple[tuple[int, ...], ...],
    ],
) -> bytes:
    if len(data) % 8 != 0:
        raise ValueError("3DES input length must be a multiple of 8 bytes.")
    s_a, s_b, s_c = schedules
    out = bytearray(len(data))
    for offset in range(0, len(data), 8):
        block = data[offset : offset + 8]
        block = _des_crypt_block(block, s_a)
        block = _des_crypt_block(block, s_b)
        block = _des_crypt_block(block, s_c)
        out[offset : offset + 8] = block
    return bytes(out)


def encrypt_qrc_hex(plaintext: str, *, key: bytes = QRC_KEY) -> str:
    """Compress and encrypt a QRC string into uppercase hex (for testing)."""
    compressed = zlib.compress(plaintext.encode("utf-8"))
    pad_len = (8 - (len(compressed) % 8)) % 8
    padded = compressed + (b"\x00" * pad_len)
    schedules = (
        _ENCRYPT_SCHEDULES
        if key == QRC_KEY
        else _three_des_schedules(key, DES_ENCRYPT)
    )
    encrypted = _three_des_crypt_bytes(padded, schedules)
    return encrypted.hex().upper()


def decrypt_qrc_hex(hex_payload: str, *, key: bytes = QRC_KEY) -> str:
    """Decrypt a hex-encoded QQ Music QRC lyric payload into UTF-8 text."""
    cleaned = hex_payload.strip()
    if not cleaned:
        return ""
    raw = bytes.fromhex(cleaned)
    if len(raw) < 8 or len(raw) % 8 != 0:
        raise ValueError("Encrypted QRC payload length must be a non-empty multiple of 8.")
    schedules = (
        _DECRYPT_SCHEDULES
        if key == QRC_KEY
        else _three_des_schedules(key, DES_DECRYPT)
    )
    decrypted = _three_des_crypt_bytes(raw, schedules)
    inflated = zlib.decompress(decrypted)
    return inflated.decode("utf-8-sig", errors="replace")
