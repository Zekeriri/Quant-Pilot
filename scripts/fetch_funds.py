# -*- coding: utf-8 -*-
"""每日拉取自选基金的公开净值数据，写入 data/funds-data.json。

数据来源：天天基金公开接口（东方财富）
- 历史净值：https://api.fund.eastmoney.com/f10/lsjz
- 基金名称：https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx
- 费率（赎回费分档/销售服务费）：https://fundf10.eastmoney.com/jjfl_<code>.html

持仓来源：data/trades.json 的交易流水（先进先出，逐笔追踪 7 天赎回费倒计时）；
若某只基金没有交易流水，则回退到 data/watchlist.json 的 shares/cost 手工字段。
只依赖 Python 标准库，便于在 GitHub Actions 中直接运行。
"""
import json
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WATCHLIST = ROOT / "data" / "watchlist.json"
TRADES = ROOT / "data" / "trades.json"
OUTPUT = ROOT / "data" / "funds-data.json"
HISTORY_DAYS = 60
CN_TZ = timezone(timedelta(hours=8))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://fundf10.eastmoney.com/",
}

SSL_CTX = ssl.create_default_context()


def http_get(url, retries=3, timeout=20):
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
                raw = resp.read()
                return raw.decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"请求失败: {url} -> {last_err}")


def fetch_fund_name(code):
    url = (
        "https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx"
        f"?m=1&key={urllib.parse.quote(code)}"
    )
    try:
        data = json.loads(http_get(url))
        for item in data.get("Datas") or []:
            if item.get("CODE") == code and str(item.get("CATEGORY")) == "700":
                return item.get("NAME") or ""
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 获取基金名称失败 {code}: {exc}", file=sys.stderr)
    return ""


def fetch_history(code, page_size=HISTORY_DAYS):
    url = (
        "https://api.fund.eastmoney.com/f10/lsjz"
        f"?fundCode={urllib.parse.quote(code)}&pageIndex=1&pageSize={page_size}"
    )
    data = json.loads(http_get(url))
    rows = ((data.get("Data") or {}).get("LSJZList")) or []
    history = []
    for row in rows:
        nav = row.get("DWJZ")
        if not nav:
            continue
        history.append(
            {
                "date": row.get("FSRQ"),
                "nav": float(nav),
                "accNav": float(row["LJJZ"]) if row.get("LJJZ") else None,
                "changePct": float(row["JZZZL"]) if row.get("JZZZL") not in (None, "") else None,
            }
        )
    return history


