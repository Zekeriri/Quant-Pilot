# -*- coding: utf-8 -*-
"""
量化策略回测：在 001595 / 009860 的历史净值上检验几种常见择时/交易策略。
规则模拟真实 C 类基金交易：
- 指标类信号：T 日收盘出信号，最早 T+1 日收盘价成交（保守，不用盘中估算）。
- 节假日类信号：节假日日期可提前知道，在节前最后交易日收盘价卖出、节后首个交易日收盘价买回。
- 持有不足 7 自然日卖出收 1.50% 赎回费；满 7 自然日后卖出 0 手续费；买入 0 手续费。
输出对比：总收益、年化、最大回撤、交易次数。
"""
import json, re, ssl, sys, urllib.request
from datetime import datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

CODES = ["001595", "009860"]
HDR = {"User-Agent": "Mozilla/5.0", "Referer": "https://fund.eastmoney.com/"}
CTX = ssl.create_default_context()
INIT = 10000.0


def fetch_series(code):
    url = f"https://fund.eastmoney.com/pingzhongdata/{code}.js"
    req = urllib.request.Request(url, headers=HDR)
    txt = urllib.request.urlopen(req, timeout=30, context=CTX).read().decode("utf-8", "replace")
    data = json.loads(re.search(r"var Data_netWorthTrend\s*=\s*(\[.*?\]);", txt).group(1))
    series = sorted(
        (datetime.utcfromtimestamp(it["x"] / 1000 + 8 * 3600).date(), float(it["y"]))
        for it in data
    )
    return [(d, v) for d, v in series if d.weekday() < 5]


class Engine:
    """按目标仓位在每日收盘调仓；支持同日/次日执行。"""

    def __init__(self, series, start=None):
        self.series = series
        self.dates = [d for d, _ in series]
        if start:
            self.dates = [d for d in self.dates if d >= start]

    def run(self, target_at, same_day=False):
        """target_at: dict date -> target ratio in [0,1]，信号在该日收盘后发出。
        same_day=False 时在下一交易日收盘执行（指标信号）；True 时当日收盘执行（节假日）。"""
        series = self.series
        dates = [d for d, _ in series]
        navs = [v for _, v in series]
        start_i = next(i for i, d in enumerate(dates) if d >= self.dates[0])
        cash = INIT
        lots = []  # [buy_date, units, buy_nav]
        units = 0.0
        pending = None
        curve = []
        trades = 0
        fee_events = 0
        for i in range(start_i, len(series)):
            d, nav = dates[i], navs[i]
            # 若要求次日执行且上一日有信号
            if not same_day and pending is not None:
                ch, uh = [cash], [units]
                traded, fee_events = self._rebalance(pending, d, nav, lots, ch, uh, fee_events)
                cash, units = ch[0], uh[0]
                if traded:
                    trades += 1
                pending = None
            # 同日执行
            if same_day and d in target_at:
                t = target_at[d]
                if abs(t - units * nav / (cash + units * nav + 1e-9)) > 1e-6:
                    tgt_eq = (cash + units * nav) * t
                    cur = units * nav
                    if tgt_eq > cur + 1e-9:
                        bv = tgt_eq - cur
                        u = bv / nav
                        units += u
                        cash -= bv
                        lots.append([d, u, nav])
                        trades += 1
                    else:
                        cash, units, fee_events = self._sell(cur - tgt_eq, d, nav, lots, cash, units, fee_events)
                        trades += 1
            curve.append(cash + units * nav)
            if not same_day:
                pending = target_at.get(d, 0.0)

        final = curve[-1]
        peak = curve[0]
        max_dd = 0.0
        for v in curve:
            peak = max(peak, v)
            max_dd = min(max_dd, v / peak - 1)
        years = (dates[-1] - dates[start_i]).days / 365.25
        ret = final / INIT - 1
        return {
            "ret": ret * 100,
            "cagr": ((final / INIT) ** (1 / years) - 1) * 100 if years > 0 else 0,
            "max_dd": max_dd * 100,
            "trades": trades,
            "fee_events": fee_events,
            "years": years,
        }

    @staticmethod
    def _sell(value_to_sell, d, nav, lots, cash, units, fee_events):
        sell_units = min(units, value_to_sell / nav)
        remain = sell_units
        proceeds = 0.0
        for lot in lots:
            if remain <= 1e-12:
                break
            use = min(lot[1], remain)
            days_held = (d - lot[0]).days
            fee_rate = 0.0 if days_held >= 7 else 0.015
            if fee_rate > 0:
                fee_events += 1
            proceeds += use * nav * (1 - fee_rate)
            lot[1] -= use
            remain -= use
        lots[:] = [l for l in lots if l[1] > 1e-12]
        return cash + proceeds, units - sell_units, fee_events

    @staticmethod
    def _rebalance(target, d, nav, lots, cash_holder, units_holder, fee_events):
        cash, units = cash_holder[0], units_holder[0]
        eq = cash + units * nav
        want = eq * target
        cur = units * nav
        traded = False
        if want > cur + 1e-6 * max(eq, 1.0):
            bv = want - cur
            u = bv / nav
            units += u
            cash -= bv
            lots.append([d, u, nav])
            traded = True
        elif want < cur - 1e-6 * max(eq, 1.0):
            cash, units, fee_events = Engine._sell(cur - want, d, nav, lots, cash, units, fee_events)
            traded = True
        cash_holder[0], units_holder[0] = cash, units
        return traded, fee_events


