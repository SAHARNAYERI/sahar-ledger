import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.orm import Session

from qma_moneyguard.advanced import AdvancedFinanceService
from qma_moneyguard.backup_schedule import BackupScheduleError
from qma_moneyguard.backup_schedule import configure as configure_backup_schedule
from qma_moneyguard.backup_schedule import run_backup as run_scheduled_backup
from qma_moneyguard.backup_schedule import status as backup_schedule_status
from qma_moneyguard.bank_csv import BankCSVError, match_score, parse_bank_statement_details
from qma_moneyguard.benchmarking import BenchmarkService
from qma_moneyguard.categorization import suggest_category
from qma_moneyguard.db import (
    Account,
    AuditLog,
    ImportDocument,
    MerchantCategoryRule,
    MonthlyIncomeOverride,
    Profile,
    RecommendationDecision,
    SpendingLimit,
    TaxProfile,
    Transaction,
    engine,
    get_session,
)
from qma_moneyguard.domain import Country, DocumentKind, ImportStatus, TransactionSource
from qma_moneyguard.emailing import (
    scan_imap,
    scan_offline_mailbox,
    suggested_transaction_type,
)
from qma_moneyguard.exports import json_bytes, transaction_csv
from qma_moneyguard.importing import (
    ExtractionError,
    extract_text,
    parse_document,
    sha256,
    source_for_kind,
)
from qma_moneyguard.leaks import LeakDetectionService
from qma_moneyguard.licensing import LicenseError, activate
from qma_moneyguard.licensing import status as license_status
from qma_moneyguard.natural_entry import NaturalEntryError, parse_natural_transaction
from qma_moneyguard.occupations import OCCUPATIONS
from qma_moneyguard.recommendations import build_recommendations
from qma_moneyguard.repositories import AccountRepository, ProfileRepository, TransactionRepository
from qma_moneyguard.rules import region_options
from qma_moneyguard.runtime import document_store_dir
from qma_moneyguard.schemas import (
    AccountCreate,
    AccountRead,
    AccountUpdate,
    AdvancedOverviewRead,
    BackupRequest,
    BenchmarkRead,
    CategoryAmount,
    Comparison,
    EmailScanRead,
    EmailScanRequest,
    FinancialDataReset,
    ImportConfirm,
    ImportDocumentRead,
    ImportDocumentUpdate,
    IncomeAnalysis,
    InvoiceSearchRead,
    LeakFindingRead,
    LicenseActivate,
    LocalIdentitySetup,
    MerchantCategoryRuleWrite,
    MonthlyIncomeOverrideRead,
    MonthlyIncomeOverrideWrite,
    MonthlySummary,
    PasswordChange,
    PasswordWrite,
    PinPreference,
    ProfileCreate,
    ProfileRead,
    QuickTransactionCreate,
    RecommendationDecisionWrite,
    RecommendationRead,
    SpendingLimitCreate,
    SpendingLimitRead,
    TaxDashboardRead,
    TaxEstimateRead,
    TaxEstimateRequest,
    TaxProfileRead,
    TaxProfileWrite,
    TransactionCreate,
    TransactionRead,
    TransactionUpdate,
    WhatIfRead,
    WhatIfRequest,
)
from qma_moneyguard.security import (
    change_app_password,
    configure_local_identity,
    configure_pin,
    create_unlock_session,
    encrypt_backup,
    local_identity_status,
    lock_is_configured,
    revoke_unlock_session,
    sqlite_backup_bytes,
    verify_app_password,
)
from qma_moneyguard.services import (
    AccountService,
    AnalyticsService,
    DomainError,
    ImportService,
    ProfileService,
    TransactionService,
)
from qma_moneyguard.taxes import TaxEstimator

router = APIRouter()


def not_found(name: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{name} not found")


def translate(call):
    try:
        return call()
    except DomainError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "sahar-ledger", "version": "1.5.0"}


@router.get("/license/status")
def get_license_status():
    try:
        return license_status()
    except LicenseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/license/activate")
def activate_license(data: LicenseActivate):
    try:
        return activate(data.code, data.email)
    except LicenseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/metadata/regions")
def regions(country: Country) -> list[dict[str, str]]:
    return region_options(country)


@router.get("/metadata/occupations")
def occupations():
    return OCCUPATIONS


@router.post("/profiles", response_model=ProfileRead, status_code=status.HTTP_201_CREATED)
def create_profile(data: ProfileCreate, session: Session = Depends(get_session)):
    return translate(lambda: ProfileService(session).create(data))


@router.get("/profiles", response_model=list[ProfileRead])
def list_profiles(session: Session = Depends(get_session)):
    return ProfileRepository(session).list()


@router.get("/profiles/{profile_id}", response_model=ProfileRead)
def get_profile(profile_id: UUID, session: Session = Depends(get_session)):
    return ProfileRepository(session).get(profile_id) or (_ for _ in ()).throw(not_found("Profile"))


@router.put("/profiles/{profile_id}", response_model=ProfileRead)
def update_profile(profile_id: UUID, data: ProfileCreate, session: Session = Depends(get_session)):
    entity = ProfileRepository(session).get(profile_id)
    if not entity:
        raise not_found("Profile")
    return translate(lambda: ProfileService(session).update(entity, data))


@router.get("/profiles/{profile_id}/tax-profile", response_model=TaxProfileRead)
def get_tax_profile(profile_id: UUID, session: Session = Depends(get_session)):
    entity = session.scalar(select(TaxProfile).where(TaxProfile.profile_id == profile_id))
    if not entity:
        raise not_found("Tax profile")
    return entity


