"""Business MVP domain for QMA Insight.

All calculations in this module are deterministic and return their evidence inputs.
The local assistant only renders results produced by these functions.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, Text, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from qma_moneyguard.db import GUID, Base, get_session, utcnow


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(160))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    owner_id: Mapped[UUID] = mapped_column(GUID(), ForeignKey("users.id"), index=True)
    plan: Mapped[str] = mapped_column(String(24), default="trial")
    credits: Mapped[int] = mapped_column(Integer, default=100)
    access_status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        Index("uq_membership_workspace_user", "workspace_id", "user_id", unique=True),
    )
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(GUID(), ForeignKey("workspaces.id"), index=True)
    user_id: Mapped[UUID] = mapped_column(GUID(), ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="member")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (Index("uq_product_workspace_sku", "workspace_id", "sku", unique=True),)
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(GUID(), ForeignKey("workspaces.id"), index=True)
    sku: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=Decimal("0"))
    list_price: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=Decimal("0"))
    stock_on_hand: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=Decimal("0"))
    reorder_point: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=Decimal("0"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class BusinessEvent(Base):
    __tablename__ = "business_events"
    __table_args__ = (Index("ix_business_event_workspace_date", "workspace_id", "occurred_at"),)
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(GUID(), ForeignKey("workspaces.id"), index=True)
    product_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("products.id"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(20))
    quantity: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=Decimal("1"))
    unit_amount: Mapped[Decimal] = mapped_column(Numeric(19, 4))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=Decimal("0"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    source: Mapped[str] = mapped_column(String(32), default="manual")
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), default=Decimal("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BusinessSnapshot(Base):
    __tablename__ = "business_snapshots"
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(GUID(), ForeignKey("workspaces.id"), index=True)
    label: Mapped[str] = mapped_column(String(120))
    metrics_json: Mapped[str] = mapped_column(Text)
    evidence_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    __tablename__ = "business_audit_events"
    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(GUID(), ForeignKey("workspaces.id"), index=True)
    actor_email: Mapped[str] = mapped_column(String(320))
    action: Mapped[str] = mapped_column(String(80))
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(64))
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Model(BaseModel):
    model_config = ConfigDict(from_attributes=True)


Email = Annotated[str, Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]


class Signup(Model):
    email: Email
    workspace_name: str = Field(min_length=1, max_length=160)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")


class WorkspaceRead(Model):
    id: UUID
    name: str
    currency: str
    owner_id: UUID
    plan: str
    credits: int
    access_status: str


class AccessUpdate(Model):
    actor_email: Email
    plan: str | None = Field(default=None, pattern=r"^(trial|starter|growth|enterprise)$")
    credits: int | None = Field(default=None, ge=0, le=10_000_000)
    access_status: str | None = Field(default=None, pattern=r"^(active|paused|blocked)$")


class ProductWrite(Model):
    actor_email: Email
    sku: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    category: str | None = Field(default=None, max_length=120)
    unit_cost: Decimal = Field(default=Decimal("0"), ge=0)
    list_price: Decimal = Field(default=Decimal("0"), ge=0)
    stock_on_hand: Decimal = Field(default=Decimal("0"), ge=0)
    reorder_point: Decimal = Field(default=Decimal("0"), ge=0)


class EventWrite(Model):
    actor_email: Email
    product_id: UUID | None = None
    kind: str = Field(pattern=r"^(sale|purchase|return|adjustment)$")
    quantity: Decimal = Field(gt=0)
    unit_amount: Decimal = Field(ge=0)
    unit_cost: Decimal = Field(default=Decimal("0"), ge=0)
    occurred_at: datetime
    source: str = Field(default="manual", max_length=32)
    source_ref: str | None = Field(default=None, max_length=255)
    confidence: Decimal = Field(default=Decimal("1"), ge=0, le=1)

    @field_validator("occurred_at")
    @classmethod
    def aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("occurred_at must include timezone")
        return value


def _member(
    session: Session,
    workspace_id: UUID,
    email: str,
    owner: bool = False,
    allow_inactive: bool = False,
) -> tuple[User, Membership]:
    user = session.scalar(select(User).where(func.lower(User.email) == email.lower()))
    membership = session.scalar(
        select(Membership).where(
            Membership.workspace_id == workspace_id, Membership.user_id == getattr(user, "id", None)
        )
    )
    if not user or not membership or (owner and membership.role not in {"owner", "admin"}):
        raise HTTPException(status_code=403, detail="Workspace access denied")
    workspace = session.get(Workspace, workspace_id)
    if not workspace or (workspace.access_status != "active" and not allow_inactive):
        raise HTTPException(status_code=403, detail="Workspace is not active")
    return user, membership


def _audit(
    session: Session,
    workspace_id: UUID,
    email: str,
    action: str,
    entity: object,
    detail: dict | None = None,
) -> None:
    session.add(
        AuditEvent(
            workspace_id=workspace_id,
            actor_email=email.lower(),
            action=action,
            entity_type=type(entity).__name__,
            entity_id=str(entity.id),
            detail_json=json.dumps(detail or {}, default=str, sort_keys=True),
        )
    )


def _analytics(session: Session, workspace_id: UUID) -> dict:
    def amount(value: Decimal) -> str:
        return str(value.quantize(Decimal("0.0001")))

    events = list(
        session.scalars(
            select(BusinessEvent).where(BusinessEvent.workspace_id == workspace_id)
        ).all()
    )
    products = list(
        session.scalars(select(Product).where(Product.workspace_id == workspace_id)).all()
    )
    sales = sum((e.quantity * e.unit_amount for e in events if e.kind == "sale"), Decimal("0"))
    returns = sum((e.quantity * e.unit_amount for e in events if e.kind == "return"), Decimal("0"))
    cogs = sum((e.quantity * e.unit_cost for e in events if e.kind == "sale"), Decimal("0"))
    purchases = sum(
        (e.quantity * e.unit_amount for e in events if e.kind == "purchase"), Decimal("0")
    )
    revenue = sales - returns
    profit = revenue - cogs
    inventory_value = sum((p.stock_on_hand * p.unit_cost for p in products), Decimal("0"))
    low_stock = [p for p in products if p.stock_on_hand <= p.reorder_point]
    negative_margin = [p for p in products if p.list_price < p.unit_cost]
    margin = (profit / revenue * 100) if revenue else Decimal("0")
    completeness = {
        "products": bool(products),
        "sales": any(e.kind == "sale" for e in events),
        "purchases": any(e.kind == "purchase" for e in events),
        "returns": any(e.kind == "return" for e in events),
    }
    completeness_score = sum(completeness.values()) * 25
    health = max(
        0,
        min(
            100,
            round(
                float(
                    50 + min(margin, Decimal("30")) - len(low_stock) * 5 - len(negative_margin) * 10
                )
            ),
        ),
    )
    evidence = {
        "event_ids": [str(e.id) for e in events],
        "product_ids": [str(p.id) for p in products],
        "event_count": len(events),
        "product_count": len(products),
    }
    recommendations = []
    for product in low_stock:
        recommendations.append(
            {
                "type": "stockout_risk",
                "severity": "high",
                "title": f"Replenish {product.name}",
                "impact": amount(
                    max(product.reorder_point - product.stock_on_hand, Decimal("0"))
                    * product.unit_cost
                ),
                "confidence": "1.0000",
                "evidence_ids": [str(product.id)],
            }
        )
    for product in negative_margin:
        recommendations.append(
            {
                "type": "negative_margin",
                "severity": "critical",
                "title": f"Review price for {product.name}",
                "impact": amount(product.unit_cost - product.list_price),
                "confidence": "1.0000",
                "evidence_ids": [str(product.id)],
            }
        )
    return {
        "revenue": amount(revenue),
        "sales": amount(sales),
        "returns": amount(returns),
        "purchases": amount(purchases),
        "cogs": amount(cogs),
        "gross_profit": amount(profit),
        "gross_margin_percent": str(margin.quantize(Decimal("0.01"))),
        "inventory_value": amount(inventory_value),
        "low_stock_count": len(low_stock),
        "negative_margin_count": len(negative_margin),
        "business_health_score": health,
        "capability_map": completeness,
        "completeness_score": completeness_score,
        "recommendations": recommendations,
        "evidence": evidence,
        "confidence": "1.0000" if events else "0.5000",
    }


router = APIRouter(prefix="/business", tags=["Sahar Ledger Business Tools"])


@router.post("/signup", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED)
def signup(data: Signup, session: Session = Depends(get_session)):
    email = data.email.lower()
    user = session.scalar(select(User).where(func.lower(User.email) == email))
    if not user:
        user = User(email=email)
        session.add(user)
        session.flush()
    workspace = Workspace(name=data.workspace_name, currency=data.currency, owner_id=user.id)
    session.add(workspace)
    session.flush()
    session.add(Membership(workspace_id=workspace.id, user_id=user.id, role="owner"))
    _audit(session, workspace.id, email, "workspace.signup", workspace)
    session.commit()
    return workspace


@router.patch("/workspaces/{workspace_id}/access", response_model=WorkspaceRead)
def update_access(workspace_id: UUID, data: AccessUpdate, session: Session = Depends(get_session)):
    _member(session, workspace_id, data.actor_email, owner=True, allow_inactive=True)
    workspace = session.get(Workspace, workspace_id)
    for key in ("plan", "credits", "access_status"):
        value = getattr(data, key)
        if value is not None:
            setattr(workspace, key, value)
    _audit(
        session,
        workspace_id,
        data.actor_email,
        "workspace.access.update",
        workspace,
        data.model_dump(exclude_none=True),
    )
    session.commit()
    return workspace


@router.post("/workspaces/{workspace_id}/products", status_code=201)
def create_product(workspace_id: UUID, data: ProductWrite, session: Session = Depends(get_session)):
    _member(session, workspace_id, data.actor_email)
    product = Product(workspace_id=workspace_id, **data.model_dump(exclude={"actor_email"}))
    session.add(product)
    session.flush()
    _audit(session, workspace_id, data.actor_email, "product.create", product)
    session.commit()
    return {
        key: (
            str(getattr(product, key))
            if isinstance(getattr(product, key), (UUID, Decimal))
            else getattr(product, key)
        )
        for key in (
            "id",
            "sku",
            "name",
            "category",
            "unit_cost",
            "list_price",
            "stock_on_hand",
            "reorder_point",
        )
    }


@router.get("/workspaces/{workspace_id}/products")
def products(
    workspace_id: UUID, actor_email: str = Query(), session: Session = Depends(get_session)
):
    _member(session, workspace_id, actor_email)
    rows = session.scalars(
        select(Product).where(Product.workspace_id == workspace_id).order_by(Product.name)
    ).all()
    return [
        {
            "id": str(p.id),
            "sku": p.sku,
            "name": p.name,
            "unit_cost": str(p.unit_cost),
            "list_price": str(p.list_price),
            "stock_on_hand": str(p.stock_on_hand),
            "margin": str(p.list_price - p.unit_cost),
            "stock_status": "low" if p.stock_on_hand <= p.reorder_point else "healthy",
        }
        for p in rows
    ]


@router.post("/workspaces/{workspace_id}/events", status_code=201)
def create_event(workspace_id: UUID, data: EventWrite, session: Session = Depends(get_session)):
    _member(session, workspace_id, data.actor_email)
    workspace = session.get(Workspace, workspace_id)
    if workspace.credits <= 0:
        raise HTTPException(status_code=402, detail="Workspace credits exhausted")
    product = session.get(Product, data.product_id) if data.product_id else None
    if product and product.workspace_id != workspace_id:
        raise HTTPException(status_code=422, detail="Product/workspace mismatch")
    event = BusinessEvent(workspace_id=workspace_id, **data.model_dump(exclude={"actor_email"}))
    session.add(event)
    if product:
        if data.kind in {"purchase", "return"}:
            product.stock_on_hand += data.quantity
        elif data.kind == "sale":
            if product.stock_on_hand < data.quantity:
                raise HTTPException(status_code=422, detail="Insufficient stock")
            product.stock_on_hand -= data.quantity
    workspace.credits -= 1
    session.flush()
    _audit(
        session,
        workspace_id,
        data.actor_email,
        "event.create",
        event,
        {"kind": data.kind, "confidence": str(data.confidence)},
    )
    session.commit()
    return {"id": str(event.id), "credits_remaining": workspace.credits}


@router.get("/workspaces/{workspace_id}/dashboard")
def dashboard(
    workspace_id: UUID, actor_email: str = Query(), session: Session = Depends(get_session)
):
    _member(session, workspace_id, actor_email)
    return _analytics(session, workspace_id)


@router.post("/workspaces/{workspace_id}/snapshots", status_code=201)
def snapshot(
    workspace_id: UUID,
    actor_email: str = Query(),
    label: str = Query(min_length=1, max_length=120),
    session: Session = Depends(get_session),
):
    _member(session, workspace_id, actor_email)
    metrics = _analytics(session, workspace_id)
    payload = json.dumps(metrics, sort_keys=True)
    row = BusinessSnapshot(
        workspace_id=workspace_id,
        label=label,
        metrics_json=payload,
        evidence_hash=hashlib.sha256(payload.encode()).hexdigest(),
    )
    session.add(row)
    session.flush()
    _audit(session, workspace_id, actor_email, "snapshot.create", row)
    session.commit()
    return {
        "id": str(row.id),
        "label": row.label,
        "metrics": metrics,
        "evidence_hash": row.evidence_hash,
    }


@router.get("/workspaces/{workspace_id}/snapshots")
def snapshots(
    workspace_id: UUID, actor_email: str = Query(), session: Session = Depends(get_session)
):
    _member(session, workspace_id, actor_email)
    rows = session.scalars(
        select(BusinessSnapshot)
        .where(BusinessSnapshot.workspace_id == workspace_id)
        .order_by(BusinessSnapshot.created_at.desc())
    ).all()
    return [
        {
            "id": str(r.id),
            "label": r.label,
            "metrics": json.loads(r.metrics_json),
            "evidence_hash": r.evidence_hash,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.get("/workspaces/{workspace_id}/assistant")
def assistant(
    workspace_id: UUID,
    actor_email: str = Query(),
    question: str = Query(min_length=1, max_length=500),
    session: Session = Depends(get_session),
):
    _member(session, workspace_id, actor_email)
    metrics = _analytics(session, workspace_id)
    q = question.lower()
    if any(word in q for word in ("inventory", "stock")):
        answer = (
            f"Inventory value is {metrics['inventory_value']}; "
            f"{metrics['low_stock_count']} products are at or below reorder point."
        )
        used = ["inventory_value", "low_stock_count"]
    elif any(word in q for word in ("profit", "margin")):
        answer = (
            f"Gross profit is {metrics['gross_profit']} and deterministic gross margin is "
            f"{metrics['gross_margin_percent']}%."
        )
        used = ["gross_profit", "gross_margin_percent"]
    else:
        answer = (
            f"Business health is {metrics['business_health_score']}/100 with data completeness "
            f"{metrics['completeness_score']}%."
        )
        used = ["business_health_score", "completeness_score"]
    return {
        "answer": answer,
        "calculation": "deterministic",
        "metrics_used": used,
        "confidence": metrics["confidence"],
        "evidence": metrics["evidence"],
        "limitations": [
            "No forecast or invented values",
            "Aging needs dated stock-lot data in a future release",
        ],
    }


@router.get("/workspaces/{workspace_id}/audit")
def audit(workspace_id: UUID, actor_email: str = Query(), session: Session = Depends(get_session)):
    _member(session, workspace_id, actor_email, owner=True)
    rows = session.scalars(
        select(AuditEvent)
        .where(AuditEvent.workspace_id == workspace_id)
        .order_by(AuditEvent.occurred_at.desc())
        .limit(500)
    ).all()
    return [
        {
            "action": r.action,
            "actor_email": r.actor_email,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "detail": json.loads(r.detail_json),
            "occurred_at": r.occurred_at,
        }
        for r in rows
    ]

