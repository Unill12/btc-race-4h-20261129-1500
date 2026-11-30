"""Beam-search DP over (cash, qty) with exact fresh-pool fill math.

Actions per bar (decision k fills at open k+1): hold, buy $100/$200/$300/$500/
$1000 (or all cash), sell 25%/50%/75%/100% of qty. One direction per bar.
States pruned to the Pareto frontier (cash vs qty) with qty bucketing.
"""
import json, time
from sim import load_bars, START

BARS = load_bars('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/btc-race-4h-20261129-1500-kit/dataset/bars/CBBTC.ndjson.gz')
N = len(BARS)
BPS = 10000

def buy_qty(notional, open_px, depth):
    spend = (notional * 9996) // BPS
    d = depth * 1_000_000
    price = (open_px * 10002 * (d + spend * 1_000_000)) // (BPS * d)
    if price <= 0:
        return 0
    return (spend * 10**13) // (price * 10**6)

def sell_proc(qty, open_px, depth):
    value = (qty * open_px * 10**6) // 10**13
    d = depth * 1_000_000
    t = d * d + value * 1_000_000 * d
    slipped = (open_px * 9998 * d * d) // (BPS * t)
    price = slipped if slipped >= 1 else 1
    gross = (qty * price * 10**6) // 10**13
    return (gross * 9996) // BPS

BUY_SIZES = [100_000_000, 150_000_000, 200_000_000, 250_000_000, 300_000_000, 400_000_000, 500_000_000, 1_000_000_000]
SELL_FRACS = [0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1.0]
BW = 1000

def beam_search(max_states=4000, verbose=True):
    # state: (cash, qty, parent_idx, action) ; action = ('hold',) | ('buy', X) | ('sell', qty_sold)
    beams = []
    cur = [(START, 0, -1, None)]  # before bar 0
    beams.append(cur)
    for k in range(N - 1):
        o = BARS[k + 1]['o']
        depth = BARS[k + 1]['o_depth']
        nxt = {}
        for pi, (cash, qty, _, _) in enumerate(cur):
            # hold
            key = qty // BW
            e = nxt.get(key)
            if e is None or cash > e[0]:
                nxt[key] = (cash, qty, pi, ('hold',))
            # buys
            sizes = set(BUY_SIZES)
            allcash = (cash // 100_000_000) * 100_000_000
            if allcash > 0:
                sizes.add(allcash)
            for X in sizes:
                if X > cash or X < 100_000_000:
                    continue
                q = buy_qty(X, o, depth)
                if q == 0:
                    continue
                nq = qty + q
                nc = cash - X
                key = nq // BW
                e = nxt.get(key)
                if e is None or nc > e[0]:
                    nxt[key] = (nc, nq, pi, ('buy', X))
            # sells (legality: a partial sell must be worth >= $100 at the
            # decision bar's close, unless it empties the position)
            if qty > 0:
                close_k = BARS[k]['c']
                for f in SELL_FRACS:
                    qs = int(qty * f)
                    if qs <= 0:
                        continue
                    if qs != qty and (qs * close_k) // 10_000_000 < 100_000_000:
                        continue
                    proc = sell_proc(qs, o, depth)
                    nc = cash + proc
                    nq = qty - qs
                    key = nq // BW
                    e = nxt.get(key)
                    if e is None or nc > e[0]:
                        nxt[key] = (nc, nq, pi, ('sell', qs))
        # Pareto prune: sort by qty desc, keep if cash beats all higher-qty states
        states = sorted(nxt.values(), key=lambda s: -s[1])
        kept = []
        best_cash = -1
        for s in states:
            if s[0] > best_cash:
                kept.append(s)
                best_cash = s[0]
        kept.sort(key=lambda s: s[1])
        if len(kept) > max_states:
            kept = kept[-max_states:]
        cur = kept
        beams.append(cur)
        if verbose and (k % 240 == 0 or k == N - 2):
            best = max(s[0] for s in cur)
            print(f'  bar {k+1}: states={len(cur)} best cash flat-ish=${best/1e6:.2f}', flush=True)
    # flatten at last close
    best_final = -1
    best_state = None
    for s in cur:
        cash, qty = s[0], s[1]
        final = cash + (sell_proc(qty, BARS[-1]['c'], BARS[-1]['c_depth']) if qty > 0 else 0)
        if final > best_final:
            best_final = final
            best_state = s
    # reconstruct actions
    actions = []
    idx = cur.index(best_state)
    state = best_state
    for k in range(N - 1, 0, -1):
        # state is in beams[k] (after decision at bar k-1); its parent is in beams[k-1]
        actions.append((k - 1, state[3]))
        idx = state[2]
        state = beams[k - 1][idx]
    actions.reverse()
    return best_final, actions

if __name__ == '__main__':
    t0 = time.time()
    final, actions = beam_search()
    print(f'beam DP final cash PnL ${(final-START)/1e6:.2f} ({time.time()-t0:.0f}s)')
    acts = [(k, a) for k, a in actions if a is not None and a[0] != 'hold']
    print(f'non-hold actions: {len(acts)}')
    for k, a in acts[:60]:
        print(' ', k, a)
    json.dump({'final_cash': final, 'actions': [[k, list(a)] for k, a in actions]},
              open('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/scratch/beam6-actions.json', 'w'))
