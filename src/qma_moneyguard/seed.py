from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select

from qma_moneyguard.catalog import CATEGORIES
from qma_moneyguard.db import Account, Base, Category, Profile, SessionLocal, Transaction, engine


def seed_categories(session) -> None:
    for code, name, parent, nature, is_income in CATEGORIES:
        if not session.scalar(select(Category).where(Category.code == code)):
            session.add(
                Category(
                    code=code, name=name, parent_code=parent, nature=nature, is_income=is_income
                )
            )


def seed_demo() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        seed_categories(session)
        if session.scalar(select(Profile).where(Profile.name == "Demo Canada")):
            session.commit()
            return
        profile = Profile(
            name="Demo Canada",
            country="CA",
            region="ON",
            currency="CAD",
            timezone="America/Toronto",
        )
        session.add(profile)
        session.flush()
        account = Account(
            profile_id=profile.id,
            name="Everyday Chequing",
            type="checking",
            currency="CAD",
            opening_balance=Decimal("2500"),
        )
        session.add(account)
        session.flush()
        now = datetime.now(UTC)
        salary = session.scalar(select(Category).where(Category.code == "income.salary"))
        groceries = session.scalar(select(Category).where(Category.code == "food.groceries"))
        session.add_all(
            [
                Transaction(
                    profile_id=profile.id,
                    account_id=account.id,
                    category_id=salary.id,
                    type="income",
                    amount=Decimal("5200"),
                    currency="CAD",
                    occurred_at=now,
                    merchant="Employer",
                    source="system",
                    source_ref="demo:salary",
                ),
                Transaction(
                    profile_id=profile.id,
                    account_id=account.id,
                    category_id=groceries.id,
                    type="expense",
                    amount=Decimal("186.40"),
                    currency="CAD",
                    occurred_at=now,
                    merchant="Local Market",
                    source="system",
                    source_ref="demo:groceries",
                ),
            ]
        )
        session.commit()


def main() -> None:
    seed_demo()
    print("Demo data seeded.")


if __name__ == "__main__":
    main()
