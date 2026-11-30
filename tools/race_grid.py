"""Race strategy grid search over 18 windows of 240 bars (dev + old17 + old15).
Exact fill math. decide(k, closes, holding, entry_px, peak_px, entry_bar) -> 'buy'|'sell'|'hold'.
"""
import numpy as np
from sim import load_bars, START
from exact_sim import Pool, buy_fill_pool, sell_fill_pool, value_of

DEV = '/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/btc-race-4h-20261129-1500-kit/dataset/bars/CBBTC.ndjson.gz'
OLD17 = '/home/hatch/workspace/makefun/btc-race-20261117-kit/btc-race-24h-20261117-0603-kit/dataset/bars/CBBTC.ndjson.gz'
OLD15 = '/home/hatch/workspace/makefun/btc-race-kit/btc-race-24h-20261115-0828-kit/dataset/bars/CBBTC.ndjson.gz'

def load_windows():
    out = []
    for name, path in [('dev', DEV), ('old17', OLD17), ('old15', OLD15)]:
        bars = load_bars(path)
        for i in range(0, 1440, 240):
            out.append((f'{name}{i // 240}', bars[i:i + 240]))
    return out

WINDOWS = load_windows()

def ema(x, n):
    k = 2 / (n + 1)
    out = np.empty(len(x), dtype=float)
    e = x[0]
    for i, v in enumerate(x):
        e = v if i == 0 else v * k + e * (1 - k)
        out[i] = e
    return out

def backtest(win, decide, size, no_entry_tail=25):
    bars = win[1]
    closes = np.array([b['c'] / 1e5 for b in bars])
    cash = START
    qty = 0
    entry_px = 0.0
    peak_px = 0.0
    entry_bar = -1
    peak = START
    max_dd = 0.0
    trades = 0
    pending = None
    n = len(bars)
    for k in range(n):
        if k > 0 and pending is not None:
            pool = Pool.of(bars[k]['o_depth'])
            if pending[0] == 'buy' and cash >= pending[1]:
                q, _, _ = buy_fill_pool(pending[1], bars[k]['o'], pool)
                if q > 0:
                    qty = q; cash -= pending[1]; trades += 1
                    entry_px = bars[k]['o'] / 1e5; peak_px = entry_px; entry_bar = k
            elif pending[0] == 'sell' and qty > 0:
                proc, _, _ = sell_fill_pool(qty, bars[k]['o'], pool)
                cash += proc; qty = 0; trades += 1
            pending = None
        eq = cash + value_of(qty, bars[k]['c'])
        peak = max(peak, eq)
        max_dd = max(max_dd, (peak - eq) / peak if peak else 0)
        if k >= n - 1:
            break
        act = decide(k, closes, qty > 0, entry_px, peak_px, entry_bar)
        if act == 'buy' and qty == 0 and cash >= size and k < n - no_entry_tail:
            pending = ('buy', min(size, cash))
        elif act == 'sell' and qty > 0:
            pending = ('sell', qty)
    if qty > 0:
        pool = Pool.of(bars[-1]['c_depth'])
        proc, _, _ = sell_fill_pool(qty, bars[-1]['c'], pool)
        cash += proc; qty = 0; trades += 1
    return (cash - START) / 1e6, trades, max_dd

def evaluate(name, decide_fn, size):
    pnls, trs, dds = [], [], []
    for win in WINDOWS:
        p, t, d = backtest(win, decide_fn(win), size)
        pnls.append(p); trs.append(t); dds.append(d)
    pnls = np.array(pnls); trs = np.array(trs); dds = np.array(dds)
    guard = (trs >= 20) & (dds <= 0.25)
    print(f'{name} size=${size/1e6:.0f}: mean ${pnls.mean():+.2f} med ${np.median(pnls):+.2f} '
          f'pos {int((pnls > 0).sum())}/18 min ${pnls.min():+.2f} max ${pnls.max():+.2f} '
          f'tr med {int(np.median(trs))} tr min {int(trs.min())} guard {int(guard.sum())}/18 maxDD {dds.max():.3f}', flush=True)
    return pnls, trs, dds

