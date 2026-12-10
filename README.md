# Solana Execution Auditor

**How much did each swap really cost you?**

Paste a Solana wallet. For every recent swap, the auditor values what you gave and what you got **at the market
price of that same minute**, using Coingecko onchain data. The difference is your **hidden execution cost**:
slippage, price impact, DEX and router fees, and MEV such as sandwiches, as one number in USD and basis points.
The network fee is shown separately.

Most "PnL" tools only show the price you got. This shows what that price cost you compared with the market at that
moment, and it is honest about precision. Each swap carries a **± noise band** from that minute's candle range, so
costs inside the band are labelled *not significant* rather than over-claimed.

> Long Tail hackathon, **Trading & Financial Markets** track. Built from 1 Dec 2026.

## What you get
- **You vs the market.** For your most-traded tokens, the auditor audits recent swaps of the same token by *other*
  wallets, at a similar size, with exactly the same method. You see your cost next to the market median, the share of
  traders who paid less, which router was cheapest for them, and one plain sentence on what to change:
  *"Switch router: others through PumpSwap paid 48 bp, you paid 88 bp: $10.44 saved on your volume"*, or
  *"Same venue, worse price: check your slippage setting and MEV protection"*.
- Total volume, total hidden cost (USD and bp of volume), and how much of it is **above noise**.
- Cost per swap over time, drawn against its noise band.
- Cost by pair, and **cost by router / program** (the first non-plumbing program each swap called: Jupiter, OKX,
  PumpSwap, a trading bot's router, …), so you can see which bot or route is expensive.
- A plain-language summary: total cost, how much of it is above noise, worst pair, worst swap, best and worst route.
- The 10 most expensive swaps, with Solscan links.
- CSV export of every swap.

## How Coingecko API is used
- `GET /onchain/networks/solana/tokens/{address}/pools`: finds each token's most-traded Solana pool.
- `GET /onchain/networks/solana/pools/{pool}/ohlcv/minute?currency=usd&token={address}`: minute candles in USD
  for that token; the swap minute's typical price `(high + low + close) / 3` values each leg, and the candle range
  sets the ± noise band.
- `GET /onchain/networks/solana/tokens/{address}`: token symbols.
- `GET /onchain/networks/solana/pools/{pool}/trades`: recent trades of the token's top pools, with transaction hash
  and trader. These are the market benchmark: each trade's transaction is read from Solana and audited the same way.
- SOL is priced from the deepest SOL/USDC pool (Orca whirlpool `Czfq3x…44zE`, configurable). USDC and USDT are $1.

With `COINGECKO_API_KEY` set, the app uses the Coingecko Pro API. Without a key it falls back to Coingecko's public
onchain endpoints, which serve the same data more slowly.

## How Solana is used
- Solana mainnet JSON-RPC: `getSignaturesForAddress` lists the wallet's recent transactions, and `getTransaction`
  (jsonParsed, versioned transactions) gives each one's balance changes.
- A **swap** is a transaction where the wallet's balance of exactly one asset went down and exactly one went up.
  Native SOL and wrapped SOL count as one asset, and small SOL changes (account rent, tips) next to a token-for-token
  swap are tolerated. The network fee is taken out of the SOL leg and reported on its own.
- Read-only: no wallet connection, keys or signatures are needed.

## Run it
```bash
git clone <this repo> && cd solana-execution-auditor
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # optional: add your Coingecko key and a faster Solana RPC
set -a; source .env; set +a
streamlit run app.py
```
Open http://localhost:8501, paste a wallet, and press **Audit wallet**.

Command-line version: `python auditor.py <WALLET> --limit 50 --compare`

## Method and limits (read before trusting a number)
- **Minute resolution.** Prices move within a minute; that is what the ± band shows. A cost is only *significant*
  when it is larger than its band.
- **Most-traded pool as the market.** The reference is the token's most-traded Coingecko pool in that minute, not
  necessarily the pool you traded in. That is intentional: it measures what you paid versus the market.
- **Swap detection is balance-based.** Transactions that move more than two assets (multi-leg, LP adds) are skipped
  instead of guessed. Very small swaps (under $0.05) are ignored.
- **Fair benchmark.** Other traders' swaps are limited to ¼× to 4× your typical size and to 3 per wallet, so price
  impact is comparable and a few busy bots can't dominate. A token needs at least 5 priced benchmark swaps to be shown.
  The benchmark covers the last few hundred trades of the token, so for old swaps it compares with today's market.
- **Thin tokens.** If a token has no Coingecko pool or no candle within 5 minutes of the swap, the swap is shown as
  unpriced, never estimated.

## Files
- `auditor.py`: swap detection from onchain data, Coingecko pricing, cost and noise calculation (also a CLI).
- `app.py`: Streamlit UI.
- `.env.example`: settings (never commit real keys).

Price data by [Coingecko](https://www.coingecko.com/en/api).
