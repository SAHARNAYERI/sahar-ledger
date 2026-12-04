"""Offline trial and prepaid activation codes.

Only code digests are shipped. This raises the effort needed to extract codes from
the executable, but an offline desktop licence can never be perfectly copy-proof.
"""

from __future__ import annotations

import calendar
import hashlib
import hmac
import json
import math
import os
import platform
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

PRIMARY_CODE_MONTHS = {
    "0395efda6c3a7696c1ac56d9174512a445cb1b7ad926cdde929a9b5d94f68f0c": 1,
    "bfce30a82714fe60798a881cb4d54261bb9566646ccae5b7750dbafe44b4ff32": 1,
    "85ba50706a6c7212595cfd954b090288309188e8631d3a6461638e64dd385937": 1,
    "4b0123920f10d972131d605c9d8db4e117afd725590d96627de38e14feec2970": 1,
    "5d741085773c09fcaa88f86f1b3aa9c0416c0c905ac4fd975adc99e8554547f0": 1,
    "aa6fad7d26663f61f0e0157d6be4ab192c9315e6e0e0f601f0ea92496e9da203": 3,
    "bc2a9da2467ba1883438ce6815b47946e502d15eb4e9f4f557a22e8c3f984181": 3,
    "0815740a1d5c8d9387958e637a5d59146fd464737db49a4372c025394e3f354d": 3,
    "30628debdf7501d2970644702ab2756173269de02e2eac107254095f462b1093": 3,
    "44a4f04da6cd4d53467e9b7fd4c8c31faee347a7628183ed78aa477a744c35d2": 3,
    "fa38c9dd1231b154fdc8d38440de11dab2e73af439db6b60c71cfdc9cee89c0e": 6,
    "e00ee3de2cf0da418d62897ee1fc04ea4b249836939b05c0931ffa2484eb8c7a": 6,
    "5ebe0bc6c5f92b5df7f9e681196cebc23cf441818111902d20d396507808146e": 6,
    "e1ec966be638c237f72b974ab6a2b95bcf74db3c434bef93311afe537e3bc34a": 6,
    "5c1543f0c3792395fee03cf75da175f8ef53318aa293e24ee51040151c0cece9": 6,
    "d5b23862dd373fdfc4fc842c5aa8b6e153e3b4db19f5619acf1918439bef7212": 12,
    "3f6cf9b9c9917799d258801b85deec19bf2ac6a74184025e2ef87018ef21cdae": 12,
    "5b4142fb24206f2e2006cfaccfbd0d427ee24527ca204f28df27952f7f5c6d62": 12,
    "d95e8c642639afb64d611526b9e765aff7af9ede50cc4c7f5e6e3f41311f0299": 12,
    "033b32ef2de1922016fc6405a20625c28deba0538fb4c207d7a49a04bad137ce": 12,
}

