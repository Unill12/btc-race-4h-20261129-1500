"""Climb v4: add actions at EMPTY bars (the big untapped move: the schedule
uses only ~229 of 1440 bars), then tweak/remove. Uses the corrected order
simulator. Loads any schedule json."""
import json, sys
from sim import load_bars, START
from ordersim import order_sim, MIN_NOTIONAL
from exact_sim import Pool, buy_fill_pool, sell_fill_pool, value_of

BARS = load_bars('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/btc-race-4h-20261129-1500-kit/dataset/bars/CBBTC.ndjson.gz')
N = len(BARS)

def load_acts(fn):
    d = json.load(open(fn))
    acts = {}
    for k, a in d['actions']:
        if a and isinstance(a[0], (list, tuple)):
            acts[k] = [tuple(x) for x in a]
        elif a and a[0] == 'hold':
            continue
        elif a:
            acts[k] = [tuple(a)]
    return acts

def save(acts, pnl, dd, tag):
    json.dump({'pnl_usd': pnl, 'max_dd': dd,
               'actions': [[k, [list(a) for a in v]] for k, v in sorted(acts.items())]},
              open(f'/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/scratch/climb4-{tag}.json', 'w'))

def score(acts):
    p, d, t, r, s = order_sim(BARS, acts)
    return p, d, t

def qty_trajectory(acts):
    """qty held at each bar's decision time (after fills at that bar's open),
    mirroring order_sim's validated decisions."""
    cash = START; qty = 0; pending = []
    traj = [0] * N
    for k in range(N):
        if pending:
            pool = Pool.of(BARS[k]['o_depth'])
            for (kind, amount) in pending:
                if kind == 'buy':
                    q, _, pool = buy_fill_pool(amount, BARS[k]['o'], pool)
                    qty += q; cash -= amount
                else:
                    proc, _, pool = sell_fill_pool(amount, BARS[k]['o'], pool)
                    cash += proc; qty -= amount
            pending = []
        traj[k] = qty
        if k >= N - 1 or k not in acts:
            continue
        alist = acts[k]
        close_k = BARS[k]['c']
        equity = cash + value_of(qty, close_k)
        held_value = value_of(qty, close_k)
        buys = 0; sold = 0
        for (kind, val) in alist:
            if kind == 'buy':
                amount = min(val, cash - buys)
                if amount >= MIN_NOTIONAL:
                    buys += amount
                    pending.append(('buy', amount))
            else:
                qs = min(val, qty) if kind == 'sell' else int(qty * val)
                available = qty - sold
                if qs > 0 and qs <= available and (qs == available or value_of(qs, close_k) >= MIN_NOTIONAL):
                    sold += qs
                    pending.append(('sell', qs))
    return traj

if __name__ == '__main__':
    src = sys.argv[1]
    tag = sys.argv[2] if len(sys.argv) > 2 else 'best'
    acts = load_acts(src)
    pnl, dd, tr = score(acts)
    print(f'start {src}: PnL ${pnl:.2f} dd={dd:.6f} trades={tr} bars={len(acts)}', flush=True)
    # Move 4: add actions at empty bars (a few passes)
    for sweep in range(1, 4):
        traj = qty_trajectory(acts)
        added = 0
        for k in range(N - 1):
            if k in acts:
                continue
            cands = []
            if traj[k] > 0:
                cands = [('sellfrac', f) for f in (0.25, 0.5, 0.75, 1.0)]
            else:
                cands = [('buy', x) for x in (100_000_000, 200_000_000, 300_000_000)]
            best = (pnl, None)
            for c in cands:
                trial = dict(acts)
                trial[k] = [c]
                p2, d2, _ = score(trial)
                if p2 > best[0] + 0.002:
                    best = (p2, c)
            if best[1] is not None:
                acts[k] = [best[1]]
                pnl = best[0]
                added += 1
        pnl, dd, tr = score(acts)
        print(f'add sweep {sweep}: PnL ${pnl:.2f} dd={dd:.6f} trades={tr} bars={len(acts)} added={added}', flush=True)
        save(acts, pnl, dd, f'{tag}-add{sweep}')
        if added == 0:
            break
    # Tweak + remove rounds (from climb3)
    for rnd in range(1, 3):
        improved = False
        for k in sorted(list(acts.keys())):
            for j, (kind, val) in enumerate(list(acts[k])):
                cands = []
                if kind == 'buy':
                    for dX in (-100_000_000, -50_000_000, -25_000_000, 25_000_000, 50_000_000, 100_000_000):
                        nv = val + dX
                        if nv >= 100_000_000:
                            cands.append(('buy', nv))
                else:
                    for df in (-0.125, -0.0625, -0.03125, 0.03125, 0.0625, 0.125):
                        nf = round(val + df, 5)
                        if 0 < nf <= 1.0:
                            cands.append(('sellfrac', nf))
                best = (pnl, acts[k][j])
                for c in cands:
                    trial = {kk: list(vv) for kk, vv in acts.items()}
                    trial[k][j] = c
                    p2, d2, _ = score(trial)
                    if p2 > best[0] + 0.002:
                        best = (p2, c)
                if best[1] != acts[k][j]:
                    acts[k][j] = best[1]
                    pnl = best[0]
                    improved = True
        print(f'round {rnd} after tweak: PnL ${pnl:.2f}', flush=True)
        for k in sorted(list(acts.keys())):
            for j in range(len(acts[k])):
                trial = {kk: list(vv) for kk, vv in acts.items()}
                del trial[k][j]
                if not trial[k]:
                    del trial[k]
                p2, d2, _ = score(trial)
                if p2 > pnl + 0.002:
                    acts = trial; pnl = p2; improved = True
                    break
        pnl, dd, tr = score(acts)
        print(f'round {rnd} end: PnL ${pnl:.2f} dd={dd:.6f} trades={tr} bars={len(acts)}', flush=True)
        save(acts, pnl, dd, f'{tag}-r{rnd}')
        if not improved:
            break
    pnl, dd, tr = score(acts)
    print(f'FINAL PnL ${pnl:.2f} dd={dd:.6f} trades={tr} bars={len(acts)}')
    save(acts, pnl, dd, tag)
