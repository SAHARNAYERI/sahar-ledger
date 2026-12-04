"""Small, deterministic offline parser for everyday transaction sentences."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from qma_moneyguard.categorization import suggest_category

AMOUNT_RE = re.compile(
    r"(?<!\d)(?:[$]\s*)?([0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?)" r"(?:\s*(?:cad|usd|\$))?",
    re.IGNORECASE,
)
ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4}-\d{1,2}-\d{1,2})(?!\d)")
SLASH_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{2,4})(?!\d)")
INCOME_WORDS = (
    "income",
    "salary",
    "payroll",
    "paid me",
    "deposit",
)
REFUND_WORDS = ("refund", "reimbursement", "cashback")


class NaturalEntryError(ValueError):
    pass


@dataclass(frozen=True)
class NaturalTransaction:
    amount: Decimal
    occurred_at: datetime
    transaction_type: str
    merchant: str
    category_code: str | None
    confidence: Decimal
    explanation: tuple[str, ...]


def _amount(text: str) -> Decimal:
    without_dates = SLASH_DATE_RE.sub("", ISO_DATE_RE.sub("", text))
    candidates: list[Decimal] = []
    for match in AMOUNT_RE.finditer(without_dates):
        raw = match.group(1).replace(",", "")
        try:
            candidates.append(Decimal(raw))
        except InvalidOperation:
            continue
    if not candidates:
        raise NaturalEntryError("I could not find an amount. Example: yesterday clothing $50")
    return max(candidates)


def _date(text: str, country: str, timezone: str, now: datetime | None) -> tuple[datetime, str]:
    zone = ZoneInfo(timezone)
    current = (now or datetime.now(zone)).astimezone(zone)
    lowered = text.casefold()
    if "day before yesterday" in lowered:
        return (current - timedelta(days=2)).replace(
            hour=12, minute=0, second=0, microsecond=0
        ), "relative date: day before yesterday"
    if "yesterday" in lowered:
        return (current - timedelta(days=1)).replace(
            hour=12, minute=0, second=0, microsecond=0
        ), "relative date: yesterday"
    if "today" in lowered:
        return current.replace(hour=12, minute=0, second=0, microsecond=0), "relative date: today"
    iso = ISO_DATE_RE.search(text)
    if iso:
        try:
            value = datetime.strptime(iso.group(1), "%Y-%m-%d").replace(tzinfo=zone, hour=12)
            return value, "explicit ISO date"
        except ValueError as exc:
            raise NaturalEntryError("The entered date is not valid") from exc
    slash = SLASH_DATE_RE.search(text)
    if slash:
        first, second, year = (int(value) for value in slash.groups())
        year = year + 2000 if year < 100 else year
        month, day = (first, second) if country == "US" else (second, first)
        try:
            return datetime(year, month, day, 12, tzinfo=zone), "explicit local-format date"
        except ValueError as exc:
            raise NaturalEntryError("The entered date is not valid") from exc
    return (
        current.replace(hour=12, minute=0, second=0, microsecond=0),
        "no date supplied; used today",
    )


def parse_natural_transaction(
    text: str, country: str, timezone: str, now: datetime | None = None
) -> NaturalTransaction:
    cleaned = " ".join(text.strip().split())
    if len(cleaned) < 3:
        raise NaturalEntryError("Please include what happened and the amount")
    amount = _amount(cleaned)
    occurred_at, date_reason = _date(cleaned, country, timezone, now)
    lowered = cleaned.casefold()
    if any(word in lowered for word in REFUND_WORDS):
        transaction_type, type_reason = "refund", "refund wording detected"
    elif any(word in lowered for word in INCOME_WORDS):
        transaction_type, type_reason = "income", "income wording detected"
    else:
        transaction_type, type_reason = "expense", "no income wording; treated as expense"
    suggestion = suggest_category(cleaned, cleaned) if transaction_type == "expense" else None
    confidence = Decimal("0.90") if suggestion else Decimal("0.75")
    explanation = [date_reason, type_reason, "largest monetary value used as amount"]
    if suggestion:
        explanation.append(suggestion.reason)
    return NaturalTransaction(
        amount=amount,
        occurred_at=occurred_at,
        transaction_type=transaction_type,
        merchant=cleaned[:180],
        category_code=suggestion.category_code if suggestion else None,
        confidence=confidence,
        explanation=tuple(explanation),
    )
