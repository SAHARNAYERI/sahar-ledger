import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import tempfile
import time
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from sqlalchemy.engine import Engine

MAGIC = b"QMABK1"
_SESSIONS: dict[str, float] = {}
SESSION_SECONDS = 30 * 60


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    if len(passphrase) < 12:
        raise ValueError("Passphrase must contain at least 12 characters")
    return Scrypt(salt=salt, length=32, n=2**14, r=8, p=1).derive(passphrase.encode("utf-8"))


def encrypt_backup(data: bytes, passphrase: str) -> bytes:
    salt, nonce = os.urandom(16), os.urandom(12)
    ciphertext = AESGCM(_derive_key(passphrase, salt)).encrypt(nonce, data, MAGIC)
    return MAGIC + salt + nonce + ciphertext


def decrypt_backup(data: bytes, passphrase: str) -> bytes:
    if not data.startswith(MAGIC) or len(data) < 50:
        raise ValueError("Not a QMA encrypted backup")
    salt, nonce, ciphertext = data[6:22], data[22:34], data[34:]
    return AESGCM(_derive_key(passphrase, salt)).decrypt(nonce, ciphertext, MAGIC)


def sqlite_backup_bytes(engine: Engine) -> bytes:
    raw = engine.raw_connection()
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as temporary:
        path = Path(temporary.name)
    try:
        target = sqlite3.connect(path)
        try:
            raw.driver_connection.backup(target)
        finally:
            target.close()
            raw.close()
        return path.read_bytes()
    finally:
        path.unlink(missing_ok=True)


def lock_file() -> Path:
    return Path(os.environ.get("QMA_LOCK_FILE", "data/app-lock.json"))


def lock_is_configured() -> bool:
    return lock_file().is_file()


def _verifier(secret: str) -> dict[str, str]:
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        secret.encode("utf-8"), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024
    )
    return {
        "salt": base64.b64encode(salt).decode("ascii"),
        "digest": base64.b64encode(digest).decode("ascii"),
    }


def _verify(secret: str, verifier: dict[str, str]) -> bool:
    salt = base64.b64decode(verifier["salt"])
    expected = base64.b64decode(verifier["digest"])
    actual = hashlib.scrypt(
        secret.encode("utf-8"), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024
    )
    return hmac.compare_digest(actual, expected)


def _read_lock() -> dict:
    payload = json.loads(lock_file().read_text(encoding="utf-8"))
    if payload.get("version") == 1:
        payload = {
            "version": 2,
            "email": None,
            "password": {"salt": payload["salt"], "digest": payload["digest"]},
            "pin": None,
        }
        _write_lock(payload)
    return payload


def _write_lock(payload: dict) -> None:
    path = lock_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload), encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def _normalized_pin(pin: str) -> str:
    value = pin
    if len(value) not in (4, 6) or not value.isascii() or not value.isdigit():
        raise ValueError("PIN must contain exactly 4 or 6 digits")
    return value


def configure_local_identity(email: str | None, password: str, pin: str | None = None) -> None:
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters")
    if len(password) > 4096:
        raise ValueError("Password is too long")
    normalized_email = email.strip().casefold() if email else None
    if normalized_email and ("@" not in normalized_email or len(normalized_email) > 254):
        raise ValueError("Enter a valid email address")
    normalized_pin = _normalized_pin(pin) if pin else None
    _write_lock(
        {
            "version": 2,
            "email": normalized_email,
            "password": _verifier(password),
            "pin": _verifier(normalized_pin) if normalized_pin else None,
        }
    )


def configure_app_password(password: str) -> None:
    configure_local_identity(None, password)


def verify_app_password(password: str) -> bool:
    try:
        return _verify(password, _read_lock()["password"])
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return False


def verify_app_credential(credential: str) -> bool:
    try:
        payload = _read_lock()
        if _verify(credential, payload["password"]):
            return True
        pin = payload.get("pin")
        normalized = credential
        return bool(
            pin and normalized.isascii() and normalized.isdigit() and _verify(normalized, pin)
        )
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return False


def local_identity_status() -> dict[str, object]:
    try:
        payload = _read_lock()
        return {"email": payload.get("email"), "pin_configured": bool(payload.get("pin"))}
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return {"email": None, "pin_configured": False}


def configure_pin(current_password: str, pin: str | None) -> None:
    if not verify_app_password(current_password):
        raise ValueError("Current password is incorrect")
    payload = _read_lock()
    normalized = _normalized_pin(pin) if pin else None
    payload["pin"] = _verifier(normalized) if normalized else None
    _write_lock(payload)
    revoke_all_unlock_sessions()


def create_unlock_session() -> str:
    token = secrets.token_urlsafe(32)
    _SESSIONS[token] = time.time() + SESSION_SECONDS
    return token


def valid_unlock_session(token: str | None) -> bool:
    if not token:
        return False
    expires = _SESSIONS.get(token, 0)
    if expires <= time.time():
        _SESSIONS.pop(token, None)
        return False
    _SESSIONS[token] = time.time() + SESSION_SECONDS
    return True


def revoke_unlock_session(token: str | None) -> None:
    if token:
        _SESSIONS.pop(token, None)


def revoke_all_unlock_sessions() -> None:
    _SESSIONS.clear()


def change_app_password(current_password: str, new_password: str) -> None:
    if not verify_app_password(current_password):
        raise ValueError("Current password is incorrect")
    if hmac.compare_digest(current_password.encode("utf-8"), new_password.encode("utf-8")):
        raise ValueError("New password must be different")
    if len(new_password) < 12 or len(new_password) > 4096:
        raise ValueError("New password is not valid")
    payload = _read_lock()
    payload["password"] = _verifier(new_password)
    _write_lock(payload)
    revoke_all_unlock_sessions()