# Previously issued codes remain valid so an upgrade never removes paid access.
LEGACY_CODE_MONTHS = {
    "072fb29577d5aa923a741b80eb4b8dd19cf2af0e07032b04bfd1dd08756aebd6": 6,
    "0529044571c97ef72c12c4d709762363fbaefa7a0e1d78f02b6a2dc4987a87c2": 6,
    "ab9877182e979931efbab67926ee4dea7d87e5c3dcf9ebf43785ee69b6ab3848": 6,
    "2a608d2e91d8e0cfe06a2d4f0fe1f3ea9237e05eb03d0936f1a25948e5d4e563": 6,
    "8b61c5562c732913a82203595c028d597ad0c58d67cac4ec53ca3ef69d169d38": 6,
    "b5b82d2565705e59d526495d92db88660267864a9eefd9c4ec2a560f58f1f173": 6,
    "6d2f80188e64fc6c7b229cfafcd0b61e60118817c2840e65c362661be9b159b8": 6,
    "60a17688f1be4d8ce67f3fc30b2ba9a2c2a81d09e5ecd0ce77b79b3f221fb969": 6,
    "f261f4d46805c1526ae24ae9fc9769eb7cce573e78e6329239bb76767a37baf3": 6,
    "788ce1783b8eae8eed5fbabc72af0ca8f81ac6f6db5de35169865008d33d004d": 6,
    "6da207be2e5faf1c72c41bfc0d461aa64cb46cd9341291237c388cbd4d3b5450": 12,
    "4a21fb63e60b5238f78887cbcfadbd5c3c41e675e3afad64325fb35975e5b638": 12,
    "d52cb0e33450ed3aebed2a505452e1c23e39d906d19e6e9ac44f60a3b614cc45": 12,
    "52c6a122dd74a87fc7cbe98e7cc02aa47ce8059e6fb7095f7a3e2246f2c00272": 12,
    "86ada3a7e15e2fb46874140b6c76fe1d81d5a743b54aff6105896aad25fd1535": 12,
    "ceb2e9a5067eb8d64f6c2055c81f89aa7a15c7de4b347ce40057fda7c3837831": 12,
    "2116622bd5f4532650e7b17baa5d6b566ca8a837e3281b4c628d68ea7706e24c": 12,
    "1bc9073962a73c467eb551e13e71d339766b8b45e719c63bd920b19061d809f6": 12,
    "281d6405a6c329dcc7a5c444adc37f564a42dbdff7284c4cbd03d9b6407113e6": 12,
    "d424d73441f6e28e18cda7c7d0d0847af804f965fd3f88a8a04ea9587e66c909": 12,
}
CODE_MONTHS = PRIMARY_CODE_MONTHS | LEGACY_CODE_MONTHS
_INTEGRITY_KEY = b"qma-moneyguard-v1-offline-license-integrity-2026"
_REGISTRY_PATH = r"Software\QMA\MoneyGuardLicense"


class LicenseError(ValueError):
    pass