@router.put("/profiles/{profile_id}/tax-profile", response_model=TaxProfileRead)
def put_tax_profile(
    profile_id: UUID, data: TaxProfileWrite, session: Session = Depends(get_session)
):
    if not session.get(Profile, profile_id):
        raise not_found("Profile")
    entity = session.scalar(select(TaxProfile).where(TaxProfile.profile_id == profile_id))
    before = None
    if entity:
        before = json.dumps(
            {key: str(getattr(entity, key)) for key in data.model_fields_set}, sort_keys=True
        )
        for key, value in data.model_dump().items():
            setattr(entity, key, value)
    else:
        entity = TaxProfile(profile_id=profile_id, **data.model_dump())
        session.add(entity)
        session.flush()
    session.add(
        AuditLog(
            profile_id=profile_id,
            entity_type="tax_profiles",
            entity_id=entity.id,
            action="update" if before else "create",
            before_json=before,
            after_json=data.model_dump_json(),
        )
    )
    session.commit()
    return entity


@router.post("/accounts", response_model=AccountRead, status_code=status.HTTP_201_CREATED)
def create_account(data: AccountCreate, session: Session = Depends(get_session)):
    return translate(lambda: AccountService(session).create(data))


@router.get("/accounts", response_model=list[AccountRead])
def list_accounts(profile_id: UUID, session: Session = Depends(get_session)):
    return AccountRepository(session).list(profile_id)


@router.patch("/accounts/{account_id}", response_model=AccountRead)
def update_account(account_id: UUID, data: AccountUpdate, session: Session = Depends(get_session)):
    entity = AccountRepository(session).get(account_id)
    if not entity:
        raise not_found("Account")
    return AccountService(session).update(entity, data)


@router.post("/transactions", response_model=TransactionRead, status_code=status.HTTP_201_CREATED)
def create_transaction(data: TransactionCreate, session: Session = Depends(get_session)):
    return translate(lambda: TransactionService(session).create(data))


@router.post(
    "/transactions/batch",
    response_model=list[TransactionRead],
    status_code=status.HTTP_201_CREATED,
)
def create_transaction_batch(
    data: list[TransactionCreate], session: Session = Depends(get_session)
):
    if not data or len(data) > 100:
        raise HTTPException(status_code=422, detail="Submit between 1 and 100 transactions")
    service = TransactionService(session)
    try:
        entities = [service.create(item, commit=False) for item in data]
        session.commit()
    except DomainError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return entities


@router.post("/transactions/quick", status_code=status.HTTP_201_CREATED)
def create_quick_transaction(data: QuickTransactionCreate, session: Session = Depends(get_session)):
    profile, account = session.get(Profile, data.profile_id), session.get(Account, data.account_id)
    if not profile or not account or account.profile_id != data.profile_id:
        raise HTTPException(status_code=422, detail="Profile/account mismatch or not found")
    try:
        parsed = parse_natural_transaction(
            data.text, country=profile.country, timezone=profile.timezone
        )
    except NaturalEntryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    transaction = translate(
        lambda: TransactionService(session).create(
            TransactionCreate(
                profile_id=profile.id,
                account_id=account.id,
                category_code=parsed.category_code,
                type=parsed.transaction_type,
                amount=parsed.amount,
                currency=profile.currency,
                occurred_at=parsed.occurred_at,
                merchant=parsed.merchant,
                description=" · ".join(parsed.explanation),
                source=TransactionSource.MANUAL,
            )
        )
    )
    return {
        "transaction": TransactionRead.model_validate(transaction),
        "confidence": parsed.confidence,
        "explanation": parsed.explanation,
    }


@router.get("/transactions", response_model=list[TransactionRead])
def list_transactions(
    profile_id: UUID,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
):
    return TransactionRepository(session).list(profile_id, start, end, limit, offset)


@router.get("/transactions/{transaction_id}", response_model=TransactionRead)
def get_transaction(transaction_id: UUID, session: Session = Depends(get_session)):
    entity = TransactionRepository(session).get(transaction_id)
    if not entity:
        raise not_found("Transaction")
    return entity


@router.patch("/transactions/{transaction_id}", response_model=TransactionRead)
def update_transaction(
    transaction_id: UUID, data: TransactionUpdate, session: Session = Depends(get_session)
):
    entity = TransactionRepository(session).get(transaction_id)
    if not entity:
        raise not_found("Transaction")
    return translate(lambda: TransactionService(session).update(entity, data))


