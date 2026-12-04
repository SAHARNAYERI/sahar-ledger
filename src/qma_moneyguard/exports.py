import csv
import io
import json
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from qma_moneyguard.db import Transaction


def transaction_csv(
    session: Session, profile_id: UUID, start: datetime | None, end: datetime | None
) -> bytes:
    query = select(Transaction).where(Transaction.profile_id == profile_id)
    if start:
        query = query.where(Transaction.occurred_at >= start)
    if end:
        query = query.where(Transaction.occurred_at < end)
    transactions = session.scalars(query.order_by(Transaction.occurred_at)).all()
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "id",
            "date",
            "type",
            "amount",
            "currency",
            "merchant",
            "category",
            "source",
            "description",
        ]
    )
    for tx in transactions:
        writer.writerow(
            [
                tx.id,
                tx.occurred_at.isoformat(),
                tx.type,
                f"{Decimal(tx.amount):.2f}",
                tx.currency,
                tx.merchant or "",
                tx.category.code if tx.category else "",
                tx.source,
                tx.description or "",
            ]
        )
    return output.getvalue().encode("utf-8-sig")


def json_bytes(value: object) -> bytes:
    return json.dumps(value, default=str, ensure_ascii=False, indent=2).encode("utf-8")
