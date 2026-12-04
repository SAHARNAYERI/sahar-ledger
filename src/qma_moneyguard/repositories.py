from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from qma_moneyguard.db import Account, Category, Profile, Transaction


class ProfileRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, entity_id: UUID) -> Profile | None:
        return self.session.get(Profile, entity_id)

    def list(self) -> list[Profile]:
        return list(self.session.scalars(select(Profile).order_by(Profile.created_at)))

    def add(self, entity: Profile) -> Profile:
        self.session.add(entity)
        self.session.flush()
        return entity


class AccountRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, entity_id: UUID) -> Account | None:
        return self.session.get(Account, entity_id)

    def list(self, profile_id: UUID) -> list[Account]:
        return list(
            self.session.scalars(
                select(Account).where(Account.profile_id == profile_id).order_by(Account.name)
            )
        )

    def add(self, entity: Account) -> Account:
        self.session.add(entity)
        self.session.flush()
        return entity


class CategoryRepository:
    def __init__(self, session: Session):
        self.session = session

    def by_code(self, code: str) -> Category | None:
        return self.session.scalar(select(Category).where(Category.code == code))

    def list(self) -> list[Category]:
        return list(self.session.scalars(select(Category).order_by(Category.code)))


class TransactionRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, entity_id: UUID) -> Transaction | None:
        return self.session.get(Transaction, entity_id)

    def add(self, entity: Transaction) -> Transaction:
        self.session.add(entity)
        self.session.flush()
        return entity

    def list(
        self,
        profile_id: UUID,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Transaction]:
        query = select(Transaction).where(Transaction.profile_id == profile_id)
        if start:
            query = query.where(Transaction.occurred_at >= start)
        if end:
            query = query.where(Transaction.occurred_at < end)
        return list(
            self.session.scalars(
                query.order_by(Transaction.occurred_at.desc()).limit(limit).offset(offset)
            )
        )
