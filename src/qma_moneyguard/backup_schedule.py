"""Windows-local encrypted backup scheduling."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
from ctypes import wintypes
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy.engine import Engine

from qma_moneyguard.licensing import _device_id
from qma_moneyguard.security import encrypt_backup, sqlite_backup_bytes

FREQUENCIES = {"daily": 1, "weekly": 7, "monthly": 30}


class BackupScheduleError(ValueError):
    pass


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _crypt32():
    library = ctypes.WinDLL("crypt32", use_last_error=True)
    library.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    library.CryptProtectData.restype = wintypes.BOOL
    library.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob),
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    library.CryptUnprotectData.restype = wintypes.BOOL
    return library


def _config_path() -> Path:
    return Path(os.environ.get("QMA_BACKUP_SCHEDULE_FILE", "data/backup-schedule.json"))


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))), buffer


def _protect(value: str) -> str:
    if os.name != "nt":
        raise BackupScheduleError("Automatic backup credentials require Windows")
    incoming, keepalive = _blob(value.encode("utf-8"))
    outgoing = _DataBlob()
    crypt32 = _crypt32()
    if crypt32.CryptProtectData(
        ctypes.byref(incoming),
        "Sahar Ledger backup",
        None,
        None,
        None,
        0x01,
        ctypes.byref(outgoing),
    ):
        try:
            protected = ctypes.string_at(outgoing.pbData, outgoing.cbData)
            return "dpapi:" + base64.b64encode(protected).decode("ascii")
        finally:
            ctypes.windll.kernel32.LocalFree(outgoing.pbData)
            del keepalive
    nonce = os.urandom(12)
    key = hashlib.sha256(f"moneyguard-backup:{_device_id()}".encode()).digest()
    protected = AESGCM(key).encrypt(nonce, value.encode("utf-8"), b"QMA-BACKUP-SCHEDULE")
    return "device:" + base64.b64encode(nonce + protected).decode("ascii")


def _unprotect(value: str) -> str:
    if value.startswith("device:"):
        payload = base64.b64decode(value.removeprefix("device:"))
        key = hashlib.sha256(f"moneyguard-backup:{_device_id()}".encode()).digest()
        try:
            return (
                AESGCM(key)
                .decrypt(payload[:12], payload[12:], b"QMA-BACKUP-SCHEDULE")
                .decode("utf-8")
            )
        except (ValueError, UnicodeDecodeError) as exc:
            raise BackupScheduleError("The backup schedule belongs to another computer") from exc
    encoded = value.removeprefix("dpapi:")
    incoming, keepalive = _blob(base64.b64decode(encoded))
    outgoing = _DataBlob()
    if not _crypt32().CryptUnprotectData(
        ctypes.byref(incoming), None, None, None, None, 0x01, ctypes.byref(outgoing)
    ):
        code = ctypes.get_last_error()
        raise BackupScheduleError(f"Windows could not unlock the backup passphrase ({code})")
    try:
        return ctypes.string_at(outgoing.pbData, outgoing.cbData).decode("utf-8")
    finally:
        ctypes.windll.kernel32.LocalFree(outgoing.pbData)
        del keepalive


def _read() -> dict[str, object] | None:
    try:
        payload = json.loads(_config_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as exc:
        raise BackupScheduleError("The automatic backup settings are damaged") from exc
    if payload.get("frequency") not in FREQUENCIES or not payload.get("protected_passphrase"):
        raise BackupScheduleError("The automatic backup settings are incomplete")
    return payload


def _write(payload: dict[str, object]) -> None:
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def _public(payload: dict[str, object] | None) -> dict[str, object]:
    if not payload:
        return {
            "configured": False,
            "folder": None,
            "frequency": None,
            "last_backup_at": None,
            "next_backup_at": None,
        }
    last_raw = payload.get("last_backup_at")
    last = datetime.fromisoformat(str(last_raw)) if last_raw else None
    days = FREQUENCIES[str(payload["frequency"])]
    return {
        "configured": True,
        "folder": payload["folder"],
        "frequency": payload["frequency"],
        "last_backup_at": last_raw,
        "next_backup_at": (last + timedelta(days=days)).isoformat() if last else None,
        "last_backup_file": payload.get("last_backup_file"),
    }


def status() -> dict[str, object]:
    return _public(_read())


def configure(folder: str, frequency: str, passphrase: str) -> dict[str, object]:
    if frequency not in FREQUENCIES:
        raise BackupScheduleError("Choose daily, weekly, or monthly backups")
    if len(passphrase) < 12:
        raise BackupScheduleError("Backup passphrase must contain at least 12 characters")
    target = Path(folder).expanduser()
    try:
        target.mkdir(parents=True, exist_ok=True)
        target = target.resolve(strict=True)
        probe = target / ".moneyguard-write-test"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        raise BackupScheduleError("MoneyGuard cannot write to the selected backup folder") from exc
    previous = _read() or {}
    payload = {
        "version": 1,
        "folder": str(target),
        "frequency": frequency,
        "protected_passphrase": _protect(passphrase),
        "last_backup_at": previous.get("last_backup_at"),
        "last_backup_file": previous.get("last_backup_file"),
    }
    _write(payload)
    return _public(payload)


def run_backup(engine: Engine, *, force: bool = False) -> dict[str, object]:
    payload = _read()
    if not payload:
        raise BackupScheduleError("Configure an automatic backup folder first")
    now = datetime.now(UTC)
    last_raw = payload.get("last_backup_at")
    last = datetime.fromisoformat(str(last_raw)) if last_raw else None
    due = not last or now >= last + timedelta(days=FREQUENCIES[str(payload["frequency"])])
    if not force and not due:
        return _public(payload)
    folder = Path(str(payload["folder"]))
    folder.mkdir(parents=True, exist_ok=True)
    name = f"MoneyGuard-Backup-{now:%Y%m%d-%H%M%S}.qmabackup"
    destination, temporary = folder / name, folder / f".{name}.tmp"
    try:
        encrypted = encrypt_backup(
            sqlite_backup_bytes(engine), _unprotect(str(payload["protected_passphrase"]))
        )
        temporary.write_bytes(encrypted)
        temporary.replace(destination)
    except (OSError, ValueError) as exc:
        temporary.unlink(missing_ok=True)
        raise BackupScheduleError("The encrypted backup could not be created") from exc
    payload["last_backup_at"] = now.isoformat()
    payload["last_backup_file"] = str(destination)
    _write(payload)
    return _public(payload)

