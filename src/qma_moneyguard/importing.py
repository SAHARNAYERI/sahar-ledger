import hashlib
import io
import re
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from PIL import Image
from pypdf import PdfReader

from qma_moneyguard.domain import DocumentKind

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
ALLOWED_MEDIA_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/png",
    "image/webp",
    "text/csv",
    "application/csv",
    "application/vnd.ms-excel",
    "text/plain",
}


class ExtractionError(ValueError):
    pass


_OCR_ENGINE = None
_OCR_INIT_LOCK = threading.Lock()
_OCR_RUN_LOCK = threading.Lock()


def _ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        with _OCR_INIT_LOCK:
            if _OCR_ENGINE is None:
                try:
                    import onnxruntime
                    from rapidocr import RapidOCR

                    disable_telemetry = getattr(onnxruntime, "disable_telemetry_events", None)
                    if disable_telemetry:
                        disable_telemetry()
                    _OCR_ENGINE = RapidOCR(params={"Global.log_level": "error"})
                except Exception as exc:
                    raise ExtractionError("The bundled offline OCR engine could not start") from exc
    return _OCR_ENGINE


def _ocr(image: Image.Image) -> tuple[str, float]:
    try:
        with _OCR_RUN_LOCK:
            result = _ocr_engine()(image.convert("RGB"))
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("Offline OCR could not read this image") from exc
    texts = tuple(getattr(result, "txts", ()) or ())
    scores = tuple(float(value) for value in (getattr(result, "scores", ()) or ()))
    return "\n".join(texts), sum(scores) / len(scores) if scores else 0.0


def _ocr_pdf(data: bytes, max_pages: int = 20) -> tuple[str, tuple[str, ...]]:
    try:
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(data)
        page_count = len(document)
        texts = []
        confidences = []
        for index in range(min(page_count, max_pages)):
            page = document[index]
            bitmap = page.render(scale=2)
            text, confidence = _ocr(bitmap.to_pil())
            if text:
                texts.append(text)
                confidences.append(confidence)
            bitmap.close()
            page.close()
        document.close()
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("The scanned PDF could not be rendered for offline OCR") from exc
    warnings = []
    if page_count > max_pages:
        warnings.append(f"OCR analyzed the first {max_pages} of {page_count} pages")
    if confidences:
        warnings.append(f"Average OCR confidence: {sum(confidences) / len(confidences):.0%}")
    if not texts:
        warnings.append("No readable text was detected in the scanned PDF")
    return "\n".join(texts), tuple(warnings)


@dataclass(frozen=True)
class Extraction:
    text: str
    extractor: str
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedDocument:
    kind: DocumentKind
    vendor: str | None
    date: datetime | None
    total: Decimal | None
    tax: Decimal | None
    currency: str | None
    confidence: Decimal


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_text(data: bytes, media_type: str) -> Extraction:
    if not data:
        raise ExtractionError("Empty document")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ExtractionError("Document exceeds the 15 MB limit")
    if media_type not in ALLOWED_MEDIA_TYPES:
        raise ExtractionError(f"Unsupported media type: {media_type}")
    if media_type in {"text/plain", "text/csv", "application/csv", "application/vnd.ms-excel"}:
        return Extraction(data.decode("utf-8-sig", errors="replace"), "utf8")
    if media_type == "application/pdf":
        try:
            text = "\n".join(
                page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages
            )
        except Exception as exc:
            raise ExtractionError("Unreadable PDF") from exc
        if len(text.strip()) >= 50:
            return Extraction(text, "pypdf")
        ocr_text, warnings = _ocr_pdf(data)
        combined = "\n".join(part for part in (text.strip(), ocr_text.strip()) if part)
        return Extraction(combined, "pypdf+rapidocr", warnings)
    try:
        image = Image.open(io.BytesIO(data))
        image.verify()
    except Exception as exc:
        raise ExtractionError("Unreadable image") from exc
    image = Image.open(io.BytesIO(data))
    text, confidence = _ocr(image)
    warnings = (
        (f"Average OCR confidence: {confidence:.0%}",)
        if text
        else ("No readable text was detected in the image",)
    )
    return Extraction(text, "rapidocr", warnings)


MONEY_RE = re.compile(r"(?i)(?:CAD|USD|C\$|US\$|\$)?\s*(-?\d+(?:,\d{3})*(?:\.\d{2}))")
DATE_PATTERNS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y", "%b %d, %Y", "%B %d, %Y")
DATE_RE = re.compile(
    r"(?i)(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},\s+\d{4})"
)


def _money(value: str) -> Decimal | None:
    try:
        return Decimal(value.replace(",", ""))
    except InvalidOperation:
        return None


def parse_document(text: str, country: str | None = None) -> ParsedDocument:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    lowered = text.lower()
    kind = (
        DocumentKind.INVOICE
        if "invoice" in lowered
        else (
            DocumentKind.RECEIPT
            if ("receipt" in lowered or "thank you" in lowered)
            else DocumentKind.STATEMENT if "statement" in lowered else DocumentKind.UNKNOWN
        )
    )
    vendor = next(
        (line[:180] for line in lines if not MONEY_RE.fullmatch(line) and len(line) <= 180), None
    )
    currency = (
        "CAD"
        if any(token in text.upper() for token in ("CAD", "C$", "GST", "HST"))
        else "USD" if any(token in text.upper() for token in ("USD", "US$")) else None
    )
    date = None
    date_candidates: list[tuple[int, str]] = []
    for line in lines:
        match = DATE_RE.search(line)
        if match:
            label = line.lower()
            priority = (
                0
                if any(
                    key in label for key in ("invoice date", "purchase date", "transaction date")
                )
                else 1
            )
            if any(key in label for key in ("due date", "payment date", "billing period")):
                priority = 2
            date_candidates.append((priority, match.group(1)))
    numeric_patterns = (
        ("%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y")
        if country == "US"
        else ("%d/%m/%Y", "%m/%d/%Y", "%m/%d/%y")
    )
    patterns = ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", *numeric_patterns)
    for _, candidate in sorted(date_candidates):
        for pattern in patterns:
            try:
                date = datetime.strptime(candidate, pattern).replace(tzinfo=UTC)
                break
            except ValueError:
                continue
        if date:
            break
    total = tax = None
    for line in reversed(lines):
        match = MONEY_RE.search(line)
        if not match:
            continue
        value = _money(match.group(1))
        label = line.lower()
        if tax is None and any(word in label for word in ("tax", "gst", "hst", "pst")):
            tax = value
        if total is None and any(
            word in label for word in ("total", "amount due", "balance due", "grand total")
        ):
            total = value
    if total is None:
        values = [_money(match.group(1)) for match in MONEY_RE.finditer(text)]
        total = max((value for value in values if value is not None), default=None)
    present = sum(value is not None for value in (vendor, date, total))
    confidence = Decimal(present) / Decimal("3")
    return ParsedDocument(kind, vendor, date, total, tax, currency, confidence)


def source_for_kind(kind: DocumentKind) -> str:
    return (
        "invoice"
        if kind == DocumentKind.INVOICE
        else "receipt" if kind == DocumentKind.RECEIPT else "bank_pdf"
    )
