"""ORM models. Import everything here so Alembic autogenerate sees all tables."""

from app.models.agent import AgentMessage, ProviderSecret
from app.models.audit import AuditLog
from app.models.automation import DailyReport, Notification, Reminder, WeeklyReview
from app.models.finance import FinancialProfileVersion, MonthlyActual, Wallet
from app.models.improvement import ImprovementRequest
from app.models.journal import DecisionEntry
from app.models.learning import BacktestRun, PaperAccount, PaperSnapshot, PaperTrade, SignalOutcome
from app.models.market import (
    AssessmentArchive,
    AssetAssessment,
    MarketPicture,
    ProviderStatus,
    ResearchCycle,
    SignalLedgerEntry,
    VenueListing,
)
from app.models.patience import MonthlyPlan, ProofDocument, Wait
from app.models.portfolio import (
    AssetPriceHistory,
    FundApproval,
    PortfolioSnapshot,
    PortfolioTransaction,
    WatchlistItem,
)
from app.models.research_data import AssetFundamentals, AssetSparkline, NewsItem, SupplySnapshot
from app.models.settings import AppSetting
from app.models.spend import ProviderBudget, SpendLedgerEntry, SpendRequest
from app.models.system import BackupRun, JobFailure, JobStatus
from app.models.user import User, UserSession
from app.models.venue import Venue

__all__ = [
    "BackupRun",
    "JobFailure",
    "JobStatus",
    "AssetPriceHistory",
    "FundApproval",
    "PortfolioSnapshot",
    "PortfolioTransaction",
    "WatchlistItem",
    "AgentMessage",
    "ProviderSecret",
    "AppSetting",
    "AssetFundamentals",
    "AssetSparkline",
    "NewsItem",
    "SupplySnapshot",
    "AssessmentArchive",
    "AssetAssessment",
    "ProviderStatus",
    "ResearchCycle",
    "SignalLedgerEntry",
    "VenueListing",
    "AuditLog",
    "BacktestRun",
    "PaperAccount",
    "PaperSnapshot",
    "PaperTrade",
    "SignalOutcome",
    "DailyReport",
    "DecisionEntry",
    "ImprovementRequest",
    "Notification",
    "WeeklyReview",
    "FinancialProfileVersion",
    "MarketPicture",
    "MonthlyActual",
    "MonthlyPlan",
    "ProofDocument",
    "Wait",
    "ProviderBudget",
    "Reminder",
    "SpendLedgerEntry",
    "SpendRequest",
    "User",
    "UserSession",
    "Venue",
    "Wallet",
]
