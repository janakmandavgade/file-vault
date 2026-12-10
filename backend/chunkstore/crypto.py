"""Encryption at rest: AES-256-GCM over 64 KiB blocks.

Layout of an encrypted stream (one per chunk file and per download-cache file):

    header  = b'AFV1' | key_id (4 bytes) | nonce_prefix (8 random bytes)
    block i = AES-GCM(plaintext[i*64KiB:(i+1)*64KiB])  -> len + 16-byte tag

Block i uses nonce = nonce_prefix | i (4 bytes, big endian), and its
associated data is the header plus a last-block flag, so flipped bytes,
reordered blocks, truncation and appended data all fail authentication.
Empty content is one empty final block.
"""
import base64
import hashlib
import math
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

MAGIC = b'AFV1'
KEY_ID_SIZE = 4
NONCE_PREFIX_SIZE = 8
HEADER_SIZE = len(MAGIC) + KEY_ID_SIZE + NONCE_PREFIX_SIZE
BLOCK_SIZE = 64 * 1024
TAG_SIZE = 16

_LAST, _NOT_LAST = b'\x01', b'\x00'


class DecryptionError(Exception):
    """Stored content is corrupt, tampered with, or under an unknown key."""


def _parse_key(value):
    try:
        key = base64.b64decode(value, validate=True)
    except ValueError:
        key = b''
    if len(key) != 32:
        raise ImproperlyConfigured('File encryption keys must be 32 bytes, base64-encoded.')
    return key


def current_key():
    if settings.FILE_ENCRYPTION_KEY:
        return _parse_key(settings.FILE_ENCRYPTION_KEY)
    # Development and tests only (settings refuses to start otherwise).
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=b'file-vault/dev-key/v1').derive(settings.SECRET_KEY.encode())


def key_id(key):
    return hashlib.sha256(key).digest()[:KEY_ID_SIZE]


def _keyring():
    keys = [current_key()] + [_parse_key(k) for k in settings.FILE_ENCRYPTION_OLD_KEYS]
    return {key_id(k): k for k in keys}


def encrypted_size(plaintext_size):
    blocks = max(1, math.ceil(plaintext_size / BLOCK_SIZE))
    return HEADER_SIZE + plaintext_size + blocks * TAG_SIZE


def _nonce(prefix, index):
    return prefix + index.to_bytes(4, 'big')


class StreamEncryptor:
    """Incremental encryptor: write() plaintext in any sizes, then finish().

    The newest full block is held back until more data arrives, because only
    then is it known whether it is the last block.
    """

    def __init__(self, out):
        key = current_key()
        self._out = out
        self._prefix = os.urandom(NONCE_PREFIX_SIZE)
        self._header = MAGIC + key_id(key) + self._prefix
        self._aead = AESGCM(key)
        self._index = 0
        self._buffer = bytearray()
        self.plaintext_size = 0
        self.written = 0
        self._emit(self._header)

    def _emit(self, data):
        self._out.write(data)
        self.written += len(data)

    def _encrypt(self, block, last):
        flag = _LAST if last else _NOT_LAST
        self._emit(self._aead.encrypt(_nonce(self._prefix, self._index), bytes(block), self._header + flag))
        self._index += 1

    def write(self, data):
        self._buffer += data
        self.plaintext_size += len(data)
        while len(self._buffer) > BLOCK_SIZE:
            self._encrypt(self._buffer[:BLOCK_SIZE], last=False)
            del self._buffer[:BLOCK_SIZE]

    def finish(self):
        self._encrypt(self._buffer, last=True)
        self._buffer = bytearray()


class DecryptingReader:
    """Read-only file-like view of the plaintext of an encrypted stream.

    Each block is authenticated before any of it is returned. `offset` starts
    reading part-way through (for HTTP Range requests) without decrypting the
    blocks before it.
    """

    def __init__(self, fileobj, offset=0):
        self._file = fileobj
        header = fileobj.read(HEADER_SIZE)
        if len(header) != HEADER_SIZE or not header.startswith(MAGIC):
            raise DecryptionError('Not an encrypted stream.')
        key = _keyring().get(header[len(MAGIC):len(MAGIC) + KEY_ID_SIZE])
        if key is None:
            raise DecryptionError('Content was encrypted with an unknown key.')
        self._header = header
        self._prefix = header[-NONCE_PREFIX_SIZE:]
        self._aead = AESGCM(key)
        start_block, skip = divmod(offset, BLOCK_SIZE)
        if start_block:
            fileobj.seek(HEADER_SIZE + start_block * (BLOCK_SIZE + TAG_SIZE))
        self._index = start_block
        self._pending = fileobj.read(BLOCK_SIZE + TAG_SIZE)
        self._buffer, self._pos = b'', 0
        self._done = False
        if skip:
            self._buffer, self._pos = self._next_block(), skip

    def _next_block(self):
        raw = self._pending
        following = self._file.read(BLOCK_SIZE + TAG_SIZE) if raw else b''
        flag = _NOT_LAST if following else _LAST
        try:
            plain = self._aead.decrypt(_nonce(self._prefix, self._index), raw, self._header + flag)
        except InvalidTag:
            raise DecryptionError('Content failed its integrity check.') from None
        self._pending, self._index = following, self._index + 1
        self._done = not following
        return plain

    def read(self, size=-1):
        """Like RawIOBase.read: may return fewer bytes than asked; b'' at EOF."""
        if size is None or size < 0:
            parts = [self._buffer[self._pos:]]
            while not self._done:
                parts.append(self._next_block())
            self._buffer, self._pos = b'', 0
            return b''.join(parts)
        while self._pos >= len(self._buffer) and not self._done:
            self._buffer, self._pos = self._next_block(), 0
        data = self._buffer[self._pos:self._pos + size]
        self._pos += len(data)
        return data

    def close(self):
        self._file.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
