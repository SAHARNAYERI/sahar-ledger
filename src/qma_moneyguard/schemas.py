from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from qma_moneyguard.domain import (
    AccountType,
    Country,
    Currency,
    DocumentKind,
    ImportStatus,
    LeakType,
    TransactionSource,
    TransactionType,
)
from qma_moneyguard.occupations import OCCUPATION_CODES


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PasswordWrite(BaseModel):
    password: SecretStr = Field(min_length=1, max_length=4096)


class LocalIdentitySetup(BaseModel):
    email: str | None = Field(default=None, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: SecretStr = Field(min_length=1, max_length=4096)
    pin: SecretStr | None = None


class PinPreference(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=4096)
    pin: SecretStr | None = None


class PasswordChange(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=4096)
    new_password: SecretStr = Field(min_length=1, max_length=4096)


class FinancialDataReset(BaseModel):
    confirmation: Literal["DELETE"]


class QuickTransactionCreate(BaseModel):
    profile_id: UUID
    account_id: UUID
    text: str = Field(min_length=3, max_length=500)


class LicenseActivate(BaseModel):
    code: str = Field(min_length=8, max_length=64)
    email: str | None = Field(default=None, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    country: Country
    region: str = Field(min_length=2, max_length=3)
    currency: Currency
    timezone: str

    @field_validator("region")
    @classmethod
    def uppercase_region(cls, value: str) -> str:
        return value.upper()

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Unknown IANA timezone") from exc
        return value

    @model_validator(mode="after")
    def country_currency(self) -> "ProfileCreate":
        expected = Currency.CAD if self.country == Country.CA else Currency.USD
        if self.currency != expected:
            raise ValueError(f"{self.country} profiles must use {expected}")
        return self


class ProfileRead(ProfileCreate, ORMModel):
    id: UUID
    created_at: datetime
    updated_at: datetime


class TaxProfileWrite(BaseModel):
    tax_year: int = Field(default=2026, ge=2020, le=2100)
    employment_type: Literal[
        "employee", "self_employed", "contractor", "sole_proprietor", "retired", "student", "mixed"
    ] = "employee"
    income_basis: Literal["gross", "net"] = "gross"
    occupation_code: str = Field(default="employee_general", max_length=48)
    filing_status: Literal["single", "married_joint", "head_household"] = "single"
    annual_deductions: Decimal = Field(default=Decimal("0"), ge=0, max_digits=19, decimal_places=4)
    tax_withheld_ytd: Decimal = Field(default=Decimal("0"), ge=0, max_digits=19, decimal_places=4)

    @field_validator("occupation_code")
    @classmethod
    def known_occupation(cls, value: str) -> str:
        if value not in OCCUPATION_CODES:
            raise ValueError("Unknown occupation")
        return value


class TaxProfileRead(TaxProfileWrite, ORMModel):
    id: UUID
    profile_id: UUID
    created_at: datetime
    updated_at: datetime


class TaxDashboardRead(BaseModel):
    month: str
    projected_annual_gross: Decimal
    estimated_annual_tax: Decimal
    estimated_monthly_tax: Decimal
    estimated_monthly_take_home: Decimal
    effective_rate: Decimal
    suggested_reserve_rate: Decimal
    tax_withheld_ytd: Decimal
    projected_tax_to_date: Decimal
    reserve_gap_to_date: Decimal
    occupation_code: str
    rule_pack_version: str
    effective_from: str | None = None
    verified_on: str | None = None
    disclaimer: str


class AccountCreate(BaseModel):
    profile_id: UUID
    name: str = Field(min_length=1, max_length=120)
    type: AccountType
    currency: Currency
    opening_balance: Decimal = Decimal("0")
    is_active: bool = True


class AccountUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    is_active: bool | None = None


class AccountRead(AccountCreate, ORMModel):
    id: UUID
    created_at: datetime
    updated_at: datetime


class TransactionCreate(BaseModel):
    profile_id: UUID
    account_id: UUID
    transfer_account_id: UUID | None = None
    category_code: str | None = None
    type: TransactionType
    amount: Decimal = Field(gt=0, max_digits=19, decimal_places=4)
    currency: Currency
    occurred_at: datetime
    merchant: str | None = Field(default=None, max_length=180)
    description: str | None = Field(default=None, max_length=500)
    source: TransactionSource = TransactionSource.MANUAL
    source_ref: str | None = Field(default=None, max_length=255)
    import_batch_id: UUID | None = None
    recurring_hint: bool = False
    is_fixed: bool = False

    @field_validator("occurred_at")
    @classmethod
    def aware_datetime(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        return value

    @model_validator(mode="after")
    def transfer_rules(self) -> "TransactionCreate":
        if self.type == TransactionType.TRANSFER:
            if not self.transfer_account_id or self.transfer_account_id == self.account_id:
                raise ValueError("transfer requires a different transfer_account_id")
        elif self.transfer_account_id:
            raise ValueError("transfer_account_id is only valid for transfers")
        return self


class TransactionUpdate(BaseModel):
    category_code: str | None = None
    amount: Decimal | None = Field(default=None, gt=0, max_digits=19, decimal_places=4)
    occurred_at: datetime | None = None
    merchant: str | None = Field(default=None, max_length=180)
    description: str | None = Field(default=None, max_length=500)
    recurring_hint: bool | None = None
    is_fixed: bool | None = None

    @field_validator("occurred_at")
    @classmethod
    def aware_datetime(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("occurred_at must be timezone-aware")
        return value


class TransactionRead(ORMModel):
    id: UUID
    profile_id: UUID
    account_id: UUID
    transfer_account_id: UUID | None
    category_id: UUID | None
    type: TransactionType
    amount: Decimal
    currency: Currency
    occurred_at: datetime
    merchant: str | None
    description: str | None
    source: TransactionSource
    source_ref: str | None
    import_batch_id: UUID | None
    recurring_hint: bool
    is_fixed: bool
    created_at: datetime
    updated_at: datetime


class MonthlySummary(BaseModel):
    profile_id: UUID
    month: str
    money_in: Decimal
    earned_income: Decimal
    refunds_received: Decimal
    money_out: Decimal
    money_kept: Decimal
    savings_rate: Decimal | None
    expense_to_income_ratio: Decimal | None
    essential_ratio: Decimal | None
    discretionary_ratio: Decimal | None
    fixed_cost_ratio: Decimal | None
    monthly_cash_surplus: Decimal


class MerchantCategoryRuleWrite(BaseModel):
    profile_id: UUID
    transaction_id: UUID
    category_code: str = Field(min_length=1, max_length=64)
    apply_to_existing: bool = True


class CategoryAmount(BaseModel):
    code: str
    name: str
    nature: str
    amount: Decimal
    share_of_expenses: Decimal | None


class IncomeAnalysis(BaseModel):
    month: str
    current_month: Decimal
    average_3m: Decimal
    average_6m: Decimal
    median_6m: Decimal
    variability: Decimal | None
    typical_income: Decimal
    detected_current_month: Decimal
    manual_override: Decimal | None


class MonthlyIncomeOverrideWrite(BaseModel):
    profile_id: UUID
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    gross_income: Decimal = Field(ge=0, max_digits=19, decimal_places=4)
    note: str | None = Field(default=None, max_length=500)


class MonthlyIncomeOverrideRead(MonthlyIncomeOverrideWrite, ORMModel):
    id: UUID
    created_at: datetime
    updated_at: datetime


class Comparison(BaseModel):
    month: str
    previous_month: str
    current: MonthlySummary
    previous: MonthlySummary
    money_in_change: Decimal | None
    money_out_change: Decimal | None
    money_kept_change: Decimal | None


class ImportDocumentRead(ORMModel):
    id: UUID
    profile_id: UUID
    account_id: UUID | None
    transaction_id: UUID | None
    filename: str
    media_type: str
    content_sha256: str
    source: TransactionSource
    document_kind: DocumentKind
    status: ImportStatus
    extractor: str
    raw_text: str
    vendor: str | None
    document_date: datetime | None
    total: Decimal | None
    tax: Decimal | None
    currency: Currency | None
    confidence: Decimal
    warnings_json: str
    created_at: datetime
    updated_at: datetime
    storage_path: str | None
    import_origin: str


class ImportConfirm(BaseModel):
    account_id: UUID | None = None
    type: TransactionType = TransactionType.EXPENSE
    category_code: str | None = None
    merchant: str | None = None
    amount: Decimal | None = Field(default=None, gt=0)
    occurred_at: datetime | None = None


class ImportDocumentUpdate(BaseModel):
    vendor: str | None = Field(default=None, max_length=180)
    document_date: datetime | None = None
    total: Decimal | None = Field(default=None, gt=0)
    tax: Decimal | None = Field(default=None, ge=0)
    status: ImportStatus | None = None

    @field_validator("document_date")
    @classmethod
    def aware_document_date(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("document_date must include a timezone")
        return value


class EmailScanRequest(BaseModel):
    profile_id: UUID
    account_id: UUID | None = None
    address: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")
    credential: SecretStr
    imap_host: str | None = Field(default=None, max_length=255)
    max_messages: int = Field(default=500, ge=1, le=5000)


class EmailScanRead(BaseModel):
    scanned_messages: int
    imported_documents: int
    duplicates_skipped: int


class InvoiceSearchRead(BaseModel):
    id: UUID
    filename: str
    vendor: str | None
    document_kind: str
    document_date: datetime | None
    total: Decimal | None
    tax: Decimal | None
    currency: str | None
    source: str
    snippet: str


class CategorySuggestionRead(BaseModel):
    category_code: str
    confidence: Decimal
    reason: str


class LeakFindingRead(BaseModel):
    type: LeakType
    merchant: str
    severity: str
    amount: Decimal
    estimated_annual_impact: Decimal
    transaction_ids: tuple[UUID, ...]
    explanation: str


class RecommendationRead(BaseModel):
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
    transaction_ids: tuple[UUID, ...]


class RecommendationDecisionWrite(BaseModel):
    profile_id: UUID
    decision: Literal["expected", "resolved", "remind", "dismiss"]
    remind_at: datetime | None = None
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def reminder_requires_date(self) -> "RecommendationDecisionWrite":
        if self.decision == "remind" and self.remind_at is None:
            raise ValueError("remind_at is required for a reminder")
        if self.remind_at is not None and (
            self.remind_at.tzinfo is None or self.remind_at.utcoffset() is None
        ):
            raise ValueError("remind_at must be timezone-aware")
        return self


class SpendingLimitCreate(BaseModel):
    profile_id: UUID
    category_code: str = Field(min_length=1, max_length=64)
    monthly_limit: Decimal = Field(gt=0)


class SpendingLimitRead(SpendingLimitCreate, ORMModel):
    id: UUID
    enabled: bool
    created_at: datetime
    updated_at: datetime


class BenchmarkRead(BaseModel):
    category: str
    amount: Decimal
    income_share: Decimal | None
    benchmark_low: Decimal
    benchmark_high: Decimal
    personal_normal: Decimal | None
    monthly_limit: Decimal | None
    status: str


class TaxEstimateRequest(BaseModel):
    country: Country
    region: str = Field(min_length=2, max_length=3)
    year: int = 2026
    gross_income: Decimal = Field(ge=0)
    employment_type: str = Field(pattern="^(employee|self_employed)$")
    filing_status: str = "single"
    deductions: Decimal = Field(default=Decimal("0"), ge=0)


class TaxEstimateRead(BaseModel):
    country: str
    region: str
    year: int
    currency: str
    gross_income: Decimal
    taxable_income: Decimal
    federal_tax: Decimal
    regional_tax: Decimal | None
    regional_supported: bool
    payroll_contributions: Decimal
    total_estimated_tax: Decimal
    take_home: Decimal
    effective_rate: Decimal
    self_employed_reserve_rate: Decimal
    rule_pack_version: str
    effective_from: str | None = None
    verified_on: str | None = None
    sources: list[str]
    disclaimer: str


class AdvancedOverviewRead(BaseModel):
    profile_id: UUID
    month: str
    currency: str
    safe_to_spend: Decimal
    planned_spending: Decimal
    tax_reserve: Decimal
    liquid_balance: Decimal
    total_debt: Decimal
    debt_to_income_ratio: Decimal | None
    emergency_fund_months: Decimal | None
    emergency_target: Decimal
    emergency_gap: Decimal
    monthly_cash_surplus: Decimal


class WhatIfRequest(BaseModel):
    profile_id: UUID
    month: str
    income_delta: Decimal = Decimal("0")
    expense_delta: Decimal = Decimal("0")
    one_time_cost: Decimal = Field(default=Decimal("0"), ge=0)


class WhatIfRead(BaseModel):
    month: str
    baseline_income: Decimal
    baseline_expenses: Decimal
    projected_income: Decimal
    projected_expenses: Decimal
    projected_money_kept: Decimal
    projected_savings_rate: Decimal | None
    change_in_cash: Decimal


class BackupRequest(BaseModel):
    passphrase: str = Field(min_length=12, max_length=256)
