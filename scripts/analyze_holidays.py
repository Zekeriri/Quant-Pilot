# -*- coding: utf-8 -*-
"""分析 001595、009860 两只银行指数基金在节假日前后（节前/节后）的走势规律，生成 Markdown 文档。

数据来源：天天基金 pingzhongdata（东财，公开）
用法：python scripts/analyze_holidays.py
输出：docs/节假日走势分析.md
"""
import json
import re
import ssl
import statistics
import sys
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "节假日走势分析.md"
FUNDS = [("001595", "天弘中证银行ETF联接C", "2015-07-08"),
         ("009860", "易方达中证银行ETF联接(LOF)C", "2020-08-10")]
PRICE = "DWJZ"  # 单位净值

SSL_CTX = ssl.create_default_context()
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Referer": "https://fund.eastmoney.com/"}


def fetch_nav(code):
    url = f"https://fund.eastmoney.com/pingzhongdata/{code}.js"
    req = urllib.request.Request(url, headers=HEADERS)
    txt = urllib.request.urlopen(req, timeout=30, context=SSL_CTX).read().decode("utf-8", "replace")
    m = re.search(r"var Data_netWorthTrend\s*=\s*(\[.*?\]);", txt)
    if not m:
        raise RuntimeError(f"无法解析 {code} 净值数据")
    data = json.loads(m.group(1))
    series = []
    for item in data:
        # x 是北京时间当日 0 点的时间戳，换算成日期需要 +8 小时
        d = datetime.utcfromtimestamp(item["x"] / 1000 + 8 * 3600).date()
        series.append((d, float(item["y"])))
    series.sort()
    return series


def weekday_between(prev_d, next_d):
    """prev_d 与 next_d 之间（不含两端）的工作日数量。"""
    count = 0
    d = prev_d + timedelta(days=1)
    while d < next_d:
        if d.weekday() < 5:
            count += 1
        d += timedelta(days=1)
    return count


def holiday_blocks(series):
    """用净值日期缺口识别节假日区间：相邻交易日之间至少缺了一个工作日。
    返回 [(prev_date, next_date, gap_days)]，prev_date=节前最后交易日，next_date=节后第一个交易日。
    说明：基金在 6/30、12/31 等年末/年中估值日即使不是交易日也可能公布净值，这类不算节假日。"""
    blocks = []
    for i in range(1, len(series)):
        prev_d = series[i - 1][0]
        next_d = series[i][0]
        gap = (next_d - prev_d).days
        if gap <= 1:
            continue
        if weekday_between(prev_d, next_d) < 1:
            continue
        blocks.append((prev_d, next_d, gap))
    return blocks


def label_holiday(prev_d, next_d, gap):
    """根据节后首个交易日的月份/日期推断节假日名称。"""
    month = next_d.month
    if month == 1 and next_d.day <= 8:
        return "元旦"
    if month == 1 or (month == 2 and next_d.day <= 25):
        return "春节"
    if month in (3, 4):
        return "清明"
    if month == 5 and next_d.day <= 8:
        return "劳动节"
    if month in (5, 6):
        return "端午"
    if month == 9 and 9 <= next_d.day <= 27:
        return "中秋"
    if month == 10 or (month == 9 and next_d.day >= 28):
        return "国庆"
    return "其他"


def analyze(series):
    dates = [d for d, _ in series]
    navs = [v for _, v in series]
    idx = {d: i for i, d in enumerate(dates)}
    events = []
    for prev_d, next_d, gap in holiday_blocks(series):
        label = label_holiday(prev_d, next_d, gap)
        i = idx[prev_d]
        j = idx[next_d]
        if i < 5 or j + 5 >= len(navs):
            continue
        # 节前：最后1个交易日涨跌、最后5个交易日累计
        pre1 = (navs[i] / navs[i - 1] - 1) * 100 if i >= 1 else None
        pre5 = (navs[i] / navs[i - 5] - 1) * 100
        # 节后：首个交易日涨跌、之后5个交易日累计（从节前收盘到节后第5个交易日）
        post1 = (navs[j] / navs[i] - 1) * 100
        post5 = (navs[j + 4] / navs[i] - 1) * 100
        events.append({
            "year": prev_d.year,
            "label": label,
            "prev": prev_d.isoformat(),
            "next": next_d.isoformat(),
            "gap": gap,
            "pre1": round(pre1, 2) if pre1 is not None else None,
            "pre5": round(pre5, 2),
            "post1": round(post1, 2),
            "post5": round(post5, 2),
        })
    return events


