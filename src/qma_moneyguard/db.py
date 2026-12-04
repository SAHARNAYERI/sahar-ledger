from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    create_engine,
    event,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    sessionmaker,
    with_loader_criteria,
)
from sqlalchemy.types import CHAR, TypeDecorator

from qma_moneyguard.config import get_settings


def utcnow() -> datetime:
    return datetime.now(UTC)


class GUID(TypeDecorator[UUID]):
    impl = CHAR(36)
    cache_ok = True

    def process_bind_param(self, value: UUID | str | None, dialect: object) -> str | None:
        return str(value) if value is not None else None

    def process_result_value(self, value: str | None, dialect: object) -> UUID | None:
        return UUID(value) if value is not None else None


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class SoftDeleteMixin:
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None, index=True
    )


class Profile(TimestampMixin, Base):
    __tablename__ = "profiles"
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120))
    country: Mapped[str] = mapped_column(String(2))
    region: Mapped[str] = mapped_column(String(3))
    currency: Mapped[str] = mapped_column(String(3))
    timezone: Mapped[str] = mapped_column(String(64))
    accounts: Mapped[list["Account"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan"
    )


class Account(TimestampMixin, Base):
    __tablename__ = "accounts"
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    profile_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    type: Mapped[str] = mapped_column(String(24))
    currency: Mapped[str] = mapped_column(String(3))
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=Decimal("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    profile: Mapped[Profile] = relationship(back_populates="accounts")


class Category(TimestampMixin, Base):
    __tablename__ = "categories"
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    parent_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nature: Mapped[str] = mapped_column(String(20))
    is_income: Mapped[bool] = mapped_column(Boolean, default=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=True)


class Transaction(SoftDeleteMixin, TimestampMixin, Base):
    __tablename__ = "transactions"
    __table_args__ = (Index("ix_transactions_profile_occurred", "profile_id", "occurred_at"),)
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    profile_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[UUID] = mapped_column(GUID(), ForeignKey("accounts.id"), index=True)
    transfer_account_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("accounts.id"), nullable=True
    )
    category_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("categories.id"), nullable=True
    )
    type: Mapped[str] = mapped_column(String(16))
    amount: Mapped[Decimal] = mapped_column(Numeric(19, 4))
    currency: Mapped[str] = mapped_column(String(3))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    merchant: Mapped[str | None] = mapped_column(String(180), nullable=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    import_batch_id: Mapped[UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    recurring_hint: Mapped[bool] = mapped_column(Boolean, default=False)
    is_fixed: Mapped[bool] = mapped_column(Boolean, default=False)
    category: Mapped[Category | None] = relationship()


class ImportDocument(SoftDeleteMixin, TimestampMixin, Base):
    __tablename__ = "import_documents"
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    profile_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("accounts.id"), nullable=True, index=True
    )
    transaction_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("transactions.id"), nullable=True, index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(100))
    content_sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source: Mapped[str] = mapped_column(String(20))
    document_kind: Mapped[str] = mapped_column(String(20), default="unknown")
    status: Mapped[str] = mapped_column(String(20))
    extractor: Mapped[str] = mapped_column(String(80))
    raw_text: Mapped[str] = mapped_column(Text, default="")
    vendor: Mapped[str | None] = mapped_column(String(180), nullable=True)
    document_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total: Mapped[Decimal | None] = mapped_column(Numeric(19, 4), nullable=True)
    tax: Mapped[Decimal | None] = mapped_column(Numeric(19, 4), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), default=Decimal("0"))
    warnings_json: Mapped[str] = mapped_column(Text, default="[]")
    storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    import_origin: Mapped[str] = mapped_column(String(20), default="local_file")


class MonthlyIncomeOverride(TimestampMixin, Base):
    __tablename__ = "monthly_income_overrides"
    __table_args__ = (
        Index("uq_income_override_profile_month", "profile_id", "month", unique=True),
    )
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    profile_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    month: Mapped[str] = mapped_column(String(7))
    gross_income: Mapped[Decimal] = mapped_column(Numeric(19, 4))
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)


class TaxProfile(TimestampMixin, Base):
    __tablename__ = "tax_profiles"
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    profile_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("profiles.id", ondelete="CASCADE"), unique=True, index=True
    )
    tax_year: Mapped[int] = mapped_column(default=2026)
    employment_type: Mapped[str] = mapped_column(String(32), default="employee")
    income_basis: Mapped[str] = mapped_column(String(8), default="gross")
    occupation_code: Mapped[str] = mapped_column(String(48), default="employee_general")
    filing_status: Mapped[str] = mapped_column(String(32), default="single")
    annual_deductions: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=Decimal("0"))
    tax_withheld_ytd: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=Decimal("0"))


class RecommendationDecision(TimestampMixin, Base):
    __tablename__ = "recommendation_decisions"
    __table_args__ = (
        Index(
            "uq_recommendation_decision_profile_recommendation",
            "profile_id",
            "recommendation_id",
            unique=True,
        ),
    )
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    profile_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    recommendation_id: Mapped[str] = mapped_column(String(32), index=True)
    decision: Mapped[str] = mapped_column(String(20))
    remind_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)


class SpendingLimit(TimestampMixin, Base):
    __tablename__ = "spending_limits"
    __table_args__ = (
        Index("uq_spending_limits_profile_category", "profile_id", "category_code", unique=True),
    )
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    profile_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    category_code: Mapped[str] = mapped_column(String(64))
    monthly_limit: Mapped[Decimal] = mapped_column(Numeric(19, 4))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class MerchantCategoryRule(TimestampMixin, Base):
    __tablename__ = "merchant_category_rules"
    __table_args__ = (
        Index(
            "uq_merchant_category_rule_profile_key",
            "profile_id",
            "merchant_key",
            unique=True,
        ),
    )
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    profile_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    merchant_key: Mapped[str] = mapped_column(String(180))
    merchant_label: Mapped[str] = mapped_column(String(180))
    category_code: Mapped[str] = mapped_column(String(64))


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    profile_id: Mapped[UUID | None] = mapped_column(GUID(), index=True, nullable=True)
    entity_type: Mapped[str] = mapped_column(String(40), index=True)
    entity_id: Mapped[UUID] = mapped_column(GUID(), index=True)
    action: Mapped[str] = mapped_column(String(12))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(64), default="local_user")
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)


def build_engine(url: str | None = None) -> Engine:
    database_url = url or get_settings().database_url
    if database_url.startswith("sqlite:///./"):
        Path(database_url.removeprefix("sqlite:///./")).parent.mkdir(parents=True, exist_ok=True)
    result = create_engine(
        database_url,
        echo=get_settings().sql_echo,
        connect_args={"check_same_thread": False} if database_url.startswith("sqlite") else {},
    )
    if database_url.startswith("sqlite"):

        @event.listens_for(result, "connect")
        def configure_sqlite(connection, _record) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            if database_url != "sqlite://":
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

    return result


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


@event.listens_for(Session, "do_orm_execute")
def hide_soft_deleted(execute_state) -> None:
    if execute_state.is_select and not execute_state.execution_options.get("include_deleted"):
        execute_state.statement = execute_state.statement.options(
            with_loader_criteria(
                SoftDeleteMixin,
                lambda model: model.deleted_at.is_(None),
                include_aliases=True,
            )
        )


def get_session() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session
