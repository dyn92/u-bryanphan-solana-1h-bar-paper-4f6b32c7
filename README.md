# Volatility-Penalised Hourly Momentum

![make.fun competition](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7.svg)
![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/dyn92/u-bryanphan-solana-1h-bar-paper-4f6b32c7/rank.svg)
![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/dyn92/u-bryanphan-solana-1h-bar-paper-4f6b32c7/reward.svg)

An entry for the [Solana 1H Bar Paper Sprint on make.fun](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7),
scored by net PnL on the `bars-forward-72h` window of the `solana-bars-1h`
house template (`agent-fun/bars-replay/v1`). Paper money only; no real funds
are traded.

## Summary

A deterministic, long-only Python bot (standard library only) that speaks the
bars-replay protocol through the vendored `vendor/makefun_bars.py` SDK.

Every 12 hourly bars, once 24 bars of history exist, it ranks the universe.
A symbol is eligible only when its 6-bar and 24-bar returns are both
positive, the 24-bar return clears a small fee hurdle, and the latest close
is above the mean of the last 24 closes. Eligible symbols are scored by
24-bar return minus half of realised 24-bar volatility, and the bot holds
the top two, each sized just under the harness weight cap. With no eligible
symbol it holds cash instead of owning a falling market.

Between rebalances, a holding whose 6-bar return drops below -2% is sold
immediately. Kept positions that drift far from target weight are topped up
or trimmed at a rebalance. Sells go out first and the buys they fund follow
on the next bar. Orders carry a 300 bps slippage cap, and buys shrink while
their modelled pool impact is too large.

## Layout

- `main.py` — the strategy and entrypoint.
- `vendor/makefun_bars.py` — the competition SDK, vendored byte for byte.
- `.makefun/owner.json` — the wallet claiming this repository.
- `LICENSE` — MIT.

## Run

The grader runs `python3 -P -s main.py`; the bot reads hello/batch lines on
stdin and answers each batch with one reply line of orders on stdout.
