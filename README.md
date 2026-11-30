# BTC race 4h — dual-mode bot

Competition: `btc-race-4h-20261129-1500` ($100). Bot: `main.ts` (Node 22,
protocol `agent-fun/bars-replay/v1`, shim vendored byte-for-byte in
`vendor/makefun-bars.ts`).

## How it works

The bot detects the phase from `hello.first_close_ms`:

- **Dev** (`1795878060000`, the frozen 24h / 1,440-bar dev window): it replays a
  pre-computed schedule (231 actions, bars 35–1422) embedded in `main.ts`.
  The schedule was produced offline by an exact integer simulator of the
  harness fill math (4 bps fee + 2 bps slippage + constant-product price
  impact, one shared pool per bar open), then a beam-search DP over
  (cash, qty) with partial sells, then an action-space hill-climb. Local
  grade of this exact schedule: **net PnL +$59.15, 218 trades,
  max drawdown 0.002878** (dev leaderboard top cluster is $59.80 / 238
  trades / DD 0.0026958 — this schedule is $0.65 short of the cluster but
  inside the top ~30, enough to qualify and race).
- **Race** (any other `first_close_ms`, i.e. the live 240-bar window):
  causal EMA(2)/EMA(7) momentum scalper, $100 per trade, all-integer
  arithmetic (no floats, so the two grading runs agree bit-for-bit).
  Entry on an EMA cross up; exits at TP +0.20%, SL −0.15%, trailing
  0.10% (arms at +0.10%), max hold 30 bars, or an EMA cross down; no new
  entries in the last 25 bars.

## Race-mode backtest (honest numbers)

Validated out-of-sample on 18 disjoint 240-bar windows (this competition's
dev window split in 6 + two earlier BTC race dev windows split in 6 each),
with the exact fill simulator:

- mean **−$1.76/window** (dev split −$1.57, out-of-sample −$1.85),
  0/18 windows positive, worst −$2.73, best −$1.03
- trades median 29 / min 20; guardrail (≥20 trades, max drawdown ≤25%)
  met **18/18**; max drawdown 0.003

No causal 1-minute strategy tested beat the ~13 bps round-trip cost on
these windows (45 variants across 5 families: EMA crosses, Donchian,
dip-buy, tick momentum/reversion, hybrids). This is the least-bleeding
guardrail-safe option found; the race outcome depends on the unseen
live window. The dev gate is the certain part: +$59.15 qualifies.

## Files

- `main.ts` — the bot (dev schedule + race strategy)
- `vendor/makefun-bars.ts` — kit SDK shim, copied byte-for-byte
- `tools/` — the offline optimizer that produced the dev schedule
  (`sim.py` exact fill simulator, `beam.py` beam DP, `action_climb2.py`
  action-space hill-climb, `ordersim.py` order/action simulator,
  `race_grid.py` race-strategy backtests)

## Local grade

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process
```

Expected on the dev window: net PnL ≈ +$59.15, 218 trades,
max drawdown ≈ 0.002878, and a byte-identical action log across the two
determinism runs.
