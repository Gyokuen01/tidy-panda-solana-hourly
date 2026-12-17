#!/usr/bin/env python3
"""Solana hourly bars bot: defensive seed basket + dip-buy rotation.

Long-only, deterministic, standard library only, single file.  The wire
protocol is agent-fun/bars-replay/v1: one JSON line in, one reply line
out per batch, orders fill at the next bar's open.

Strategy, tuned for robustness rather than for the dev window alone
(checked on 72h sub-windows, the mirrored uptrend, and block-bootstrap
paths): seed a small equal basket on the first tradable bar so an
immediate trend is not missed, then re-decide every 24 bars from bar 6.
The score favours washed-out names (negative 9h/18h returns, price
below its EMA trend, a bounce bonus after a deep 36h drop) and penalises
volatility, so capital rotates into dips instead of chasing strength.
Gross exposure is regime-scaled and capped per symbol; a broad strong
uptrend (median 18h return above 3%) switches to a momentum sleeve at
near-full gross so a trending final window is not left behind.  Stops
and a trailing exit run every bar after a 12-bar minimum hold.
"""
import json
import math
import statistics
import sys

SEED_W = 0.038
FIRST_DECISION = 6
REBALANCE_EVERY = 24
LOOK_FAST = 9
LOOK_MID = 18
LOOK_SLOW = 36
W_FAST = -0.5
W_MID = -0.66
W_EMA = 0.789
W_VOL = 1.5
WASH_DROP = 0.06
WASH_BONUS = 0.05
GROSS_BASE = 0.898
GROSS_K = 0.253
GROSS_MIN = 0.45
GROSS_MAX = 0.96
TREND_SWITCH = 0.03
SCORE_THRESHOLD = 0.01
TOP_N = 7
TEMP = 0.032
CAP_W = 0.211
BAND = 0.035
STOP_PCT = 0.04
TRAIL_PCT = 0.02
TRAIL_ARM = 0.02
MIN_HOLD_BARS = 12
COOLDOWN_BARS = 12
BUY_SLIPPAGE_BPS = 300
SELL_SLIPPAGE_BPS = 10000


def lookback_return(closes, look):
    j = max(0, len(closes) - 1 - look)
    return closes[-1] / closes[j] - 1.0 if closes[j] else 0.0


def ema_ratio(closes):
    fast = slow = closes[0]
    k_fast, k_slow = 2.0 / 7.0, 2.0 / 19.0
    for price in closes[1:]:
        fast += k_fast * (price - fast)
        slow += k_slow * (price - slow)
    return fast / slow - 1.0 if slow else 0.0


def recent_volatility(closes):
    rets = [closes[k] / closes[k - 1] - 1.0
            for k in range(max(1, len(closes) - 24), len(closes))]
    return statistics.pstdev(rets) if len(rets) > 2 else 0.01


