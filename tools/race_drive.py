"""Protocol driver: run the real TS bot (node main.ts) over 240-bar windows
and score its RACE mode with the exact fill math + engine decision checks.
Forces race mode by sending first_close_ms = the real race value.
Compares against the Python backtest (int-EMA + working trailing)."""
import json, subprocess, sys
from race_grid import WINDOWS
from sim import START, BPS, FEE, SLIP
from exact_sim import Pool, value_of

BOT = '/home/hatch/workspace/makefun/btc-race-4h-20261129-1500/repo/main.ts'
MIN_NOTIONAL = 100_000_000
RACE_FIRST_CLOSE_MS = 1796051760000

def buy_fill_full(notional, open_px, pool):
    spend = (notional * (BPS - FEE)) // BPS
    num, den, after = pool.buy(spend)
    price = (open_px * (BPS + SLIP) * num) // (BPS * den)
    qty = (spend * 10**13) // (price * 10**6)
    return qty, price, notional - spend, after

def sell_fill_full(qty, open_px, pool):
    value = (qty * open_px * 10**6) // 10**13
    num, den, after = pool.sell(value)
    slipped = (open_px * (BPS - SLIP) * den) // (BPS * num)
    price = slipped if slipped >= 1 else 1
    gross = (qty * price * 10**6) // 10**13
    proceeds = (gross * (BPS - FEE)) // BPS
    return proceeds, price, gross - proceeds, after

