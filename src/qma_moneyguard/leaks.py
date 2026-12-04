import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from itertools import pairwise
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from qma_moneyguard.db import Transaction
from qma_moneyguard.domain import LeakType, TransactionType


@dataclass(frozen=True)
class LeakFinding:
    type: LeakType
    merchant: str
    severity: str
    amount: Decimal
    estimated_annual_impact: Decimal
    transaction_ids: tuple[UUID, ...]
    explanation: str


def _merchant(value: str | None) -> str:
    return " ".join((value or "Unknown merchant").lower().split())


class LeakDetectionService:
    def __init__(self, session: Session):
        self.session = session

    def _expenses(
        self, profile_id: UUID, start: datetime | None = None, end: datetime | None = None
    ) -> list[Transaction]:
        query = select(Transaction).where(
            Transaction.profile_id == profile_id, Transaction.type == TransactionType.EXPENSE
        )
        if start:
            query = query.where(Transaction.occurred_at >= start)
        if end:
            query = query.where(Transaction.occurred_at < end)
        return list(self.session.scalars(query.order_by(Transaction.occurred_at)))

    def analyze(
        self, profile_id: UUID, start: datetime | None = None, end: datetime | None = None
    ) -> list[LeakFinding]:
        expenses = self._expenses(profile_id, start, end)
        grouped: dict[str, list[Transaction]] = defaultdict(list)
        for transaction in expenses:
            grouped[_merchant(transaction.merchant)].append(transaction)
        findings = self._duplicates(expenses)
        for merchant, transactions in grouped.items():
            findings.extend(self._recurring(merchant, transactions))
            finding = self._price_creep(merchant, transactions)
            if finding:
                findings.append(finding)
        findings.extend(self._unusual(grouped))
        return sorted(
            findings,
            key=lambda finding: (finding.severity != "high", -finding.estimated_annual_impact),
        )

    def _duplicates(self, expenses: list[Transaction]) -> list[LeakFinding]:
        grouped: dict[tuple[str, Decimal, str], list[Transaction]] = defaultdict(list)
        for transaction in expenses:
            grouped[
                (
                    _merchant(transaction.merchant),
                    transaction.amount,
                    transaction.occurred_at.date().isoformat(),
                )
            ].append(transaction)
        return [
            LeakFinding(
                LeakType.DUPLICATE_CHARGE,
                merchant,
                "high",
                amount,
                amount,
                tuple(tx.id for tx in txs),
                f"{len(txs)} matching charges occurred on the same day",
            )
            for (merchant, amount, _), txs in grouped.items()
            if len(txs) > 1
        ]

    def _recurring(self, merchant: str, txs: list[Transaction]) -> list[LeakFinding]:
        if len(txs) < 3:
            return []
        gaps = [
            (right.occurred_at.date() - left.occurred_at.date()).days
            for left, right in pairwise(txs)
        ]
        stable_amount = max(Decimal(tx.amount) for tx in txs) - min(
            Decimal(tx.amount) for tx in txs
        ) <= max(Decimal("1"), Decimal(txs[-1].amount) * Decimal("0.10"))
        if not stable_amount or not gaps:
            return []
        median_gap = statistics.median(gaps)
        if not (25 <= median_gap <= 35 or 350 <= median_gap <= 380):
            return []
        annual_factor = Decimal("12") if median_gap < 100 else Decimal("1")
        amount = Decimal(txs[-1].amount)
        return [
            LeakFinding(
                LeakType.SUBSCRIPTION,
                merchant,
                "medium",
                amount,
                amount * annual_factor,
                tuple(tx.id for tx in txs),
                f"Recurring charge approximately every {median_gap:g} days",
            )
        ]

    def _price_creep(self, merchant: str, txs: list[Transaction]) -> LeakFinding | None:
        if len(txs) < 3:
            return None
        prior = sum((Decimal(tx.amount) for tx in txs[:-1]), Decimal("0")) / len(txs[:-1])
        latest = Decimal(txs[-1].amount)
        increase = latest - prior
        if prior <= 0 or increase / prior < Decimal("0.05"):
            return None
        leak_type = LeakType.BILL_INCREASE if txs[-1].is_fixed else LeakType.PRICE_CREEP
        return LeakFinding(
            leak_type,
            merchant,
            "medium",
            increase,
            increase * Decimal("12"),
            tuple(tx.id for tx in txs[-3:]),
            f"Latest charge is {increase / prior * 100:.1f}% above the prior average",
        )

    def _unusual(self, grouped: dict[str, list[Transaction]]) -> list[LeakFinding]:
        findings = []
        for merchant, txs in grouped.items():
            if len(txs) < 4:
                continue
            amounts = [float(tx.amount) for tx in txs[:-1]]
            deviation = statistics.pstdev(amounts)
            latest, baseline = Decimal(txs[-1].amount), Decimal(str(statistics.mean(amounts)))
            threshold = baseline + Decimal(str(max(3 * deviation, float(baseline) * 0.5)))
            if latest > threshold:
                findings.append(
                    LeakFinding(
                        LeakType.UNUSUAL_SPEND,
                        merchant,
                        "high",
                        latest - baseline,
                        latest - baseline,
                        (txs[-1].id,),
                        "Latest charge is materially above this merchant's history",
                    )
                )
        return findings
