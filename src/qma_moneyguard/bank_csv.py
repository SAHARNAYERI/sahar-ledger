"""Conservative bank-statement parsing and transaction reconciliation."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from pathlib import Path

from pypdf import PdfReader


class BankCSVError(ValueError):
    pass


BankStatementError = BankCSVError


@dataclass(frozen=True)
class BankRow:
    row_number: int
    occurred_at: datetime
    description: str
    amount: Decimal
    transaction_type: str
    reference: str


@dataclass(frozen=True)
class BankStatement:
    rows: tuple[BankRow, ...]
    institution: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    stated_deposits: Decimal | None = None
    stated_withdrawals: Decimal | None = None
    extractor: str = "bank-table-v3"
    warnings: tuple[str, ...] = ()


DATE_HEADERS = (
    "date",
    "transaction date",
    "posted date",
    "posting date",
    "effective date",
    "processing date",
    "date de transaction",
    "date d'operation",
    "date d\u2019opération",
)
DESCRIPTION_HEADERS = (
    "description",
    "merchant",
    "payee",
    "name",
    "details",
    "memo",
    "transaction",
    "transaction details",
    "transaction description",
    "libelle",
    "libellé",
    "description de transaction",
)
AMOUNT_HEADERS = (
    "amount",
    "transaction amount",
    "value",
    "net amount",
    "montant",
)
DEBIT_HEADERS = (
    "debit",
    "débit",
    "withdrawal",
    "withdrawals",
    "retrait",
    "retraits",
    "money out",
    "paid out",
    "outflow",
    "charge",
    "debits",
)
CREDIT_HEADERS = (
    "credit",
    "crédit",
    "deposit",
    "deposits",
    "dépôt",
    "dépôts",
    "money in",
    "paid in",
    "inflow",
    "credits",
)
BALANCE_HEADERS = (
    "balance",
    "account balance",
    "running balance",
    "available balance",
    "solde",
)
DIRECTION_HEADERS = (
    "type",
    "transaction type",
    "direction",
    "debit/credit",
    "credit/debit",
    "dr/cr",
    "cr/dr",
    "flow",
    "credit debit indicator",
    "transaction direction",
    "sens",
)
REFERENCE_HEADERS = (
    "reference",
    "reference number",
    "transaction id",
    "confirmation",
    "confirmation number",
    "id",
)
DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%d/%m/%Y",
    "%d/%m/%y",
    "%b %d, %Y",
    "%B %d, %Y",
)

MONTHS = {
    name: index
    for index, name in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        start=1,
    )
}
MONEY_VALUE_RE = re.compile(r"(?<![\w#-])((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\.[0-9]{2})(?!\d)")
RBC_TRANSACTION_RE = re.compile(
    r"(?i)^(?:e-?transfer|contactless interac purchase|visa debit|payroll deposit|"
    r"online banking transfer|auto insurance|monthly fee|service charge|interest)",
)

CANADIAN_INSTITUTIONS = (
    ("Royal Bank of Canada (RBC)", (r"\broyal bank of canada\b", r"\brbc\b")),
    ("TD Canada Trust", (r"\btd canada trust\b", r"\btoronto[ -]dominion\b", r"\btd bank\b")),
    ("Scotiabank", (r"\bscotiabank\b", r"\bbank of nova scotia\b")),
    ("Bank of Montreal (BMO)", (r"\bbank of montreal\b", r"\bbmo\b")),
    ("CIBC", (r"\bcanadian imperial bank of commerce\b", r"\bcibc\b")),
    ("National Bank of Canada", (r"\bnational bank of canada\b", r"\bnbc\b")),
    ("Tangerine Bank", (r"\btangerine bank\b", r"\btangerine\b")),
    ("Simplii Financial", (r"\bsimplii financial\b", r"\bsimplii\b")),
)


def _detect_institution(*values: str) -> str | None:
    haystack = " ".join(values).casefold()
    for institution, patterns in CANADIAN_INSTITUTIONS:
        if any(re.search(pattern, haystack, re.IGNORECASE) for pattern in patterns):
            return institution
    return None


def _rows_period(rows: Sequence[BankRow]) -> tuple[datetime | None, datetime | None]:
    if not rows:
        return None, None
    dates = [row.occurred_at for row in rows]
    return min(dates), max(dates)


def _table_statement(
    matrix: Sequence[Sequence[object]], country: str, filename: str, extractor: str
) -> BankStatement:
    rows = tuple(_parse_rows(matrix, country))
    period_start, period_end = _rows_period(rows)
    metadata = " ".join(_text(cell) for row in matrix[:25] for cell in row)
    return BankStatement(
        rows,
        institution=_detect_institution(filename, metadata),
        period_start=period_start,
        period_end=period_end,
        extractor=extractor,
    )


def _clean_header(value: str) -> str:
    normalized = value.strip().lower().lstrip("\ufeff")
    normalized = re.sub(r"[_\-]+", " ", normalized)
    normalized = re.sub(r"[\[({]\s*(?:cad|usd|eur|gbp)\s*[\])}]", "", normalized)
    normalized = re.sub(r"\s+(?:cad|usd|eur|gbp)$", "", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day).isoformat()
    return str(value).strip()


def _first(row: dict[str, object], names: tuple[str, ...]) -> object:
    return next((row[name] for name in names if name in row and _text(row[name])), "")


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    cleaned = re.sub(r"[^0-9,.()\-+]", "", _text(value)).replace(",", "")
    if not cleaned:
        return None
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = f"-{cleaned[1:-1]}"
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _transaction_direction(direction: object, amount: object) -> str | None:
    """Return the explicit bank direction without guessing from the description."""

    direction_text = re.sub(r"[^a-zà-ÿ]+", " ", _text(direction).casefold()).strip()
    amount_text = _text(amount).casefold().strip()
    income_phrases = (
        "credit",
        "cr",
        "deposit",
        "paid in",
        "money in",
        "inflow",
        "incoming",
        "income",
        "payroll",
        "salary",
        "refund",
        "received",
        "crédit",
        "dépôt",
    )
    expense_phrases = (
        "debit",
        "dr",
        "withdrawal",
        "paid out",
        "money out",
        "outflow",
        "outgoing",
        "expense",
        "purchase",
        "payment",
        "charge",
        "fee",
        "débit",
        "retrait",
    )

    def contains(phrase: str) -> bool:
        return bool(re.search(rf"(^|\s){re.escape(phrase)}($|\s)", direction_text))

    if contains("refund") or contains("reversal") or contains("cashback"):
        return "refund"
    if any(contains(phrase) for phrase in income_phrases):
        return "income"
    if any(contains(phrase) for phrase in expense_phrases):
        return "expense"
    if re.search(r"(?:^|\s)cr\.?$", amount_text):
        return "income"
    if re.search(r"(?:^|\s)dr\.?$", amount_text):
        return "expense"
    return None


def _description_direction(description: str) -> str | None:
    normalized = re.sub(r"[^a-z0-9]+", " ", description.casefold()).strip()
    refund_signals = (
        "refund",
        "purchase reversal",
        "debit reversal",
        "cashback",
        "returned purchase",
    )
    income_signals = (
        "payroll",
        "salary",
        "direct deposit",
        "deposit received",
        "e transfer received",
        "interest paid",
        "government payment",
        "benefit payment",
    )
    if any(signal in normalized for signal in refund_signals):
        return "refund"
    return "income" if any(signal in normalized for signal in income_signals) else None


def _date(value: object, country: str) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=value.tzinfo or UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    ordered = DATE_FORMATS
    if country == "CA":
        ordered = DATE_FORMATS[:2] + DATE_FORMATS[4:6] + DATE_FORMATS[2:4] + DATE_FORMATS[6:]
    for pattern in ordered:
        try:
            return datetime.strptime(_text(value), pattern).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    raise BankCSVError("The CSV text encoding is not supported")


def _header_index(rows: Sequence[Sequence[object]]) -> int:
    for index, cells in enumerate(rows[:25]):
        headers = {_clean_header(_text(value)) for value in cells if _text(value)}
        has_date = any(name in headers for name in DATE_HEADERS)
        has_amount = any(
            name in headers for name in (*AMOUNT_HEADERS, *DEBIT_HEADERS, *CREDIT_HEADERS)
        )
        if has_date and has_amount:
            return index
    raise BankCSVError(
        "No supported header row was found. Include a date column and an amount, debit, "
        "or credit column."
    )


def _parse_rows(rows: Iterable[Sequence[object]], country: str) -> list[BankRow]:
    materialized = [tuple(row) for row in rows]
    if not materialized:
        raise BankCSVError("The statement is empty")
    header_index = _header_index(materialized)
    headers = [_clean_header(_text(value)) for value in materialized[header_index]]
    normalized_rows = [
        {
            header: values[index] if index < len(values) else ""
            for index, header in enumerate(headers)
            if header
        }
        for values in materialized[header_index + 1 :]
    ]
    signed_amount_scheme = any(
        (value := _decimal(_first(row, AMOUNT_HEADERS))) is not None and value < 0
        for row in normalized_rows
    )
    rows: list[BankRow] = []
    previous_balance: Decimal | None = None
    previous_date: datetime | None = None
    for number, row in enumerate(normalized_rows, start=header_index + 2):
        occurred_at = _date(_first(row, DATE_HEADERS), country)
        description = _text(_first(row, DESCRIPTION_HEADERS)) or "Bank transaction"
        debit, credit = _decimal(_first(row, DEBIT_HEADERS)), _decimal(_first(row, CREDIT_HEADERS))
        raw_amount = _first(row, AMOUNT_HEADERS)
        amount = _decimal(raw_amount)
        current_balance = _decimal(_first(row, BALANCE_HEADERS))
        direction = _transaction_direction(
            _first(row, DIRECTION_HEADERS), raw_amount
        ) or _description_direction(description)
        if debit is not None and debit != 0:
            kind, value = "expense", abs(debit)
        elif credit is not None and credit != 0:
            kind, value = "income", abs(credit)
        elif amount is not None and amount != 0:
            if direction:
                kind, value = direction, abs(amount)
            elif (
                amount > 0
                and not signed_amount_scheme
                and current_balance is not None
                and previous_balance is not None
                and occurred_at is not None
                and previous_date is not None
                and occurred_at >= previous_date
                and abs(abs(current_balance - previous_balance) - abs(amount)) <= Decimal("0.01")
            ):
                kind = "income" if current_balance > previous_balance else "expense"
                value = amount
            elif amount > 0 and not signed_amount_scheme:
                kind, value = "expense", amount
            else:
                kind, value = ("expense", abs(amount)) if amount < 0 else ("income", amount)
        else:
            continue
        if not occurred_at:
            continue
        raw_reference = _text(_first(row, REFERENCE_HEADERS))
        fingerprint = "|".join(
            (
                occurred_at.date().isoformat(),
                str(value),
                kind,
                description.casefold(),
                raw_reference,
            )
        )
        reference = hashlib.sha256(fingerprint.encode()).hexdigest()
        rows.append(BankRow(number, occurred_at, description[:180], value, kind, reference))
        if current_balance is not None:
            previous_balance, previous_date = current_balance, occurred_at
    if not rows:
        raise BankCSVError("No valid transaction rows were found")
    return rows


def _csv_rows(data: bytes) -> list[list[str]]:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return list(csv.reader(io.StringIO(text), dialect=dialect))


def _xlsx_rows(data: bytes) -> list[tuple[object, ...]]:
    try:
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise BankCSVError("The Excel workbook is damaged, encrypted, or unsupported") from exc
    try:
        candidates: list[tuple[object, ...]] = []
        for sheet in workbook.worksheets:
            sheet_rows = [tuple(row) for row in sheet.iter_rows(values_only=True)]
            try:
                _header_index(sheet_rows)
            except BankCSVError:
                continue
            candidates.extend(sheet_rows)
            break
        if not candidates:
            raise BankCSVError("No worksheet contains recognizable bank transactions")
        return candidates
    finally:
        workbook.close()


def _xls_rows(data: bytes) -> list[tuple[object, ...]]:
    try:
        import xlrd

        workbook = xlrd.open_workbook(file_contents=data, on_demand=True)
    except Exception as exc:
        raise BankCSVError("The legacy Excel workbook is damaged or unsupported") from exc
    try:
        for sheet in workbook.sheets():
            values: list[tuple[object, ...]] = []
            for row_index in range(sheet.nrows):
                row: list[object] = []
                for cell in sheet.row(row_index):
                    value: object = cell.value
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(value, workbook.datemode)
                    row.append(value)
                values.append(tuple(row))
            try:
                _header_index(values)
            except BankCSVError:
                continue
            return values
        raise BankCSVError("No worksheet contains recognizable bank transactions")
    finally:
        workbook.release_resources()


def _pdf_text_pages(data: bytes) -> list[str]:
    try:
        return [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages]
    except Exception as exc:
        raise BankCSVError("The PDF bank statement is damaged, encrypted, or unreadable") from exc


def _period_from_text(text: str) -> tuple[datetime | None, datetime | None]:
    patterns = (
        r"(?i)from\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})\s+to\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})",
        r"(?i)(?:statement\s+)?period\s*:?\s*([A-Z][a-z]+\s+\d{1,2},\s+\d{4})\s*(?:to|-|through)\s*([A-Z][a-z]+\s+\d{1,2},\s+\d{4})",
        r"(?i)(?:statement\s+)?period\s*:?\s*(\d{4}-\d{2}-\d{2})\s*(?:to|-|through)\s*(\d{4}-\d{2}-\d{2})",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        for date_format in ("%B %d, %Y", "%Y-%m-%d"):
            try:
                return tuple(
                    datetime.strptime(value, date_format).replace(tzinfo=UTC)
                    for value in match.groups()
                )  # type: ignore[return-value]
            except ValueError:
                continue
    return None, None


def _summary_money(text: str, label: str) -> Decimal | None:
    match = re.search(rf"(?i){label}[^\n]*?([0-9][0-9,]*\.\d{{2}})", text)
    return _decimal(match.group(1)) if match else None


def _dated_activity(line: str) -> tuple[int | None, int | None, str]:
    match = re.match(
        r"^(?:(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+)?(.*)$",
        line.strip(),
        re.IGNORECASE,
    )
    if not match:
        return None, None, line
    day, month, remainder = match.groups()
    return (int(day), MONTHS[month.title()], remainder.strip()) if day else (None, None, remainder)


def _activity_date(
    day: int, month: int, period_start: datetime | None, period_end: datetime | None
) -> datetime:
    year = (period_end or period_start or datetime.now(UTC)).year
    if period_start and period_end and period_start.year != period_end.year:
        year = period_start.year if month >= period_start.month else period_end.year
    return datetime(year, month, day, tzinfo=UTC)


def _clean_rbc_description(lines: list[str]) -> str:
    cleaned = [MONEY_VALUE_RE.sub("", line).strip(" -") for line in lines]
    cleaned = [re.sub(r"\s+", " ", line).strip() for line in cleaned if line.strip()]
    action = cleaned[0]
    if "e-transfer" in action.casefold():
        action = " ".join(cleaned)
        action = re.sub(r"(?i)\bC[A-Z0-9]{10,}\b", "", action)
        action = re.sub(r"\s+", " ", action).strip(" -")
        return action[:180] or "e-Transfer"
    if len(cleaned) > 1 and re.search(
        r"(?i)contactless interac purchase|visa debit (?:purchase|reversal|authorization|auth)",
        action,
    ):
        return cleaned[-1][:180]
    action = re.sub(r"(?i)\s+[A-Z0-9]{6,32}$", "", action).strip()
    action = re.sub(r"\s+", " ", action)
    return action[:180] or "Bank transaction"


def _rbc_pdf_statement(data: bytes) -> BankStatement:
    pages = _pdf_text_pages(data)
    text = "\n".join(pages)
    if "RBC personal banking" not in text and "Royal Bank of Canada" not in text:
        raise BankCSVError("This PDF bank statement layout is not recognized yet")
    period_start, period_end = _period_from_text(text)
    current_day: int | None = None
    current_month: int | None = None
    blocks: list[tuple[int, datetime, list[str]]] = []
    row_number = 0
    for page in pages:
        current: list[str] | None = None
        current_date: datetime | None = None
        in_activity = False
        for raw_line in page.splitlines():
            line = " ".join(raw_line.strip().split())
            if line.startswith("Details of your account activity"):
                in_activity = True
                continue
            if not in_activity or line.startswith(("Date Description", "Opening Balance")):
                continue
            if line.startswith(("Closing Balance", "Important information about your account")):
                if current and current_date:
                    blocks.append((row_number, current_date, current))
                current = None
                break
            day, month, activity = _dated_activity(line)
            if day is not None and month is not None:
                current_day, current_month = day, month
            if RBC_TRANSACTION_RE.match(activity):
                if current and current_date:
                    blocks.append((row_number, current_date, current))
                if current_day is None or current_month is None:
                    continue
                row_number += 1
                current_date = _activity_date(current_day, current_month, period_start, period_end)
                current = [activity]
            elif current is not None and line and not re.match(r"^\d+ of \d+$", line):
                current.append(activity)
        if current and current_date:
            blocks.append((row_number, current_date, current))

    rows: list[BankRow] = []
    for number, occurred_at, lines in blocks:
        values = [value for line in lines for value in MONEY_VALUE_RE.findall(line)]
        amount = _decimal(values[0]) if values else None
        if not amount or amount <= 0:
            continue
        combined = " ".join(lines).casefold()
        if "auth reversal expired" in combined:
            transaction_type = "expense"
        elif "reversal" in combined or "authorization expired" in combined:
            transaction_type = "refund"
        elif any(
            signal in combined
            for signal in ("autodeposit", "payroll deposit", "direct deposit", "interest credit")
        ):
            transaction_type = "income"
        else:
            transaction_type = "expense"
        description = _clean_rbc_description(lines)
        fingerprint = "|".join(
            (occurred_at.date().isoformat(), str(amount), transaction_type, description.casefold())
        )
        rows.append(
            BankRow(
                number,
                occurred_at,
                description,
                amount,
                transaction_type,
                hashlib.sha256(fingerprint.encode()).hexdigest(),
            )
        )
    if not rows:
        raise BankCSVError("No RBC transaction rows were recognized in this PDF")
    stated_deposits = _summary_money(text, "Total deposits into your account")
    stated_withdrawals = _summary_money(text, "Total withdrawals from your account")
    parsed_deposits = sum(
        (row.amount for row in rows if row.transaction_type in {"income", "refund"}), Decimal("0")
    )
    parsed_withdrawals = sum(
        (row.amount for row in rows if row.transaction_type == "expense"), Decimal("0")
    )
    warnings = []
    if stated_deposits is not None and parsed_deposits != stated_deposits:
        warnings.append(
            f"Deposit reconciliation differs: statement {stated_deposits}, parsed {parsed_deposits}"
        )
    if stated_withdrawals is not None and parsed_withdrawals != stated_withdrawals:
        warnings.append(
            "Withdrawal reconciliation differs: "
            f"statement {stated_withdrawals}, parsed {parsed_withdrawals}"
        )
    return BankStatement(
        rows=tuple(rows),
        institution="Royal Bank of Canada (RBC)",
        period_start=period_start,
        period_end=period_end,
        opening_balance=_summary_money(text, "opening balance on"),
        closing_balance=_summary_money(text, "closing balance on"),
        stated_deposits=stated_deposits,
        stated_withdrawals=stated_withdrawals,
        extractor="rbc-pdf-v1",
        warnings=tuple(warnings),
    )


GENERIC_PDF_ROW_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2})\s+(.+)$",
    re.IGNORECASE,
)


def _generic_pdf_date(
    raw: str, country: str, period_start: datetime | None, period_end: datetime | None
) -> datetime | None:
    parsed = _date(raw, country)
    if parsed:
        return parsed
    match = re.match(r"(?i)([A-Z]{3})\s+(\d{1,2})", raw)
    if not match:
        return None
    month_number = MONTHS.get(match.group(1).title())
    if not month_number:
        return None
    return _activity_date(int(match.group(2)), month_number, period_start, period_end)


def _generic_pdf_statement(data: bytes, filename: str, country: str) -> BankStatement:
    pages = _pdf_text_pages(data)
    text = "\n".join(pages)
    institution = _detect_institution(filename, text)
    if not institution:
        raise BankCSVError("This PDF bank statement layout is not recognized yet")
    period_start, period_end = _period_from_text(text)
    rows: list[BankRow] = []
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = " ".join(raw_line.strip().split())
        match = GENERIC_PDF_ROW_RE.match(line)
        if not match:
            continue
        raw_date, remainder = match.groups()
        occurred_at = _generic_pdf_date(raw_date, country, period_start, period_end)
        values = MONEY_VALUE_RE.findall(remainder)
        if not occurred_at or not values:
            continue
        amount = _decimal(values[0])
        if not amount or amount <= 0:
            continue
        description = MONEY_VALUE_RE.sub("", remainder, count=1).strip(" -")
        description = MONEY_VALUE_RE.sub("", description).strip(" -")
        combined = remainder.casefold()
        explicit_direction = _transaction_direction(combined, combined)
        inferred = _description_direction(description)
        if "refund" in combined or "reversal" in combined:
            transaction_type = "refund"
        elif explicit_direction or inferred:
            transaction_type = explicit_direction or inferred or "expense"
        else:
            transaction_type = "expense"
        fingerprint = "|".join(
            (occurred_at.date().isoformat(), str(amount), transaction_type, description.casefold())
        )
        rows.append(
            BankRow(
                number,
                occurred_at,
                (description or "Bank transaction")[:180],
                amount,
                transaction_type,
                hashlib.sha256(fingerprint.encode()).hexdigest(),
            )
        )
    if not rows:
        raise BankCSVError(f"No transaction rows were recognized in this {institution} PDF")
    if not period_start or not period_end:
        period_start, period_end = _rows_period(rows)
    stated_deposits = next(
        (
            value
            for label in ("total deposits", "total credits", "deposits and credits")
            if (value := _summary_money(text, label)) is not None
        ),
        None,
    )
    stated_withdrawals = next(
        (
            value
            for label in ("total withdrawals", "total debits", "withdrawals and debits")
            if (value := _summary_money(text, label)) is not None
        ),
        None,
    )
    parsed_deposits = sum(
        (row.amount for row in rows if row.transaction_type in {"income", "refund"}),
        Decimal("0"),
    )
    parsed_withdrawals = sum(
        (row.amount for row in rows if row.transaction_type == "expense"), Decimal("0")
    )
    warnings: list[str] = []
    if stated_deposits is not None and parsed_deposits != stated_deposits:
        warnings.append(
            f"Deposit reconciliation differs: statement {stated_deposits}, parsed {parsed_deposits}"
        )
    if stated_withdrawals is not None and parsed_withdrawals != stated_withdrawals:
        warnings.append(
            "Withdrawal reconciliation differs: "
            f"statement {stated_withdrawals}, parsed {parsed_withdrawals}"
        )
    return BankStatement(
        rows=tuple(rows),
        institution=institution,
        period_start=period_start,
        period_end=period_end,
        opening_balance=_summary_money(text, "opening balance"),
        closing_balance=_summary_money(text, "closing balance"),
        stated_deposits=stated_deposits,
        stated_withdrawals=stated_withdrawals,
        extractor="canadian-bank-pdf-v1",
        warnings=tuple(warnings),
    )


def _ofx_statement(data: bytes, filename: str) -> BankStatement:
    text = _decode(data)
    rows: list[BankRow] = []
    for number, block in enumerate(
        re.findall(r"(?is)<STMTTRN>(.*?)(?=<STMTTRN>|</BANKTRANLIST>|$)", text), start=1
    ):

        def tag(name: str, source: str = block) -> str:
            match = re.search(rf"(?im)<{name}>\s*([^<\r\n]+)", source)
            return match.group(1).strip() if match else ""

        raw_date, raw_amount = tag("DTPOSTED"), _decimal(tag("TRNAMT"))
        if not raw_date or raw_amount is None or raw_amount == 0:
            continue
        try:
            occurred_at = datetime.strptime(raw_date[:8], "%Y%m%d").replace(tzinfo=UTC)
        except ValueError:
            continue
        description = " - ".join(filter(None, (tag("NAME"), tag("MEMO")))) or "Bank transaction"
        transaction_type = (
            "expense" if raw_amount < 0 else (_description_direction(description) or "income")
        )
        reference = (
            tag("FITID")
            or hashlib.sha256(
                f"{occurred_at.date()}|{raw_amount}|{description}".encode()
            ).hexdigest()
        )
        rows.append(
            BankRow(
                number,
                occurred_at,
                description[:180],
                abs(raw_amount),
                transaction_type,
                reference,
            )
        )
    if not rows:
        raise BankCSVError("No valid OFX/QFX transaction rows were found")
    period_start, period_end = _rows_period(rows)
    institution = _detect_institution(filename, text)
    balance_match = re.search(r"(?im)<BALAMT>\s*([^<\r\n]+)", text)
    return BankStatement(
        tuple(rows),
        institution=institution,
        period_start=period_start,
        period_end=period_end,
        closing_balance=_decimal(balance_match.group(1)) if balance_match else None,
        extractor="ofx-v2",
    )


def _mt940_statement(data: bytes, filename: str) -> BankStatement:
    """Parse the common SWIFT MT940/STA offline statement format."""

    text = _decode(data).replace("\r\n", "\n")
    entries = re.findall(r"(?ms)^:61:(.*?)(?=^:61:|^:62[FM]:|\Z)", text)
    rows: list[BankRow] = []
    for number, entry in enumerate(entries, start=1):
        first, *continuation = entry.splitlines()
        match = re.match(
            r"^(\d{6})(?:\d{4})?([R]?[CD])([A-Z])?([0-9,\.]+)(.*)$",
            first.strip(),
        )
        if not match:
            continue
        raw_date, marker, _funds_code, raw_amount, remainder = match.groups()
        try:
            occurred_at = datetime.strptime(raw_date, "%y%m%d").replace(tzinfo=UTC)
            amount = Decimal(raw_amount.replace(",", "."))
        except (ValueError, InvalidOperation):
            continue
        detail = " ".join(line.removeprefix(":86:").strip() for line in continuation)
        description = re.sub(r"\s+", " ", f"{remainder} {detail}").strip(" -")
        is_debit = marker.endswith("D")
        transaction_type = (
            "expense" if is_debit else (_description_direction(description) or "income")
        )
        reference = hashlib.sha256(
            f"{occurred_at.date()}|{amount}|{transaction_type}|{description.casefold()}".encode()
        ).hexdigest()
        rows.append(
            BankRow(
                number,
                occurred_at,
                (description or "Bank transaction")[:180],
                abs(amount),
                transaction_type,
                reference,
            )
        )
    if not rows:
        raise BankCSVError("No valid MT940 transaction rows were found")
    period_start, period_end = _rows_period(rows)
    closing = re.search(r"(?m)^:62[FM]:[CD]\d{6}[A-Z]{3}([0-9,\.]+)", text)
    return BankStatement(
        tuple(rows),
        institution=_detect_institution(filename, text),
        period_start=period_start,
        period_end=period_end,
        closing_balance=_decimal(closing.group(1).replace(",", ".")) if closing else None,
        extractor="mt940-v1",
    )


def _json_statement(data: bytes, country: str) -> BankStatement:
    try:
        payload = json.loads(_decode(data))
    except json.JSONDecodeError as exc:
        raise BankCSVError("The JSON bank statement is not valid JSON") from exc
    if isinstance(payload, dict):
        payload = next(
            (
                payload[key]
                for key in ("transactions", "activity", "items", "data")
                if isinstance(payload.get(key), list)
            ),
            [],
        )
    if not isinstance(payload, list):
        raise BankCSVError("The JSON statement must contain a transaction list")
    keys = sorted({str(key) for item in payload if isinstance(item, dict) for key in item})
    matrix = [keys] + [
        [item.get(key, "") for key in keys] for item in payload if isinstance(item, dict)
    ]
    return _table_statement(matrix, country, "", "bank-json-v2")


def parse_bank_csv(data: bytes, country: str) -> list[BankRow]:
    if not data:
        raise BankCSVError("The CSV file is empty")
    return _parse_rows(_csv_rows(data), country)


def parse_bank_statement(data: bytes, filename: str, country: str) -> list[BankRow]:
    """Parse a supported bank statement and return deterministic transaction rows."""

    return list(parse_bank_statement_details(data, filename, country).rows)


def parse_bank_statement_details(data: bytes, filename: str, country: str) -> BankStatement:
    """Parse statement rows plus period, institution, balance, and reconciliation metadata."""

    if not data:
        raise BankCSVError("The bank statement is empty")
    suffix = Path(filename).suffix.casefold()
    if suffix == ".csv":
        return _table_statement(_csv_rows(data), country, filename, "bank-csv-v4")
    if suffix in {".tsv", ".txt"}:
        return _table_statement(_csv_rows(data), country, filename, "bank-text-v2")
    if suffix in {".xlsx", ".xlsm"}:
        return _table_statement(_xlsx_rows(data), country, filename, "bank-excel-v3")
    if suffix == ".xls":
        return _table_statement(_xls_rows(data), country, filename, "bank-xls-v3")
    if suffix == ".pdf":
        pages = _pdf_text_pages(data)
        text = "\n".join(pages)
        if "RBC personal banking" in text or "Royal Bank of Canada" in text:
            return _rbc_pdf_statement(data)
        return _generic_pdf_statement(data, filename, country)
    if suffix in {".ofx", ".qfx", ".qbo"}:
        return _ofx_statement(data, filename)
    if suffix in {".mt940", ".sta"}:
        return _mt940_statement(data, filename)
    if suffix == ".json":
        return _json_statement(data, country)
    raise BankCSVError(
        "Choose a PDF, CSV, TSV, XLSX, XLSM, XLS, OFX, QFX, QBO, MT940, STA, or JSON bank statement"
    )


def merchant_key(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").casefold())


def match_score(row: BankRow, transaction: object) -> Decimal:
    if Decimal(str(transaction.amount)) != row.amount:  # type: ignore[attr-defined]
        return Decimal("0")
    kind = str(transaction.type)  # type: ignore[attr-defined]
    if kind != row.transaction_type:
        return Decimal("0")
    occurred_at = transaction.occurred_at  # type: ignore[attr-defined]
    if abs((occurred_at.date() - row.occurred_at.date()).days) > 3:
        return Decimal("0")
    candidate = getattr(transaction, "merchant", None) or getattr(transaction, "description", None)
    similarity = SequenceMatcher(
        None, merchant_key(row.description), merchant_key(candidate)
    ).ratio()
    date_score = (
        Decimal("0.30") if occurred_at.date() == row.occurred_at.date() else Decimal("0.20")
    )
    return Decimal("0.55") + date_score + Decimal(str(round(similarity * 0.15, 4)))
