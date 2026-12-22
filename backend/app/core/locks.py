"""Locks for read-check-write steps that must not run twice at the same time.

The app runs as one process (docs/ARCHITECTURE.md) and serves requests from worker threads: a
double click would otherwise pass the same check twice. Re-entrant, so a locked step may call
another one. Never take `money_lock` while holding `paper_lock` or the other way round.
"""

from __future__ import annotations

import threading

money_lock = threading.RLock()  # portfolio transactions, fund approvals, drawdown readings
paper_lock = threading.RLock()  # the paper account: trades, stops, daily readings