def parse_optional_number(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_period(period):
    """解析赎回费率表里的『适用期限』文本，返回 (minDays, maxDays) 闭区间，maxDays=None 表示不封顶。"""
    lo, hi = 0, None
    for part in re.split(r"[，,]", period):
        part = part.strip()
        m = re.search(r"小于等于(\d+)天", part)
        if m:
            hi = int(m.group(1))
            continue
        m = re.search(r"小于(\d+)天", part)
        if m:
            hi = int(m.group(1)) - 1
            continue
        m = re.search(r"大于等于(\d+)天", part)
        if m:
            lo = int(m.group(1))
            continue
        m = re.search(r"大于(\d+)天", part)
        if m:
            lo = int(m.group(1)) + 1
            continue
    return lo, hi


def fetch_fee_info(code):
    """从天天基金费率页抓取：赎回费率分档 + 销售服务费率(每年)。"""
    url = f"https://fundf10.eastmoney.com/jjfl_{code}.html"
    html = http_get(url)

    sales_rate = None
    m = re.search(r"销售服务费率</td>\s*<td[^>]*>([\d.]+)%", html)
    if m:
        try:
            sales_rate = float(m.group(1))
        except ValueError:
            sales_rate = None

    rules = []
    anchor = html.find('name="shfl"')
    if anchor >= 0:
        body_m = re.search(r"<tbody>(.*?)</tbody>", html[anchor : anchor + 3000], re.S)
        if body_m:
            rows = re.findall(
                r"<tr[^>]*>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*</tr>",
                body_m.group(1),
                re.S,
            )
            for period_html, rate_html in rows:
                period = re.sub(r"<[^>]+>", "", period_html).strip()
                rate_txt = re.sub(r"<[^>]+>", "", rate_html).replace("%", "").strip()
                try:
                    rate = float(rate_txt)
                except ValueError:
                    continue
                lo, hi = parse_period(period)
                rules.append({"period": period, "rate": rate, "minDays": lo, "maxDays": hi})
    return {"rules": rules, "salesServiceRate": sales_rate}


def rate_for_days(rules, days):
    for r in rules:
        if days >= r["minDays"] and (r["maxDays"] is None or days <= r["maxDays"]):
            return r
    return None


def evaluate_redeem(rules, effective_date, today):
    """按生效日与今天计算持有天数、当前赎回费率、降档/免费倒计时。"""
    if not rules or not effective_date:
        return None
    try:
        buy = datetime.strptime(effective_date, "%Y-%m-%d").date()
    except ValueError:
        return None
    days = (today - buy).days
    free_at = None
    for r in rules:
        if r["rate"] == 0:
            free_at = r["minDays"] if free_at is None else min(free_at, r["minDays"])
    if days < 0:
        # 15:00 后下单顺延到下一交易日：还没到生效日，但免费日期可以直接算出来
        return {
            "buyDate": effective_date,
            "holdDays": days,
            "feeNow": None,
            "freeAtDays": free_at,
            "freeInDays": (free_at - days) if free_at is not None else None,
            "freeDate": (buy + timedelta(days=free_at)).isoformat() if free_at is not None else None,
            "nextTier": None,
        }
    current = rate_for_days(rules, days)
    next_tier = None
    if current and free_at is not None and days < free_at:
        candidates = [
            r for r in rules if r["minDays"] > days and r["minDays"] <= free_at and r["rate"] < current["rate"]
        ]
        if candidates:
            nt = min(candidates, key=lambda r: r["minDays"])
            next_tier = {
                "days": nt["minDays"],
                "rate": nt["rate"],
                "inDays": nt["minDays"] - days,
                "date": (buy + timedelta(days=nt["minDays"])).isoformat(),
            }
    free_date = (buy + timedelta(days=free_at)).isoformat() if free_at is not None else None
    return {
        "buyDate": effective_date,
        "holdDays": days,
        "feeNow": current["rate"] if current else None,
        "freeAtDays": free_at,
        "freeInDays": (free_at - days) if free_at is not None and days < free_at else 0,
        "freeDate": free_date,
        "nextTier": next_tier,
    }


# ---------- 交易日（简化：按工作日，未考虑法定节假日） ----------

def next_weekday(d):
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def effective_trade_date(date_str, time_str=None):
    """申请日 + 下单时间 → 生效交易日：>15:00 顺延到下一交易日，周末顺延到周一。"""
    d = datetime.strptime(str(date_str), "%Y-%m-%d").date()
    if time_str:
        try:
            parts = [int(p) for p in str(time_str).split(":")]
            minutes = parts[0] * 60 + (parts[1] if len(parts) > 1 else 0)
            if minutes > 15 * 60:
                d += timedelta(days=1)
        except (ValueError, IndexError):
            pass
    return next_weekday(d)


def next_trading_day(d):
    return next_weekday(d + timedelta(days=1))


def get_base(code, cache, share_class_hint=None):
    """拉取并缓存单只基金的净值/费率基础信息（只读公开接口）。"""
    if code in cache:
        return cache[code]
    try:
        history = fetch_history(code)
    except Exception as exc:  # noqa: BLE001
        print(f"[error] 拉取 {code} 历史净值失败: {exc}", file=sys.stderr)
        return None
    if not history:
        print(f"[warn] {code} 没有净值数据", file=sys.stderr)
        return None
    name = fetch_fund_name(code) or code
    latest = history[0]
    prev = history[1] if len(history) > 1 else None
    change_pct = latest.get("changePct")
    if change_pct is None and prev and prev["nav"]:
        change_pct = round((latest["nav"] / prev["nav"] - 1) * 100, 2)
    try:
        fee_info = fetch_fee_info(code)
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 获取 {code} 费率失败: {exc}", file=sys.stderr)
        fee_info = {"rules": [], "salesServiceRate": None}
    share_class = str(share_class_hint or "").strip().upper() or ("C" if name.endswith("C") else "")
    cache[code] = {
        "code": code,
        "name": name,
        "shareClass": share_class or None,
        "nav": latest["nav"],
        "accNav": latest.get("accNav"),
        "navDate": latest["date"],
        "changePct": change_pct,
        "history": list(reversed(history)),
        "redeemRules": fee_info["rules"],
        "salesServiceRate": fee_info.get("salesServiceRate"),
    }
    rule_txt = " / ".join(f"{r['period']} {r['rate']}%" for r in fee_info["rules"]) or "未获取"
    print(
        f"[ok] {code} {name} [{share_class or '-'}类] {latest['date']} nav={latest['nav']} "
        f"change={change_pct} fee={rule_txt} sales={fee_info.get('salesServiceRate')}%/年"
    )
    return cache[code]


def process_platform_trades(platform_id, platform_name, trades, cache, today):
    """按平台处理交易流水：先进先出逐笔追踪买入批次及其赎回费状态。"""
    grouped = {}
    for idx, t in enumerate(trades):
        code = str(t.get("code", "")).strip()
        if not (code.isdigit() and len(code) == 6):
            print(f"[warn] 跳过非法交易代码: {code!r}", file=sys.stderr)
            continue
        grouped.setdefault(code, []).append((idx, t))

    fund_positions = {}
    all_lots = []
    for code, items in grouped.items():
        base = get_base(code, cache)
        if not base:
            continue
        items = sorted(items, key=lambda x: (effective_trade_date(x[1].get("date"), x[1].get("time")), x[0]))
        open_lots = []
        for _, t in items:
            ttype = str(t.get("type") or "buy").lower()
            if ttype not in ("buy", "sell"):
                print(f"[warn] 跳过未知交易类型: {t.get('type')!r}", file=sys.stderr)
                continue
            try:
                eff = effective_trade_date(t.get("date"), t.get("time"))
            except Exception:  # noqa: BLE001
                print(f"[warn] 交易日期非法: {t.get('date')!r}", file=sys.stderr)
                continue
            nav_row = next((h for h in base["history"] if h["date"] == eff.isoformat()), None)
            nav = nav_row["nav"] if nav_row else None
            amount = parse_optional_number(t.get("amount"))
            shares = parse_optional_number(t.get("shares"))

            if ttype == "buy":
                nav_pending = False
                if shares is None and amount is not None:
                    if nav:
                        shares = round(amount / nav, 2)
                    else:
                        shares = round(amount / base["nav"], 2)
                        nav_pending = True
                if nav is None:
                    nav_pending = True
                    nav = base["nav"]
                if amount is None and shares is not None:
                    amount = round(shares * nav, 2)
                if shares is None or shares <= 0:
                    continue
                open_lots.append(
                    {
                        "type": "buy",
                        "tradeId": t.get("id"),
                        "tradeDate": str(t.get("date")),
                        "tradeTime": t.get("time"),
                        "effectiveDate": eff.isoformat(),
                        "confirmDate": next_trading_day(eff).isoformat(),
                        "amount": amount,
                        "nav": nav,
                        "navPending": nav_pending,
                        "shares": shares,
                        "remainingShares": shares,
                        "remainingAmount": amount,
                        "sample": bool(t.get("sample")),
                        "note": t.get("note") or "",
                    }
                )
            else:  # sell: 先进先出消耗最早买入的批次
                sell_shares = shares
                if sell_shares is None and amount is not None:
                    sell_shares = round(amount / (nav or base["nav"]), 2)
                if not sell_shares:
                    continue
                remain = sell_shares
                for lot in open_lots:
                    if remain <= 0:
                        break
                    lot_sh = lot["remainingShares"] or 0
                    if lot_sh <= 0:
                        continue
                    used = min(lot_sh, remain)
                    if lot["remainingAmount"] is not None and lot_sh > 0:
                        lot["remainingAmount"] = round(lot["remainingAmount"] * (lot_sh - used) / lot_sh, 2)
                    lot["remainingShares"] = round(lot_sh - used, 2)
                    remain -= used
                if remain > 0.001:
                    print(f"[warn] {code} 卖出份额超过持仓 {remain} 份未匹配", file=sys.stderr)

        lots = []
        for lot in open_lots:
            rem_sh = lot.get("remainingShares") or 0
            if rem_sh <= 0.001:
                continue
            redeem = evaluate_redeem(base.get("redeemRules") or [], lot["effectiveDate"], today)
            lot_out = {
                "platform": platform_id,
                "platformName": platform_name,
                "code": code,
                "name": base["name"],
                "shareClass": base.get("shareClass"),
                "tradeId": lot["tradeId"],
                "tradeDate": lot["tradeDate"],
                "tradeTime": lot["tradeTime"],
                "effectiveDate": lot["effectiveDate"],
                "confirmDate": lot["confirmDate"],
                "amount": lot["remainingAmount"],
                "shares": rem_sh,
                "nav": lot["nav"],
                "navPending": lot["navPending"],
                "sample": lot["sample"],
                "note": lot["note"],
                "redeem": redeem,
            }
            lots.append(lot_out)

        total_shares = sum(l["shares"] for l in lots)
        total_amount = sum(l["amount"] or 0 for l in lots)
        fund_positions[code] = {
            "shares": round(total_shares, 2),
            "costValue": round(total_amount, 2),
            "lots": lots,
        }
        all_lots.extend(lots)
    return fund_positions, all_lots


def build_fund(entry, platform, cache, override, today, sample_flag):
    code = str(entry.get("code", "")).strip()
    if not (code.isdigit() and len(code) == 6):
        print(f"[warn] 跳过非法基金代码: {code!r}", file=sys.stderr)
        return None
    base = get_base(code, cache, entry.get("shareClass"))
    if not base:
        return None

    if override:
        shares = override["shares"]
        cost_value = override["costValue"]
        lots = override["lots"]
        redeem = None
    else:
        shares = parse_optional_number(entry.get("shares"))
        cost = parse_optional_number(entry.get("cost"))
        cost_value = round(shares * cost, 2) if shares is not None and cost is not None else None
        lots = []
        redeem = evaluate_redeem(base.get("redeemRules") or [], entry.get("buyDate"), today)

    market_value = round(shares * base["nav"], 2) if shares is not None else None
    profit = round(market_value - cost_value, 2) if market_value is not None and cost_value is not None else None
    cost = round(cost_value / shares, 4) if shares and cost_value is not None else None
    profit_pct = round((base["nav"] / cost - 1) * 100, 2) if cost else None

    # 当前可免费赎回份额：按先进先出，逐笔批次里赎回到 0 费的份额之和
    free_shares = None
    locked_shares = None
    locked_free_date = None
    if override:
        free_shares = round(sum(l["shares"] for l in lots if (l.get("redeem") or {}).get("feeNow") == 0), 2)
        locked_shares = round(shares - free_shares, 2)
        locked_dates = sorted(
            l["redeem"].get("freeDate")
            for l in lots
            if (l.get("redeem") or {}).get("feeNow") not in (None, 0) and (l.get("redeem") or {}).get("freeDate")
        )
        locked_free_date = locked_dates[0] if locked_dates else None
    elif redeem is not None and shares is not None:
        if redeem.get("feeNow") == 0:
            free_shares = shares
        else:
            free_shares = 0.0
        locked_shares = round(shares - free_shares, 2)
        locked_free_date = redeem.get("freeDate") if locked_shares > 0 else None

    free_value = round(free_shares * base["nav"], 2) if free_shares is not None else None

    fund = dict(base)
    fund.update(
        {
            "shares": shares,
            "cost": cost,
            "marketValue": market_value,
            "costValue": cost_value,
            "profit": profit,
            "profitPct": profit_pct,
            "redeem": redeem,
            "lots": lots,
            "freeShares": free_shares,
            "lockedShares": locked_shares,
            "lockedFreeDate": locked_free_date,
            "freeValue": free_value,
            "positionSource": "trades" if override else "watchlist",
            "sample": bool(sample_flag or any(l.get("sample") for l in lots)),
        }
    )
    return fund


def build_platform(platform, cache, platform_trades, today):
    platform_id = platform.get("id") or platform.get("name") or "default"
    platform_name = platform.get("name") or "默认平台"
    overrides, all_lots = process_platform_trades(platform_id, platform_name, platform_trades, cache, today)

    entries = list(platform.get("funds") or [])
    entry_codes = {str(e.get("code", "")).strip() for e in entries}
    # 交易流水里有、但自选列表里没写的基金也自动补上
    for code in overrides:
        if code not in entry_codes:
            entries.append({"code": code})

    funds = []
    for entry in entries:
        code = str(entry.get("code", "")).strip()
        fund = build_fund(entry, platform, cache, overrides.get(code), today, platform.get("sample"))
        if fund:
            funds.append(fund)

    total_value = sum(f["marketValue"] for f in funds if f["marketValue"] is not None)
    total_cost = sum(f["costValue"] for f in funds if f["costValue"] is not None)
    has_positions = any(f["marketValue"] is not None for f in funds)
    total_profit = round(total_value - total_cost, 2) if has_positions and total_cost else None
    profit_pct = round(total_profit / total_cost * 100, 2) if total_profit is not None and total_cost else None

    cash_cfg = platform.get("cash") or {}
    cash_balance = parse_optional_number(cash_cfg.get("balance"))
    cash_label = cash_cfg.get("label") or "现金"
    cash_note = cash_cfg.get("note") or ""

    # 在途资金：已确认成交但尚未到账的卖出/赎回款、转换差额退回等
    pending_items = []
    for item in cash_cfg.get("pending") or []:
        amt = parse_optional_number(item.get("amount"))
        if amt is None:
            continue
        pending_items.append(
            {
                "label": item.get("label") or "",
                "amount": round(amt, 2),
                "arriveDate": item.get("arriveDate") or "",
                "to": item.get("to") or cash_label,
            }
        )
    pending_total = round(sum(i["amount"] for i in pending_items), 2)

    fund_value = round(total_value, 2) if has_positions else 0.0
    available_cash = cash_balance or 0.0
    total_assets = round(fund_value + available_cash + pending_total, 2)

    target_pct = parse_optional_number(platform.get("targetInvestPct"))
    suggested_invest = None
    if target_pct is not None and cash_balance is not None:
        target_value = total_assets * target_pct / 100
        gap = target_value - fund_value
        if gap > 0:
            gap = min(gap, cash_balance)
            suggested_invest = int(gap // 100) * 100

    return {
        "id": platform_id,
        "name": platform_name,
        "sample": bool(platform.get("sample")),
        "cash": {
            "label": cash_label,
            "balance": round(cash_balance, 2) if cash_balance is not None else None,
            "pending": pending_items,
            "pendingTotal": pending_total,
            "note": cash_note,
        },
        "totalPending": pending_total,
        "totalAssets": total_assets,
        "targetInvestPct": target_pct,
        "suggestedInvest": suggested_invest,
        "funds": funds,
        "totalValue": round(total_value, 2) if has_positions else None,
        "totalCost": round(total_cost, 2) if total_cost else None,
        "totalProfit": total_profit,
        "profitPct": profit_pct,
    }, all_lots


def main():
    config = json.loads(WATCHLIST.read_text(encoding="utf-8"))
    trades_cfg = {"trades": []}
    if TRADES.exists():
        try:
            trades_cfg = json.loads(TRADES.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"[error] 读取 trades.json 失败: {exc}", file=sys.stderr)

    trades = trades_cfg.get("trades") or []
    trades_by_platform = {}
    for t in trades:
        pid = t.get("platform") or "default"
        trades_by_platform.setdefault(pid, []).append(t)

    platform_defs = list(config.get("platforms") or [])
    if not platform_defs:
        platform_defs = [{"id": "default", "name": "自选基金", "funds": config.get("funds") or []}]
    # 若交易流水里出现了 watchlist 没有的平台，也补一个
    known_ids = {p.get("id") for p in platform_defs}
    for pid in trades_by_platform:
        if pid not in known_ids:
            platform_defs.append({"id": pid, "name": pid, "funds": []})

    today = datetime.now(CN_TZ).date()
    cache = {}
    platforms = []
    all_lots = []
    for p in platform_defs:
        built, lots = build_platform(p, cache, trades_by_platform.get(p.get("id"), []), today)
        platforms.append(built)
        all_lots.extend(lots)

    # 倒计时排序：未满 7 天的按免费日期升序在前，已可免费赎回的在后
    def lot_sort_key(l):
        r = l.get("redeem") or {}
        free_in = r.get("freeInDays")
        return (0 if free_in not in (None, 0) else 1, free_in if free_in is not None else 999, l.get("effectiveDate") or "")

    all_lots.sort(key=lot_sort_key)

    all_values = [p["totalValue"] for p in platforms if p["totalValue"] is not None]
    all_profits = [p["totalProfit"] for p in platforms if p["totalProfit"] is not None]
    all_costs = [p["totalCost"] for p in platforms if p["totalCost"] is not None]
    all_cash = [p["cash"]["balance"] for p in platforms if p["cash"]["balance"] is not None]
    all_pending = [p.get("totalPending") or 0 for p in platforms]
    total_value = round(sum(all_values), 2) if all_values else None
    total_profit = round(sum(all_profits), 2) if all_profits else None
    total_cost = round(sum(all_costs), 2) if all_costs else None
    total_cash = round(sum(all_cash), 2) if all_cash else None
    total_pending = round(sum(all_pending), 2)
    total_assets = round((total_value or 0) + (total_cash or 0) + total_pending, 2)

    output = {
        "updatedAt": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "today": today.isoformat(),
        "source": "天天基金公开净值数据",
        "reminder": config.get("reminder"),
        "platforms": platforms,
        "lots": all_lots,
        "totals": {
            "totalValue": total_value,
            "totalCash": total_cash,
            "totalPending": total_pending,
            "totalAssets": total_assets,
            "totalCost": total_cost,
            "totalProfit": total_profit,
            "profitPct": round(total_profit / total_cost * 100, 2) if total_profit is not None and total_cost else None,
        },
    }
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {OUTPUT.relative_to(ROOT)}，共 {len(platforms)} 个平台，{len(cache)} 只基金，{len(all_lots)} 笔持仓批次")


if __name__ == "__main__":
    main()
