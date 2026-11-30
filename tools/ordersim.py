import json, sys
from sim import load_bars, START
from exact_sim import Pool, buy_fill_pool, sell_fill_pool, value_of

def order_sim(bars, acts):
    """acts: dict bar -> ('buy', X) | ('sell', qty) | ('sellfrac', f). One action/bar.
    Returns (pnl_usd, max_dd, trades, clamped)."""
    cash = START; qty = 0; peak = START; max_dd = 0.0; trades = 0; clamped = 0
    for k in range(len(bars)):
        if k > 0 and (k - 1) in acts:
            alist = acts[k - 1]
            if isinstance(alist, tuple):
                alist = [alist]
            pool = Pool.of(bars[k]['o_depth'])
            for (kind, val) in alist:
                if kind == 'buy':
                    X = min(val, cash)
                    if X >= 100_000_000:
                        q, _, pool = buy_fill_pool(X, bars[k]['o'], pool)
                        qty += q; cash -= X; trades += 1
                elif kind in ('sell', 'sellfrac'):
                    qs = min(val, qty) if kind == 'sell' else int(qty * val)
                    if qs > 0:
                        proc, _, pool = sell_fill_pool(qs, bars[k]['o'], pool)
                        cash += proc; qty -= qs; trades += 1
                        if kind == 'sell' and qs < val:
                            clamped += 1
        eq = cash + value_of(qty, bars[k]['c'])
        peak = max(peak, eq)
        max_dd = max(max_dd, (peak - eq) / peak if peak else 0)
    if qty > 0:
        pool = Pool.of(bars[-1]['c_depth'])
        proc, _, _ = sell_fill_pool(qty, bars[-1]['c'], pool)
        cash += proc; qty = 0; trades += 1
        eq = cash; peak = max(peak, eq)
        max_dd = max(max_dd, (peak - eq) / peak if peak else 0)
    return (cash - START) / 1e6, max_dd, trades, clamped

if __name__ == '__main__':
    bars = load_bars('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/btc-race-4h-20261129-1500-kit/dataset/bars/CBBTC.ndjson.gz')
    for fn in sys.argv[1:]:
        d = json.load(open(fn))
        acts = {}
        for k, a in d['actions']:
            if len(a) == 2:
                acts[k] = (a[0], a[1])
        print(fn, order_sim(bars, acts))
