import json
import statistics
from collections import defaultdict
from decimal import Decimal
from importlib.resources import files
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from qma_moneyguard.db import Profile, SpendingLimit, Transaction
from qma_moneyguard.domain import TransactionType
from qma_moneyguard.services import ZERO, _ratio, _round, month_bounds, shift_month


def load_benchmarks(country: str, year: int = 2026) -> dict:
    resource = files("qma_moneyguard.benchmarkpacks").joinpath(country.lower(), f"{year}.json")
    if not resource.is_file():
        raise ValueError(f"No benchmark pack for {country}/{year}")
    return json.loads(resource.read_text(encoding="utf-8"))


def parent_category(code: str) -> str:
    return code.split(".", 1)[0]


class BenchmarkService:
    def __init__(self, session: Session):
        self.session = session

    def report(self, profile_id: UUID, month: str) -> list[dict[str, object]]:
        profile = self.session.get(Profile, profile_id)
        if not profile:
            raise ValueError("Profile not found")
        pack = load_benchmarks(profile.country)
        start, end = month_bounds(month)
        txs = list(
            self.session.scalars(
                select(Transaction).where(
                    Transaction.profile_id == profile_id,
                    Transaction.occurred_at >= start,
                    Transaction.occurred_at < end,
                )
            )
        )
        income = sum(
            (
                Decimal(tx.amount)
                for tx in txs
                if tx.type in (TransactionType.INCOME, TransactionType.REFUND)
            ),
            ZERO,
        )
        grouped: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for tx in txs:
            if tx.type == TransactionType.EXPENSE and tx.category:
                grouped[parent_category(tx.category.code)] += Decimal(tx.amount)
        history = self._history(profile_id, month)
        limits = {
            item.category_code: item.monthly_limit
            for item in self.session.scalars(
                select(SpendingLimit).where(
                    SpendingLimit.profile_id == profile_id, SpendingLimit.enabled.is_(True)
                )
            )
        }
        result = []
        for category, amount in sorted(grouped.items()):
            low, high = pack["categories"].get(category, (0, 100))
            share = _ratio(amount, income)
            normal = history.get(category)
            limit = limits.get(category)
            status = (
                "above_typical"
                if share is not None and share > Decimal(str(high))
                else (
                    "below_typical"
                    if share is not None and share < Decimal(str(low))
                    else "typical"
                )
            )
            if limit is not None and amount > limit:
                status = "over_limit"
            result.append(
                {
                    "category": category,
                    "amount": _round(amount),
                    "income_share": share,
                    "benchmark_low": Decimal(str(low)),
                    "benchmark_high": Decimal(str(high)),
                    "personal_normal": normal,
                    "monthly_limit": limit,
                    "status": status,
                }
            )
        return result

    def _history(self, profile_id: UUID, month: str) -> dict[str, Decimal]:
        values: dict[str, list[Decimal]] = defaultdict(list)
        for offset in range(1, 7):
            start, end = month_bounds(shift_month(month, -offset))
            grouped: dict[str, Decimal] = defaultdict(lambda: ZERO)
            for tx in self.session.scalars(
                select(Transaction).where(
                    Transaction.profile_id == profile_id,
                    Transaction.type == TransactionType.EXPENSE,
                    Transaction.occurred_at >= start,
                    Transaction.occurred_at < end,
                )
            ):
                if tx.category:
                    grouped[parent_category(tx.category.code)] += Decimal(tx.amount)
            for category, amount in grouped.items():
                values[category].append(amount)
        return {
            category: _round(Decimal(str(statistics.median(amounts))))
            for category, amounts in values.items()
            if len(amounts) >= 2
        }

    def set_limit(self, profile_id: UUID, category_code: str, amount: Decimal) -> SpendingLimit:
        limit = self.session.scalar(
            select(SpendingLimit).where(
                SpendingLimit.profile_id == profile_id, SpendingLimit.category_code == category_code
            )
        )
        if limit:
            limit.monthly_limit, limit.enabled = amount, True
        else:
            limit = SpendingLimit(
                profile_id=profile_id, category_code=category_code, monthly_limit=amount
            )
            self.session.add(limit)
        self.session.commit()
        return limit
