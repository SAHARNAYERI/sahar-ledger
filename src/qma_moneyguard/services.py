import json
import statistics
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from itertools import pairwise
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from qma_moneyguard.categorization import (
    CATEGORY_EXPLANATIONS,
    is_multi_purpose_merchant,
    merchant_key,
    merchant_label,
    suggest_category,
)
from qma_moneyguard.db import (
    Account,
    AuditLog,
    Category,
    ImportDocument,
    MerchantCategoryRule,
    MonthlyIncomeOverride,
    Profile,
    Transaction,
)
from qma_moneyguard.domain import AuditAction, ImportStatus, SpendingNature, TransactionType
from qma_moneyguard.repositories import (
    AccountRepository,
    CategoryRepository,
    ProfileRepository,
    TransactionRepository,
)
from qma_moneyguard.rules import validate_region
from qma_moneyguard.schemas import (
    AccountCreate,
    AccountUpdate,
    ProfileCreate,
    TransactionCreate,
    TransactionUpdate,
)

ZERO = Decimal("0")
HUNDRED = Decimal("100")

CATEGORY_FAMILIES = {
    "housing": ("Housing", "Home costs, rent, mortgage and utilities"),
    "food": ("Food", "Groceries, restaurants, coffee and delivery"),
    "household": ("Household", "Home supplies and everyday household purchases"),
    "transport": ("Transportation", "Uber, transit, fuel, parking and vehicle repairs"),
    "health": ("Health", "Medical, dental, pharmacy and health spending"),
    "personal": ("Personal", "Clothing, shopping and personal care"),
    "business": ("Business", "Business supplies, software and professional services"),
    "debt": ("Debt", "Loan and credit payments"),
    "insurance": ("Insurance", "Home, auto, health and other insurance premiums"),
    "subscriptions": ("Subscriptions", "Streaming, software and recurring memberships"),
}


class DomainError(ValueError):
    pass


def _decimal(value: object) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value or 0))


