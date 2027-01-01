"""Pure-stdlib authenticated encryption for optional password-protected DocuLab backups (.dlbak).

Format:
  Magic (5B):  b"DLBK1"
  Salt (16B):  random salt for PBKDF2-HMAC-SHA256 (200,000 iterations -> 64B key material)
  Nonce (16B): random nonce for SHA256-CTR keystream
  Ciphertext:  XOR with keystream blocks SHA256(enc_key || nonce || counter_be_u64)
  MAC (32B):   HMAC-SHA256(mac_key, magic || salt || nonce || ciphertext)
"""

from __future__ import annotations

import hashlib
import hmac
import os
import struct
from typing import Tuple

MAGIC = b"DLBK1"
PBKDF2_ITERS = 200_000


def _derive_keys(password: str, salt: bytes) -> Tuple[bytes, bytes]:
    km = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERS, dklen=64)
    return km[:32], km[32:]


def _xor_keystream(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    mv = memoryview(data)
    block_idx = 0
    pos = 0
    total = len(data)
    while pos < total:
        ks = hashlib.sha256(enc_key + nonce + struct.pack(">Q", block_idx)).digest()
        chunk_len = min(32, total - pos)
        for i in range(chunk_len):
            out[pos + i] = mv[pos + i] ^ ks[i]
        pos += chunk_len
        block_idx += 1
    return bytes(out)


def encrypt_backup_bytes(plaintext: bytes, password: str) -> bytes:
    if not password or len(password) < 4:
        raise ValueError("备份密码至少需要 4 位字符")
    salt = os.urandom(16)
    nonce = os.urandom(16)
    enc_key, mac_key = _derive_keys(password, salt)
    ciphertext = _xor_keystream(plaintext, enc_key, nonce)
    header_and_ct = MAGIC + salt + nonce + ciphertext
    tag = hmac.new(mac_key, header_and_ct, hashlib.sha256).digest()
    return header_and_ct + tag


def decrypt_backup_bytes(blob: bytes, password: str) -> bytes:
    if len(blob) < len(MAGIC) + 16 + 16 + 32:
        raise ValueError("加密备份文件格式无效或已损坏")
    if blob[: len(MAGIC)] != MAGIC:
        raise ValueError("不是有效的 DocuLab 加密备份包（缺少 DLBK1 文件头）")
    salt = blob[5:21]
    nonce = blob[21:37]
    ciphertext = blob[37:-32]
    tag = blob[-32:]
    enc_key, mac_key = _derive_keys(password, salt)
    expected_tag = hmac.new(mac_key, blob[:-32], hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("密码错误或备份文件已被篡改")
    return _xor_keystream(ciphertext, enc_key, nonce)
