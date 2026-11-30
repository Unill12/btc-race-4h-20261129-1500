"""Exact replica of the bars-replay fill math (single hop, integer arithmetic).

From harness sim/bars/engine.ts BarsPool + barsBuyFill/barsSellFill.
Scales: price_scale=5, qty_scale=8, quote_scale=6. BPS=10000, fee 4, slippage 2.
"""
import gzip, json, math

BPS = 10000
FEE = 4
SLIP = 2
START = 1_000_000_000  # micro-USDC

def load_bars(path):
    bars = []
    with gzip.open(path, 'rt') as f:
        for line in f:
            b = json.loads(line)
            bars.append({
                't': b['t'],
                'o': int(b['o']), 'h': int(b['h']), 'l': int(b['l']), 'c': int(b['c']),
                'o_depth': int(b['o_depth'][0]), 'c_depth': int(b['c_depth'][0]),
            })
    return bars

def buy_fill(notional, open_px, depth):
    """Returns (qty, spend, fee). depth = raw USDC units of the fill bar's open."""
    spend = (notional * (BPS - FEE)) // BPS
    # M = (d + spend*1e6) / d where d = depth * 10^6
    d = depth * 1_000_000
    price = (open_px * (BPS + SLIP) * (d + spend * 1_000_000)) // (BPS * d)
    qty = (spend * 10**13) // (price * 10**6)
    return qty, spend, notional - spend

def sell_fill(qty, open_px, depth):
    """Returns (proceeds, gross, fee)."""
    value = (qty * open_px * 10**6) // 10**13
    d = depth * 1_000_000
    # t = d^2 + value*1e6*d ; slipped = open*(10000-2)*d^2/(10000*t)
    t = d * d + value * 1_000_000 * d
    slipped = (open_px * (BPS - SLIP) * d * d) // (BPS * t)
    price = slipped if slipped >= 1 else 1
    gross = (qty * price * 10**6) // 10**13
    proceeds = (gross * (BPS - FEE)) // BPS
    return proceeds, gross, gross - proceeds

def value_of(qty, price):
    return (qty * price * 10**6) // 10**13

def simulate(bars, decisions):
    """decisions: dict seq -> 'buy'|'sell' (full size). Returns final cash, trades, max DD, equity path.
    Decision at bar k fills at open of bar k+1. Position flattened at last close."""
    cash = START
    qty = 0
    equity = [START]
    peak = START
    max_dd = 0.0
    trades = 0
    n = len(bars)
    for k in range(n):
        # fill for decision at k-1 happens at open of bar k
        if k > 0 and (k - 1) in decisions:
            act = decisions[k - 1]
            if act == 'buy' and qty == 0 and cash > 0:
                q, _, _ = buy_fill(cash, bars[k]['o'], bars[k]['o_depth'])
                qty = q
                cash = 0
                trades += 1
            elif act == 'sell' and qty > 0:
                proc, _, _ = sell_fill(qty, bars[k]['o'], bars[k]['o_depth'])
                cash = proc
                qty = 0
                trades += 1
        eq = cash + value_of(qty, bars[k]['c'])
        equity.append(eq)
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak if peak else 0
        if dd > max_dd:
            max_dd = dd
    # flatten at last close
    if qty > 0:
        proc, _, _ = sell_fill(qty, bars[-1]['c'], bars[-1]['c_depth'])
        cash = proc
        qty = 0
        trades += 1
        eq = cash
        equity.append(eq)
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak if peak else 0
        max_dd = max(max_dd, dd)
    return cash, trades, max_dd, equity