def _round(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _ratio(numerator: Decimal, denominator: Decimal) -> Decimal | None:
    return _round(numerator / denominator * HUNDRED) if denominator else None


def _snapshot(entity: object) -> str:
    return json.dumps(
        {
            c.name: str(getattr(entity, c.name)) if getattr(entity, c.name) is not None else None
            for c in entity.__table__.columns
        },
        sort_keys=True,
    )


def _audit(
    session: Session, entity: object, action: AuditAction, before: str | None = None
) -> None:
    session.add(
        AuditLog(
            profile_id=getattr(entity, "profile_id", None),
            entity_type=entity.__tablename__,
            entity_id=entity.id,
            action=action,
            before_json=before,
            after_json=None if action == AuditAction.DELETE else _snapshot(entity),
        )
    )


class ProfileService:
    def __init__(self, session: Session):
        self.session, self.repo = session, ProfileRepository(session)

    def create(self, data: ProfileCreate) -> Profile:
        try:
            validate_region(data.country, data.region)
        except ValueError as exc:
            raise DomainError(str(exc)) from exc
        entity = self.repo.add(Profile(**data.model_dump()))
        _audit(self.session, entity, AuditAction.CREATE)
        self.session.commit()
        return entity

    def update(self, entity: Profile, data: ProfileCreate) -> Profile:
        try:
            validate_region(data.country, data.region)
        except ValueError as exc:
            raise DomainError(str(exc)) from exc
        currency_changed = data.currency.value != entity.currency
        if currency_changed and self.session.scalar(
            select(Transaction.id).where(Transaction.profile_id == entity.id).limit(1)
        ):
            raise DomainError(
                "Country and currency cannot change after financial records exist; "
                "create a separate profile instead"
            )
        before = _snapshot(entity)
        for key, value in data.model_dump().items():
            setattr(entity, key, value)
        if currency_changed:
            for account in self.session.scalars(
                select(Account).where(Account.profile_id == entity.id)
            ):
                account.currency = data.currency
        self.session.flush()
        _audit(self.session, entity, AuditAction.UPDATE, before)
        self.session.commit()
        return entity


class AccountService:
    def __init__(self, session: Session):
        self.session, self.repo = session, AccountRepository(session)

    def create(self, data: AccountCreate) -> Account:
        profile = self.session.get(Profile, data.profile_id)
        if not profile:
            raise DomainError("Profile not found")
        if data.currency.value != profile.currency:
            raise DomainError("Account currency must match profile currency")
        entity = self.repo.add(Account(**data.model_dump()))
        _audit(self.session, entity, AuditAction.CREATE)
        self.session.commit()
        return entity

    def update(self, entity: Account, data: AccountUpdate) -> Account:
        before = _snapshot(entity)
        for key, value in data.model_dump(exclude_unset=True).items():
            setattr(entity, key, value)
        self.session.flush()
        _audit(self.session, entity, AuditAction.UPDATE, before)
        self.session.commit()
        return entity


class TransactionService:
    def __init__(self, session: Session):
        self.session, self.repo = session, TransactionRepository(session)

    def _category(self, code: str | None) -> Category | None:
        category = CategoryRepository(self.session).by_code(code) if code else None
        if code and not category:
            raise DomainError(f"Unknown category: {code}")
        return category

    def create(self, data: TransactionCreate, *, commit: bool = True) -> Transaction:
        profile, account = self.session.get(Profile, data.profile_id), self.session.get(
            Account, data.account_id
        )
        if not profile or not account or account.profile_id != data.profile_id:
            raise DomainError("Profile/account mismatch or not found")
        if data.currency.value != account.currency:
            raise DomainError("Transaction currency must match account currency")
        if data.transfer_account_id:
            target = self.session.get(Account, data.transfer_account_id)
            if (
                not target
                or target.profile_id != data.profile_id
                or target.currency != account.currency
            ):
                raise DomainError("Invalid transfer account")
        values = data.model_dump(exclude={"category_code"})
        category_code = data.category_code
        if not category_code and data.type == TransactionType.EXPENSE:
            key = merchant_key(data.merchant or data.description)
            learned = self.session.scalar(
                select(MerchantCategoryRule).where(
                    MerchantCategoryRule.profile_id == data.profile_id,
                    MerchantCategoryRule.merchant_key == key,
                )
            )
            if learned and not is_multi_purpose_merchant(data.merchant):
                category_code = learned.category_code
            else:
                suggestion = suggest_category(data.merchant, data.description)
                category_code = suggestion.category_code if suggestion else None
        entity = self.repo.add(
            Transaction(
                **values,
                category_id=self._category(category_code).id if category_code else None,
            )
        )
        _audit(self.session, entity, AuditAction.CREATE)
        if commit:
            self.session.commit()
        return entity

    def remember_merchant_category(
        self,
        profile_id: UUID,
        transaction_id: UUID,
        category_code: str,
        *,
        apply_to_existing: bool = True,
    ) -> dict[str, object]:
        transaction = self.repo.get(transaction_id)
        if not transaction or transaction.profile_id != profile_id:
            raise DomainError("Transaction not found for this profile")
        category = self._category(category_code)
        if not category or category.is_income:
            raise DomainError("Choose an expense category")
        label = merchant_label(transaction.merchant or transaction.description)
        key = merchant_key(label)
        if not key:
            raise DomainError("This transaction has no merchant to learn")
        rule = self.session.scalar(
            select(MerchantCategoryRule).where(
                MerchantCategoryRule.profile_id == profile_id,
                MerchantCategoryRule.merchant_key == key,
            )
        )
        if rule:
            rule.category_code = category.code
            rule.merchant_label = label
        else:
            rule = MerchantCategoryRule(
                profile_id=profile_id,
                merchant_key=key,
                merchant_label=label,
                category_code=category.code,
            )
            self.session.add(rule)

        candidates = [transaction]
        if apply_to_existing:
            candidates = list(
                self.session.scalars(
                    select(Transaction).where(
                        Transaction.profile_id == profile_id,
                        Transaction.type == TransactionType.EXPENSE,
                    )
                )
            )
        updated = 0
        for candidate in candidates:
            if merchant_key(candidate.merchant or candidate.description) != key:
                continue
            if candidate.category_id == category.id:
                continue
            before = _snapshot(candidate)
            candidate.category_id = category.id
            self.session.flush()
            _audit(self.session, candidate, AuditAction.UPDATE, before)
            updated += 1
        self.session.commit()
        return {
            "merchant": label,
            "category_code": category.code,
            "updated_transactions": updated,
        }

    def update(self, entity: Transaction, data: TransactionUpdate) -> Transaction:
        before, values = _snapshot(entity), data.model_dump(
            exclude_unset=True, exclude={"category_code"}
        )
        for key, value in values.items():
            setattr(entity, key, value)
        if "category_code" in data.model_fields_set:
            entity.category_id = (
                self._category(data.category_code).id if data.category_code else None
            )
        self.session.flush()
        _audit(self.session, entity, AuditAction.UPDATE, before)
        self.session.commit()
        return entity

    def delete(self, entity: Transaction, *, commit: bool = True) -> None:
        before = _snapshot(entity)
        _audit(self.session, entity, AuditAction.DELETE, before)
        entity.deleted_at = datetime.now(UTC)
        if commit:
            self.session.commit()

    def restore(self, entity: Transaction, *, commit: bool = True) -> Transaction:
        before = _snapshot(entity)
        entity.deleted_at = None
        _audit(self.session, entity, AuditAction.RESTORE, before)
        if commit:
            self.session.commit()
        return entity

    def permanently_delete(self, entity: Transaction) -> None:
        self.session.delete(entity)
        self.session.commit()


class ImportService:
    def __init__(self, session: Session):
        self.session = session

    def get(self, document_id: UUID) -> ImportDocument | None:
        return self.session.scalar(select(ImportDocument).where(ImportDocument.id == document_id))

    def list(self, profile_id: UUID) -> list[ImportDocument]:
        return list(
            self.session.scalars(
                select(ImportDocument)
                .where(ImportDocument.profile_id == profile_id)
                .order_by(ImportDocument.created_at.desc())
            )
        )

    def confirm(self, document: ImportDocument, data: object) -> Transaction:
        if document.status == ImportStatus.CONFIRMED:
            raise DomainError("Document is already confirmed")
        account_id = data.account_id or document.account_id
        amount = data.amount or document.total
        occurred_at = data.occurred_at or document.document_date
        if not account_id or not amount or not occurred_at or not document.currency:
            raise DomainError("Account, amount, date, and currency are required to confirm")
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=UTC)
        transaction = TransactionService(self.session).create(
            TransactionCreate(
                profile_id=document.profile_id,
                account_id=account_id,
                category_code=data.category_code,
                type=data.type,
                amount=amount,
                currency=document.currency,
                occurred_at=occurred_at,
                merchant=data.merchant or document.vendor,
                source=document.source,
                source_ref=f"document:{document.id}:sha256:{document.content_sha256}",
                import_batch_id=document.id,
            )
        )
        document.transaction_id = transaction.id
        document.status = ImportStatus.CONFIRMED
        self.session.commit()
        return transaction

    def update(self, document: ImportDocument, data: object) -> ImportDocument:
        before = _snapshot(document)
        for key, value in data.model_dump(exclude_unset=True).items():
            setattr(document, key, value)
        self.session.flush()
        _audit(self.session, document, AuditAction.UPDATE, before)
        self.session.commit()
        return document

    def delete(self, document: ImportDocument, delete_transaction: bool = True) -> None:
        if delete_transaction and document.transaction_id:
            transaction = self.session.scalar(
                select(Transaction)
                .where(Transaction.id == document.transaction_id)
                .execution_options(include_deleted=True)
            )
            if transaction:
                TransactionService(self.session).delete(transaction, commit=False)
        _audit(self.session, document, AuditAction.DELETE, _snapshot(document))
        document.deleted_at = datetime.now(UTC)
        self.session.commit()

    def restore(self, document: ImportDocument, restore_transaction: bool = True) -> ImportDocument:
        before = _snapshot(document)
        document.deleted_at = None
        if restore_transaction and document.transaction_id:
            transaction = self.session.scalar(
                select(Transaction)
                .where(Transaction.id == document.transaction_id)
                .execution_options(include_deleted=True)
            )
            if transaction and transaction.deleted_at:
                TransactionService(self.session).restore(transaction, commit=False)
        _audit(self.session, document, AuditAction.RESTORE, before)
        self.session.commit()
        return document

    def permanently_delete(self, document: ImportDocument) -> None:
        stored_path = document.storage_path
        if document.transaction_id:
            transaction = self.session.scalar(
                select(Transaction)
                .where(Transaction.id == document.transaction_id)
                .execution_options(include_deleted=True)
            )
            if transaction and transaction.deleted_at:
                self.session.delete(transaction)
        self.session.delete(document)
        self.session.commit()
        if stored_path:
            from pathlib import Path

            Path(stored_path).unlink(missing_ok=True)