def run_window(win):
    name, bars = win
    n = len(bars)
    proc = subprocess.Popen(['node', BOT], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, bufsize=1)
    def send(obj):
        proc.stdin.write(json.dumps(obj) + '\n')
        proc.stdin.flush()
    def recv():
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError('bot closed stdout (stderr: %s)' % proc.stderr.read()[:500])
        return json.loads(line)

    hello = {
        'type': 'hello', 'protocol': 'agent-fun/bars-replay/v1', 'seed': '1',
        'symbols': [{'symbol': 'CBBTC', 'mint': 'cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij',
                     'price_scale': 5, 'qty_scale': 8}],
        'capital': {'quote': 'USDC', 'quote_scale': 6, 'quote_units': '1000000000'},
        'bar_interval': '1m', 'first_close_ms': RACE_FIRST_CLOSE_MS,
        'caps': {'max_open_positions': 1, 'max_orders_per_bar': 16,
                 'max_weight_bps': 10000, 'shorts': False, 'leverage': False},
        'fees': {'fee_bps': 4, 'slippage_bps': 2, 'min_notional_quote_units': '100000000'},
        'latency_bars': 1,
    }
    send(hello)
    cash = START; qty = 0; peak = START; max_dd = 0.0; trades = 0
    rejected = 0; orders_sent = 0
    pending = []  # (order, decided_bar_ms) validated at decision time
    try:
        for k in range(n):
            # 1) resolve pending at bar k's open (shared pool)
            fills = []
            if pending:
                pool = Pool.of(bars[k]['o_depth'])
                for (o, decided_ms) in pending:
                    if o['side'] == 'buy':
                        q, price, fee, pool = buy_fill_full(int(o['notional_quote_units']), bars[k]['o'], pool)
                        qty += q; cash -= int(o['notional_quote_units']); trades += 1
                        fills.append({'client_id': o['client_id'], 'symbol': 'CBBTC', 'side': 'buy',
                                      'status': 'filled', 'reason': None, 'decided_bar': decided_ms,
                                      'fill_bar': bars[k]['t'], 'price': str(price), 'qty': str(q),
                                      'notional_quote_units': str(o['notional_quote_units']),
                                      'fee_quote_units': str(fee)})
                    else:
                        proc_amt, price, fee, pool = sell_fill_full(int(o['qty']), bars[k]['o'], pool)
                        cash += proc_amt; qty -= int(o['qty']); trades += 1
                        fills.append({'client_id': o['client_id'], 'symbol': 'CBBTC', 'side': 'sell',
                                      'status': 'filled', 'reason': None, 'decided_bar': decided_ms,
                                      'fill_bar': bars[k]['t'], 'price': str(price), 'qty': str(o['qty']),
                                      'notional_quote_units': str(proc_amt),
                                      'fee_quote_units': str(fee)})
                pending = []
            # 2) equity / DD at this bar's close
            eq = cash + value_of(qty, bars[k]['c'])
            peak = max(peak, eq)
            max_dd = max(max_dd, (peak - eq) / peak if peak else 0)
            # 3) send batch
            bar = bars[k]
            batch = {'type': 'batch', 'seq': k, 't': bar['t'],
                     'bars': [{'symbol': 'CBBTC', 't': bar['t'], 'o': str(bar['o']), 'h': str(bar['h']),
                               'l': str(bar['l']), 'c': str(bar['c']), 'v': None,
                               'o_depth': [str(bar['o_depth'])], 'c_depth': [str(bar['c_depth'])]}],
                     'fills': fills,
                     'account': {'cash_quote_units': str(cash),
                                 'positions': [{'symbol': 'CBBTC', 'qty': str(qty),
                                                'cost_quote_units': '0'}] if qty > 0 else [],
                                 'equity_quote_units': str(eq)}}
            send(batch)
            # 4) read reply; validate orders (decision checks) at bar k
            reply = recv()
            assert reply.get('type') == 'reply' and reply.get('seq') == k, reply
            orders = reply.get('orders', [])
            orders_sent += len(orders)
            is_last = (k == n - 1)
            close_k = bars[k]['c']
            equity_k = eq
            held_value = value_of(qty, close_k)
            buys = 0; sold = 0
            for o in orders:
                if is_last:
                    rejected += 1
                    continue
                if o['side'] == 'buy':
                    amount = int(o['notional_quote_units'])
                    cash_left = cash - buys
                    if amount == 0 or amount < MIN_NOTIONAL or amount > cash_left or \
                       (held_value + buys + amount) * 10000 > 10000 * equity_k:
                        rejected += 1
                    else:
                        buys += amount
                        pending.append((o, bar['t']))
                else:
                    amount = int(o['qty'])
                    available = qty - sold
                    if amount == 0 or amount > available or \
                       (amount != available and value_of(amount, close_k) < MIN_NOTIONAL):
                        rejected += 1
                    else:
                        sold += amount
                        pending.append((o, bar['t']))
        # flatten at last close
        if qty > 0:
            pool = Pool.of(bars[-1]['c_depth'])
            proc_amt, price, fee, pool = sell_fill_full(qty, bars[-1]['c'], pool)
            cash += proc_amt; qty = 0
            eq = cash; peak = max(peak, eq)
            max_dd = max(max_dd, (peak - eq) / peak if peak else 0)
        send({'type': 'done', 'seq': n, 'reason': 'end_of_data',
              'account': {'cash_quote_units': str(cash), 'positions': [],
                          'equity_quote_units': str(cash)}})
        proc.stdin.close()
        proc.wait(timeout=10)
    except Exception:
        proc.kill()
        raise
    return (cash - START) / 1e6, trades, max_dd, orders_sent, rejected

if __name__ == '__main__':
    import numpy as np
    pnls, trs, dds = [], [], []
    for win in WINDOWS:
        p, t, d, sent, rej = run_window(win)
        pnls.append(p); trs.append(t); dds.append(d)
        print(f'{win[0]}: PnL ${p:+.2f} trades {t} dd {d:.3f} orders {sent} rejected {rej}', flush=True)
    pnls = np.array(pnls); trs = np.array(trs); dds = np.array(dds)
    print(f'TS-BOT race: mean ${pnls.mean():+.2f} dev ${pnls[:6].mean():+.2f} oos ${pnls[6:].mean():+.2f} '
          f'pos {int((pnls > 0).sum())}/18 min ${pnls.min():+.2f} max ${pnls.max():+.2f} '
          f'trMed {int(np.median(trs))} trMin {int(trs.min())} guard {int(((trs >= 20) & (dds <= 0.25)).sum())}/18 '
          f'maxDD {dds.max():.3f}')
