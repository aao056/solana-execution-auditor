"""Streamlit UI for the Solana Execution Auditor. Run: streamlit run app.py"""
import time
import pandas as pd
import streamlit as st
import auditor

st.set_page_config(page_title="Solana Execution Auditor", page_icon="🔎", layout="wide")
st.title("Solana Execution Auditor")
st.caption("How much did each swap really cost you? Every fill is valued at the market price of the same minute, "
           "so slippage, price impact, router fees and MEV show up as one number, with its error bar.")

with st.sidebar:
    st.header("Wallet")
    wallet = st.text_input("Solana wallet address", placeholder="e.g. 7xKX…")
    limit = st.slider("Transactions to scan (most recent)", 10, 300, 60, step=10)
    run = st.button("Audit wallet", type="primary", width="stretch")
    st.divider()
    st.markdown(f"**Data source:** {auditor.CG_MODE}  \n"
                f"**Solana RPC:** `{auditor.RPC_URL.split('?')[0]}`")
    st.caption("Read-only: the app never asks for keys or signatures.")

if run and wallet.strip():
    bar = st.progress(0.0, text="Reading the wallet's transactions…")
    def prog(n, t, phase=[0]): bar.progress(min(1.0, (n + 1) / max(t, 1)), text=f"Working… {n + 1}/{t}")
    t0 = time.time()
    try:
        rows = auditor.audit(wallet.strip(), limit, prog)
    except Exception as e:
        bar.empty(); st.error(f"Could not audit this wallet: {e}"); st.stop()
    bar.empty()
    st.session_state["rows"], st.session_state["wallet"], st.session_state["secs"] = rows, wallet.strip(), time.time() - t0

rows = st.session_state.get("rows")
if not rows:
    st.info("Enter a wallet address and press **Audit wallet**. Only public onchain data is used.")
    with st.expander("How it works"):
        st.markdown("""
1. **Swaps from Solana onchain data.** For each recent transaction we take the wallet's own balance changes.
   One asset down and one asset up is a swap (SOL and wrapped SOL count as one asset). The network fee is kept separate.
2. **Market price of that minute from Coingecko.** Each side is valued in USD with the minute candle of the token's
   most-traded pool (typical price = (high + low + close) / 3).
3. **Hidden cost = what you gave − what you got**, both at that minute's market price. It includes slippage,
   price impact, DEX and router fees, and MEV such as sandwiches.
4. **Error bar.** Prices move inside a minute, so each swap gets a ± band from the two candles' ranges.
   A cost inside its band is *not significant*: we say so instead of guessing.
""")
    st.stop()

df = pd.DataFrame(rows)
priced = df[df["cost_usd"].notna()].copy()
st.subheader(f"Wallet `{st.session_state['wallet'][:6]}…{st.session_state['wallet'][-4:]}`")
if priced.empty:
    st.warning(f"Found {len(df)} swaps but none could be priced (no Coingecko pool or candle near the swap time).")
    st.dataframe(df); st.stop()

priced["when"] = pd.to_datetime(priced["time"], unit="s", utc=True)
priced["pair"] = priced["in_symbol"] + " → " + priced["out_symbol"]
priced["significant"] = priced["cost_bp"].abs() > priced["noise_bp"]
priced["tx"] = "https://solscan.io/tx/" + priced["signature"]
tot_in, tot_cost = priced["in_usd"].sum(), priced["cost_usd"].sum()
sig = priced[priced["significant"]]

# ---- plain-language summary
by_pair = priced.groupby("pair").agg(cost=("cost_usd", "sum"), vol=("in_usd", "sum"), n=("cost_usd", "size"))
worst_pair = by_pair.sort_values("cost", ascending=False).iloc[0]
worst_swap = priced.sort_values("cost_usd", ascending=False).iloc[0]
sig_cost = priced[priced["significant"] & (priced["cost_usd"] > 0)]
span_days = max((priced["time"].max() - priced["time"].min()) / 86400, 1 / 24)
lines = [f"In your last **{len(priced)} swaps** (${tot_in:,.0f} traded over {span_days:.1f} days), execution cost you "
         f"**${tot_cost:,.2f}**, or **{1e4 * tot_cost / tot_in:.1f} bp** of what you traded."]
if len(sig_cost):
    lines.append(f"**{len(sig_cost)} swaps** were clearly worse than the market (beyond their noise band), costing "
                 f"**${sig_cost['cost_usd'].sum():,.2f}** together.")
else:
    lines.append("No swap was clearly worse than the market: every cost is within the minute's price noise.")
if worst_pair["cost"] > 0:
    lines.append(f"Your most expensive pair was **{worst_pair.name}**: ${worst_pair['cost']:,.2f} over {int(worst_pair['n'])} swaps "
                 f"({1e4 * worst_pair['cost'] / worst_pair['vol']:.0f} bp).")
if worst_swap["cost_usd"] > 0:
    lines.append(f"Worst single swap: **{worst_swap['pair']}** on {worst_swap['when']:%b %d %H:%M} UTC, "
                 f"${worst_swap['cost_usd']:,.2f} ({worst_swap['cost_bp']:.0f} bp, noise ±{worst_swap['noise_bp']:.0f} bp).")
