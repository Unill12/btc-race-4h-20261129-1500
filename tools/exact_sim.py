"""Exact simulator with shared per-bar pool state (BarsPool) and per-lot tracking.
Validates a flow schedule (list of intervals) bar by bar, as the engine does.
"""
import math
from sim import load_bars, START, BPS, FEE, SLIP

def gcd(a, b):
    while b:
        a, b = b, a % b
    return a

class Pool:
    __slots__ = ('yn', 'yd', 'kn', 'kd', 'unit')
    def __init__(self, yn, yd, kn, kd, unit=1_000_000):
        g = gcd(yn, yd)
        self.yn, self.yd = yn // g, yd // g
        self.kn, self.kd, self.unit = kn, kd, unit
    @staticmethod
    def of(depth):
        d = depth * 1_000_000
        return Pool(d, 1, d * d, 1)
    def buy(self, spend):
        yn2 = self.yn + spend * self.unit * self.yd
        num = self.yn * yn2 * self.kd
        den = self.yd * self.yd * self.kn
        return num, den, Pool(yn2, self.yd, self.kn, self.kd, self.unit)
    def sell(self, value):
        t = self.kn * self.yd + value * self.unit * self.yn * self.kd
        num = t * self.yd
        den = self.kd * self.yn * self.yn
        return num, den, Pool(self.kn * self.yn, t, self.kn, self.kd, self.unit)

def buy_fill_pool(notional, open_px, pool):
    spend = (notional * (BPS - FEE)) // BPS
    num, den, after = pool.buy(spend)
    price = (open_px * (BPS + SLIP) * num) // (BPS * den)
    qty = (spend * 10**13) // (price * 10**6)
    return qty, spend, after

def sell_fill_pool(qty, open_px, pool):
    value = (qty * open_px * 10**6) // 10**13
    num, den, after = pool.sell(value)
    slipped = (open_px * (BPS - SLIP) * den) // (BPS * num)
    price = slipped if slipped >= 1 else 1
    gross = (qty * price * 10**6) // 10**13
    proceeds = (gross * (BPS - FEE)) // BPS
    return proceeds, gross, after

def value_of(qty, price):
    return (qty * price * 10**6) // 10**13

def exact_sim(bars, intervals, size=100_000_000, verbose=False):
    """intervals: list of (buy_open, sell_open|'flat'). Returns dict of results.
    Decisions: buy at bar buy_open-1, sell at bar sell_open-1."""
    n = len(bars)
    buys_at = {}   # decision bar -> list of lot ids
    sells_at = {}  # decision bar -> list of lot ids
    lots = {}      # lot id -> {'qty': int, 'open': bool}
    next_lot = 0
    for (a, b) in intervals:
        lid = next_lot; next_lot += 1
        lots[lid] = {'qty': 0, 'alive': False}
        buys_at.setdefault(a - 1, []).append(lid)
        if b != 'flat':
            sells_at.setdefault(b - 1, []).append(lid)
    cash = START
    total_qty = 0
    trades = 0
    rejected = []
    equity = []
    peak = START
    max_dd = 0.0
    for k in range(n):
        # fills for decisions made at bar k-1, at open of bar k
        if k > 0:
            pool = Pool.of(bars[k]['o_depth'])
            for lid in buys_at.get(k - 1, []):
                if cash < size:
                    rejected.append((k - 1, lid, 'insufficient_cash'))
                    continue
                q, spend, pool = buy_fill_pool(size, bars[k]['o'], pool)
                if q == 0:
                    rejected.append((k - 1, lid, 'zero_qty'))
                    continue
                lots[lid]['qty'] = q
                lots[lid]['alive'] = True
                cash -= size
                total_qty += q
                trades += 1
            for lid in sells_at.get(k - 1, []):
                if not lots[lid]['alive']:
                    rejected.append((k - 1, lid, 'sell_without_lot'))
                    continue
                q = lots[lid]['qty']
                proc, _, pool = sell_fill_pool(q, bars[k]['o'], pool)
                cash += proc
                total_qty -= q
                lots[lid]['alive'] = False
                trades += 1
        eq = cash + value_of(total_qty, bars[k]['c'])
        equity.append(eq)
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak if peak else 0.0
        if dd > max_dd:
            max_dd = dd
    # flatten remaining lots at last close (single aggregate sell, as engine does)
    if total_qty > 0:
        pool = Pool.of(bars[-1]['c_depth'])
        proc, _, _ = sell_fill_pool(total_qty, bars[-1]['c'], pool)
        cash += proc
        trades += 1  # one flatten fill
        total_qty = 0
        eq = cash
        equity.append(eq)
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak if peak else 0.0
        max_dd = max(max_dd, dd)
    open_lots = sum(1 for l in lots.values() if l['alive'])
    return {'final_cash': cash, 'pnl_micro': cash - START, 'pnl_usd': (cash - START) / 1e6,
            'trades': trades, 'max_dd': max_dd, 'rejected': rejected,
            'open_lots_at_end': open_lots, 'n_intervals': len(intervals),
            'peak_equity': peak, 'min_equity': min(equity)}

if __name__ == '__main__':
    import json, sys
    bars = load_bars('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/btc-race-4h-20261129-1500-kit/dataset/bars/CBBTC.ndjson.gz')
    d = json.load(open('/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/scratch/flow-100.json'))
    intervals = [(int(a), int(b) if b != 'flat' else 'flat') for a, b in d['intervals']]
    r = exact_sim(bars, intervals)
    print(r)
