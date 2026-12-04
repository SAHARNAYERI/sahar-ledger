from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from qma_moneyguard.db import Account, Profile, Transaction
from qma_moneyguard.domain import AccountType, SpendingNature, TransactionType
from qma_moneyguard.services import (
    ZERO,
    AnalyticsService,
    _ratio,
    _round,
    month_bounds,
    shift_month,
)


def account_balance(account: Account, transactions: list[Transaction]) -> Decimal:
    balance = Decimal(account.opening_balance)
    for transaction in transactions:
        amount = Decimal(transaction.amount)
        if transaction.account_id == account.id:
            if transaction.type in (TransactionType.INCOME, TransactionType.REFUND):
                balance += amount
            elif transaction.type in (TransactionType.EXPENSE, TransactionType.TRANSFER):
                balance -= amount
        if transaction.transfer_account_id == account.id:
            balance += amount
    return _round(balance)


class AdvancedFinanceService:
    def __init__(self, session: Session):
        self.session = session
        self.analytics = AnalyticsService(session)

    def overview(
        self,
        profile_id: UUID,
        month: str,
        planned_spending: Decimal = ZERO,
        tax_reserve: Decimal = ZERO,
        emergency_target_months: Decimal = Decimal("6"),
    ) -> dict[str, object]:
        profile = self.session.get(Profile, profile_id)
        if not profile:
            raise ValueError("Profile not found")
        monthly = self.analytics.monthly(profile_id, month)
        accounts = list(
            self.session.scalars(select(Account).where(Account.profile_id == profile_id))
        )
        _, end = month_bounds(month)
        transactions = list(
            self.session.scalars(
                select(Transaction).where(
                    Transaction.profile_id == profile_id, Transaction.occurred_at < end
                )
            )
        )
        balances = {account.id: account_balance(account, transactions) for account in accounts}
        liquid = sum(
            (
                max(ZERO, balances[account.id])
                for account in accounts
                if account.type in (AccountType.CHECKING, AccountType.SAVINGS, AccountType.CASH)
            ),
            ZERO,
        )
        debt = sum(
            (
                max(ZERO, -balances[account.id])
                for account in accounts
                if account.type in (AccountType.CREDIT, AccountType.LOAN)
            ),
            ZERO,
        )
        essential_average = self._essential_average(profile_id, month)
        emergency_months = liquid / essential_average if essential_average else None
        emergency_target = essential_average * emergency_target_months
        safe = max(
            ZERO,
            Decimal(monthly["money_kept"]) - planned_spending - tax_reserve,
        )
        return {
            "profile_id": profile_id,
            "month": month,
            "currency": profile.currency,
            "safe_to_spend": _round(safe),
            "planned_spending": _round(planned_spending),
            "tax_reserve": _round(tax_reserve),
            "liquid_balance": _round(liquid),
            "total_debt": _round(debt),
            "debt_to_income_ratio": _ratio(debt, Decimal(monthly["money_in"])),
            "emergency_fund_months": (
                _round(emergency_months) if emergency_months is not None else None
            ),
            "emergency_target": _round(emergency_target),
            "emergency_gap": _round(max(ZERO, emergency_target - liquid)),
            "monthly_cash_surplus": monthly["monthly_cash_surplus"],
        }

    def what_if(
        self,
        profile_id: UUID,
        month: str,
        income_delta: Decimal,
        expense_delta: Decimal,
        one_time_cost: Decimal,
    ) -> dict[str, object]:
        baseline = self.analytics.monthly(profile_id, month)
        projected_income = max(ZERO, Decimal(baseline["money_in"]) + income_delta)
        projected_expenses = max(
            ZERO, Decimal(baseline["money_out"]) + expense_delta + one_time_cost
        )
        projected_kept = projected_income - projected_expenses
        return {
            "month": month,
            "baseline_income": baseline["money_in"],
            "baseline_expenses": baseline["money_out"],
            "projected_income": _round(projected_income),
            "projected_expenses": _round(projected_expenses),
            "projected_money_kept": _round(projected_kept),
            "projected_savings_rate": _ratio(projected_kept, projected_income),
            "change_in_cash": _round(projected_kept - Decimal(baseline["money_kept"])),
        }

    def statement(self, profile_id: UUID, month: str) -> dict[str, object]:
        profile = self.session.get(Profile, profile_id)
        if not profile:
            raise ValueError("Profile not found")
        monthly = self.analytics.monthly(profile_id, month)
        comparison = self.analytics.comparison(profile_id, month)
        categories = self.analytics.categories(profile_id, month)
        income = self.analytics.income(profile_id, month)
        start, end = month_bounds(month)
        transaction_count = len(
            list(
                self.session.scalars(
                    select(Transaction.id).where(
                        Transaction.profile_id == profile_id,
                        Transaction.occurred_at >= start,
                        Transaction.occurred_at < end,
                    )
                )
            )
        )
        return {
            "profile": {"id": profile.id, "name": profile.name, "country": profile.country},
            "month": month,
            "currency": profile.currency,
            "summary": monthly,
            "comparison": comparison,
            "income_analysis": income,
            "categories": categories,
            "transaction_count": transaction_count,
            "generated_at": datetime.now().astimezone().isoformat(),
        }

    def _essential_average(self, profile_id: UUID, month: str) -> Decimal:
        totals = []
        for offset in range(3):
            start, end = month_bounds(shift_month(month, -offset))
            total = sum(
                (
                    Decimal(tx.amount)
                    for tx in self.session.scalars(
                        select(Transaction).where(
                            Transaction.profile_id == profile_id,
                            Transaction.type == TransactionType.EXPENSE,
                            Transaction.occurred_at >= start,
                            Transaction.occurred_at < end,
                        )
                    )
                    if tx.category and tx.category.nature == SpendingNature.ESSENTIAL
                ),
                ZERO,
            )
            totals.append(total)
        return sum(totals, ZERO) / Decimal("3")
