"""Hill climb in action space, starting from beam3 actions.
Actions: dict bar -> ('buy', X) | ('sellfrac', f). Objective: exact order sim.
"""
import json, time
from sim import load_bars, START
from ordersim import order_sim
from exact_sim import Pool, buy_fill_pool, sell_fill_pool, value_of

BARS = load_bars('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/btc-race-4h-20261129-1500-kit/dataset/bars/CBBTC.ndjson.gz')
N = len(BARS)

def to_frac_actions(path):
    """Convert absolute-qty sells to fractions by replaying."""
    d = json.load(open(path))
    abs_acts = {}
    for k, a in d['actions']:
        if len(a) == 2:
            abs_acts[k] = (a[0], a[1])
    # replay to get qty at each sell bar
    cash = START; qty = 0
    frac = {}
    for k in range(N):
        if k > 0 and (k - 1) in abs_acts:
            kind, val = abs_acts[k - 1]
            pool = Pool.of(BARS[k]['o_depth'])
            if kind == 'buy':
                X = min(val, cash)
                if X >= 100_000_000:
                    q, _, _ = buy_fill_pool(X, BARS[k]['o'], pool)
                    qty += q; cash -= X
                    frac[k - 1] = ('buy', X)
            else:
                f = val / qty if qty > 0 else 0
                qs = min(val, qty)
                if qs > 0:
                    proc, _, _ = sell_fill_pool(qs, BARS[k]['o'], pool)
                    cash += proc; qty -= qs
                    frac[k - 1] = ('sellfrac', round(f, 4))
    return frac

if __name__ == '__main__':
    acts = to_frac_actions('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/scratch/beam3-actions.json')
    pnl, dd, tr, cl = order_sim(BARS, acts)
    print(f'start PnL ${pnl:.2f} dd={dd:.6f} trades={tr} actions={len(acts)}', flush=True)
    best_pnl, best_dd = pnl, dd
    for rnd in range(1, 6):
        improved = False
        # 1. tweak each action
        for k in sorted(list(acts.keys())):
            kind, val = acts[k]
            cands = []
            if kind == 'buy':
                for dX in (-100_000_000, -50_000_000, 50_000_000, 100_000_000, 200_000_000):
                    nv = val + dX
                    if nv >= 100_000_000:
                        cands.append(('buy', nv))
            else:
                for df in (-0.25, -0.125, -0.0625, 0.0625, 0.125, 0.25):
                    nf = round(val + df, 4)
                    if 0 < nf <= 1.0:
                        cands.append(('sellfrac', nf))
            cur = (pnl, acts[k])
            for c in cands:
                trial = dict(acts); trial[k] = c
                p2, d2, _, _ = order_sim(BARS, trial)
                if p2 > cur[0] + 0.002:
                    cur = (p2, c)
            if cur[1] != acts[k]:
                acts[k] = cur[1]
                pnl = cur[0]
                improved = True
        print(f'round {rnd} after tweak: PnL ${pnl:.2f} n={len(acts)}', flush=True)
        # 2. remove each action
        for k in sorted(list(acts.keys())):
            trial = dict(acts); del trial[k]
            p2, d2, _, _ = order_sim(BARS, trial)
            if p2 > pnl + 0.002:
                acts = trial; pnl = p2; improved = True
        print(f'round {rnd} after remove: PnL ${pnl:.2f} n={len(acts)}', flush=True)
        # 3. add actions at empty bars
        empty = [k for k in range(N - 1) if k not in acts]
        for k in empty:
            for c in (('buy', 100_000_000), ('buy', 200_000_000), ('sellfrac', 0.5), ('sellfrac', 1.0)):
                trial = dict(acts); trial[k] = c
                p2, d2, _, _ = order_sim(BARS, trial)
                if p2 > pnl + 0.002:
                    acts = trial; pnl = p2; improved = True
                    break
        print(f'round {rnd} after add: PnL ${pnl:.2f} n={len(acts)}', flush=True)
        # 4. shift actions
        for k in sorted(list(acts.keys())):
            for dk in (-3, -2, -1, 1, 2, 3):
                nk = k + dk
                if nk < 0 or nk >= N - 1 or nk in acts:
                    continue
                trial = dict(acts); v = trial.pop(k); trial[nk] = v
                p2, d2, _, _ = order_sim(BARS, trial)
                if p2 > pnl + 0.002:
                    acts = trial; pnl = p2; improved = True
                    break
        pnl, dd, tr, cl = order_sim(BARS, acts)
        print(f'round {rnd} after shift: PnL ${pnl:.2f} dd={dd:.6f} n={len(acts)}', flush=True)
        json.dump({'pnl_usd': pnl, 'max_dd': dd,
                   'actions': [[k, list(v)] for k, v in sorted(acts.items())]},
                  open(f'/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/scratch/aclimb-r{rnd}.json', 'w'))
        if not improved:
            print('no improvement, stop')
            break
    pnl, dd, tr, cl = order_sim(BARS, acts)
    print(f'FINAL PnL ${pnl:.2f} dd={dd:.6f} trades={tr} actions={len(acts)} clamped={cl}')
    json.dump({'pnl_usd': pnl, 'max_dd': dd,
               'actions': [[k, list(v)] for k, v in sorted(acts.items())]},
              open('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/scratch/aclimb-best.json', 'w'))
