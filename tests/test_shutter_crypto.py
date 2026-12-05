#!/usr/bin/env python3
"""
Tests for src/shutter_crypto.py

tests/fixtures/shutter-sdk-test-data.json is tests/test-data.json from
https://github.com/shutter-network/shutter-sdk (commit 9a01a6e). The encryption
vectors must match the SDK byte for byte.

Run with: python -m pytest tests/
"""

import json
import os
import sys

import pytest

# Add src to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from shutter_crypto import (
    G2,
    Q,
    ShutterCryptoError,
    _encode_g1,
    _encode_g2,
    compute_identity,
    decrypt,
    decrypt_hex,
    encrypt,
    encrypt_hex,
    multiply,
)

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'shutter-sdk-test-data.json')
with open(FIXTURE) as f:
    VECTORS = json.load(f)
ENCRYPTION_VECTORS = [v for v in VECTORS if v["type"] == "encryption"]
DECRYPTION_VECTORS = [v for v in VECTORS if v["type"] == "decryption"]

# A local single-keyper setup: eon key = s*G2, decryption key for an identity = s*H(identity)
SECRET = int.from_bytes(os.urandom(32), "big") % Q or 1
IDENTITY = "0x" + os.urandom(32).hex()
EON_KEY = _encode_g2(multiply(G2, SECRET))
DECRYPTION_KEY = _encode_g1(multiply(compute_identity(IDENTITY), SECRET))


def test_fixture_counts():
    assert len(ENCRYPTION_VECTORS) == 9
    assert len(DECRYPTION_VECTORS) == 9


@pytest.mark.parametrize("vector", ENCRYPTION_VECTORS, ids=[v["name"] for v in ENCRYPTION_VECTORS])
def test_sdk_encryption_vector(vector):
    t = vector["test_data"]
    result = encrypt_hex(t["message"], t["epoch_id"], t["eon_public_key"], t["sigma"])
    assert result == t["expected"].lower()


@pytest.mark.parametrize("vector", DECRYPTION_VECTORS, ids=[v["name"] for v in DECRYPTION_VECTORS])
def test_sdk_decryption_vector(vector):
    t = vector["test_data"]
    result = decrypt_hex(t["cipher"], t["epoch_secret_key"])
    assert result == t["expected"].lower()


@pytest.mark.parametrize("length", [0, 1, 31, 32, 33, 100])
def test_round_trip_with_local_key(length):
    message = os.urandom(length)
    ciphertext = encrypt(message, IDENTITY, EON_KEY)
    assert ciphertext[0] == 0x03
    assert decrypt(ciphertext, DECRYPTION_KEY) == message


def test_wrong_decryption_key_is_rejected():
    ciphertext = encrypt(b"secret", IDENTITY, EON_KEY)
    other_key = _encode_g1(multiply(compute_identity(os.urandom(32)), SECRET))
    with pytest.raises(ShutterCryptoError):
        decrypt(ciphertext, other_key)


def test_tampered_ciphertext_is_rejected():
    ciphertext = bytearray(encrypt(b"A" * 40, IDENTITY, EON_KEY))
    ciphertext[-1] ^= 1
    with pytest.raises(ShutterCryptoError):
        decrypt(bytes(ciphertext), DECRYPTION_KEY)