# ---------- strategy factories (decide_fn(win) -> decide) ----------
def ema_cross_factory(fast, slow, tp, sl, trail, maxhold):
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        ef = ema(closes, fast); es = ema(closes, slow)
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k >= slow and ef[k] > es[k] and ef[k - 1] <= es[k - 1]:
                    return 'buy'
                return 'hold'
            c = cl[k]
            if c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if trail and peak_px >= entry_px * (1 + tp / 2) and c <= peak_px * (1 - trail):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            if ef[k] < es[k] and ef[k - 1] >= es[k - 1]:
                return 'sell'
            return 'hold'
        return decide
    return make

def momentum_factory(look, thr, tp, sl, trail, maxhold):
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k >= look and cl[k] / cl[k - look] - 1 > thr:
                    return 'buy'
                return 'hold'
            c = cl[k]
            if c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if trail and peak_px >= entry_px * (1 + tp / 2) and c <= peak_px * (1 - trail):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            if k >= look and cl[k] / cl[k - look] - 1 < -thr:
                return 'sell'
            return 'hold'
        return decide
    return make

def dip_factory(look, dip, bounce, tp, sl, trail, maxhold):
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k >= look + 5:
                    drop = cl[k - 5] / cl[k - 5 - look] - 1
                    bounce_r = cl[k] / cl[k - 5] - 1
                    if drop < -dip and bounce_r > bounce:
                        return 'buy'
                return 'hold'
            c = cl[k]
            if c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if trail and peak_px >= entry_px * (1 + tp / 2) and c <= peak_px * (1 - trail):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            return 'hold'
        return decide
    return make

def donchian_factory(n_hi, n_lo, tp, sl, maxhold):
    def make(win):
        bars = win[1]
        highs = np.array([b['h'] / 1e5 for b in bars])
        lows = np.array([b['l'] / 1e5 for b in bars])
        closes = np.array([b['c'] / 1e5 for b in bars])
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k >= n_hi and cl[k] > np.max(highs[k - n_hi:k]):
                    return 'buy'
                return 'hold'
            c = cl[k]
            if c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if k >= n_lo and c < np.min(lows[k - n_lo:k]):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            return 'hold'
        return decide
    return make

if __name__ == '__main__':
    for size in (200_000_000,):
        evaluate('ema 5/20 tp.35 sl.25 tr.15 mh60', ema_cross_factory(5, 20, 0.0035, 0.0025, 0.0015, 60), size)
        evaluate('ema 3/10 tp.3 sl.2 tr.1 mh45', ema_cross_factory(3, 10, 0.003, 0.002, 0.001, 45), size)
        evaluate('ema 8/21 tp.5 sl.3 tr.2 mh90', ema_cross_factory(8, 21, 0.005, 0.003, 0.002, 90), size)
        evaluate('mom 5/.001 tp.35 sl.25 tr.15 mh60', momentum_factory(5, 0.001, 0.0035, 0.0025, 0.0015, 60), size)
        evaluate('mom 10/.0015 tp.5 sl.3 tr.2 mh90', momentum_factory(10, 0.0015, 0.005, 0.003, 0.002, 90), size)
        evaluate('mom 3/.0008 tp.25 sl.2 tr.1 mh30', momentum_factory(3, 0.0008, 0.0025, 0.002, 0.001, 30), size)
        evaluate('dip 30/.004/.001 tp.4 sl.3 tr.15 mh90', dip_factory(30, 0.004, 0.001, 0.004, 0.003, 0.0015, 90), size)
        evaluate('dip 20/.003/.0008 tp.3 sl.25 tr.1 mh60', dip_factory(20, 0.003, 0.0008, 0.003, 0.0025, 0.001, 60), size)
        evaluate('donch 20/10 tp.5 sl.3 mh90', donchian_factory(20, 10, 0.005, 0.003, 90), size)
        evaluate('donch 10/5 tp.35 sl.25 mh60', donchian_factory(10, 5, 0.0035, 0.0025, 60), size)