def month_bounds(month: str) -> tuple[datetime, datetime]:
    try:
        year, number = map(int, month.split("-"))
        start = datetime(year, number, 1, tzinfo=UTC)
    except (ValueError, TypeError) as exc:
        raise DomainError("month must be YYYY-MM") from exc
    if number == 12:
        end = datetime(year + 1, 1, 1, tzinfo=UTC)
    else:
        end = datetime(year, number + 1, 1, tzinfo=UTC)
    return start, end


def shift_month(month: str, delta: int) -> str:
    year, number = map(int, month.split("-"))
    index = year * 12 + number - 1 + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


class AnalyticsService:
    def __init__(self, session: Session):
        self.session = session

    def transactions(self, profile_id: UUID, month: str) -> list[Transaction]:
        start, end = month_bounds(month)
        return list(
            self.session.scalars(
                select(Transaction).where(
                    Transaction.profile_id == profile_id,
                    Transaction.occurred_at >= start,
                    Transaction.occurred_at < end,
                )
            )
        )

    def detected_income(self, profile_id: UUID, month: str) -> Decimal:
        return _round(
            sum(
                (
                    _decimal(t.amount)
                    for t in self.transactions(profile_id, month)
                    if t.type == TransactionType.INCOME
                ),
                ZERO,
            )
        )

    def income_override(self, profile_id: UUID, month: str) -> MonthlyIncomeOverride | None:
        return self.session.scalar(
            select(MonthlyIncomeOverride).where(
                MonthlyIncomeOverride.profile_id == profile_id,
                MonthlyIncomeOverride.month == month,
            )
        )

    def monthly(self, profile_id: UUID, month: str) -> dict[str, object]:
        txs = self.transactions(profile_id, month)
        override = self.income_override(profile_id, month)
        earned_income = sum(
            (_decimal(t.amount) for t in txs if t.type == TransactionType.INCOME), ZERO
        )
        refunds = sum((_decimal(t.amount) for t in txs if t.type == TransactionType.REFUND), ZERO)
        incoming = (
            _decimal(override.gross_income) + refunds if override else earned_income + refunds
        )
        expenses = [t for t in txs if t.type == TransactionType.EXPENSE]
        outgoing = sum((_decimal(t.amount) for t in expenses), ZERO)
        essential = sum(
            (
                _decimal(t.amount)
                for t in expenses
                if t.category and t.category.nature == SpendingNature.ESSENTIAL
            ),
            ZERO,
        )
        discretionary = sum(
            (
                _decimal(t.amount)
                for t in expenses
                if t.category and t.category.nature == SpendingNature.DISCRETIONARY
            ),
            ZERO,
        )
        fixed = sum((_decimal(t.amount) for t in expenses if t.is_fixed), ZERO)
        kept = incoming - outgoing
        return {
            "profile_id": profile_id,
            "month": month,
            "money_in": _round(incoming),
            "earned_income": _round(_decimal(override.gross_income) if override else earned_income),
            "refunds_received": _round(refunds),
            "money_out": _round(outgoing),
            "money_kept": _round(kept),
            "savings_rate": _ratio(kept, incoming),
            "expense_to_income_ratio": _ratio(outgoing, incoming),
            "essential_ratio": _ratio(essential, outgoing),
            "discretionary_ratio": _ratio(discretionary, outgoing),
            "fixed_cost_ratio": _ratio(fixed, incoming),
            "monthly_cash_surplus": _round(kept),
        }

    def categories(self, profile_id: UUID, month: str) -> list[dict[str, object]]:
        expenses = [
            t for t in self.transactions(profile_id, month) if t.type == TransactionType.EXPENSE
        ]
        total = sum((_decimal(t.amount) for t in expenses), ZERO)
        grouped: dict[str, dict[str, object]] = {}
        for tx in expenses:
            code, name, nature = (
                (tx.category.code, tx.category.name, tx.category.nature)
                if tx.category
                else ("uncategorized", "Uncategorized", "neutral")
            )
            grouped.setdefault(code, {"code": code, "name": name, "nature": nature, "amount": ZERO})
            grouped[code]["amount"] += _decimal(tx.amount)
        for item in grouped.values():
            item["amount"], item["share_of_expenses"] = _round(item["amount"]), _ratio(
                item["amount"], total
            )
        return sorted(grouped.values(), key=lambda x: x["amount"], reverse=True)

    def spending_breakdown(self, profile_id: UUID, month: str) -> dict[str, object]:
        expenses = [
            transaction
            for transaction in self.transactions(profile_id, month)
            if transaction.type == TransactionType.EXPENSE
        ]
        account_names = {
            account.id: account.name
            for account in self.session.scalars(
                select(Account).where(Account.profile_id == profile_id)
            )
        }
        category_groups: dict[str, dict[str, object]] = {}
        merchant_groups: dict[str, dict[str, object]] = {}
        for transaction in expenses:
            code = transaction.category.code if transaction.category else "other"
            name = transaction.category.name if transaction.category else "Other"
            category = category_groups.setdefault(
                code,
                {
                    "code": code,
                    "name": name,
                    "explanation": CATEGORY_EXPLANATIONS.get(code, "Review this spending group"),
                    "count": 0,
                    "amount": ZERO,
                    "merchants": set(),
                    "transactions": [],
                },
            )
            label = merchant_label(transaction.merchant or transaction.description)
            category["count"] += 1
            category["amount"] += _decimal(transaction.amount)
            category["merchants"].add(label)
            category["transactions"].append(
                {
                    "id": transaction.id,
                    "merchant": label,
                    "description": transaction.description,
                    "amount": _round(_decimal(transaction.amount)),
                    "currency": transaction.currency,
                    "occurred_at": transaction.occurred_at,
                    "account_id": transaction.account_id,
                    "account_name": account_names.get(transaction.account_id, "Unknown account"),
                    "source": transaction.source,
                    "source_ref": transaction.source_ref,
                    "is_fixed": transaction.is_fixed,
                    "recurring_hint": transaction.recurring_hint,
                    "nature": transaction.category.nature if transaction.category else "neutral",
                }
            )

            key = label.casefold()
            merchant = merchant_groups.setdefault(
                key,
                {
                    "merchant": label,
                    "category": name,
                    "category_code": code,
                    "count": 0,
                    "amount": ZERO,
                },
            )
            merchant["count"] += 1
            merchant["amount"] += _decimal(transaction.amount)

        categories = []
        for item in category_groups.values():
            item["amount"] = _round(item["amount"])
            item["merchants"] = sorted(item["merchants"])[:5]
            item["transactions"].sort(key=lambda row: row["occurred_at"], reverse=True)
            categories.append(item)
        merchants = []
        for item in merchant_groups.values():
            item["amount"] = _round(item["amount"])
            merchants.append(item)
        categories.sort(key=lambda item: item["amount"], reverse=True)
        merchants.sort(key=lambda item: item["amount"], reverse=True)
        total = sum((_decimal(item.amount) for item in expenses), ZERO)
        family_groups: dict[str, dict[str, object]] = {}
        for category in categories:
            code = str(category["code"])
            category_record = next(
                (
                    transaction.category
                    for transaction in expenses
                    if transaction.category and transaction.category.code == code
                ),
                None,
            )
            family_code = (
                category_record.parent_code
                if category_record and category_record.parent_code
                else code.split(".", 1)[0]
            )
            family_name, family_explanation = CATEGORY_FAMILIES.get(
                family_code,
                (str(category["name"]), str(category["explanation"])),
            )
            family = family_groups.setdefault(
                family_code,
                {
                    "code": family_code,
                    "name": family_name,
                    "explanation": family_explanation,
                    "amount": ZERO,
                    "count": 0,
                    "categories": [],
                },
            )
            family["amount"] += _decimal(category["amount"])
            family["count"] += int(category["count"])
            family["categories"].append(category)
        families = list(family_groups.values())
        for family in families:
            family["amount"] = _round(_decimal(family["amount"]))
            family["share_of_expenses"] = _ratio(_decimal(family["amount"]), total)
        families.sort(key=lambda item: item["amount"], reverse=True)
        categorized = sum(
            (
                _decimal(transaction.amount)
                for transaction in expenses
                if transaction.category and transaction.category.code != "other"
            ),
            ZERO,
        )
        return {
            "month": month,
            "total": _round(total),
            "transaction_count": len(expenses),
            "categorized_amount": _round(categorized),
            "review_amount": _round(total - categorized),
            "classification_coverage": _ratio(categorized, total),
            "families": families,
            "categories": categories,
            "merchants": merchants,
        }

    def category_review(self, profile_id: UUID, month: str) -> list[dict[str, object]]:
        categories = {
            item.code: item
            for item in self.session.scalars(select(Category).where(Category.is_income.is_(False)))
        }
        account_names = {
            account.id: account.name
            for account in self.session.scalars(
                select(Account).where(Account.profile_id == profile_id)
            )
        }
        reviews = []
        for transaction in self.transactions(profile_id, month):
            if transaction.type != TransactionType.EXPENSE:
                continue
            if transaction.category and transaction.category.code != "other":
                continue
            suggestion = suggest_category(transaction.merchant, transaction.description)
            if not suggestion or not suggestion.needs_review:
                continue
            choices = [
                {"code": code, "name": categories[code].name}
                for code in suggestion.alternatives
                if code in categories
            ]
            reviews.append(
                {
                    "transaction_id": transaction.id,
                    "merchant": merchant_label(transaction.merchant or transaction.description),
                    "description": transaction.description,
                    "amount": _round(_decimal(transaction.amount)),
                    "currency": transaction.currency,
                    "occurred_at": transaction.occurred_at,
                    "account_name": account_names.get(transaction.account_id, "Unknown account"),
                    "source": transaction.source,
                    "confidence": suggestion.confidence,
                    "reason": suggestion.reason,
                    "question": suggestion.question,
                    "choices": choices,
                }
            )
        return sorted(reviews, key=lambda item: item["amount"], reverse=True)

    def bank_comparison(self, profile_id: UUID, month: str) -> dict[str, object]:
        """Compare account activity and identify likely transfers without changing records."""

        accounts = list(
            self.session.scalars(
                select(Account)
                .where(Account.profile_id == profile_id, Account.is_active.is_(True))
                .order_by(Account.created_at, Account.name)
            )
        )
        current = self.transactions(profile_id, month)
        previous = self.transactions(profile_id, shift_month(month, -1))
        documents = list(
            self.session.scalars(
                select(ImportDocument)
                .where(
                    ImportDocument.profile_id == profile_id,
                    ImportDocument.account_id.is_not(None),
                    ImportDocument.document_kind == "statement",
                )
                .order_by(ImportDocument.created_at.desc())
            )
        )
        institutions: dict[UUID, str] = {}
        for document in documents:
            if document.account_id and document.vendor and document.account_id not in institutions:
                institutions[document.account_id] = document.vendor

        total_spending = sum(
            (_decimal(item.amount) for item in current if item.type == TransactionType.EXPENSE),
            ZERO,
        )
        comparison: list[dict[str, object]] = []
        for account in accounts:
            activity = [item for item in current if item.account_id == account.id]
            prior_activity = [item for item in previous if item.account_id == account.id]
            expenses = [item for item in activity if item.type == TransactionType.EXPENSE]
            incoming = [
                item
                for item in activity
                if item.type in (TransactionType.INCOME, TransactionType.REFUND)
            ]
            expense_total = sum((_decimal(item.amount) for item in expenses), ZERO)
            income_total = sum((_decimal(item.amount) for item in incoming), ZERO)
            prior_expense_total = sum(
                (
                    _decimal(item.amount)
                    for item in prior_activity
                    if item.type == TransactionType.EXPENSE
                ),
                ZERO,
            )
            change = (
                _ratio(expense_total - prior_expense_total, prior_expense_total)
                if prior_expense_total
                else None
            )
            category_totals: dict[str, dict[str, object]] = {}
            for transaction in expenses:
                code = transaction.category.code if transaction.category else "uncategorized"
                category = category_totals.setdefault(
                    code,
                    {
                        "code": code,
                        "name": (
                            transaction.category.name if transaction.category else "Uncategorized"
                        ),
                        "amount": ZERO,
                        "count": 0,
                    },
                )
                category["amount"] += _decimal(transaction.amount)
                category["count"] += 1
            top_categories = sorted(
                category_totals.values(), key=lambda item: item["amount"], reverse=True
            )[:4]
            for category in top_categories:
                category["amount"] = _round(category["amount"])
            dates = [item.occurred_at for item in activity]
            comparison.append(
                {
                    "account_id": account.id,
                    "account_name": account.name,
                    "account_type": account.type,
                    "institution": institutions.get(account.id) or account.name,
                    "expense_total": _round(expense_total),
                    "income_total": _round(income_total),
                    "net_cashflow": _round(income_total - expense_total),
                    "expense_count": len(expenses),
                    "income_count": len(incoming),
                    "share_of_spending": _ratio(expense_total, total_spending),
                    "previous_expense_total": _round(prior_expense_total),
                    "spending_change_percent": change,
                    "top_categories": top_categories,
                    "first_activity": min(dates) if dates else None,
                    "last_activity": max(dates) if dates else None,
                }
            )

        expenses = [item for item in current if item.type == TransactionType.EXPENSE]
        incoming = [
            item
            for item in current
            if item.type in (TransactionType.INCOME, TransactionType.REFUND)
        ]
        account_names = {account.id: account.name for account in accounts}
        candidates: list[dict[str, object]] = []
        used_income: set[UUID] = set()
        for outgoing in sorted(expenses, key=lambda item: item.occurred_at):
            matches = [
                received
                for received in incoming
                if received.id not in used_income
                and received.account_id != outgoing.account_id
                and _decimal(received.amount) == _decimal(outgoing.amount)
                and abs((received.occurred_at.date() - outgoing.occurred_at.date()).days) <= 3
            ]
            if not matches:
                continue
            received = min(
                matches,
                key=lambda item: abs((item.occurred_at.date() - outgoing.occurred_at.date()).days),
            )
            used_income.add(received.id)
            candidates.append(
                {
                    "amount": _round(_decimal(outgoing.amount)),
                    "from_account": account_names.get(outgoing.account_id, "Unknown account"),
                    "to_account": account_names.get(received.account_id, "Unknown account"),
                    "outgoing_date": outgoing.occurred_at,
                    "incoming_date": received.occurred_at,
                    "date_gap_days": abs(
                        (received.occurred_at.date() - outgoing.occurred_at.date()).days
                    ),
                    "confidence": (
                        Decimal("0.95")
                        if outgoing.occurred_at.date() == received.occurred_at.date()
                        else Decimal("0.88")
                    ),
                    "status": "possible_own_account_transfer",
                }
            )
        comparison.sort(key=lambda item: item["expense_total"], reverse=True)
        return {
            "month": month,
            "account_count": len(accounts),
            "active_accounts": sum(1 for item in comparison if item["expense_count"]),
            "total_spending": _round(total_spending),
            "total_income": _round(
                sum(
                    (
                        _decimal(item.amount)
                        for item in current
                        if item.type in (TransactionType.INCOME, TransactionType.REFUND)
                    ),
                    ZERO,
                )
            ),
            "accounts": comparison,
            "possible_transfers": candidates[:20],
        }

    def income(self, profile_id: UUID, month: str) -> dict[str, object]:
        months = [shift_month(month, -i) for i in range(6)]
        values = [self.monthly(profile_id, item)["earned_income"] for item in months]
        avg3, avg6 = sum(values[:3], ZERO) / 3, sum(values, ZERO) / 6
        mean = avg6
        variability = (
            _round(Decimal(str(statistics.pstdev([float(x) for x in values]))) / mean * HUNDRED)
            if mean
            else None
        )
        median = Decimal(str(statistics.median(values)))
        typical = median if variability is not None and variability >= Decimal("20") else avg3
        return {
            "month": month,
            "current_month": values[0],
            "average_3m": _round(avg3),
            "average_6m": _round(avg6),
            "median_6m": _round(median),
            "variability": variability,
            "typical_income": _round(typical),
            "detected_current_month": self.detected_income(profile_id, month),
            "manual_override": (
                _round(self.income_override(profile_id, month).gross_income)
                if self.income_override(profile_id, month)
                else None
            ),
        }

    def comparison(self, profile_id: UUID, month: str) -> dict[str, object]:
        previous_month = shift_month(month, -1)
        current, previous = self.monthly(profile_id, month), self.monthly(
            profile_id, previous_month
        )

        def change(key: str) -> Decimal | None:
            return _ratio(current[key] - previous[key], previous[key]) if previous[key] else None

        return {
            "month": month,
            "previous_month": previous_month,
            "current": current,
            "previous": previous,
            "money_in_change": change("money_in"),
            "money_out_change": change("money_out"),
            "money_kept_change": change("money_kept"),
        }

    def trends(self, profile_id: UUID, month: str, months: int = 6) -> dict[str, object]:
        periods = [shift_month(month, offset) for offset in range(-(months - 1), 1)]
        summaries = [self.monthly(profile_id, period) for period in periods]
        current_categories = {item["code"]: item for item in self.categories(profile_id, month)}
        previous_month = shift_month(month, -1)
        previous_categories = {
            item["code"]: item for item in self.categories(profile_id, previous_month)
        }
        category_changes = []
        for code in current_categories.keys() | previous_categories.keys():
            current = _decimal(current_categories.get(code, {}).get("amount", ZERO))
            previous = _decimal(previous_categories.get(code, {}).get("amount", ZERO))
            change = current - previous
            if change:
                source = current_categories.get(code) or previous_categories[code]
                category_changes.append(
                    {
                        "code": code,
                        "name": source["name"],
                        "current": _round(current),
                        "previous": _round(previous),
                        "change": _round(change),
                    }
                )
        category_changes.sort(key=lambda item: abs(item["change"]), reverse=True)
        return {
            "months": summaries,
            "comparison": self.comparison(profile_id, month),
            "category_changes": category_changes[:8],
        }

    def spending_patterns(self, profile_id: UUID, month: str) -> dict[str, object]:
        history_start, _ = month_bounds(shift_month(month, -5))
        current_start, current_end = month_bounds(month)
        expenses = list(
            self.session.scalars(
                select(Transaction)
                .where(
                    Transaction.profile_id == profile_id,
                    Transaction.type == TransactionType.EXPENSE,
                    Transaction.occurred_at >= history_start,
                    Transaction.occurred_at < current_end,
                )
                .order_by(Transaction.occurred_at)
            )
        )
        grouped: dict[str, list[Transaction]] = {}
        for transaction in expenses:
            key = " ".join((transaction.merchant or "Unknown merchant").casefold().split())
            grouped.setdefault(key, []).append(transaction)

        recurring_ids: set[UUID] = set()
        for transactions in grouped.values():
            if len(transactions) < 2:
                continue
            gaps = [
                (right.occurred_at.date() - left.occurred_at.date()).days
                for left, right in pairwise(transactions)
            ]
            amounts = [_decimal(item.amount) for item in transactions]
            stable = max(amounts) - min(amounts) <= max(Decimal("2"), amounts[-1] * Decimal("0.15"))
            monthly_or_annual = gaps and all(
                20 <= gap <= 45 or 330 <= gap <= 400 for gap in gaps[-3:]
            )
            if stable and monthly_or_annual:
                recurring_ids.update(item.id for item in transactions)

        current = [
            item
            for item in expenses
            if current_start.date() <= item.occurred_at.date() < current_end.date()
        ]
        current_total = sum((_decimal(item.amount) for item in current), ZERO)
        large_threshold = max(Decimal("500"), current_total * Decimal("0.20"))

        def serialize(item: Transaction, pattern: str) -> dict[str, object]:
            return {
                "id": item.id,
                "merchant": item.merchant or item.description or "Unknown merchant",
                "amount": _round(item.amount),
                "date": item.occurred_at,
                "pattern": pattern,
            }

        recurring = [serialize(item, "recurring") for item in current if item.id in recurring_ids]
        one_time = [serialize(item, "one_time") for item in current if item.id not in recurring_ids]
        large = [serialize(item, "large") for item in current if item.amount >= large_threshold]
        return {
            "large_threshold": _round(large_threshold),
            "recurring": recurring,
            "one_time": one_time,
            "large": sorted(large, key=lambda item: item["amount"], reverse=True),
        }
