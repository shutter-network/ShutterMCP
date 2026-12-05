#!/usr/bin/env python3
"""
Live round trip on Chiado through the MCP tool functions (skipped unless SHUTTER_LIVE=1).

timelock_encrypt registers an identity a couple of minutes ahead (the Shutter API pays
the gas), the test checks that the message is locked, waits for the keypers to release
the key and decrypts with decrypt_timelock_message. It also asks the Shutter API's
/decrypt_commitment endpoint to decrypt the same ciphertext, to show the format matches.

Run with: SHUTTER_LIVE=1 python -m pytest -s tests/test_live_chiado.py
"""

import base64
import json
import os
import sys
import time

import pytest
import requests

# Add src to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from server import SHUTTER_API_BASE, check_decryption_status, decrypt_timelock_message, timelock_encrypt

LEAD_SECONDS = int(os.getenv("SHUTTER_LEAD_SECONDS", "120"))
WAIT_TIMEOUT = int(os.getenv("SHUTTER_WAIT_TIMEOUT", "600"))


def log(event, **data):
    data.update(event=event, time=int(time.time()))
    print("LIVE", json.dumps(data), flush=True)


def as_bytes(value):
    """/decrypt_commitment returns the plaintext as JSON-encoded bytes."""
    if isinstance(value, list):
        return bytes(value)
    if value.startswith("0x"):
        return bytes.fromhex(value[2:])
    return base64.b64decode(value)


@pytest.mark.skipif(os.getenv("SHUTTER_LIVE") != "1", reason="set SHUTTER_LIVE=1 to run against Chiado")
def test_live_round_trip_on_chiado():
    message = f"ShutterMCP live round trip {int(time.time())}"
    unlock_timestamp = int(time.time()) + LEAD_SECONDS

    encrypted = json.loads(timelock_encrypt(message, str(unlock_timestamp)))
    assert encrypted["status"] == "success", encrypted
    identity = encrypted["identity"]
    ciphertext = encrypted["encrypted_data"]
    log("encrypted", message=message, unlock_timestamp=unlock_timestamp, identity=identity,
        tx_hash=encrypted["tx_hash"], ciphertext=ciphertext)
    assert ciphertext.startswith("0x03")
    assert message.encode().hex() not in ciphertext

    early_status = json.loads(check_decryption_status(identity))
    early_decrypt = json.loads(decrypt_timelock_message(identity, ciphertext))
    log("before_unlock", status=early_status["status"], decrypt_status=early_decrypt["status"])
    assert early_status["status"] == "locked", early_status
    assert early_decrypt["status"] == "locked", early_decrypt

    while time.time() < unlock_timestamp:
        time.sleep(5)
    deadline = unlock_timestamp + WAIT_TIMEOUT
    while True:
        status = json.loads(check_decryption_status(identity))
        if status["status"] != "locked" or time.time() > deadline:
            break
        time.sleep(10)
    log("after_unlock", status=status["status"], seconds_after_unlock=int(time.time()) - unlock_timestamp)
    assert status["status"] == "ready", status

    decrypted = json.loads(decrypt_timelock_message(identity, ciphertext))
    log("decrypted", status=decrypted["status"], decrypted_message=decrypted.get("decrypted_message"),
        matches=decrypted.get("decrypted_message") == message)
    assert decrypted["status"] == "success", decrypted
    assert decrypted["decrypted_message"] == message

    response = requests.get(
        f"{SHUTTER_API_BASE}/decrypt_commitment",
        params={"identity": identity, "encryptedCommitment": ciphertext},
        timeout=30,
    )
    response.raise_for_status()
    server_plaintext = as_bytes(response.json()["message"])
    log("api_decrypt_commitment", plaintext=server_plaintext.decode("utf-8", "replace"),
        matches=server_plaintext == message.encode())
    assert server_plaintext == message.encode()