rts = priced.groupby("route").agg(cost=("cost_usd", "sum"), vol=("in_usd", "sum"), n=("cost_usd", "size"))
rts = rts[rts["n"] >= 3]
if len(rts) >= 1:
    r_bp = (1e4 * rts["cost"] / rts["vol"]).sort_values()
    if len(r_bp) >= 2 and r_bp.iloc[-1] - r_bp.iloc[0] > 20:
        lines.append(f"Routing matters: swaps through **{r_bp.index[-1]}** cost **{r_bp.iloc[-1]:.0f} bp**, "
                     f"through **{r_bp.index[0]}** only **{r_bp.iloc[0]:.0f} bp**.")
    elif r_bp.iloc[-1] > 50:
        lines.append(f"Most of your swaps go through **{r_bp.index[-1]}**, which costs you **{r_bp.iloc[-1]:.0f} bp** per trade.")
per_year = tot_cost / span_days * 365
if tot_cost > 0 and span_days >= 1:
    lines.append(f"At this pace that is about **${per_year:,.0f} a year** lost to execution.")
st.info("  \n".join(lines))

c1, c2, c3, c4 = st.columns(4)
c1.metric("Swaps priced", f"{len(priced)} of {len(df)}")
c2.metric("Volume", f"${tot_in:,.0f}")
c3.metric("Hidden cost", f"${tot_cost:,.2f}", f"{1e4 * tot_cost / tot_in:+.1f} bp of volume", delta_color="inverse")
c4.metric("Costs above noise", f"{len(sig)}", f"${sig['cost_usd'].sum():,.2f}", delta_color="inverse")
scan = auditor.LAST_SCAN
if scan.get("unreadable"):
    st.warning(f"{scan['unreadable']} of {scan['transactions']} transactions could not be read from the RPC after retries "
               "(rate limit). The totals below cover the rest; set a faster SOLANA_RPC_URL and run again for a complete audit.")
st.caption(f"Network fees on these swaps: {priced['fee_sol'].sum():.5f} SOL (not included in the hidden cost). "
           f"Scanned in {st.session_state['secs']:.0f} s.")

left, right = st.columns([3, 2])
with left:
    st.markdown("**Cost per swap (bp) with its noise band**: points outside the band are real costs (or gains).")
    chart = priced[["when", "cost_bp", "noise_bp"]].set_index("when").sort_index()
    chart["noise +"] = chart["noise_bp"]; chart["noise −"] = -chart["noise_bp"]
    st.line_chart(chart[["cost_bp", "noise +", "noise −"]])
with right:
    st.markdown("**By pair**")
    by = priced.groupby("pair").agg(swaps=("cost_usd", "size"), volume_usd=("in_usd", "sum"), cost_usd=("cost_usd", "sum"))
    by["cost_bp"] = 1e4 * by["cost_usd"] / by["volume_usd"]
    st.dataframe(by.sort_values("cost_usd", ascending=False).style.format(
        {"volume_usd": "${:,.0f}", "cost_usd": "${:,.2f}", "cost_bp": "{:+.1f}"}), width="stretch")

st.markdown("**By router / program**: the same trade can cost very different amounts depending on the bot or router you use.")
rt = priced.groupby("route").agg(swaps=("cost_usd", "size"), volume_usd=("in_usd", "sum"), cost_usd=("cost_usd", "sum"))
rt["cost_bp"] = 1e4 * rt["cost_usd"] / rt["volume_usd"]
st.dataframe(rt.sort_values("cost_bp", ascending=False).style.format(
    {"volume_usd": "${:,.0f}", "cost_usd": "${:,.2f}", "cost_bp": "{:+.1f}"}), width="stretch")

st.markdown("**Most expensive swaps**")
cols = ["when", "pair", "route", "in_amount", "out_amount", "in_usd", "out_usd", "cost_usd", "cost_bp", "noise_bp", "significant", "tx"]
worst = priced.sort_values("cost_usd", ascending=False)[cols].head(10)
st.dataframe(worst, width="stretch", hide_index=True,
             column_config={"tx": st.column_config.LinkColumn("tx", display_text="Solscan"),
                            "in_usd": st.column_config.NumberColumn(format="$%.2f"), "out_usd": st.column_config.NumberColumn(format="$%.2f"),
                            "cost_usd": st.column_config.NumberColumn(format="$%.2f"), "cost_bp": st.column_config.NumberColumn(format="%+.1f"),
                            "noise_bp": st.column_config.NumberColumn("± noise bp", format="%.1f")})
with st.expander("All swaps"):
    st.dataframe(priced[cols + ["price_note"]].sort_values("when", ascending=False), width="stretch", hide_index=True,
                 column_config={"tx": st.column_config.LinkColumn("tx", display_text="Solscan")})
st.download_button("Download CSV", priced.drop(columns=["when"]).to_csv(index=False), "execution_audit.csv", "text/csv")
st.caption("Price data by [Coingecko](https://www.coingecko.com/en/api). Onchain data from Solana mainnet.")