# ---------- mean reversion + RSI ----------
def meanrev_factory(ema_n, dip, tp, sl, trail, maxhold):
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        e = ema(closes, ema_n)
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k >= ema_n and cl[k] < e[k] * (1 - dip):
                    return 'buy'
                return 'hold'
            c = cl[k]
            if c >= e[k] or c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if trail and peak_px >= entry_px * (1 + tp / 2) and c <= peak_px * (1 - trail):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            return 'hold'
        return decide
    return make

def rsi_factory(n, lo, hi, tp, sl, maxhold):
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        d = np.diff(closes, prepend=closes[0])
        up = np.where(d > 0, d, 0.0); dn = np.where(d < 0, -d, 0.0)
        au = ema(up, n); ad = ema(dn, n)
        rsi = 100 - 100 / (1 + au / np.where(ad == 0, 1e-12, ad))
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k >= n and rsi[k] < lo:
                    return 'buy'
                return 'hold'
            c = cl[k]
            if rsi[k] > hi or c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            return 'hold'
        return decide
    return make

def evaluate2(name, decide_fn, size):
    res = {}
    for tag, wins in [('dev', WINDOWS[:6]), ('oos', WINDOWS[6:])]:
        pnls, trs, dds = [], [], []
        for win in wins:
            p, t, d = backtest(win, decide_fn(win), size)
            pnls.append(p); trs.append(t); dds.append(d)
        pnls = np.array(pnls); trs = np.array(trs); dds = np.array(dds)
        guard = (trs >= 20) & (dds <= 0.25)
        res[tag] = (pnls.mean(), int((pnls > 0).sum()), int(np.median(trs)), int(guard.sum()), len(wins))
    print(f'{name} size=${size/1e6:.0f}: dev mean ${res["dev"][0]:+.2f} pos {res["dev"][1]}/6 trMed {res["dev"][2]} guard {res["dev"][3]}/6 | '
          f'OOS mean ${res["oos"][0]:+.2f} pos {res["oos"][1]}/12 trMed {res["oos"][2]} guard {res["oos"][3]}/12', flush=True)

def micro_factory(dip, tp, sl, maxhold):
    """Buy any small dip vs last close, sell on small rip or SL."""
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k >= 3 and cl[k] / cl[k - 3] - 1 < -dip:
                    return 'buy'
                return 'hold'
            c = cl[k]
            if c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            return 'hold'
        return decide
    return make

def combo_factory(fast, slow, tp, sl, trail, maxhold, dip):
    """EMA cross OR dip-buy entries; TP/SL/trail exits."""
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        ef = ema(closes, fast); es = ema(closes, slow)
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k >= slow and ef[k] > es[k] and ef[k - 1] <= es[k - 1]:
                    return 'buy'
                if k >= 5 and cl[k] / cl[k - 5] - 1 < -dip and cl[k] / cl[k - 1] - 1 > 0:
                    return 'buy'
                return 'hold'
            c = cl[k]
            if c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if trail and peak_px >= entry_px * (1 + tp / 2) and c <= peak_px * (1 - trail):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            return 'hold'
        return decide
    return make

def ema_filt_factory(fast, slow, tp, sl, trail, maxhold, trend_n=0, vol_n=0, vol_min=0.0):
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        highs = np.array([b['h'] / 1e5 for b in win[1]])
        lows = np.array([b['l'] / 1e5 for b in win[1]])
        ef = ema(closes, fast); es = ema(closes, slow)
        et = ema(closes, trend_n) if trend_n else None
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k < slow:
                    return 'hold'
                if trend_n and cl[k] < et[k]:
                    return 'hold'
                if vol_n and k >= vol_n:
                    rng = (np.max(highs[k - vol_n:k]) - np.min(lows[k - vol_n:k])) / cl[k]
                    if rng < vol_min:
                        return 'hold'
                if ef[k] > es[k] and ef[k - 1] <= es[k - 1]:
                    return 'buy'
                return 'hold'
            c = cl[k]
            if tp < 0.02 and c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if trail and peak_px >= entry_px * (1 + 0.002) and c <= peak_px * (1 - trail):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            return 'hold'
        return decide
    return make