def dp_optimum(bars):
    """All-in/all-out DP. Opens indexed 1..n-1 are tradeable fills (decision bar = open-1).
    Returns (final_cash, schedule dict decision_seq->act, trades)."""
    n = len(bars)
    # F[a] = max cash flat, ready to buy at open a (a in 1..n-1); F[n] = final via carry
    NEG = -1
    F = [NEG] * (n + 1)
    F[1] = START
    # parent pointers for reconstruction: par[a] = ('carry', a-1) or ('sell', buy_open, sell_open)
    par = [None] * (n + 1)
    par[1] = ('start',)
    # qty[a] = qty bought at open a with F[a]
    qty_at = [0] * (n + 1)
    for a in range(1, n):
        if F[a] == NEG:
            continue
        # carry flat to a+1
        if F[a] > F[a + 1]:
            F[a + 1] = F[a]
            par[a + 1] = ('carry', a)
        q, _, _ = buy_fill(F[a], bars[a]['o'], bars[a]['o_depth'])
        if q == 0:
            continue
        qty_at[a] = q
        for b in range(a + 1, n):
            proc, _, _ = sell_fill(q, bars[b]['o'], bars[b]['o_depth'])
            if proc > F[b + 1]:
                F[b + 1] = proc
                par[b + 1] = ('sell', a, b)
    # final: best of F[n] (flat at end) and flattening a long bought at a
    best = F[n]
    best_kind = ('flat', n)
    for a in range(1, n):
        if F[a] == NEG:
            continue
        q, _, _ = buy_fill(F[a], bars[a]['o'], bars[a]['o_depth'])
        if q == 0:
            continue
        proc, _, _ = sell_fill(q, bars[-1]['c'], bars[-1]['c_depth'])
        if proc > best:
            best = proc
            best_kind = ('flatten', a)
    # reconstruct
    sched = {}
    if best_kind[0] == 'flatten':
        a = best_kind[1]
        sched[a - 1] = 'buy'
        # walk back to a
        cur = a
        while cur > 1:
            p = par[cur]
            if p is None:
                break
            if p[0] == 'carry':
                cur = p[1]
            elif p[0] == 'sell':
                _, ba, bb = p
                sched[bb - 1] = 'sell'
                sched[ba - 1] = 'buy'
                cur = ba
            else:
                break
    else:
        cur = n
        while cur > 1:
            p = par[cur]
            if p is None:
                break
            if p[0] == 'carry':
                cur = p[1]
            elif p[0] == 'sell':
                _, ba, bb = p
                sched[bb - 1] = 'sell'
                sched[ba - 1] = 'buy'
                cur = ba
            else:
                break
    return best, sched, par, F

if __name__ == '__main__':
    import sys
    bars = load_bars(sys.argv[1] if len(sys.argv) > 1 else
        '/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/btc-race-4h-20261129-1500-kit/dataset/bars/CBBTC.ndjson.gz')
    print('bars', len(bars), 'first close $', bars[0]['c']/1e5, 'last $', bars[-1]['c']/1e5)
    # sanity: buy-and-hold
    cash, tr, dd, _ = simulate(bars, {0: 'buy'})
    print(f'buy&hold: PnL ${(cash-START)/1e6:.2f} trades={tr} dd={dd:.4f}')
    # sanity: hold cash
    cash, tr, dd, _ = simulate(bars, {})
    print(f'hold cash: PnL ${(cash-START)/1e6:.2f} trades={tr} dd={dd:.4f}')
    best, sched, par, F = dp_optimum(bars)
    print(f'DP optimum: PnL ${(best-START)/1e6:.2f} ({best-START} micro) decisions={len(sched)}')
    cash, tr, dd, _ = simulate(bars, sched)
    print(f'DP schedule simulated: PnL ${(cash-START)/1e6:.2f} trades={tr} dd={dd:.6f}')
    print('schedule (decision seq: act):', sorted(sched.items())[:40])

def dp_fixed(bars, size):
    """One fixed-size lot, sequential round trips. size = notional micro-USDC per buy.
    Returns (final_cash, schedule, trades)."""
    n = len(bars)
    NEG = -1
    F = [NEG] * (n + 1)
    F[1] = START
    par = [None] * (n + 1)
    par[1] = ('start',)
    qty_at = [0] * (n + 1)
    for a in range(1, n):
        if F[a] == NEG or F[a] < size:
            if F[a] != NEG and F[a] > F[a + 1]:
                F[a + 1] = F[a]; par[a + 1] = ('carry', a)
            continue
        if F[a] > F[a + 1]:
            F[a + 1] = F[a]; par[a + 1] = ('carry', a)
        q, _, _ = buy_fill(size, bars[a]['o'], bars[a]['o_depth'])
        if q == 0:
            continue
        qty_at[a] = q
        base = F[a] - size
        for b in range(a + 1, n):
            proc, _, _ = sell_fill(q, bars[b]['o'], bars[b]['o_depth'])
            cand = base + proc
            if cand > F[b + 1]:
                F[b + 1] = cand
                par[b + 1] = ('sell', a, b)
    best = F[n]
    best_kind = ('flat', n)
    for a in range(1, n):
        if F[a] == NEG or F[a] < size:
            continue
        q, _, _ = buy_fill(size, bars[a]['o'], bars[a]['o_depth'])
        if q == 0:
            continue
        proc, _, _ = sell_fill(q, bars[-1]['c'], bars[-1]['c_depth'])
        cand = F[a] - size + proc
        if cand > best:
            best = cand
            best_kind = ('flatten', a)
    sched = {}
    if best_kind[0] == 'flatten':
        a = best_kind[1]
        sched[a - 1] = 'buy'
        cur = a
    else:
        cur = n
    while cur > 1:
        p = par[cur]
        if p is None:
            break
        if p[0] == 'carry':
            cur = p[1]
        elif p[0] == 'sell':
            _, ba, bb = p
            sched[bb - 1] = 'sell'
            sched[ba - 1] = 'buy'
            cur = ba
        else:
            break
    return best, sched
