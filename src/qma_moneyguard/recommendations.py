"""Explainable recommendations assembled from deterministic local finance signals."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from qma_moneyguard.leaks import LeakFinding


@dataclass(frozen=True)
class Recommendation:
    id: str
    kind: str
    title: str
    summary: str
    why_it_matters: str
    evidence: tuple[str, ...]
    confidence: Decimal
    severity: str
    monthly_impact: Decimal
    annual_impact: Decimal
    actions: tuple[str, ...]
    transaction_ids: tuple[UUID, ...] = ()


def _id(kind: str, evidence: tuple[str, ...]) -> str:
    digest = hashlib.sha256(f"{kind}|{'|'.join(evidence)}".encode()).hexdigest()[:16]
    return f"rec_{digest}"


def from_leak(finding: LeakFinding) -> Recommendation:
    merchant = finding.merchant.title()
    labels = {
        "subscription": (
            f"Review recurring payment to {merchant}",
            "Recurring charges can continue unnoticed even when the service is no longer useful.",
            ("Keep it", "Mark as expected", "Remind me next month", "Open related transactions"),
            Decimal("0.94"),
        ),
        "duplicate_charge": (
            f"Possible duplicate charge at {merchant}",
            (
                "Two identical same-day charges may indicate a duplicate payment "
                "or an accidental import."
            ),
            ("Compare receipts", "Mark both as valid", "Delete duplicate", "Contact merchant"),
            Decimal("0.97"),
        ),
        "price_creep": (
            f"Price increased at {merchant}",
            "Small repeated price increases can have a meaningful annual effect.",
            ("Compare prior charges", "Accept new price", "Set a spending limit"),
            Decimal("0.88"),
        ),
        "bill_increase": (
            f"Your {merchant} bill increased",
            "A fixed bill changed compared with its recent history and may be worth checking.",
            ("View bill history", "Check invoice", "Set a reminder", "Accept new amount"),
            Decimal("0.91"),
        ),
        "unusual_spend": (
            f"Unusual spending at {merchant}",
            "The latest amount is materially above your own history for this merchant.",
            ("Review transaction", "Mark as expected", "Report incorrect category"),
            Decimal("0.86"),
        ),
    }
    title, why, actions, confidence = labels[str(finding.type)]
    evidence = (
        finding.explanation,
        f"Amount involved: {finding.amount:.2f}",
        f"Related transactions: {len(finding.transaction_ids)}",
    )
    monthly = (
        finding.estimated_annual_impact / Decimal("12")
        if finding.estimated_annual_impact
        else finding.amount
    ).quantize(Decimal("0.01"))
    return Recommendation(
        id=_id(str(finding.type), (finding.merchant.casefold(),)),
        kind=str(finding.type),
        title=title,
        summary=finding.explanation,
        why_it_matters=why,
        evidence=evidence,
        confidence=confidence,
        severity=finding.severity,
        monthly_impact=monthly,
        annual_impact=finding.estimated_annual_impact.quantize(Decimal("0.01")),
        actions=actions,
        transaction_ids=finding.transaction_ids,
    )


def from_benchmark(item: dict[str, object]) -> Recommendation | None:
    status = str(item["status"])
    if status not in {"above_typical", "over_limit"}:
        return None
    category = str(item["category"]).replace("_", " ").title()
    amount = Decimal(str(item["amount"]))
    normal_value = item.get("personal_normal")
    normal = Decimal(str(normal_value)) if normal_value is not None else None
    impact = max(Decimal("0"), amount - normal) if normal is not None else Decimal("0")
    evidence = (
        f"This month: {amount:.2f}",
        f"Personal normal: {normal:.2f}" if normal is not None else "Not enough personal history",
        f"Share of income: {item.get('income_share') or 0}%",
    )
    return Recommendation(
        id=_id(f"benchmark:{item['category']}", (str(item["category"]),)),
        kind="category_over_limit" if status == "over_limit" else "category_above_typical",
        title=f"Review {category} spending",
        summary=(
            "Spending passed your chosen limit."
            if status == "over_limit"
            else "Spending is above the expected range for this month."
        ),
        why_it_matters=(
            "Comparing with both your own history and a broad benchmark helps avoid "
            "one-size-fits-all advice."
        ),
        evidence=evidence,
        confidence=Decimal("0.92") if normal is not None else Decimal("0.70"),
        severity="medium",
        monthly_impact=impact.quantize(Decimal("0.01")),
        annual_impact=(impact * Decimal("12")).quantize(Decimal("0.01")),
        actions=("View category", "Set or change limit", "Mark as expected this month"),
    )


def build_recommendations(
    leaks: list[LeakFinding], benchmarks: list[dict[str, object]]
) -> list[Recommendation]:
    recommendations = [from_leak(item) for item in leaks]
    recommendations.extend(
        recommendation
        for item in benchmarks
        if (recommendation := from_benchmark(item)) is not None
    )
    severity_order = {"high": 0, "medium": 1, "low": 2}
    return sorted(
        recommendations,
        key=lambda item: (severity_order.get(item.severity, 3), -item.annual_impact),
    )
