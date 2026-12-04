import imaplib
import mailbox
import re
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from email import policy
from email.message import Message
from email.parser import BytesParser
from pathlib import Path

from qma_moneyguard.importing import ALLOWED_MEDIA_TYPES, MAX_UPLOAD_BYTES

INVOICE_WORDS = re.compile(
    r"(?i)\b(invoice|receipt|bill|statement|order|purchase|payment|payroll|salary|"
    r"deposit|refund|facture|recu|pay stub|credit memo)\b"
)
INCOME_WORDS = re.compile(
    r"(?i)\b(payroll|salary|direct deposit|payment received|deposit received|income|"
    r"wages|client payment|pay stub|commission payment)\b"
)


@dataclass(frozen=True)
class EmailDocument:
    message_id: str
    subject: str
    sender: str
    filename: str
    media_type: str
    content: bytes


def suggested_transaction_type(document: EmailDocument, extracted_text: str) -> str:
    evidence = f"{document.subject}\n{document.sender}\n{extracted_text[:4000]}"
    return "income" if INCOME_WORDS.search(evidence) else "expense"


def provider_host(address: str) -> str | None:
    domain = address.rsplit("@", 1)[-1].lower()
    providers = {
        "gmail.com": "imap.gmail.com",
        "googlemail.com": "imap.gmail.com",
        "outlook.com": "outlook.office365.com",
        "hotmail.com": "outlook.office365.com",
        "live.com": "outlook.office365.com",
        "yahoo.com": "imap.mail.yahoo.com",
        "ymail.com": "imap.mail.yahoo.com",
        "icloud.com": "imap.mail.me.com",
        "me.com": "imap.mail.me.com",
        "mac.com": "imap.mail.me.com",
    }
    return providers.get(domain)


def documents_from_message(message: Message) -> list[EmailDocument]:
    subject = str(message.get("Subject", ""))
    sender = str(message.get("From", ""))
    message_id = str(message.get("Message-ID", ""))
    likely_invoice = bool(INVOICE_WORDS.search(f"{subject} {sender}"))
    found: list[EmailDocument] = []
    for part in message.walk():
        filename = part.get_filename()
        media_type = part.get_content_type().lower()
        if not filename or media_type not in ALLOWED_MEDIA_TYPES:
            continue
        if not likely_invoice and not INVOICE_WORDS.search(filename):
            continue
        content = part.get_payload(decode=True) or b""
        if content and len(content) <= MAX_UPLOAD_BYTES:
            found.append(EmailDocument(message_id, subject, sender, filename, media_type, content))
    if likely_invoice and not found:
        body_parts: list[str] = []
        for part in message.walk():
            if part.get_filename() or part.get_content_type().lower() != "text/plain":
                continue
            payload = part.get_payload(decode=True) or b""
            charset = part.get_content_charset() or "utf-8"
            body_parts.append(payload.decode(charset, errors="replace"))
        body = "\n".join(body_parts).strip()
        if body:
            safe_subject = re.sub(r"[^a-zA-Z0-9_-]+", "-", subject).strip("-")[:80]
            filename = f"{safe_subject or 'email-receipt'}.txt"
            found.append(
                EmailDocument(
                    message_id,
                    subject,
                    sender,
                    filename,
                    "text/plain",
                    body.encode("utf-8")[:MAX_UPLOAD_BYTES],
                )
            )
    return found


def scan_offline_mailbox(data: bytes, filename: str) -> tuple[list[EmailDocument], int]:
    """Read a Google Takeout MBOX or an exported EML without any network access."""

    suffix = Path(filename).suffix.casefold()
    if suffix == ".eml":
        message = BytesParser(policy=policy.default).parsebytes(data)
        return documents_from_message(message), 1
    if suffix != ".mbox":
        raise ValueError("Choose a Gmail Takeout .mbox file or an exported .eml message")

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mbox", delete=False) as temporary:
            temporary.write(data)
            temporary_path = Path(temporary.name)
        box = mailbox.mbox(
            temporary_path,
            factory=lambda stream: BytesParser(policy=policy.default).parse(stream),
            create=False,
        )
        found: list[EmailDocument] = []
        scanned = 0
        try:
            for message in box:
                scanned += 1
                found.extend(documents_from_message(message))
        finally:
            box.close()
        return found, scanned
    finally:
        if temporary_path:
            temporary_path.unlink(missing_ok=True)


def scan_imap(
    address: str,
    credential: str,
    host: str | None = None,
    max_messages: int = 500,
) -> tuple[list[EmailDocument], int]:
    resolved_host = host or provider_host(address)
    if not resolved_host:
        raise ValueError("IMAP server is required for this email provider")
    client = imaplib.IMAP4_SSL(resolved_host, 993, timeout=30)
    scanned = 0
    try:
        client.login(address, credential)
        status, mailboxes = client.list()
        if status != "OK":
            raise ValueError("Could not list email folders")
        results: list[EmailDocument] = []
        remaining = max_messages
        for raw_mailbox in reversed(mailboxes or []):
            if remaining <= 0:
                break
            mailbox = raw_mailbox.decode(errors="replace").rsplit(' "', 1)[-1].strip('"')
            if client.select(f'"{mailbox}"', readonly=True)[0] != "OK":
                continue
            status, ids = client.search(None, "ALL")
            if status != "OK" or not ids or not ids[0]:
                continue
            selected = ids[0].split()[-remaining:]
            remaining -= len(selected)
            for message_number in reversed(selected):
                status, payload = client.fetch(message_number, "(RFC822)")
                scanned += 1
                if status != "OK" or not payload:
                    continue
                raw = next(
                    (item[1] for item in payload if isinstance(item, tuple) and item[1]), None
                )
                if raw:
                    results.extend(
                        documents_from_message(BytesParser(policy=policy.default).parsebytes(raw))
                    )
        return results, scanned
    except imaplib.IMAP4.error as exc:
        raise ValueError(
            "Email sign-in failed. Use the provider's app password or OAuth credential."
        ) from exc
    finally:
        with suppress(imaplib.IMAP4.error, OSError):
            client.logout()
