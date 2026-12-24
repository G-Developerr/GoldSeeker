# ruff: noqa: E501
"""The owner's own records for the privacy export: everything personal the app keeps about them,
decrypted for the owner alone. Market data and saved keys (AI, Telegram, email) are not in it."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import Base
from app.models import (
    AgentMessage,
    DecisionEntry,
    FundApproval,
    ImprovementRequest,
    MonthlyActual,
    MonthlyPlan,
    Notification,
    PaperAccount,
    PaperSnapshot,
    PaperTrade,
    PortfolioSnapshot,
    PortfolioTransaction,
    ProofDocument,
    Reminder,
    User,
    Wait,
    Wallet,
    WatchlistItem,
    WeeklyReview,
)


def _row(r: Base) -> dict[str, Any]:
    return {c.key: getattr(r, c.key) for c in r.__mapper__.column_attrs if c.key != "user_id"}


def records(db: Session, user: User) -> dict[str, list[dict[str, Any]]]:
    def mine(model: Any) -> list[dict[str, Any]]:
        return [_row(r) for r in db.scalars(select(model).where(model.user_id == user.id).order_by(model.id)).all()]

    accounts = select(PaperAccount.id).where(PaperAccount.user_id == user.id)
    return {
        "monthly_actuals": mine(MonthlyActual),
        "wallets": mine(Wallet),
        "portfolio_transactions": mine(PortfolioTransaction),
        "portfolio_values": mine(PortfolioSnapshot),
        "opportunity_fund_approvals": mine(FundApproval),
        "watchlist": mine(WatchlistItem),
        "decision_journal": mine(DecisionEntry),
        "improvement_requests": mine(ImprovementRequest),
        "paper_accounts": mine(PaperAccount),
        "paper_trades": [_row(r) for r in db.scalars(select(PaperTrade).where(PaperTrade.account_id.in_(accounts)).order_by(PaperTrade.id)).all()],
        "paper_values": [_row(r) for r in db.scalars(select(PaperSnapshot).where(PaperSnapshot.account_id.in_(accounts)).order_by(PaperSnapshot.id)).all()],
        "weekly_reviews": mine(WeeklyReview),
        "reminders": mine(Reminder),
        "waits": mine(Wait),
        "monthly_plan": mine(MonthlyPlan),
        # The files themselves come from the folder of /tax: here is only what each one is.
        "proof_documents": [{"id": d.id, "size": d.size, "created_at": d.created_at, "data": d.data}
                            for d in db.scalars(select(ProofDocument).where(ProofDocument.user_id == user.id).order_by(ProofDocument.id)).all()],
        "notifications": mine(Notification),
        "assistant_messages": [_row(r) for r in db.scalars(select(AgentMessage).order_by(AgentMessage.id)).all()],
    }