def detail(name, decide_fn, size):
    print(f'--- {name} size=${size/1e6:.0f}')
    allp = []
    for win in WINDOWS:
        p, t, d = backtest(win, decide_fn(win), size)
        allp.append(p)
        print(f'  {win[0]}: PnL ${p:+.2f} tr {t} dd {d:.3f}')
    allp = np.array(allp)
    print(f'  MEAN ${allp.mean():+.2f} dev ${allp[:6].mean():+.2f} oos ${allp[6:].mean():+.2f} pos {int((allp>0).sum())}/18')

def tick_factory(up_thr, tp, sl, maxhold, mode='mom'):
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k >= 2:
                    r1 = cl[k] / cl[k - 1] - 1
                    r2 = cl[k - 1] / cl[k - 2] - 1
                    if mode == 'mom' and r1 > up_thr and r2 > 0:
                        return 'buy'
                    if mode == 'rev' and r1 < -up_thr and r2 < 0:
                        return 'buy'
                return 'hold'
            c = cl[k]
            if c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            return 'hold'
        return decide
    return make

def twophase_factory(fast, slow, trend_n, switch_bar, tp, sl, trail, maxhold):
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        ef = ema(closes, fast); es = ema(closes, slow)
        et = ema(closes, trend_n)
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k < slow:
                    return 'hold'
                if k < switch_bar and cl[k] < et[k]:
                    return 'hold'
                if ef[k] > es[k] and ef[k - 1] <= es[k - 1]:
                    return 'buy'
                return 'hold'
            c = cl[k]
            if tp < 0.02 and c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if trail and peak_px >= entry_px * (1 + 0.002) and c <= peak_px * (1 - trail):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            return 'hold'
        return decide
    return make

def ema_veto_factory(fast, slow, tp, sl, trail, maxhold, trend_n, veto_dip):
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        ef = ema(closes, fast); es = ema(closes, slow)
        et = ema(closes, trend_n)
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k < slow:
                    return 'hold'
                if cl[k] < et[k] * (1 - veto_dip):
                    return 'hold'
                if ef[k] > es[k] and ef[k - 1] <= es[k - 1]:
                    return 'buy'
                return 'hold'
            c = cl[k]
            if c >= entry_px * (1 + tp):
                return 'sell'
            if c <= entry_px * (1 - sl):
                return 'sell'
            if trail and peak_px >= entry_px * (1 + tp / 2) and c <= peak_px * (1 - trail):
                return 'sell'
            if k - entry_bar >= maxhold:
                return 'sell'
            return 'hold'
        return decide
    return make

def ema_cd_factory(fast, slow, tp, sl, trail, maxhold, cooldown):
    def make(win):
        closes = np.array([b['c'] / 1e5 for b in win[1]])
        ef = ema(closes, fast); es = ema(closes, slow)
        state = {'last_exit': -1000}
        def decide(k, cl, holding, entry_px, peak_px, entry_bar):
            if not holding:
                if k - state['last_exit'] < cooldown:
                    return 'hold'
                if k >= slow and ef[k] > es[k] and ef[k - 1] <= es[k - 1]:
                    return 'buy'
                return 'hold'
            c = cl[k]
            if c >= entry_px * (1 + tp):
                state['last_exit'] = k
                return 'sell'
            if c <= entry_px * (1 - sl):
                state['last_exit'] = k
                return 'sell'
            if trail and peak_px >= entry_px * (1 + tp / 2) and c <= peak_px * (1 - trail):
                state['last_exit'] = k
                return 'sell'
            if k - entry_bar >= maxhold:
                state['last_exit'] = k
                return 'sell'
            return 'hold'
        return decide
    return make