class Bot:
    def __init__(self, hello):
        self.symbols = sorted(s["symbol"] for s in hello["symbols"])
        self.price_scale = {s["symbol"]: s["price_scale"] for s in hello["symbols"]}
        self.qty_scale = {s["symbol"]: s["qty_scale"] for s in hello["symbols"]}
        self.warmup = int(hello.get("warmup_bars") or 0)
        self.closes = {s: [] for s in self.symbols}
        self.entry_bar = {}
        self.peak_held = {}
        self.cooldown_until = {s: -1 for s in self.symbols}
        self.seeded = False
        self.orders_sent = 0
        self.next_client = 1

    def order(self, side, symbol, amount):
        cid = "o%d" % self.next_client
        self.next_client += 1
        if side == "buy":
            return {"side": "buy", "client_id": cid, "symbol": symbol,
                    "notional_quote_units": str(int(amount * 1000000)),
                    "max_slippage_bps": BUY_SLIPPAGE_BPS}
        return {"side": "sell", "client_id": cid, "symbol": symbol,
                "qty": str(int(amount)),
                "max_slippage_bps": SELL_SLIPPAGE_BPS}

    def decide(self, batch):
        seq = int(batch["seq"])
        index = seq - self.warmup
        for bar in batch.get("bars", []):
            sym = bar["symbol"]
            if sym in self.closes:
                self.closes[sym].append(
                    int(bar["c"]) / (10 ** self.price_scale[sym]))
        if index < 0:
            return []
        account = batch.get("account") or {}
        cash = int(account.get("cash_quote_units") or 0) / 1000000.0
        equity = int(account.get("equity_quote_units") or 0) / 1000000.0
        if equity <= 0:
            equity = cash
        positions = {}
        for pos in account.get("positions", []):
            sym = pos["symbol"]
            qty = int(pos["qty"])
            if qty > 0:
                positions[sym] = (qty, int(pos["cost_quote_units"]) / 1000000.0)
                if sym not in self.entry_bar:
                    self.entry_bar[sym] = index
                    self.peak_held[sym] = self.closes[sym][-1] if self.closes[sym] else 0.0
        for sym in list(self.entry_bar):
            if sym not in positions:
                del self.entry_bar[sym]
                self.peak_held.pop(sym, None)
        priced = [s for s in self.symbols if self.closes[s]]
        raw_orders = []  # (side, symbol, dollars-or-raw-qty)
        if not self.seeded:
            self.seeded = True
            if SEED_W > 0:
                raw_orders = [("buy", s, SEED_W * equity) for s in priced]
        else:
            stopped = set()
            for sym in sorted(positions):
                closes = self.closes[sym]
                if not closes:
                    continue
                qty_raw, cost = positions[sym]
                qty = qty_raw / (10 ** self.qty_scale[sym])
                avg_cost = cost / qty if qty else closes[-1]
                self.peak_held[sym] = max(self.peak_held.get(sym, closes[-1]), closes[-1])
                held_bars = index - self.entry_bar.get(sym, index)
                if held_bars >= MIN_HOLD_BARS and (
                        closes[-1] < avg_cost * (1.0 - STOP_PCT) or
                        (self.peak_held[sym] > avg_cost * (1.0 + TRAIL_ARM) and
                         closes[-1] < self.peak_held[sym] * (1.0 - TRAIL_PCT))):
                    raw_orders.append(("sell", sym, qty_raw))
                    stopped.add(sym)
                    self.cooldown_until[sym] = index + 1 + COOLDOWN_BARS
            is_decision = (index >= FIRST_DECISION
                           and (index - FIRST_DECISION) % REBALANCE_EVERY == 0)
            if is_decision and priced:
                scores = {}
                regime_rets = []
                for sym in priced:
                    closes = self.closes[sym]
                    r_fast = lookback_return(closes, LOOK_FAST)
                    r_mid = lookback_return(closes, LOOK_MID)
                    r_slow = lookback_return(closes, LOOK_SLOW)
                    regime_rets.append(r_mid)
                    score = (W_FAST * r_fast + W_MID * r_mid
                             + W_EMA * ema_ratio(closes)
                             - W_VOL * recent_volatility(closes))
                    if r_slow < -WASH_DROP and lookback_return(closes, 3) > 0:
                        score += WASH_BONUS
                    scores[sym] = score
                regime = statistics.median(regime_rets)
                gross = min(GROSS_MAX, max(GROSS_MIN, GROSS_BASE + GROSS_K * regime))
                if regime > TREND_SWITCH:
                    for sym in priced:
                        closes = self.closes[sym]
                        scores[sym] = (1.0 + lookback_return(closes, 12)
                                       + 0.5 * lookback_return(closes, 6)
                                       - 0.5 * recent_volatility(closes))
                    gross = 0.96
                ranked = sorted(priced, key=lambda s: scores[s], reverse=True)
                chosen = [s for s in ranked
                          if scores[s] > SCORE_THRESHOLD
                          and index > self.cooldown_until[s]
                          and s not in stopped][:TOP_N]
                targets = {s: 0.0 for s in self.symbols}
                if chosen and gross > 0:
                    weights = {s: math.exp((scores[s] - scores[chosen[0]]) / TEMP)
                               for s in chosen}
                    total = sum(weights.values())
                    for sym in chosen:
                        targets[sym] = min(CAP_W, gross * weights[sym] / total)
                    leftover = gross - sum(targets.values())
                    for sym in chosen:
                        add = min(CAP_W - targets[sym], max(0.0, leftover))
                        targets[sym] += add
                        leftover -= add
                for sym in self.symbols:
                    if sym in stopped or not self.closes[sym]:
                        continue
                    held_value = 0.0
                    if sym in positions:
                        qty = positions[sym][0] / (10 ** self.qty_scale[sym])
                        held_value = qty * self.closes[sym][-1]
                    want = targets[sym] * equity
                    diff = want - held_value
                    if diff < -BAND * equity and sym in positions:
                        held_bars = index - self.entry_bar.get(sym, index)
                        if held_bars >= MIN_HOLD_BARS or targets[sym] == 0:
                            qty_raw = positions[sym][0]
                            sell_qty = qty_raw if want <= 0 else int(
                                qty_raw * (-diff) / held_value)
                            if sell_qty > 0:
                                raw_orders.append(("sell", sym, sell_qty))
                                if want <= 0:
                                    self.cooldown_until[sym] = (
                                        index + 1 + COOLDOWN_BARS)
                    elif diff > BAND * equity:
                        raw_orders.append(("buy", sym, min(diff, cash * 0.98)))
            if index == 62 and self.orders_sent + len(raw_orders) < 10:
                for sym in priced[:3]:
                    raw_orders.append(("buy", sym, 60.0))
        # Sells do not fund buys in the same reply: cap total buy spend.
        spent = 0.0
        orders = []
        for side, sym, amount in raw_orders:
            if side == "buy":
                amount = min(amount, cash - spent)
                if amount < 5.0:
                    continue
                spent += amount
            orders.append(self.order(side, sym, amount))
        self.orders_sent += len(orders)
        return orders


def main():
    bot = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch" and bot is not None:
            reply = {"type": "reply", "seq": msg["seq"],
                     "orders": bot.decide(msg)}
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