def _path() -> Path:
    path = Path(os.environ.get("QMA_LICENSE_FILE", "data/license.json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _device_id() -> str:
    override = os.environ.get("QMA_DEVICE_ID")
    if override:
        return hashlib.sha256(override.encode()).hexdigest()
    raw = ""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
            ) as key:
                raw = str(winreg.QueryValueEx(key, "MachineGuid")[0])
        except OSError:
            raw = ""
    if not raw:
        for candidate in (Path("/etc/machine-id"), Path("/var/lib/dbus/machine-id")):
            try:
                raw = candidate.read_text(encoding="utf-8").strip()
                if raw:
                    break
            except OSError:
                continue
    raw = raw or f"{platform.node()}:{uuid.getnode()}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _integrity_key() -> bytes:
    return hmac.new(_INTEGRITY_KEY, _device_id().encode(), hashlib.sha256).digest()


def _canonical(state: dict[str, Any]) -> bytes:
    unsigned = {key: value for key, value in state.items() if key != "signature"}
    return json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode()


def _sign(state: dict[str, Any], key: bytes | None = None) -> str:
    return hmac.new(key or _integrity_key(), _canonical(state), hashlib.sha256).hexdigest()


def _ledger_file() -> Path:
    path = Path(os.environ.get("QMA_LICENSE_LEDGER_FILE", "data/license-ledger.json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _read_ledger_raw() -> str | None:
    if sys.platform == "win32" and "QMA_LICENSE_LEDGER_FILE" not in os.environ:
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REGISTRY_PATH) as key:
                return str(winreg.QueryValueEx(key, "Ledger")[0])
        except OSError:
            return None
    try:
        return _ledger_file().read_text(encoding="utf-8")
    except OSError:
        return None


def _write_ledger_raw(value: str) -> None:
    if sys.platform == "win32" and "QMA_LICENSE_LEDGER_FILE" not in os.environ:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _REGISTRY_PATH) as key:
            winreg.SetValueEx(key, "Ledger", 0, winreg.REG_SZ, value)
        return
    path, temporary = _ledger_file(), _ledger_file().with_suffix(".tmp")
    temporary.write_text(value, encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def _load_ledger() -> dict[str, Any] | None:
    raw = _read_ledger_raw()
    if not raw:
        return None
    try:
        ledger = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LicenseError("The device licence ledger is damaged") from exc
    signature = str(ledger.pop("signature", ""))
    if not hmac.compare_digest(signature, _sign(ledger)):
        raise LicenseError("The device licence ledger failed its integrity check")
    if ledger.get("device_id") != _device_id():
        raise LicenseError("The device licence ledger belongs to another computer")
    return ledger


def _save_ledger(state: dict[str, Any]) -> None:
    ledger = {
        "version": 2,
        "device_id": _device_id(),
        "trial_started_at": state["trial_started_at"],
        "expires_at": state.get("expires_at"),
        "redeemed": sorted(set(state.get("redeemed", []))),
        "last_seen_at": state["last_seen_at"],
        "email": state.get("email"),
    }
    ledger["signature"] = _sign(ledger)
    _write_ledger_raw(json.dumps(ledger, sort_keys=True))


def _save(state: dict[str, Any]) -> None:
    state["version"] = 2
    state["device_id"] = _device_id()
    state["signature"] = _sign(state)
    path, temporary = _path(), _path().with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)
    _save_ledger(state)


def _new(now: datetime) -> dict[str, Any]:
    ledger = _load_ledger()
    state = (
        {
            key: ledger.get(key)
            for key in (
                "version",
                "device_id",
                "trial_started_at",
                "expires_at",
                "redeemed",
                "last_seen_at",
                "email",
            )
        }
        if ledger
        else {
            "version": 2,
            "device_id": _device_id(),
            "trial_started_at": now.isoformat(),
            "expires_at": None,
            "redeemed": [],
            "last_seen_at": now.isoformat(),
            "email": None,
        }
    )
    _save(state)
    return state


def _load(now: datetime) -> dict[str, Any]:
    if not _path().exists():
        return _new(now)
    try:
        state = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LicenseError("The local licence file is damaged") from exc
    signature = str(state.pop("signature", ""))
    current_valid = hmac.compare_digest(signature, _sign(state))
    legacy_valid = state.get("version") == 1 and hmac.compare_digest(
        signature, _sign(state, _INTEGRITY_KEY)
    )
    if not current_valid and not legacy_valid:
        raise LicenseError("The local licence file failed its integrity check")
    if state.get("device_id") not in (None, _device_id()):
        raise LicenseError("This licence file belongs to another computer")
    if legacy_valid:
        _save(state)
    return state


def _add_months(value: datetime, months: int) -> datetime:
    month_index = value.month - 1 + months
    year, month = value.year + month_index // 12, month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def status(now: datetime | None = None) -> dict[str, Any]:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    state = _load(now)
    last_seen = datetime.fromisoformat(state["last_seen_at"])
    if now < last_seen - timedelta(hours=24):
        return {
            "active": False,
            "kind": "clock_error",
            "days_remaining": 0,
            "expires_at": None,
            "email": state.get("email"),
            "message": "The computer clock appears to have moved backwards.",
        }
    paid = datetime.fromisoformat(state["expires_at"]) if state.get("expires_at") else None
    trial_end = datetime.fromisoformat(state["trial_started_at"]) + timedelta(days=15)
    effective_end, kind = (paid, "subscription") if paid else (trial_end, "trial")
    active = now < effective_end
    state["last_seen_at"] = now.isoformat()
    _save(state)
    return {
        "active": active,
        "kind": kind if active else "expired",
        "days_remaining": max(0, math.ceil((effective_end - now).total_seconds() / 86400)),
        "expires_at": effective_end.isoformat(),
        "email": state.get("email"),
        "message": "Licence active" if active else "Your access period has ended.",
    }


def activate(code: str, email: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    normalized = "".join(code.upper().split())
    digest = hashlib.sha256(normalized.encode()).hexdigest()
    months = CODE_MONTHS.get(digest)
    if not months:
        raise LicenseError("This activation code is not valid")
    state = _load(now)
    ledger = _load_ledger()
    redeemed_on_device = set(state["redeemed"]) | set((ledger or {}).get("redeemed", []))
    if digest in redeemed_on_device:
        raise LicenseError("This activation code has already been used on this device")
    current_end = datetime.fromisoformat(state["expires_at"]) if state.get("expires_at") else None
    base = max(now, current_end) if current_end else now
    new_end = _add_months(base, months)
    state["expires_at"] = new_end.isoformat()
    state["last_seen_at"] = now.isoformat()
    state["redeemed"].append(digest)
    state["email"] = email or state.get("email")
    _save(state)
    result = status(now)
    result["months_added"] = months
    return result
