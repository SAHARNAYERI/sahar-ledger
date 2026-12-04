from enum import StrEnum


class Country(StrEnum):
    CA = "CA"
    US = "US"


class Currency(StrEnum):
    CAD = "CAD"
    USD = "USD"


class AccountType(StrEnum):
    CHECKING = "checking"
    SAVINGS = "savings"
    CREDIT = "credit"
    CASH = "cash"
    INVESTMENT = "investment"
    LOAN = "loan"
    OTHER = "other"


class TransactionType(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"
    TRANSFER = "transfer"
    REFUND = "refund"


class TransactionSource(StrEnum):
    MANUAL = "manual"
    BANK_CSV = "bank_csv"
    BANK_PDF = "bank_pdf"
    EMAIL = "email"
    INVOICE = "invoice"
    RECEIPT = "receipt"
    SYSTEM = "system"
    LOCAL_FILE = "local_file"
    WHATSAPP = "whatsapp"
    TELEGRAM = "telegram"


class SpendingNature(StrEnum):
    ESSENTIAL = "essential"
    DISCRETIONARY = "discretionary"
    NEUTRAL = "neutral"


class AuditAction(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    RESTORE = "restore"


class DocumentKind(StrEnum):
    INVOICE = "invoice"
    RECEIPT = "receipt"
    STATEMENT = "statement"
    UNKNOWN = "unknown"


class ImportStatus(StrEnum):
    EXTRACTED = "extracted"
    NEEDS_REVIEW = "needs_review"
    CONFIRMED = "confirmed"
    FAILED = "failed"
    REJECTED = "rejected"


class LeakType(StrEnum):
    SUBSCRIPTION = "subscription"
    DUPLICATE_CHARGE = "duplicate_charge"
    PRICE_CREEP = "price_creep"
    BILL_INCREASE = "bill_increase"
    UNUSUAL_SPEND = "unusual_spend"
