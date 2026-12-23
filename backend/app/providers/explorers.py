"""What a public address holds, from free public services (no key of ours, nothing to sign, read only).

Each request tells the service which address is asked about, so the owner agrees before the first one.
Only the network's own coin and token contracts are returned: a token's name proves nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from app.providers.base import HttpProvider, require


@dataclass
class Holdings:
    native: Decimal
    tokens: dict[str, Decimal] = field(default_factory=dict)  # contract -> quantity


def _units(raw: Any, decimals: Any) -> Decimal | None:
    try:
        q = Decimal(str(raw)).scaleb(-int(str(decimals)))
    except (InvalidOperation, ValueError):
        return None
    return q if q.is_finite() and q > 0 else None


class Ethplorer(HttpProvider):
    key = "ethplorer"
    base_url = "https://api.ethplorer.io"
    requests_per_second = 0.5

    def holdings(self, address: str) -> Holdings:
        # "freekey" is the public key the service publishes for everyone.
        d = self.get_json(f"/getAddressInfo/{address}", {"apiKey": "freekey"}).data
        eth = d.get("ETH") if isinstance(d, dict) else None
        require(isinstance(eth, dict) and "rawBalance" in eth, self.key, "address")
        out = Holdings(_units(eth["rawBalance"], 18) or Decimal(0))
        for t in d.get("tokens") or []:
            info = t.get("tokenInfo") if isinstance(t, dict) else None
            if isinstance(info, dict) and isinstance(info.get("address"), str):
                q = _units(t.get("rawBalance"), info.get("decimals") or 0)
                if q is not None:
                    out.tokens[info["address"].lower()] = q
        return out


class SolanaRpc(HttpProvider):
    key = "solana_rpc"
    base_url = "https://api.mainnet-beta.solana.com"
    requests_per_second = 1.0
    PROGRAMS = ("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")

    def _ask(self, method: str, params: list[Any]) -> Any:
        d = self.post_json("/", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).data
        require(isinstance(d, dict) and isinstance(d.get("result"), dict), self.key, method)
        return d["result"].get("value")

    def holdings(self, address: str) -> Holdings:
        lamports = self._ask("getBalance", [address, {"commitment": "finalized"}])
        require(isinstance(lamports, int), self.key, "getBalance")
        out = Holdings(Decimal(lamports).scaleb(-9))
        for program in self.PROGRAMS:
            how = {"encoding": "jsonParsed", "commitment": "finalized"}
            rows = self._ask("getTokenAccountsByOwner", [address, {"programId": program}, how])
            require(isinstance(rows, list), self.key, "token accounts")
            for r in rows:
                try:
                    info = r["account"]["data"]["parsed"]["info"]
                    q = _units(info["tokenAmount"]["amount"], info["tokenAmount"]["decimals"])
                    mint = str(info["mint"])
                except (KeyError, TypeError):
                    continue
                if q is not None:
                    out.tokens[mint] = out.tokens.get(mint, Decimal(0)) + q
        return out


class Mempool(HttpProvider):
    key = "mempool_space"
    base_url = "https://mempool.space"
    requests_per_second = 1.0

    def holdings(self, address: str) -> Holdings:
        d = self.get_json(f"/api/address/{address}").data
        c = d.get("chain_stats") if isinstance(d, dict) else None
        require(isinstance(c, dict), self.key, "address")
        sats = [c.get("funded_txo_sum"), c.get("spent_txo_sum")]
        require(all(isinstance(s, int) for s in sats), self.key, "address sums")
        return Holdings(Decimal(sats[0] - sats[1]).scaleb(-8))


Explorer = Ethplorer | SolanaRpc | Mempool
EXPLORERS: dict[str, Callable[..., Explorer]] = {
    "ethereum": Ethplorer, "solana": SolanaRpc, "bitcoin": Mempool,
}  # fmt: skip