def main():
    for code in CODES:
        series = fetch_series(code)
        dates = [d for d, _ in series]
        navs = [v for _, v in series]
        eng = Engine(series)
        print("=" * 74)
        print(f"{code}  {dates[0]} ~ {dates[-1]}  共 {len(series)} 个交易日")
        bh = eng.run({})  # 空目标=不交易，和起点一样？这里改为全仓持有
        # 用信号一直为 1.0 的方式算买入持有
        all_buy = {d: 1.0 for d in dates}
        bh = eng.run(all_buy)
        print(f"[买入持有] 总收益 {bh['ret']:+.1f}%  年化 {bh['cagr']:+.2f}%  最大回撤 {bh['max_dd']:.1f}%")

        # ---- 择时（次日执行）----
        def signal_to_target(fn):
            return {d: fn(i) for i, d in enumerate(dates)}

        print("\n-- 单均线（站上均线持有，跌破空仓；次日成交）--")
        for w in [10, 20, 30, 60, 120]:
            def fn(i, w=w):
                if i + 1 < w:
                    return 0.0
                ma = sum(navs[i + 1 - w:i + 1]) / w
                return 1.0 if navs[i] > ma else 0.0
            r = eng.run(signal_to_target(fn))
            print(f"MA{w:<3} 总收益 {r['ret']:+7.1f}%  年化 {r['cagr']:+6.2f}%  最大回撤 {r['max_dd']:6.1f}%  交易 {r['trades']:3d}  收赎回费 {r['fee_events']}")

        print("\n-- 双均线（金叉持有，死叉空仓；次日成交）--")
        for s, l in [(5, 20), (10, 30), (10, 60), (20, 60), (20, 120)]:
            def fn(i, s=s, l=l):
                if i + 1 < l:
                    return 0.0
                ms = sum(navs[i + 1 - s:i + 1]) / s
                ml = sum(navs[i + 1 - l:i + 1]) / l
                return 1.0 if ms > ml else 0.0
            r = eng.run(signal_to_target(fn))
            print(f"MA{s}/{l:<3} 总收益 {r['ret']:+7.1f}%  年化 {r['cagr']:+6.2f}%  最大回撤 {r['max_dd']:6.1f}%  交易 {r['trades']:3d}  收赎回费 {r['fee_events']}")

        print("\n-- 回调买入/反弹卖出（距 20 日高点回撤 dip% 买，创新高卖；次日成交）--")
        for dip in [2, 3, 5, 8]:
            st = {"held": False}
            tg = {}
            for i, d in enumerate(dates):
                look = navs[max(0, i - 20):i + 1]
                if not st["held"]:
                    if len(look) >= 5 and navs[i] <= max(look) * (1 - dip / 100):
                        st["held"] = True
                else:
                    if navs[i] >= max(look) - 1e-9:
                        st["held"] = False
                tg[d] = 1.0 if st["held"] else 0.0
            r = eng.run(tg)
            print(f"回调{dip}%买/新高卖 总收益 {r['ret']:+7.1f}%  年化 {r['cagr']:+6.2f}%  最大回撤 {r['max_dd']:6.1f}%  交易 {r['trades']:3d}  收赎回费 {r['fee_events']}")

        # ---- 节假日减仓（当日成交，节假日提前已知）----
        print("\n-- 节前最后一日减仓 f、节后首日买回（当日收盘成交，节假日提前已知）--")
        gaps = []
        for k in range(1, len(series)):
            p, n = series[k - 1][0], series[k][0]
            if (n - p).days > 3:
                gaps.append((p, n))

        def classify(p, n):
            m = p.month
            gd = (n - p).days
            if m == 12 or (m == 1 and gd <= 4):
                return "元旦"
            if m in (1, 2):
                return "春节"
            if m == 4:
                return "清明"
            if m == 5:
                return "劳动节"
            if m == 6:
                return "端午"
            if m == 9:
                return "中秋"
            if m == 10:
                return "国庆"
            return "其他"

        by_type = {}
        for p, n in gaps:
            by_type.setdefault(classify(p, n), []).append((p, n))

        for htype in ["元旦", "春节", "清明", "劳动节", "端午", "中秋", "国庆"]:
            evs = by_type.get(htype, [])
            if not evs:
                continue
            for frac in [0.5, 1.0]:
                tg = {d: 1.0 for d in dates}
                for p, n in evs:
                    tg[p] = 1.0 - frac
                    tg[n] = 1.0
                r = eng.run(tg, same_day=True)
                print(f"{htype:<4} 减仓{int(frac*100):>3}% ({len(evs):2d}次) 总收益 {r['ret']:+7.1f}%  年化 {r['cagr']:+6.2f}%  最大回撤 {r['max_dd']:6.1f}%  (买入持有 {bh['ret']:+7.1f}%)")

        # ---- 分半样本稳健性（节前减仓最肥的节假日）----
        if code == "001595":
            print("\n-- 分半样本检验：清明 + 中秋 + 春节 合并，减仓 50% --")
            evs = by_type.get("清明", []) + by_type.get("中秋", []) + by_type.get("春节", [])
            half = dates[len(dates) // 2]
            for label, lo, hi in [("前半段", dates[0], half), ("后半段", half, dates[-1])]:
                tg = {d: 1.0 for d in dates if lo <= d <= hi}
                for p, n in evs:
                    if lo <= p <= hi:
                        tg[p] = 0.5
                        tg[n] = 1.0
                sub = Engine(series, start=lo)
                r = sub.run(tg, same_day=True)
                bh_sub = sub.run({d: 1.0 for d in sub.dates}, same_day=True)
                print(f"{label}: 策略 {r['ret']:+.1f}%  vs 持有 {bh_sub['ret']:+.1f}%")


if __name__ == "__main__":
    main()
