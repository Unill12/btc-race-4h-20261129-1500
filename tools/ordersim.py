import json, sys
from collections import Counter
from sim import load_bars, START
from exact_sim import Pool, buy_fill_pool, sell_fill_pool, value_of

MIN_NOTIONAL = 100_000_000  # $100 micro-USDC
MAX_WEIGHT_BPS = 10000

def order_sim(bars, acts):
    """acts: dict bar -> ('buy', X) | ('sell', qty) | ('sellfrac', f), or list of those.
    Models the harness decision checks exactly (RULES.txt:60, engine.ts decide):
      buy: written amount = min(val, cash); reject below_min_notional if < $100,
           insufficient_cash if > cash left, max_weight if position value after
           buy would exceed 100% of equity (== cash check for a single symbol).
      sell: qs computed from qty held; reject insufficient_position if 0 or >
           available; reject below_min_notional if partial and value(qs, close)
           < $100 (a full-position sell is always allowed).
    Fills happen at the NEXT bar's open against a shared pool (one pool per
    open, actions in listed order). Returns (pnl_usd, max_dd, trades,
    rejected Counter, skipped count). Trades = filled orders only (the final
    flatten is not a trade)."""
    cash = START; qty = 0; peak = START; max_dd = 0.0; trades = 0
    rejected = Counter(); skipped = 0
    pending = []  # validated actions decided at bar k-1, to fill at bar k
    n = len(bars)
    for k in range(n):
        # 1) fill pending (decided at k-1) at bar k's open, shared pool
        if pending:
            pool = Pool.of(bars[k]['o_depth'])
            for (kind, amount) in pending:
                if kind == 'buy':
                    q, _, pool = buy_fill_pool(amount, bars[k]['o'], pool)
                    qty += q; cash -= amount; trades += 1
                else:  # sell qty
                    proc, _, pool = sell_fill_pool(amount, bars[k]['o'], pool)
                    cash += proc; qty -= amount; trades += 1
            pending = []
        # 2) equity / drawdown at this bar's close
        eq = cash + value_of(qty, bars[k]['c'])
        peak = max(peak, eq)
        max_dd = max(max_dd, (peak - eq) / peak if peak else 0)
        if k >= n - 1:
            break
        # 3) decide actions for bar k (validate against state at bar k)
        if k not in acts:
            continue
        alist = acts[k]
        if isinstance(alist, tuple):
            alist = [alist]
        close_k = bars[k]['c']
        equity = eq
        held_value = value_of(qty, close_k)
        buys = 0; sold = 0
        for (kind, val) in alist:
            if kind == 'buy':
                # The bot only sends a buy when min(val, cash) >= $100, so a
                # buy that fails the checks is never sent (a skip, not a
                # rejection); a sent buy always passes (weight cap == cash
                # check for a single symbol at 10000 bps).
                amount = min(val, cash - buys)
                if amount < MIN_NOTIONAL:
                    skipped += 1
                else:
                    buys += amount
                    pending.append(('buy', amount))
            else:  # sell / sellfrac
                qs = min(val, qty) if kind == 'sell' else int(qty * val)
                available = qty - sold
                if qs <= 0:
                    skipped += 1
                elif qs > available:
                    rejected['insufficient_position'] += 1
                elif qs != available and value_of(qs, close_k) < MIN_NOTIONAL:
                    rejected['below_min_notional'] += 1
                else:
                    sold += qs
                    pending.append(('sell', qs))
    # final flatten at last close (not a trade)
    if qty > 0:
        pool = Pool.of(bars[-1]['c_depth'])
        proc, _, _ = sell_fill_pool(qty, bars[-1]['c'], pool)
        cash += proc; qty = 0
        eq = cash; peak = max(peak, eq)
        max_dd = max(max_dd, (peak - eq) / peak if peak else 0)
    return (cash - START) / 1e6, max_dd, trades, rejected, skipped

if __name__ == '__main__':
    bars = load_bars('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/btc-race-4h-20261129-1500-kit/dataset/bars/CBBTC.ndjson.gz')
    for fn in sys.argv[1:]:
        d = json.load(open(fn))
        if 'actions' not in d:
            print(fn, 'no actions key, keys:', list(d.keys())); continue
        acts = {}
        for k, a in d['actions']:
            # a is either [[kind, val], ...], a flat [kind, val], or ['hold']
            if a and isinstance(a[0], (list, tuple)):
                acts[k] = [(x[0], x[1]) for x in a]
            elif a and a[0] == 'hold':
                continue
            elif a:
                acts[k] = (a[0], a[1])
        print(fn, order_sim(bars, acts))