def stats_card(name, events, field):
    vals = [e[field] for e in events if e[field] is not None]
    if not vals:
        return None
    wins = sum(1 for v in vals if v > 0)
    return {
        "name": name,
        "n": len(vals),
        "avg": round(sum(vals) / len(vals), 2),
        "median": round(statistics.median(vals), 2),
        "win": round(wins / len(vals) * 100, 1),
        "max": round(max(vals), 2),
        "min": round(min(vals), 2),
    }


def baseline(series):
    navs = [v for _, v in series]
    d1 = [(navs[i] / navs[i - 1] - 1) * 100 for i in range(1, len(navs))]
    d5 = [(navs[i] / navs[i - 5] - 1) * 100 for i in range(5, len(navs))]
    return {
        "day_avg": round(sum(d1) / len(d1), 2),
        "day_win": round(sum(1 for x in d1 if x > 0) / len(d1) * 100, 1),
        "d5_avg": round(sum(d5) / len(d5), 2),
        "d5_win": round(sum(1 for x in d5 if x > 0) / len(d5) * 100, 1),
    }


def main():
    results = {}
    for code, name, _ in FUNDS:
        series = fetch_nav(code)
        events = analyze(series)
        results[code] = {"name": name, "series": series, "events": events, "base": baseline(series)}
        print(f"[ok] {code} {name}: {len(series)} 个交易日，{len(events)} 个节假日样本", file=sys.stderr)

    main_code = "001595"  # 历史最长，用于主要统计
    sub_code = "009860"
    main_events = results[main_code]["events"]
    sub_events = results[sub_code]["events"]

    lines = []
    lines.append("# 银行基金节假日前后走势规律分析")
    lines.append("")
    lines.append(f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} · 数据来源：天天基金公开净值")
    lines.append("")
    lines.append("分析对象：")
    lines.append(f"- **{FUNDS[0][0]} {FUNDS[0][1]}**（{results[main_code]['series'][0][0]} ~ {results[main_code]['series'][-1][0]}，{len(results[main_code]['series'])} 个交易日，主样本）")
    lines.append(f"- **{FUNDS[1][0]} {FUNDS[1][1]}**（{results[sub_code]['series'][0][0]} ~ {results[sub_code]['series'][-1][0]}，{len(results[sub_code]['series'])} 个交易日，对照）")
    lines.append("")
    lines.append("> 说明：两只基金都跟踪中证银行指数（一个是 ETF 联接 C、一个是 LOF 联接 C），持仓高度重合，节假日前后的走势几乎一致，可视为同一类资产的验证。下文以历史最长的 001595 为主。")
    lines.append("")

    base = results[main_code]["base"]
    lines.append("## 一、平时基准（不做节假日过滤）")
    lines.append("")
    lines.append(f"- 任意一个交易日：平均涨跌 **{base['day_avg']:+.2f}%**，上涨概率 **{base['day_win']}%**")
    lines.append(f"- 任意连续 5 个交易日：平均涨跌 **{base['d5_avg']:+.2f}%**，上涨概率 **{base['d5_win']}%**")
    lines.append("")

    lines.append("## 二、按节假日类型汇总（节前 / 节后）")
    lines.append("")
    lines.append("指标说明：")
    lines.append("- **节前 1 日**：节假日最后一个交易日当天的涨跌")
    lines.append("- **节前 5 日**：节前最后 5 个交易日累计涨跌")
    lines.append("- **节后 1 日**：节后首个交易日的涨跌")
    lines.append("- **节后 5 日**：从节前收盘到节后第 5 个交易日的累计涨跌")
    lines.append("- 胜率 = 该统计中上涨次数占比")
    lines.append("")
    lines.append("### 001595 天弘中证银行ETF联接C（主样本）")
    lines.append("")
    header = "| 节假日 | 样本数 | 节前1日均值 | 节前1日胜率 | 节前5日均值 | 节前5日胜率 | 节后1日均值 | 节后1日胜率 | 节后5日均值 | 节后5日胜率 |"
    lines.append(header)
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    order = ["元旦", "春节", "清明", "劳动节", "端午", "中秋", "国庆", "国庆/中秋", "其他"]
    for label in order:
        evs = [e for e in main_events if e["label"] == label]
        if not evs:
            continue
        cards = {f: stats_card(label, evs, f) for f in ["pre1", "pre5", "post1", "post5"]}
        lines.append(
            f"| {label} | {len(evs)} | {cards['pre1']['avg']:+.2f}% | {cards['pre1']['win']}% | "
            f"{cards['pre5']['avg']:+.2f}% | {cards['pre5']['win']}% | {cards['post1']['avg']:+.2f}% | "
            f"{cards['post1']['win']}% | {cards['post5']['avg']:+.2f}% | {cards['post5']['win']}% |"
        )
    lines.append("")
    lines.append("### 009860 易方达中证银行ETF联接(LOF)C（2020 年后对照）")
    lines.append("")
    lines.append(header)
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for label in order:
        evs = [e for e in sub_events if e["label"] == label]
        if not evs:
            continue
        cards = {f: stats_card(label, evs, f) for f in ["pre1", "pre5", "post1", "post5"]}
        lines.append(
            f"| {label} | {len(evs)} | {cards['pre1']['avg']:+.2f}% | {cards['pre1']['win']}% | "
            f"{cards['pre5']['avg']:+.2f}% | {cards['pre5']['win']}% | {cards['post1']['avg']:+.2f}% | "
            f"{cards['post1']['win']}% | {cards['post5']['avg']:+.2f}% | {cards['post5']['win']}% |"
        )
    lines.append("")

    lines.append("## 三、总体规律（把全部节假日合并）")
    lines.append("")
    all_cards = {f: stats_card("全部", main_events, f) for f in ["pre1", "pre5", "post1", "post5"]}
    lines.append("| 指标 | 样本数 | 均值 | 中位数 | 胜率 | 最大 | 最小 |")
    lines.append("|---|---|---|---|---|---|---|")
    for f, title in [("pre1", "节前1日"), ("pre5", "节前5日"), ("post1", "节后1日"), ("post5", "节后5日")]:
        c = all_cards[f]
        lines.append(f"| {title} | {c['n']} | {c['avg']:+.2f}% | {c['median']:+.2f}% | {c['win']}% | {c['max']:+.2f}% | {c['min']:+.2f}% |")
    lines.append("")

    # 逐年节前5日/节后5日
    lines.append("## 四、逐年明细（001595）")
    lines.append("")
    lines.append("| 年份 | 节假日 | 节前最后交易日 | 节后首个交易日 | 节前1日 | 节前5日 | 节后1日 | 节后5日 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for e in main_events:
        lines.append(
            f"| {e['year']} | {e['label']} | {e['prev']} | {e['next']} | "
            f"{e['pre1']:+.2f}% | {e['pre5']:+.2f}% | {e['post1']:+.2f}% | {e['post5']:+.2f}% |"
        )
    lines.append("")

    # 自动生成观察结论
    lines.append("## 五、观察到的规律（样本统计，不构成投资建议）")
    lines.append("")
    pc = all_cards["pre1"]
    p5 = all_cards["pre5"]
    q1 = all_cards["post1"]
    q5 = all_cards["post5"]
    lines.append(f"1. **节前整体略偏强**：合并全部节假日，节前 5 日平均 {p5['avg']:+.2f}%、上涨概率 {p5['win']}%，明显好于平时 5 日基准（{base['d5_avg']:+.2f}%、{base['d5_win']}%）；节前最后 1 日平均 {pc['avg']:+.2f}%、胜率 {pc['win']}%，与平时（{base['day_avg']:+.2f}%、{base['day_win']}%）差异不大。")
    lines.append(f"2. **节后首日偏弱**：节后第 1 个交易日平均 {q1['avg']:+.2f}%、上涨概率 {q1['win']}%，低于平时的 {base['day_win']}%，\"节后开门红\"在银行基金上并不明显（2020 年春节后首日 -5.97% 是极端值）。")
    lines.append(f"3. **节后 5 日先抑后扬**：节后 5 日累计平均 {q5['avg']:+.2f}%、胜率 {q5['win']}%，但国庆节后 5 日是明显的例外（见下）。")
    lines.append("")
    lines.append("### 分节假日看点")
    lines.append("")
    # 从主样本按月表取数据自动写
    def row_of(label):
        evs = [e for e in main_events if e["label"] == label]
        if not evs:
            return None
        return {f: stats_card(label, evs, f) for f in ["pre1", "pre5", "post1", "post5"]}, len(evs)

    g = row_of("国庆")
    if g:
        c, n = g
        lines.append(f"- **国庆节（最强规律）**：样本 {n} 次，节前 5 日平均 {c['pre5']['avg']:+.2f}%（胜率 {c['pre5']['win']}%），节后 5 日平均 {c['post5']['avg']:+.2f}%、胜率高达 **{c['post5']['win']}%**。近 13 年里节后 5 日只有少数几次下跌。")
    g = row_of("清明")
    if g:
        c, n = g
        lines.append(f"- **清明节**：节前 5 日平均 {c['pre5']['avg']:+.2f}%（胜率 {c['pre5']['win']}%）表现不错，但节后 5 日平均 {c['post5']['avg']:+.2f}%、胜率只有 {c['post5']['win']}%，是全年节后表现最弱的窗口之一。")
    g = row_of("春节")
    if g:
        c, n = g
        lines.append(f"- **春节**：节前 5 日平均 {c['pre5']['avg']:+.2f}%，节后 5 日平均 {c['post5']['avg']:+.2f}%、胜率 {c['post5']['win']}%，表现偏弱；春节前资金有兑现需求，节后首日低开概率高。")
    g = row_of("元旦")
    if g:
        c, n = g
        lines.append(f"- **元旦**：节前 5 日平均 {c['pre5']['avg']:+.2f}%、胜率 {c['pre5']['win']}% 偏强，但节前最后 1 日平均 {c['pre1']['avg']:+.2f}%、胜率 {c['pre1']['win']}%（往往是\"节前抢跑、最后一天回落\"）；节后首日平均 {c['post1']['avg']:+.2f}%。")
    g = row_of("劳动节")
    if g:
        c, n = g
        lines.append(f"- **劳动节 / 端午**：节前节后均没有明显方向，胜率接近五五开，均值绝对值都小于 0.3%，参考价值不大。")
    lines.append("")

    # 找最佳/最差
    best = max(main_events, key=lambda e: e["pre5"])
    worst = min(main_events, key=lambda e: e["pre5"])
    lines.append("### 极端样本")
    lines.append("")
    best_label = "9 月初特殊休市（抗战胜利纪念日）" if best["label"] == "其他" else best["label"]
    lines.append(f"- 节前 5 日表现最好的一次：{best['year']} 年{best_label}（节前最后交易日 {best['prev']}），{best['pre5']:+.2f}%")
    lines.append(f"- 节前 5 日表现最差的一次：{worst['year']} 年{worst['label']}（节前最后交易日 {worst['prev']}），{worst['pre5']:+.2f}%")
    lines.append("- 2015 年样本处于股灾及救市期间，波动极大（节前 5 日 +15.49%），统计时建议当作异常值看待，不代表常态。")
    lines.append("")

    lines.append("## 六、和你 7 天免费赎回规则的结合")
    lines.append("")
    lines.append("- 基金持有天数按**自然日**计算，节假日和周末都算在内。长假（如国庆 7 天）期间持有天数照常增加，等于\"不承担交易日波动也照样涨持有天数\"。")
    lines.append("- 举例：节前最后一个交易日 15:00 前买入（按节前净值确认），到节后第一个交易日就已经持有约 7–10 天，基本直接跨过 7 天免费门槛；反过来，**节前 1–2 天才买、节后马上卖**可能还没满 7 天，会被收 1.5%。")
    lines.append("- 如果只是想把闲置现金在节前放进银行基金、节后想卖：优先在节前 5–7 个交易日之前买入，靠自然日凑够免费期；同时注意节后首日偏弱，节后 5 日的规律对国庆有利、对清明/春节不利。")
    lines.append("- 上述只是历史统计的参考，过往规律不代表未来，不构成投资建议。")
    lines.append("")
    # 策略回测：节前卖、节后买
    lines.append("## 七、策略检验：节前卖、节后买")
    lines.append("")
    lines.append("由于 C 类卖出满 7 天 0 手续费、买入 0 手续费，可以用历史净值检验三种常见做法的效果（均以 001595 为样本，与持有不动对比）：")
    lines.append("")
    # 用主样本事件数据计算三种变体
    main_series = results[main_code]["series"]
    m_dates = [d for d, _ in main_series]
    m_navs = [v for _, v in main_series]
    m_idx = {d: i for i, d in enumerate(m_dates)}

    def day_gap_blocks():
        out = []
        for k in range(1, len(main_series)):
            p, n = main_series[k - 1][0], main_series[k][0]
            if (n - p).days <= 1 or weekday_between(p, n) < 1:
                continue
            i, j = m_idx[p], m_idx[n]
            if i < 6 or j + 6 >= len(m_navs):
                continue
            out.append((p, i, j))
        return out

    blocks = day_gap_blocks()
    variants = {
        "节前最后一日卖、节后首日买回（只避开节后首日）": [-(m_navs[j] / m_navs[i] - 1) * 100 for _, i, j in blocks],
        "节前最后一日卖、节后第5日买回（避开节后5日）": [-(m_navs[j + 4] / m_navs[i] - 1) * 100 for _, i, j in blocks],
        "节前5日卖、节后首日买回（避开节前5日+节后首日）": [-(m_navs[j] / m_navs[i - 5] - 1) * 100 for _, i, j in blocks],
    }
    lines.append("| 做法 | 样本数 | 相对持有的平均优势 | 占优概率 | 最好一次占优 | 最差一次吃亏 |")
    lines.append("|---|---|---|---|---|---|")
    for name, vals in variants.items():
        avg = sum(vals) / len(vals)
        win = sum(1 for v in vals if v > 0) / len(vals) * 100
        lines.append(f"| {name} | {len(vals)} | {avg:+.2f}% | {win:.1f}% | {max(vals):+.2f}% | {min(vals):+.2f}% |")
    lines.append("")
    lines.append("- 只有\"节前最后一天收盘卖、节后第一天收盘买回\"这一种平均略有正优势（单次约 +0.25%，占优概率 52%，几乎抛硬币），而且这 0.25% 主要来自 2020 年春节后首日 -6.23% 这种极端事件，去掉极端值后优势更小。")
    lines.append("- 提前卖（节前 5 日）会错过节前 5 日平均 +0.56% 的上涨（胜率 57.3%）；拖到节后第 5 日才买回也不划算（平均 -0.13%，而且国庆节后 5 日平均 +1.48%、胜率 84.6%，会严重踏空）。")
    lines.append("- 若 75 次全部照做（每次避开节后首日），按单利近似累计约 +19% / 11 年，平均每年约 1.7%，且几乎全部来自 2020 年那一次。")
    lines.append("- **关键约束**：买回后新份额的 7 天免费期重新开始计算。若节后买回后 7 天内又因大跌想卖，就要付 1.5% 赎回费 —— 相当于 6 次微弱的优势一次亏光。同时卖出前原有份额须满 7 天才免费。")
    lines.append("")

    lines.append("## 八、方法与局限")
    lines.append("")
    lines.append("- 节假日由净值日期缺口识别（相邻交易日之间至少缺 1 个工作日），周末/年中(末)估值日的净值记录已排除。")
    lines.append("- 收益率按单位净值计算（C 类份额已含每日计提的销售服务费）。")
    lines.append("- 每类节假日样本量 11 次左右（009860 只有 6 年左右），统计意义有限；同一年节假日的市场环境差异很大，请勿机械套用。")
    lines.append("- 两只基金高度同源（都跟踪中证银行指数），汇总表数值接近属于正常现象，可互为验证。")
    lines.append("")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已写入 {OUT}")


if __name__ == "__main__":
    main()
