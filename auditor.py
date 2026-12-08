"""Solana Execution Auditor: how much did each swap really cost?

For every swap a wallet made, compare what it gave with what it got, both valued at the market price of that same
minute (Coingecko onchain pool OHLCV). The difference is the hidden execution cost: slippage, price impact,
DEX/router fees and MEV, in USD and basis points. The network fee is shown separately.

Data
- Solana onchain data (JSON-RPC): the wallet's transactions and its token balance changes.
- Coingecko API (onchain endpoints): token pools and minute OHLCV in USD.
  With COINGECKO_API_KEY set it uses the Coingecko Pro API (hackathon Analyst access); without a key it uses the
  public endpoints with the same data, slower (rate limited).
"""
from __future__ import annotations
import json, os, time, math, threading
from dataclasses import dataclass, asdict
import requests

def _load_env(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")):
    """Read KEY=VALUE lines from .env next to this file (never committed); real env vars win."""
    try:
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1); os.environ.setdefault(k.strip(), v.strip())
    except FileNotFoundError:
        pass
_load_env()

RPC_URL = os.environ.get("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
CG_KEY = os.environ.get("COINGECKO_API_KEY", "").strip()
CG_PLAN = os.environ.get("COINGECKO_PLAN", "auto").strip().lower()       # auto | pro (Analyst/Lite) | demo
PRO = ("https://pro-api.coingecko.com/api/v3/onchain", "x-cg-pro-api-key", 0.13)
DEMO = ("https://api.coingecko.com/api/v3/onchain", "x-cg-demo-api-key", 2.1)
PUBLIC = ("https://api.geckoterminal.com/api/v2", None, 2.1)

def _detect_plan():
    """Pick the Coingecko endpoint that accepts the key (hackathon Analyst keys are Pro keys)."""
    if not CG_KEY: return PUBLIC
    if CG_PLAN == "pro": return PRO
    if CG_PLAN == "demo": return DEMO
    for base, hdr, gap in (PRO, DEMO):
        try:
            r = requests.get(base + "/networks/solana/pools/Czfq3xZZDmsdGdUyrNLtRhGc47cXcZtLG4crryfu44zE",
                             headers={hdr: CG_KEY, "accept": "application/json"}, timeout=20)
            if r.status_code == 200: return base, hdr, gap
        except requests.RequestException:
            pass
    return PUBLIC

_base, _hdr, CG_GAP = _detect_plan()
CG_BASE, CG_HDR = _base, ({_hdr: CG_KEY} if _hdr else {})
CG_MODE = {PRO[0]: "Coingecko Pro API", DEMO[0]: "Coingecko Demo API", PUBLIC[0]: "Coingecko public onchain API (no key)"}[CG_BASE]

SOL = "So11111111111111111111111111111111111111112"
STABLES = {"EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT"}
DUST_USD = 0.05
# programs that are plumbing, not the swap venue/router
PLUMBING = {"ComputeBudget111111111111111111111111111111", "11111111111111111111111111111111",
            "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
            "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL", "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr",
            "Memo1UhkJRfHyvLMcVucJwxXeuD728EqVDDwQDxFMNo"}
KNOWN_PROGRAMS = {
    "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4": "Jupiter v6", "JUP4Fb2cqiRUcaTHdrPC8h2gNsA2ETXiPDD33WcGuJB": "Jupiter v4",
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8": "Raydium AMM v4", "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK": "Raydium CLMM",
    "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C": "Raydium CPMM", "LanMV9sAd7wArD4vJFi2qDdfnVhFxYSUg6eADduJ3uj": "Raydium LaunchLab",
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc": "Orca Whirlpool", "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo": "Meteora DLMM",
    "Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB": "Meteora pools", "cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG": "Meteora DAMM v2",
    "dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN": "Meteora DBC", "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P": "pump.fun",
    "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA": "PumpSwap", "6m2CDdhRgxpH4WjvdzxAYbGxwdGUz5MziiL5jek2kBma": "OKX DEX router",
    "proVF4pMXVaYqmy4NjniPh4pqKNfMmsihgd4wdkCX3u": "proVF4 router",
}

def route_of(tx: dict) -> str:
    """Name of the first top-level program that is not plumbing: the router or venue the wallet called."""
    for ix in tx["transaction"]["message"].get("instructions") or []:
        pid = ix.get("programId") or ""
        if pid and pid not in PLUMBING:
            return KNOWN_PROGRAMS.get(pid, pid[:6] + "…")
    return "unknown"                      # balance changes smaller than this (in USD) are ignored when finding swap legs
SESSION = requests.Session()
_lock = threading.Lock(); _last = [0.0]

# ---------------------------------------------------------------- http helpers
def _cg(path: str, params: dict | None = None) -> dict | None:
    """Coingecko onchain GET with pacing and retries."""
    for attempt in range(5):
        with _lock:
            wait = CG_GAP - (time.time() - _last[0])
            if wait > 0: time.sleep(wait)
            _last[0] = time.time()
        try:
            r = SESSION.get(CG_BASE + path, params=params or {}, headers={"accept": "application/json", **CG_HDR}, timeout=30)
            if r.status_code == 429: time.sleep(5 + 5 * attempt); continue
            if r.status_code == 404: return None
            r.raise_for_status(); return r.json()
        except requests.RequestException:
            time.sleep(1 + attempt)
    return None

def rpc(method: str, params: list):
    for attempt in range(8):
        try:
            r = SESSION.post(RPC_URL, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=30)
            if r.status_code == 429: time.sleep(min(20, 1.5 * 2 ** attempt)); continue
            j = r.json()
            if "error" in j:
                if j["error"].get("code") in (-32429, 429): time.sleep(min(20, 1.5 * 2 ** attempt)); continue
                raise RuntimeError(j["error"])
            return j["result"]
        except requests.RequestException:
            time.sleep(1 + attempt)
    raise RuntimeError(f"RPC {method} failed after retries")

# ---------------------------------------------------------------- swaps from onchain data
@dataclass
class Swap:
    signature: str
    time: int
    in_mint: str
    in_amount: float
    out_mint: str
    out_amount: float
    fee_sol: float
    route: str = ""                      # first non-plumbing program called (router / venue)
    in_symbol: str = ""
    out_symbol: str = ""
    in_usd: float | None = None          # market value of what the wallet gave, at that minute
    out_usd: float | None = None         # market value of what the wallet got, at that minute
    cost_usd: float | None = None        # in_usd - out_usd: hidden execution cost (positive = paid)
    cost_bp: float | None = None
    noise_bp: float | None = None        # +/- band from the two minutes' candle ranges: costs inside it are not significant
    price_note: str = ""

def signatures(wallet: str, limit: int = 100, before: str | None = None) -> list[dict]:
    out, cur = [], before
    while len(out) < limit:
        cfg = {"limit": min(1000, limit - len(out))}
        if cur: cfg["before"] = cur
        batch = rpc("getSignaturesForAddress", [wallet, cfg])
        if not batch: break
        out += [b for b in batch if b.get("err") is None]
        cur = batch[-1]["signature"]
        if len(batch) < cfg["limit"]: break
    return out[:limit]

def parse_swap(tx: dict, wallet: str) -> Swap | None:
    """A swap = the wallet's balance of exactly one asset went down and exactly one went up (native SOL and wSOL
    count as one asset). Returns None for transfers, failed or multi-asset transactions."""
    if not tx or not tx.get("meta") or tx["meta"].get("err") is not None: return None
    meta, msg = tx["meta"], tx["transaction"]["message"]
    keys = [k["pubkey"] if isinstance(k, dict) else k for k in msg["accountKeys"]]
    delta: dict[str, float] = {}
    for side, sign in (("preTokenBalances", -1), ("postTokenBalances", 1)):
        for b in meta.get(side) or []:
            if b.get("owner") != wallet: continue
            amt = float(b["uiTokenAmount"].get("uiAmountString") or 0)
            delta[b["mint"]] = delta.get(b["mint"], 0.0) + sign * amt
    fee = meta.get("fee", 0) / 1e9 if keys and keys[0] == wallet else 0.0
    if wallet in keys:
        i = keys.index(wallet)
        sol = (meta["postBalances"][i] - meta["preBalances"][i]) / 1e9 + fee      # SOL change excluding the network fee
        delta[SOL] = delta.get(SOL, 0.0) + sol
    legs = {m: d for m, d in delta.items() if abs(d) > 1e-9}
    neg = [(m, d) for m, d in legs.items() if d < 0]; pos = [(m, d) for m, d in legs.items() if d > 0]
    # tolerate a small SOL leg (account rent / tips) next to a token-for-token swap
    if len(neg) + len(pos) > 2 and SOL in legs and abs(legs[SOL]) < 0.01:
        legs.pop(SOL); neg = [(m, d) for m, d in legs.items() if d < 0]; pos = [(m, d) for m, d in legs.items() if d > 0]
    if len(neg) != 1 or len(pos) != 1: return None
    return Swap(signature=tx["transaction"]["signatures"][0], time=int(tx.get("blockTime") or 0),
                in_mint=neg[0][0], in_amount=-neg[0][1], out_mint=pos[0][0], out_amount=pos[0][1], fee_sol=fee,
                route=route_of(tx))

LAST_SCAN = {"transactions": 0, "unreadable": 0, "swaps": 0}

def wallet_swaps(wallet: str, limit: int = 100, progress=None) -> list[Swap]:
    """Fetch the wallet's recent transactions (a few in parallel) and keep the swaps, newest first."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    sigs = signatures(wallet, limit)
    def one(sig):
        try:
            tx = rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1}])
            return parse_swap(tx, wallet)
        except Exception:
            return "unreadable"                        # counted and reported, never silently dropped
    swaps, done, bad = [], 0, 0
    public = "api.mainnet-beta.solana.com" in RPC_URL
    with ThreadPoolExecutor(int(os.environ.get("RPC_THREADS", "3" if public else "8"))) as ex:
        for f in as_completed([ex.submit(one, s["signature"]) for s in sigs]):
            done += 1
            if progress: progress(done - 1, len(sigs))
            r = f.result()
            if r == "unreadable": bad += 1
            elif r: swaps.append(r)
    LAST_SCAN.update(transactions=len(sigs), unreadable=bad, swaps=len(swaps))
    return sorted(swaps, key=lambda s: -s.time)

# ---------------------------------------------------------------- market prices (Coingecko onchain)
_pool_cache: dict[str, tuple[str, str] | None] = {}
_ohlcv_cache: dict[tuple[str, int], list] = {}
_symbol_cache: dict[str, str] = dict(STABLES, **{SOL: "SOL"})

def top_pool(mint: str) -> tuple[str, str] | None:
    """(pool address, symbol) of the token's most liquid Solana pool."""
    if mint == SOL and mint not in _pool_cache:         # deepest SOL/USDC pool (Orca whirlpool), checked below
        _pool_cache[mint] = (os.environ.get("SOL_USD_POOL", "Czfq3xZZDmsdGdUyrNLtRhGc47cXcZtLG4crryfu44zE"), "SOL / USDC")
    if mint not in _pool_cache:
        d = _cg(f"/networks/solana/tokens/{mint}/pools", {"page": 1})
        pools = (d or {}).get("data") or []
        best = None
        for p in pools:                                # most-traded pool: its minute candles are the densest
            a = p["attributes"]
            vol = float(((a.get("volume_usd") or {}).get("h24")) or 0)
            if best is None or vol > best[0]: best = (vol, a["address"], a.get("name", ""))
        if best:
            name = best[2].split(" / ")
            sym = name[0] if (pools and pools[0]["relationships"]["base_token"]["data"]["id"].endswith(mint)) else (name[-1] if name else "")
            _symbol_cache.setdefault(mint, sym.split(" ")[0])
        _pool_cache[mint] = (best[1], best[2]) if best else None
    return _pool_cache[mint]

def usd_price(mint: str, ts: int) -> tuple[float | None, str]:
    p, note, _ = usd_price_band(mint, ts); return p, note

def usd_price_band(mint: str, ts: int) -> tuple[float | None, str, float]:
    """USD price of `mint` in the minute of `ts`: typical price (H+L+C)/3 of that minute's candle on its most-traded
    pool, plus the candle's half-range relative to that price (how far the true fill-time price could be)."""
    if mint in STABLES: return 1.0, "stablecoin", 0.0
    pool = top_pool(mint)
    if not pool: return None, "no pool", 0.0
    bucket = ts // 3600                                # one OHLCV request covers the hour around the swap
    key = (mint, bucket)
    if key not in _ohlcv_cache:
        d = _cg(f"/networks/solana/pools/{pool[0]}/ohlcv/minute",
                {"aggregate": 1, "before_timestamp": (bucket + 1) * 3600 + 60, "limit": 120, "currency": "usd", "token": mint})
        _ohlcv_cache[key] = sorted(((d or {}).get("data") or {}).get("attributes", {}).get("ohlcv_list") or [])
    rows = _ohlcv_cache[key]
    minute = ts - ts % 60
    best = None
    for t, o, h, l, c, v in rows:                     # exact minute, else the nearest within 5 minutes
        gap = abs(t - minute)
        if gap <= 300 and (best is None or gap < best[0]):
            typ = (h + l + c) / 3
            best = (gap, typ, (h - l) / 2 / typ if typ else 0.0)
    if not best: return None, "no candle near swap time", 0.0
    return best[1], ("exact minute" if best[0] == 0 else f"candle {best[0] // 60} min away"), best[2]

def symbol(mint: str) -> str:
    if mint not in _symbol_cache:
        d = _cg(f"/networks/solana/tokens/{mint}")
        _symbol_cache[mint] = (((d or {}).get("data") or {}).get("attributes") or {}).get("symbol") or mint[:4] + "…"
    return _symbol_cache[mint]

def price_swaps(swaps: list[Swap], progress=None) -> list[Swap]:
    for n, s in enumerate(swaps):
        if progress: progress(n, len(swaps))
        s.in_symbol, s.out_symbol = symbol(s.in_mint), symbol(s.out_mint)
        pi, ni, bi = usd_price_band(s.in_mint, s.time); po, no, bo = usd_price_band(s.out_mint, s.time)
        s.price_note = f"in: {ni}; out: {no}"
        if pi is None or po is None: continue
        s.in_usd, s.out_usd = s.in_amount * pi, s.out_amount * po
        if s.in_usd < DUST_USD: s.in_usd = s.out_usd = None; continue
        s.cost_usd = s.in_usd - s.out_usd
        s.cost_bp = 1e4 * s.cost_usd / s.in_usd
        s.noise_bp = 1e4 * math.hypot(bi, bo)
    return swaps

def audit(wallet: str, limit: int = 100, progress=None) -> list[dict]:
    swaps = wallet_swaps(wallet, limit, progress)
    return [asdict(s) for s in price_swaps(swaps, progress)]

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Audit the execution cost of a Solana wallet's swaps")
    ap.add_argument("wallet"); ap.add_argument("--limit", type=int, default=50)
    a = ap.parse_args()
    rows = audit(a.wallet, a.limit, lambda n, t: print(f"  {n + 1}/{t}", end="\r", flush=True))
    print()
    for r in rows:
        c = (f"{r['cost_usd']:+.2f} USD ({r['cost_bp']:+.0f} bp, noise +/-{r['noise_bp']:.0f} bp)"
             if r["cost_usd"] is not None else "unpriced: " + r["price_note"])
        print(time.strftime("%m-%d %H:%M", time.gmtime(r["time"])), f"{r['in_amount']:.4g} {r['in_symbol']} -> {r['out_amount']:.4g} {r['out_symbol']}:", c)
    priced = [r for r in rows if r["cost_usd"] is not None]
    if priced:
        tot_in = sum(r["in_usd"] for r in priced); tot = sum(r["cost_usd"] for r in priced)
        print(f"\n{LAST_SCAN['transactions']} transactions read ({LAST_SCAN['unreadable']} unreadable after retries)")
        print(f"{len(rows)} swaps, {len(priced)} priced: total traded ${tot_in:,.2f}, hidden cost ${tot:,.2f} ({1e4 * tot / tot_in:+.0f} bp)")
