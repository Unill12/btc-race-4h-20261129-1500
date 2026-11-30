"""Climb v3: action-space hill-climb on the CORRECTED order simulator
(min-notional on partial sells modelled). Moves: add 2nd opposite action at
occupied bars, tweak sizes/fracs, remove actions. Loads any schedule json."""
import json, sys, time
from sim import load_bars
from ordersim import order_sim

BARS = load_bars('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/btc-race-4h-20261129-1500-kit/dataset/bars/CBBTC.ndjson.gz')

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
              open(f'/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/scratch/climb3-{tag}.json', 'w'))

def score(acts):
    p, d, t, r, s = order_sim(BARS, acts)
    return p, d, t

if __name__ == '__main__':
    src = sys.argv[1]
    tag = sys.argv[2] if len(sys.argv) > 2 else 'best'
    acts = load_acts(src)
    pnl, dd, tr = score(acts)
    print(f'start {src}: PnL ${pnl:.2f} dd={dd:.6f} trades={tr} bars={len(acts)}', flush=True)
    for rnd in range(1, 5):
        improved = False
        # 1. add a second (opposite) action at occupied bars: sell before buy
        for k in sorted(list(acts.keys())):
            kinds = [a[0] for a in acts[k]]
            if len(acts[k]) >= 2:
                continue
            cands = []
            if kinds == ['buy']:
                cands = [('sellfrac', 0.5), ('sellfrac', 1.0), ('sellfrac', 0.25)]
            elif kinds == ['sellfrac']:
                cands = [('buy', 100_000_000), ('buy', 200_000_000), ('buy', 300_000_000)]
            for c in cands:
                trial = dict(acts)
                trial[k] = ([c] + acts[k]) if c[0] == 'sellfrac' else (acts[k] + [c])
                p2, d2, _ = score(trial)
                if p2 > pnl + 0.002:
                    acts = trial; pnl = p2; improved = True
                    break
        print(f'round {rnd} after 2nd-action: PnL ${pnl:.2f} bars={len(acts)}', flush=True)
        # 2. tweak each action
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
        # 3. remove single actions (or whole bars)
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
        print(f'round {rnd} after remove: PnL ${pnl:.2f} bars={len(acts)}', flush=True)
        pnl, dd, tr = score(acts)
        print(f'round {rnd} end: PnL ${pnl:.2f} dd={dd:.6f} trades={tr}', flush=True)
        save(acts, pnl, dd, f'{tag}-r{rnd}')
        if not improved:
            print('no improvement, stop')
            break
    pnl, dd, tr = score(acts)
    print(f'FINAL PnL ${pnl:.2f} dd={dd:.6f} trades={tr} bars={len(acts)}')
    save(acts, pnl, dd, tag)
