"""Volatility-penalised hourly momentum bot for agent-fun/bars-replay/v1.

Strategy (paper only, long only, deterministic, standard library only)
---------------------------------------------------------------------
On every bar the bot records each symbol's latest close.  Every 12 bars,
once at least 24 bars of history exist, it ranks the universe:

* a symbol is only eligible when its 6-bar and 24-bar returns are both
  positive, the 24-bar return clears a small fee hurdle, and the latest
  close sits above the mean of the last 24 closes;
* eligible symbols are scored by their 24-bar return minus half of their
  realised 24-bar volatility (hourly-return standard deviation scaled by
  sqrt(24)), so a jumpy mover must earn its place over a steadier one;
* the bot holds the top two eligible symbols, each sized near (but safely
  under) the harness weight cap.  If nothing is eligible it holds cash:
  beating buy-and-hold in a falling window mostly means not owning it.

Between rebalances, a held symbol whose 6-bar return falls below -2% is
sold at once rather than waiting for the next rebalance.  Positions that
drift far from their target weight are topped up or trimmed at a
rebalance, which also keeps the trade count honest.  Sells are sent
first and the buys they fund go out on the next bar, because a sell's
proceeds never fund a buy in the same reply.  Every order carries a
300 bps slippage cap, and a buy is shrunk (then skipped) while its
modelled pool impact is too large for that cap to be meaningful.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

LOOKBACK = 24          # bars of history a ranking needs
FAST = 6               # short momentum / exit window, in bars
REBALANCE_EVERY = 12   # bars between rankings
TOP_N = 2              # symbols held at most
EXIT_FAST_RETURN = -0.02
FEE_HURDLE_24 = 0.003  # 24-bar return must clear round-trip costs
VOL_PENALTY = 0.5
TARGET_WEIGHT_BPS = 2450   # just under the 2500 bps cap, for fill drift
DRIFT_BPS = 400            # resize a kept position only past this drift
MAX_SLIPPAGE_BPS = 300
MAX_IMPACT_BPS = 200       # shrink a buy while its pool impact exceeds this

# symbol -> list of closes (ints, harness price scale), one entry per batch
history = {}
next_rebalance = LOOKBACK
target = None          # set of symbols we currently want to hold
pending_buys = None    # symbols to buy on the next batch (after sells)


def closes(symbol):
    return [c for c in history.get(symbol, []) if c is not None]


def window_return(series, bars):
    """Return over the last `bars` steps, or None without enough history."""
    if len(series) <= bars or series[-1 - bars] <= 0:
        return None
    return series[-1] / series[-1 - bars] - 1.0


def realised_vol_24(series):
    """Hourly-return stdev over the last 24 bars, scaled to a 24-bar vol."""
    tail = series[-(LOOKBACK + 1):]
    rets = [tail[i] / tail[i - 1] - 1.0 for i in range(1, len(tail)) if tail[i - 1] > 0]
    if len(rets) < 8:
        return None
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var) * math.sqrt(LOOKBACK)


def rank(state):
    """Eligible symbols, best score first; ties broken by symbol name."""
    scored = []
    for symbol in sorted(state.symbols):
        series = closes(symbol)
        if len(series) <= LOOKBACK:
            continue
        r_fast = window_return(series, FAST)
        r_slow = window_return(series, LOOKBACK)
        vol = realised_vol_24(series)
        if r_fast is None or r_slow is None or vol is None:
            continue
        mean_24 = sum(series[-LOOKBACK:]) / LOOKBACK
        if r_fast <= 0 or r_slow <= FEE_HURDLE_24 or series[-1] <= mean_24:
            continue
        scored.append((-(r_slow - VOL_PENALTY * vol), symbol))
    scored.sort()
    return [symbol for _, symbol in scored[:TOP_N]]


def buy_orders(state, symbols):
    """Buy/top-up orders bringing each symbol toward its target weight."""
    orders = []
    cash = state.cash
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    for symbol in symbols:
        if state.close(symbol) is None:
            continue
        held = state.positions.get(symbol)
        current = state.value(symbol, held.qty) if held else 0
        goal = TARGET_WEIGHT_BPS * state.equity // makefun_bars.BPS
        # A fresh entry is always bought; a kept one only past the drift band.
        if held and goal - current < DRIFT_BPS * state.equity // makefun_bars.BPS:
            continue
        amount = min(goal - current, state.weight_room(symbol), cash)
        # Shrink while modelled pool impact would eat the slippage budget.
        while amount >= min_notional:
            impact = state.impact_bps(symbol, amount)
            if impact is None or impact <= MAX_IMPACT_BPS:
                break
            amount //= 2
        if amount < min_notional:
            continue
        orders.append({
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": amount,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        })
        cash -= amount
    return orders


def sell_order(state, symbol, qty=None):
    held = state.positions[symbol]
    return {
        "side": "sell",
        "symbol": symbol,
        "qty": held.qty if qty is None else qty,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def on_hello(state):
    global next_rebalance
    # Warm-up bars count as history, so the first tradable bar can rank
    # immediately when the warm-up already supplied 24 bars.
    next_rebalance = max(LOOKBACK, state.warmup_bars)


def on_batch(state, batch):
    global next_rebalance, target, pending_buys
    for symbol in state.symbols:
        history.setdefault(symbol, []).append(state.close(symbol))
    if state.warming_up:
        return []

    # Buys deferred from a rebalance whose sells have now had a bar to fill.
    if pending_buys is not None:
        symbols, pending_buys = pending_buys, None
        return buy_orders(state, symbols)

    seq = batch["seq"]
    if seq >= next_rebalance:
        next_rebalance = seq + REBALANCE_EVERY
        target = rank(state)
        sells = [sell_order(state, s) for s in sorted(state.positions) if s not in target]
        # Trim kept positions that drifted well above target weight.
        for symbol in target:
            held = state.positions.get(symbol)
            if not held:
                continue
            value = state.value(symbol, held.qty)
            goal = TARGET_WEIGHT_BPS * state.equity // makefun_bars.BPS
            excess = value - goal
            if excess > DRIFT_BPS * state.equity // makefun_bars.BPS and value > 0:
                qty = held.qty * excess // value
                if 0 < qty < held.qty:
                    sells.append(sell_order(state, symbol, qty))
        if sells:
            pending_buys = list(target)
            return sells
        return buy_orders(state, target)

    # Between rebalances: fast-exit a collapsing holding, and retry any
    # non-target sale the market refused on an earlier bar.
    sells = []
    for symbol in sorted(state.positions):
        r_fast = window_return(closes(symbol), FAST)
        collapsed = r_fast is not None and r_fast < EXIT_FAST_RETURN
        unwanted = target is not None and symbol not in target
        if collapsed or unwanted:
            sells.append(sell_order(state, symbol))
            if target is not None and symbol in target:
                target = [s for s in target if s != symbol]
    return sells


if __name__ == "__main__":
    makefun_bars.run(on_batch, on_hello=on_hello)
