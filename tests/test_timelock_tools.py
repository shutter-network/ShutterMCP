#!/usr/bin/env python3
"""
Encrypt -> decrypt through the MCP tool functions, with the Shutter API mocked.

The test plays the keypers itself: it generates an eon secret locally, hands out the
matching eon key at registration and releases the decryption key for the identity.

Run with: python -m pytest tests/
"""

import json
import os
import sys
from unittest.mock import patch

import pytest
import requests

# Add src to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import server
from server import check_decryption_status, decrypt_timelock_message, timelock, timelock_encrypt
from shutter_crypto import G2, Q, _encode_g1, _encode_g2, compute_identity, multiply

SECRET = int.from_bytes(os.urandom(32), "big") % Q or 1
EON_KEY = "0x" + _encode_g2(multiply(G2, SECRET)).hex()


def decryption_key_for(identity: str) -> str:
    return "0x" + _encode_g1(multiply(compute_identity(identity), SECRET)).hex()


def registration_response(identity: str) -> dict:
    return {
        "message": {
            "eon": 1,
            "identity": identity,
            "identity_prefix": "0x" + os.urandom(32).hex(),
            "eon_key": EON_KEY,
            "tx_hash": "0x" + os.urandom(32).hex(),
        }
    }


def key_response(identity: str) -> dict:
    return {
        "message": {
            "decryption_key": decryption_key_for(identity),
            "identity": identity,
            "decryption_timestamp": 1800000000,
        }
    }


def api_response(status_code: int, body: dict) -> requests.Response:
    response = requests.Response()
    response.status_code = status_code
    response._content = json.dumps(body).encode()
    response.url = "https://shutter-api.example/api/time/get_decryption_key"
    return response


@pytest.mark.parametrize("message", ["Happy New Year!", "", "x" * 100, "Grüße ✓"])
def test_encrypt_then_decrypt_round_trip(message):
    identity = "0x" + os.urandom(32).hex()

    with patch.object(timelock, "register_identity", return_value=registration_response(identity)):
        encrypted = json.loads(timelock_encrypt(message, "1 hour from now"))

    assert encrypted["status"] == "success", encrypted
    assert encrypted["identity"] == identity
    ciphertext = encrypted["encrypted_data"]
    assert ciphertext.startswith("0x03")
    if message:
        assert message.encode("utf-8").hex() not in ciphertext

    with patch.object(timelock, "get_decryption_key", return_value=key_response(identity)):
        decrypted = json.loads(decrypt_timelock_message(identity, ciphertext))

    assert decrypted["status"] == "success", decrypted
    assert decrypted["decrypted_message"] == message


def test_decrypt_before_release_is_locked():
    identity = "0x" + os.urandom(32).hex()
    with patch.object(timelock, "register_identity", return_value=registration_response(identity)):
        ciphertext = json.loads(timelock_encrypt("later", "1 hour from now"))["encrypted_data"]

    with patch.object(timelock, "get_decryption_key", return_value=None):
        result = json.loads(decrypt_timelock_message(identity, ciphertext))
    assert result["status"] == "locked"


def test_decrypt_with_key_for_other_identity_fails():
    identity = "0x" + os.urandom(32).hex()
    with patch.object(timelock, "register_identity", return_value=registration_response(identity)):
        ciphertext = json.loads(timelock_encrypt("secret", "1 hour from now"))["encrypted_data"]

    other = "0x" + os.urandom(32).hex()
    with patch.object(timelock, "get_decryption_key", return_value=key_response(other)):
        result = json.loads(decrypt_timelock_message(identity, ciphertext))
    assert result["status"] == "error"
    assert "secret" not in json.dumps(result)


def test_decrypt_rejects_non_hex_data():
    identity = "0x" + os.urandom(32).hex()
    with patch.object(timelock, "get_decryption_key", return_value=key_response(identity)):
        result = json.loads(decrypt_timelock_message(identity, "SHUTTER_ENCRYPTED:eyJ9"))
    assert result["status"] == "error"


def test_register_identity_uses_time_endpoint():
    with patch("requests.post", return_value=api_response(200, {"message": {}})) as mock_post:
        timelock.register_identity(1800000000, "0x" + "11" * 32)
    assert mock_post.call_args.args[0] == f"{server.SHUTTER_API_BASE}/time/register_identity"
    assert mock_post.call_args.kwargs["json"] == {
        "decryptionTimestamp": 1800000000,
        "identityPrefix": "0x" + "11" * 32,
    }


def test_get_encryption_data_uses_time_endpoint():
    with patch("requests.get", return_value=api_response(200, {"message": {}})) as mock_get:
        timelock.get_encryption_data()
    assert mock_get.call_args.args[0] == f"{server.SHUTTER_API_BASE}/time/get_data_for_encryption"


@pytest.mark.parametrize("description", [
    "timestamp not reached yet, decryption key requested too early",
    "identity has not been registerd yet",
])
def test_get_decryption_key_not_released_yet(description):
    # Responses observed from the Chiado API before release / while registration is pending
    with patch("requests.get", return_value=api_response(400, {"description": description, "statusCode": 400})) as mock_get:
        assert timelock.get_decryption_key("0x" + "22" * 32) is None
        status = json.loads(check_decryption_status("0x" + "22" * 32))
    assert mock_get.call_args.args[0] == f"{server.SHUTTER_API_BASE}/time/get_decryption_key"
    assert status["status"] == "locked"


def test_get_decryption_key_other_errors_are_raised():
    body = {"description": "identity should be of length 32", "statusCode": 400}
    with patch("requests.get", return_value=api_response(400, body)):
        with pytest.raises(requests.exceptions.HTTPError):
            timelock.get_decryption_key("0x1234")
        status = json.loads(check_decryption_status("0x1234"))
    assert status["status"] == "error"


def test_get_decryption_key_released():
    identity = "0x" + "33" * 32
    body = key_response(identity)
    with patch("requests.get", return_value=api_response(200, body)):
        assert timelock.get_decryption_key(identity) == body
        status = json.loads(check_decryption_status(identity))
    assert status["status"] == "ready"