@router.delete("/transactions/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_transaction(transaction_id: UUID, session: Session = Depends(get_session)) -> Response:
    entity = TransactionRepository(session).get(transaction_id)
    if not entity:
        raise not_found("Transaction")
    TransactionService(session).delete(entity)
    return Response(status_code=204)


@router.get("/trash")
def list_trash(profile_id: UUID, session: Session = Depends(get_session)):
    transactions = list(
        session.scalars(
            select(Transaction)
            .where(Transaction.profile_id == profile_id, Transaction.deleted_at.is_not(None))
            .order_by(Transaction.deleted_at.desc())
            .execution_options(include_deleted=True)
        )
    )
    documents = list(
        session.scalars(
            select(ImportDocument)
            .where(ImportDocument.profile_id == profile_id, ImportDocument.deleted_at.is_not(None))
            .order_by(ImportDocument.deleted_at.desc())
            .execution_options(include_deleted=True)
        )
    )
    return {
        "transactions": [
            {
                "id": str(item.id),
                "label": item.merchant or item.description or "Transaction",
                "amount": str(item.amount),
                "deleted_at": item.deleted_at,
            }
            for item in transactions
        ],
        "documents": [
            {
                "id": str(item.id),
                "label": item.filename,
                "amount": str(item.total) if item.total is not None else None,
                "deleted_at": item.deleted_at,
            }
            for item in documents
        ],
    }


def _deleted_transaction(session: Session, transaction_id: UUID) -> Transaction:
    entity = session.scalar(
        select(Transaction)
        .where(Transaction.id == transaction_id)
        .execution_options(include_deleted=True)
    )
    if not entity or not entity.deleted_at:
        raise not_found("Deleted transaction")
    return entity


def _deleted_document(session: Session, document_id: UUID) -> ImportDocument:
    entity = session.scalar(
        select(ImportDocument)
        .where(ImportDocument.id == document_id)
        .execution_options(include_deleted=True)
    )
    if not entity or not entity.deleted_at:
        raise not_found("Deleted document")
    return entity


@router.post("/trash/transactions/{transaction_id}/restore", response_model=TransactionRead)
def restore_transaction(transaction_id: UUID, session: Session = Depends(get_session)):
    return TransactionService(session).restore(_deleted_transaction(session, transaction_id))


@router.delete("/trash/transactions/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT)
def permanently_delete_transaction(
    transaction_id: UUID, confirm: bool = False, session: Session = Depends(get_session)
):
    if not confirm:
        raise HTTPException(status_code=422, detail="Permanent deletion requires confirm=true")
    TransactionService(session).permanently_delete(_deleted_transaction(session, transaction_id))
    return Response(status_code=204)


@router.post("/trash/documents/{document_id}/restore", response_model=ImportDocumentRead)
def restore_document(document_id: UUID, session: Session = Depends(get_session)):
    return ImportService(session).restore(_deleted_document(session, document_id))


@router.delete("/trash/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def permanently_delete_document(
    document_id: UUID, confirm: bool = False, session: Session = Depends(get_session)
):
    if not confirm:
        raise HTTPException(status_code=422, detail="Permanent deletion requires confirm=true")
    ImportService(session).permanently_delete(_deleted_document(session, document_id))
    return Response(status_code=204)


@router.post("/profiles/{profile_id}/reset-financial-data")
def reset_financial_data(
    profile_id: UUID,
    data: FinancialDataReset,
    session: Session = Depends(get_session),
) -> dict[str, int]:
    """Erase one profile's financial history while preserving its identity and settings."""

    if data.confirmation != "DELETE":
        raise HTTPException(status_code=422, detail="Type DELETE to confirm permanent erasure")
    if not session.get(Profile, profile_id):
        raise not_found("Profile")

    documents = list(
        session.scalars(
            select(ImportDocument)
            .where(ImportDocument.profile_id == profile_id)
            .execution_options(include_deleted=True)
        )
    )
    document_paths = [item.storage_path for item in documents if item.storage_path]
    counts = {
        "documents": len(documents),
        "transactions": session.scalar(
            select(func.count())
            .select_from(Transaction)
            .where(Transaction.profile_id == profile_id)
            .execution_options(include_deleted=True)
        )
        or 0,
        "income_overrides": session.scalar(
            select(func.count())
            .select_from(MonthlyIncomeOverride)
            .where(MonthlyIncomeOverride.profile_id == profile_id)
        )
        or 0,
        "merchant_rules": session.scalar(
            select(func.count())
            .select_from(MerchantCategoryRule)
            .where(MerchantCategoryRule.profile_id == profile_id)
        )
        or 0,
    }

    session.execute(delete(ImportDocument).where(ImportDocument.profile_id == profile_id))
    session.execute(delete(Transaction).where(Transaction.profile_id == profile_id))
    session.execute(
        delete(MonthlyIncomeOverride).where(MonthlyIncomeOverride.profile_id == profile_id)
    )
    session.execute(
        delete(RecommendationDecision).where(RecommendationDecision.profile_id == profile_id)
    )
    session.execute(delete(SpendingLimit).where(SpendingLimit.profile_id == profile_id))
    session.execute(
        delete(MerchantCategoryRule).where(MerchantCategoryRule.profile_id == profile_id)
    )
    session.execute(delete(AuditLog).where(AuditLog.profile_id == profile_id))
    session.commit()

    storage_root = document_store_dir().resolve()
    for storage_path in document_paths:
        try:
            candidate = Path(storage_path).resolve()
            if candidate.is_relative_to(storage_root) and candidate.is_file():
                candidate.unlink()
        except OSError:
            continue
    return counts


@router.get("/dashboard/monthly", response_model=MonthlySummary)
def monthly(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    return translate(lambda: AnalyticsService(session).monthly(profile_id, month))


@router.get("/dashboard/categories", response_model=list[CategoryAmount])
def categories(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    return translate(lambda: AnalyticsService(session).categories(profile_id, month))


@router.get("/dashboard/spending-breakdown")
def spending_breakdown(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    return translate(lambda: AnalyticsService(session).spending_breakdown(profile_id, month))


@router.get("/insights/category-review")
def category_review(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    return translate(lambda: AnalyticsService(session).category_review(profile_id, month))


@router.put("/money/merchant-category-rule")
def remember_merchant_category(
    data: MerchantCategoryRuleWrite, session: Session = Depends(get_session)
):
    return translate(
        lambda: TransactionService(session).remember_merchant_category(
            data.profile_id,
            data.transaction_id,
            data.category_code,
            apply_to_existing=data.apply_to_existing,
        )
    )


@router.get("/dashboard/banks")
def bank_comparison(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    return translate(lambda: AnalyticsService(session).bank_comparison(profile_id, month))


@router.get("/dashboard/income", response_model=IncomeAnalysis)
def income(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    return translate(lambda: AnalyticsService(session).income(profile_id, month))


@router.put("/dashboard/income/manual", response_model=MonthlyIncomeOverrideRead)
def set_manual_income(data: MonthlyIncomeOverrideWrite, session: Session = Depends(get_session)):
    if not session.get(Profile, data.profile_id):
        raise not_found("Profile")
    entity = session.scalar(
        select(MonthlyIncomeOverride).where(
            MonthlyIncomeOverride.profile_id == data.profile_id,
            MonthlyIncomeOverride.month == data.month,
        )
    )
    if entity:
        entity.gross_income, entity.note = data.gross_income, data.note
    else:
        entity = MonthlyIncomeOverride(**data.model_dump())
        session.add(entity)
    session.commit()
    return entity


@router.delete("/dashboard/income/manual", status_code=status.HTTP_204_NO_CONTENT)
def clear_manual_income(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    entity = session.scalar(
        select(MonthlyIncomeOverride).where(
            MonthlyIncomeOverride.profile_id == profile_id,
            MonthlyIncomeOverride.month == month,
        )
    )
    if entity:
        session.delete(entity)
        session.commit()
    return Response(status_code=204)


@router.get("/dashboard/comparison", response_model=Comparison)
def comparison(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    return translate(lambda: AnalyticsService(session).comparison(profile_id, month))


@router.get("/dashboard/trends")
def trends(
    profile_id: UUID,
    month: str,
    months: int = Query(default=6, ge=2, le=24),
    session: Session = Depends(get_session),
):
    return translate(lambda: AnalyticsService(session).trends(profile_id, month, months))


@router.get("/insights/spending-patterns")
def spending_patterns(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    return translate(lambda: AnalyticsService(session).spending_patterns(profile_id, month))


@router.post("/imports/bank-csv", status_code=status.HTTP_201_CREATED, include_in_schema=False)
@router.post("/imports/bank-statements", status_code=status.HTTP_201_CREATED)
async def import_bank_statement(
    profile_id: UUID = Form(),
    account_id: UUID = Form(),
    file: UploadFile = File(),
    session: Session = Depends(get_session),
):
    profile, account = session.get(Profile, profile_id), session.get(Account, account_id)
    if not profile or not account or account.profile_id != profile_id:
        raise HTTPException(status_code=422, detail="Profile/account mismatch or not found")
    data = await file.read()
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Statement exceeds the 50 MB offline limit")
    digest = sha256(data)
    duplicate_file = session.scalar(
        select(ImportDocument).where(ImportDocument.content_sha256 == digest)
    )
    if duplicate_file:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "duplicate_statement",
                "message": f"This statement was already imported as {duplicate_file.filename}.",
            },
        )
    try:
        filename = file.filename or "statement.csv"
        statement = parse_bank_statement_details(data, filename, profile.country)
        rows = list(statement.rows)
    except BankCSVError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    suffix = Path(filename).suffix.lower()[:12] or ".csv"
    is_csv = suffix in {".csv", ".tsv", ".txt"}
    stored_path = document_store_dir() / f"{digest}{suffix}"
    stored_path.write_bytes(data)
    document = ImportDocument(
        profile_id=profile_id,
        account_id=account_id,
        filename=filename,
        media_type=file.content_type or "text/csv",
        content_sha256=digest,
        source=TransactionSource.BANK_CSV,
        import_origin=TransactionSource.LOCAL_FILE,
        document_kind=DocumentKind.STATEMENT,
        status=ImportStatus.CONFIRMED,
        extractor=statement.extractor,
        raw_text=(
            data.decode("utf-8-sig", errors="replace")
            if is_csv
            else (
                f"{statement.institution or 'Bank'} statement: {filename} · "
                f"{len(rows)} recognized transaction rows · period "
                f"{statement.period_start.date() if statement.period_start else 'unknown'} to "
                f"{statement.period_end.date() if statement.period_end else 'unknown'}"
            )
        ),
        document_date=statement.period_end,
        vendor=statement.institution,
        total=statement.stated_withdrawals,
        currency=profile.currency,
        confidence=Decimal("1") if not statement.warnings else Decimal("0.90"),
        warnings_json=json.dumps(statement.warnings),
        storage_path=str(stored_path),
    )
    session.add(document)
    session.flush()

    start = min(row.occurred_at for row in rows)
    end = max(row.occurred_at for row in rows)
    candidates = list(
        session.scalars(
            select(Transaction).where(
                Transaction.profile_id == profile_id,
                Transaction.account_id == account_id,
                Transaction.occurred_at >= start - timedelta(days=3),
                Transaction.occurred_at <= end + timedelta(days=3),
            )
        )
    )
    matched_ids: set[UUID] = set()
    matched, created, skipped = 0, 0, 0
    details: list[dict[str, object]] = []
    for row in rows:
        source_ref = f"bank-statement:{row.reference}"
        if session.scalar(
            select(Transaction.id).where(
                Transaction.profile_id == profile_id, Transaction.source_ref == source_ref
            )
        ):
            skipped += 1
            details.append({"row": row.row_number, "result": "previously_imported"})
            continue
        scored = sorted(
            (
                (match_score(row, candidate), candidate)
                for candidate in candidates
                if candidate.id not in matched_ids
            ),
            key=lambda item: item[0],
            reverse=True,
        )
        if scored and scored[0][0] >= Decimal("0.88"):
            score, candidate = scored[0]
            matched_ids.add(candidate.id)
            matched += 1
            details.append(
                {
                    "row": row.row_number,
                    "result": "matched",
                    "transaction_id": str(candidate.id),
                    "confidence": str(score.quantize(Decimal("0.0001"))),
                }
            )
            continue
        transaction = TransactionService(session).create(
            TransactionCreate(
                profile_id=profile_id,
                account_id=account_id,
                type=row.transaction_type,
                amount=row.amount,
                currency=profile.currency,
                occurred_at=row.occurred_at,
                merchant=row.description,
                description=f"Imported from {file.filename or 'bank statement'}",
                source=TransactionSource.BANK_CSV,
                source_ref=source_ref,
                import_batch_id=document.id,
                recurring_hint=any(
                    word in row.description.casefold()
                    for word in ("subscription", "membership", "netflix", "spotify", "adobe")
                ),
            ),
            commit=False,
        )
        candidates.append(transaction)
        created += 1
        details.append(
            {"row": row.row_number, "result": "created", "transaction_id": str(transaction.id)}
        )
    session.commit()
    return {
        "document_id": str(document.id),
        "filename": document.filename,
        "rows": len(rows),
        "matched": matched,
        "created": created,
        "skipped": skipped,
        "institution": statement.institution,
        "period_start": statement.period_start,
        "period_end": statement.period_end,
        "total_deposits": statement.stated_deposits,
        "total_withdrawals": statement.stated_withdrawals,
        "opening_balance": statement.opening_balance,
        "closing_balance": statement.closing_balance,
        "warnings": statement.warnings,
        "details": details,
    }


@router.post(
    "/imports/documents", response_model=ImportDocumentRead, status_code=status.HTTP_201_CREATED
)
async def import_document(
    profile_id: UUID = Form(),
    account_id: UUID | None = Form(default=None),
    source: TransactionSource = Form(default=TransactionSource.LOCAL_FILE),
    file: UploadFile = File(),
    session: Session = Depends(get_session),
):
    profile = session.get(Profile, profile_id)
    if not profile:
        raise not_found("Profile")
    if account_id:
        account = session.get(Account, account_id)
        if not account or account.profile_id != profile_id:
            raise HTTPException(status_code=422, detail="Invalid account")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="Document is empty")
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Document exceeds the 50 MB offline limit")
    digest = sha256(data)
    existing = session.scalar(select(ImportDocument).where(ImportDocument.content_sha256 == digest))
    if existing:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "duplicate_document",
                "message": f"This file was already imported as {existing.filename}.",
                "existing_document_id": str(existing.id),
            },
        )
    try:
        extraction = extract_text(data, file.content_type or "application/octet-stream")
    except ExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    parsed = parse_document(extraction.text, profile.country)
    suffix = Path(file.filename or "document").suffix.lower()[:12]
    stored_path = document_store_dir() / f"{digest}{suffix}"
    if not stored_path.exists():
        stored_path.write_bytes(data)
    document = ImportDocument(
        profile_id=profile_id,
        account_id=account_id,
        filename=file.filename or "document",
        media_type=file.content_type or "application/octet-stream",
        content_sha256=digest,
        source=source_for_kind(parsed.kind),
        import_origin=(
            source
            if source in {TransactionSource.WHATSAPP, TransactionSource.TELEGRAM}
            else TransactionSource.LOCAL_FILE
        ),
        document_kind=parsed.kind,
        status=(
            ImportStatus.EXTRACTED if parsed.total and parsed.date else ImportStatus.NEEDS_REVIEW
        ),
        extractor=extraction.extractor,
        raw_text=extraction.text,
        vendor=parsed.vendor,
        document_date=parsed.date,
        total=parsed.total,
        tax=parsed.tax,
        currency=parsed.currency or profile.currency,
        confidence=parsed.confidence,
        warnings_json=json.dumps(extraction.warnings),
        storage_path=str(stored_path),
    )
    session.add(document)
    session.commit()
    return document


@router.get("/imports/documents", response_model=list[ImportDocumentRead])
def list_imports(
    profile_id: UUID,
    sort_by: str = Query(
        default="newest", pattern="^(newest|oldest|amount_high|amount_low|status)$"
    ),
    session: Session = Depends(get_session),
):
    documents = ImportService(session).list(profile_id)
    if sort_by == "oldest":
        documents.reverse()
    elif sort_by == "amount_high":
        documents.sort(key=lambda item: item.total or Decimal("-1"), reverse=True)
    elif sort_by == "amount_low":
        documents.sort(key=lambda item: item.total or Decimal("Infinity"))
    elif sort_by == "status":
        documents.sort(key=lambda item: (item.status, item.filename.lower()))
    return documents


@router.get("/imports/documents/{document_id}", response_model=ImportDocumentRead)
def get_import(document_id: UUID, session: Session = Depends(get_session)):
    document = ImportService(session).get(document_id)
    if not document:
        raise not_found("Document")
    return document


@router.patch("/imports/documents/{document_id}", response_model=ImportDocumentRead)
def update_import(
    document_id: UUID, data: ImportDocumentUpdate, session: Session = Depends(get_session)
):
    document = ImportService(session).get(document_id)
    if not document:
        raise not_found("Document")
    if document.status == ImportStatus.CONFIRMED:
        raise HTTPException(status_code=422, detail="Delete the linked expense before editing")
    return ImportService(session).update(document, data)


@router.delete("/imports/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_import(
    document_id: UUID,
    delete_transaction: bool = True,
    session: Session = Depends(get_session),
):
    document = ImportService(session).get(document_id)
    if not document:
        raise not_found("Document")
    ImportService(session).delete(document, delete_transaction)
    return Response(status_code=204)


@router.post("/imports/documents/{document_id}/confirm", response_model=TransactionRead)
def confirm_import(document_id: UUID, data: ImportConfirm, session: Session = Depends(get_session)):
    document = ImportService(session).get(document_id)
    if not document:
        raise not_found("Document")
    return translate(lambda: ImportService(session).confirm(document, data))


@router.post("/email/scan", response_model=EmailScanRead)
def scan_email(data: EmailScanRequest, session: Session = Depends(get_session)):
    profile = session.get(Profile, data.profile_id)
    if not profile:
        raise not_found("Profile")
    if data.account_id:
        account = session.get(Account, data.account_id)
        if not account or account.profile_id != data.profile_id:
            raise HTTPException(status_code=422, detail="Invalid account")
    try:
        attachments, scanned = scan_imap(
            data.address,
            data.credential.get_secret_value(),
            data.imap_host,
            data.max_messages,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    imported = duplicates = 0
    for attachment in attachments:
        digest = sha256(attachment.content)
        if session.scalar(select(ImportDocument.id).where(ImportDocument.content_sha256 == digest)):
            duplicates += 1
            continue
        try:
            extraction = extract_text(attachment.content, attachment.media_type)
        except ExtractionError:
            continue
        parsed = parse_document(extraction.text, profile.country)
        session.add(
            ImportDocument(
                profile_id=data.profile_id,
                account_id=data.account_id,
                filename=attachment.filename,
                media_type=attachment.media_type,
                content_sha256=digest,
                source="email",
                document_kind=parsed.kind,
                status=(
                    ImportStatus.EXTRACTED
                    if parsed.total and parsed.date
                    else ImportStatus.NEEDS_REVIEW
                ),
                extractor=f"email:{extraction.extractor}",
                raw_text=(
                    f"Subject: {attachment.subject}\nFrom: {attachment.sender}\n"
                    f"Message-ID: {attachment.message_id}\n\n{extraction.text}"
                ),
                vendor=parsed.vendor,
                document_date=parsed.date,
                total=parsed.total,
                tax=parsed.tax,
                currency=parsed.currency or profile.currency,
                confidence=parsed.confidence,
                warnings_json=json.dumps(
                    [
                        *extraction.warnings,
                        (
                            "Suggested transaction type: "
                            f"{suggested_transaction_type(attachment, extraction.text)}"
                        ),
                    ]
                ),
                import_origin=TransactionSource.EMAIL,
            )
        )
        imported += 1
    session.commit()
    return EmailScanRead(
        scanned_messages=scanned,
        imported_documents=imported,
        duplicates_skipped=duplicates,
    )


@router.post("/email/import-offline", response_model=EmailScanRead)
async def import_offline_email(
    profile_id: UUID = Form(...),
    account_id: UUID | None = Form(None),
    file: UploadFile = File(...),
    session: Session = Depends(get_session),
):
    profile = session.get(Profile, profile_id)
    if not profile:
        raise not_found("Profile")
    if account_id:
        account = session.get(Account, account_id)
        if not account or account.profile_id != profile_id:
            raise HTTPException(status_code=422, detail="Invalid account")
    data = await file.read(250 * 1024 * 1024 + 1)
    if len(data) > 250 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Offline mailbox must be 250 MB or smaller")
    try:
        attachments, scanned = scan_offline_mailbox(data, file.filename or "mailbox")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    imported = duplicates = 0
    for attachment in attachments:
        digest = sha256(attachment.content)
        if session.scalar(select(ImportDocument.id).where(ImportDocument.content_sha256 == digest)):
            duplicates += 1
            continue
        try:
            extraction = extract_text(attachment.content, attachment.media_type)
        except ExtractionError:
            continue
        parsed = parse_document(extraction.text, profile.country)
        session.add(
            ImportDocument(
                profile_id=profile_id,
                account_id=account_id,
                filename=attachment.filename,
                media_type=attachment.media_type,
                content_sha256=digest,
                source=TransactionSource.EMAIL,
                document_kind=parsed.kind,
                status=(
                    ImportStatus.EXTRACTED
                    if parsed.total and parsed.date
                    else ImportStatus.NEEDS_REVIEW
                ),
                extractor=f"offline-email:{extraction.extractor}",
                raw_text=(
                    f"Subject: {attachment.subject}\nFrom: {attachment.sender}\n"
                    f"Message-ID: {attachment.message_id}\n\n{extraction.text}"
                ),
                vendor=parsed.vendor,
                document_date=parsed.date,
                total=parsed.total,
                tax=parsed.tax,
                currency=parsed.currency or profile.currency,
                confidence=parsed.confidence,
                warnings_json=json.dumps(
                    [
                        *extraction.warnings,
                        (
                            "Suggested transaction type: "
                            f"{suggested_transaction_type(attachment, extraction.text)}"
                        ),
                    ]
                ),
                import_origin=TransactionSource.EMAIL,
            )
        )
        imported += 1
    session.commit()
    return EmailScanRead(
        scanned_messages=scanned,
        imported_documents=imported,
        duplicates_skipped=duplicates,
    )


@router.get("/search/invoices", response_model=list[InvoiceSearchRead])
def search_invoices(
    profile_id: UUID,
    query: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
):
    pattern = f"%{query.strip()}%"
    documents = session.scalars(
        select(ImportDocument)
        .where(
            ImportDocument.profile_id == profile_id,
            or_(
                ImportDocument.filename.ilike(pattern),
                ImportDocument.vendor.ilike(pattern),
                ImportDocument.raw_text.ilike(pattern),
            ),
        )
        .order_by(ImportDocument.created_at.desc())
        .limit(limit)
    ).all()
    return [
        InvoiceSearchRead(
            id=document.id,
            filename=document.filename,
            vendor=document.vendor,
            document_kind=document.document_kind,
            document_date=document.document_date,
            total=document.total,
            tax=document.tax,
            currency=document.currency,
            source=document.source,
            snippet=(document.raw_text[:240] + ("…" if len(document.raw_text) > 240 else "")),
        )
        for document in documents
    ]


@router.get("/money/category-suggestion")
def category_suggestion(merchant: str = "", description: str = ""):
    suggestion = suggest_category(merchant, description)
    return suggestion or Response(status_code=204)


@router.get("/insights/leaks", response_model=list[LeakFindingRead])
def leaks(
    profile_id: UUID,
    start: datetime | None = None,
    end: datetime | None = None,
    session: Session = Depends(get_session),
):
    if start and start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    if end and end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    return LeakDetectionService(session).analyze(profile_id, start, end)


@router.get("/insights/recommendations", response_model=list[RecommendationRead])
def recommendations(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    try:
        leak_findings = LeakDetectionService(session).analyze(profile_id)
        benchmark_findings = BenchmarkService(session).report(profile_id, month)
        generated = build_recommendations(leak_findings, benchmark_findings)
        decisions = {
            item.recommendation_id: item
            for item in session.scalars(
                select(RecommendationDecision).where(
                    RecommendationDecision.profile_id == profile_id
                )
            )
        }
        now = datetime.now(UTC)
        visible = []
        for item in generated:
            decision = decisions.get(item.id)
            if not decision:
                visible.append(item)
                continue
            remind_at = decision.remind_at
            if remind_at is not None and remind_at.tzinfo is None:
                remind_at = remind_at.replace(tzinfo=UTC)
            if decision.decision == "remind" and remind_at is not None and remind_at <= now:
                visible.append(item)
        return visible
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/insights/recommendations/{recommendation_id}/decision")
def decide_recommendation(
    recommendation_id: str,
    data: RecommendationDecisionWrite,
    session: Session = Depends(get_session),
):
    if not session.get(Profile, data.profile_id):
        raise not_found("Profile")
    if not recommendation_id.startswith("rec_") or len(recommendation_id) > 32:
        raise HTTPException(status_code=422, detail="Invalid recommendation ID")
    entity = session.scalar(
        select(RecommendationDecision).where(
            RecommendationDecision.profile_id == data.profile_id,
            RecommendationDecision.recommendation_id == recommendation_id,
        )
    )
    before = None
    if entity:
        before = json.dumps(
            {
                "decision": entity.decision,
                "remind_at": str(entity.remind_at),
                "note": entity.note,
            },
            sort_keys=True,
        )
        entity.decision = data.decision
        entity.remind_at = data.remind_at
        entity.note = data.note
    else:
        entity = RecommendationDecision(
            profile_id=data.profile_id,
            recommendation_id=recommendation_id,
            decision=data.decision,
            remind_at=data.remind_at,
            note=data.note,
        )
        session.add(entity)
        session.flush()
    session.add(
        AuditLog(
            profile_id=data.profile_id,
            entity_type="recommendation_decisions",
            entity_id=entity.id,
            action="update" if before else "create",
            before_json=before,
            after_json=data.model_dump_json(),
        )
    )
    session.commit()
    return {
        "recommendation_id": recommendation_id,
        "decision": entity.decision,
        "remind_at": entity.remind_at,
    }


@router.put("/benchmarks/limits", response_model=SpendingLimitRead)
def set_spending_limit(data: SpendingLimitCreate, session: Session = Depends(get_session)):
    return BenchmarkService(session).set_limit(
        data.profile_id, data.category_code, data.monthly_limit
    )


@router.get("/benchmarks/monthly", response_model=list[BenchmarkRead])
def benchmark_report(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    try:
        return BenchmarkService(session).report(profile_id, month)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/taxes/estimate", response_model=TaxEstimateRead)
def tax_estimate(data: TaxEstimateRequest):
    try:
        return TaxEstimator().estimate(
            data.country.value,
            data.region.upper(),
            data.gross_income,
            data.employment_type,
            data.filing_status,
            data.deductions,
            data.year,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/dashboard/tax", response_model=TaxDashboardRead)
def tax_dashboard(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    profile = session.get(Profile, profile_id)
    tax_profile = session.scalar(select(TaxProfile).where(TaxProfile.profile_id == profile_id))
    if not profile:
        raise not_found("Profile")
    if not tax_profile:
        raise HTTPException(
            status_code=422,
            detail="Complete your work and tax profile before using automatic tax estimates",
        )
    income_data = translate(lambda: AnalyticsService(session).income(profile_id, month))
    current = Decimal(str(income_data["current_month"]))
    typical = Decimal(str(income_data["typical_income"]))
    monthly_basis = max(current, typical, Decimal("0"))
    projected_gross = monthly_basis * Decimal("12")
    estimator_type = (
        "self_employed"
        if tax_profile.employment_type
        in {"self_employed", "contractor", "sole_proprietor", "mixed"}
        else "employee"
    )
    try:
        estimate = TaxEstimator().estimate(
            country=profile.country,
            region=profile.region,
            gross_income=projected_gross,
            employment_type=estimator_type,
            filing_status=tax_profile.filing_status,
            deductions=Decimal(str(tax_profile.annual_deductions)),
            year=tax_profile.tax_year,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    annual_tax = Decimal(str(estimate["total_estimated_tax"]))
    monthly_tax = (annual_tax / Decimal("12")).quantize(Decimal("0.01"))
    months_elapsed = int(month.split("-")[1])
    projected_to_date = (monthly_tax * months_elapsed).quantize(Decimal("0.01"))
    withheld = Decimal(str(tax_profile.tax_withheld_ytd))
    return {
        "month": month,
        "projected_annual_gross": projected_gross.quantize(Decimal("0.01")),
        "estimated_annual_tax": annual_tax,
        "estimated_monthly_tax": monthly_tax,
        "estimated_monthly_take_home": (
            current
            if tax_profile.income_basis == "net"
            else max(Decimal("0"), current - monthly_tax)
        ),
        "effective_rate": estimate["effective_rate"],
        "suggested_reserve_rate": estimate["self_employed_reserve_rate"],
        "tax_withheld_ytd": withheld,
        "projected_tax_to_date": projected_to_date,
        "reserve_gap_to_date": max(Decimal("0"), projected_to_date - withheld),
        "occupation_code": tax_profile.occupation_code,
        "rule_pack_version": estimate["rule_pack_version"],
        "effective_from": estimate["effective_from"],
        "verified_on": estimate["verified_on"],
        "disclaimer": estimate["disclaimer"],
    }


@router.get("/advanced/overview", response_model=AdvancedOverviewRead)
def advanced_overview(
    profile_id: UUID,
    month: str,
    planned_spending: Decimal = Decimal("0"),
    tax_reserve: Decimal = Decimal("0"),
    emergency_target_months: Decimal = Decimal("6"),
    session: Session = Depends(get_session),
):
    try:
        return AdvancedFinanceService(session).overview(
            profile_id, month, planned_spending, tax_reserve, emergency_target_months
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/advanced/what-if", response_model=WhatIfRead)
def what_if(data: WhatIfRequest, session: Session = Depends(get_session)):
    return AdvancedFinanceService(session).what_if(
        data.profile_id, data.month, data.income_delta, data.expense_delta, data.one_time_cost
    )


@router.get("/statements/monthly")
def monthly_statement(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    try:
        return AdvancedFinanceService(session).statement(profile_id, month)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/exports/transactions.csv")
def export_transactions(
    profile_id: UUID,
    start: datetime | None = None,
    end: datetime | None = None,
    session: Session = Depends(get_session),
):
    data = transaction_csv(session, profile_id, start, end)
    return Response(
        data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=moneyguard-transactions.csv"},
    )


@router.get("/exports/monthly.json")
def export_statement(profile_id: UUID, month: str, session: Session = Depends(get_session)):
    data = AdvancedFinanceService(session).statement(profile_id, month)
    return Response(
        json_bytes(data),
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename=moneyguard-statement-{month}.json"},
    )


@router.post("/security/backup")
def encrypted_backup(data: BackupRequest):
    try:
        encrypted = encrypt_backup(sqlite_backup_bytes(engine), data.passphrase)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        encrypted,
        media_type="application/octet-stream",
        headers={"Content-Disposition": "attachment; filename=qma-moneyguard.qmabackup"},
    )


@router.get("/security/backup-schedule")
def get_backup_schedule():
    try:
        return backup_schedule_status()
    except BackupScheduleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.put("/security/backup-schedule")
def put_backup_schedule(
    folder: str = Form(min_length=3, max_length=1000),
    frequency: str = Form(),
    passphrase: str = Form(min_length=12, max_length=256),
):
    try:
        return configure_backup_schedule(folder, frequency, passphrase)
    except BackupScheduleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/security/backup-schedule/run")
def create_scheduled_backup():
    try:
        return run_scheduled_backup(engine, force=True)
    except BackupScheduleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/security/lock/status")
def lock_status(request: Request) -> dict[str, object]:
    configured = lock_is_configured()
    from qma_moneyguard.security import valid_unlock_session

    return {
        "configured": configured,
        "unlocked": not configured or valid_unlock_session(request.cookies.get("qma_session")),
        **(local_identity_status() if configured else {"email": None, "pin_configured": False}),
    }


@router.post("/security/lock/setup", status_code=status.HTTP_204_NO_CONTENT)
def setup_lock(data: LocalIdentitySetup):
    if lock_is_configured():
        raise HTTPException(status_code=409, detail="App password is already configured")
    try:
        configure_local_identity(
            data.email,
            data.password.get_secret_value(),
            data.pin.get_secret_value() if data.pin else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(status_code=204)


@router.post("/security/lock/unlock", status_code=status.HTTP_204_NO_CONTENT)
def unlock(data: PasswordWrite):
    if not lock_is_configured() or not verify_app_password(data.password.get_secret_value()):
        raise HTTPException(status_code=401, detail="Incorrect password")
    response = Response(status_code=204)
    response.set_cookie(
        "qma_session",
        create_unlock_session(),
        max_age=30 * 60,
        httponly=True,
        samesite="strict",
    )
    return response


@router.post("/security/lock/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request):
    revoke_unlock_session(request.cookies.get("qma_session"))
    response = Response(status_code=204)
    response.delete_cookie("qma_session")
    return response


@router.post("/security/lock/change", status_code=status.HTTP_204_NO_CONTENT)
def change_password(data: PasswordChange):
    try:
        change_app_password(
            data.current_password.get_secret_value(), data.new_password.get_secret_value()
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    response = Response(status_code=204)
    response.set_cookie(
        "qma_session",
        create_unlock_session(),
        max_age=30 * 60,
        httponly=True,
        samesite="strict",
    )
    return response


@router.put("/security/lock/pin", status_code=status.HTTP_204_NO_CONTENT)
def set_pin(data: PinPreference):
    try:
        configure_pin(
            data.current_password.get_secret_value(),
            data.pin.get_secret_value() if data.pin else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(status_code=204)


@router.post("/security/lock/now", status_code=status.HTTP_204_NO_CONTENT)
def lock_now(request: Request):
    return logout(request)


@router.get("/settings/status")
def settings_status(session: Session = Depends(get_session)) -> dict[str, object]:
    integrity = session.execute(text("PRAGMA quick_check")).scalar_one()
    documents = session.scalar(select(func.count()).select_from(ImportDocument)) or 0
    transactions = session.scalar(select(func.count()).select_from(Transaction)) or 0
    profiles = session.scalar(select(func.count()).select_from(Profile)) or 0
    audit_events = session.scalar(select(func.count()).select_from(AuditLog)) or 0
    stored_bytes = 0
    for storage_path in session.scalars(
        select(ImportDocument.storage_path).where(ImportDocument.storage_path.is_not(None))
    ):
        try:
            stored_bytes += Path(storage_path).stat().st_size
        except OSError:
            continue
    return {
        "version": "1.5.0",
        "database_integrity": integrity,
        "profiles": profiles,
        "transactions": transactions,
        "documents": documents,
        "audit_events": audit_events,
        "stored_document_bytes": stored_bytes,
        "automatic_lock_minutes": 30,
        "telemetry": False,
        "live_database_encrypted": False,
    }

