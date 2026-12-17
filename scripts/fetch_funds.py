# -*- coding: utf-8 -*-
"""每日拉取自选基金的公开净值数据，写入 data/funds-data.json。

数据来源：天天基金公开接口（东方财富）
- 历史净值：https://api.fund.eastmoney.com/f10/lsjz
- 基金搜索/名称：https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx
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
OUTPUT = ROOT / "data" / "funds-data.json"
HISTORY_DAYS = 60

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
    """从天天基金费率页抓取：赎回费率分档 + 销售服务费率(每年)。

    C 类基金典型特征：无申购费、按日计提销售服务费、持有满 7 天免赎回费（以各基金实际公告为准）。
    """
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


def evaluate_redeem(rules, buy_date):
    """根据最近一次买入日期和赎回费率分档，判断当前赎回费与免赎回费倒计时。"""
    if not rules or not buy_date:
        return None
    try:
        buy = datetime.strptime(buy_date, "%Y-%m-%d").date()
    except ValueError:
        return None
    tz = timezone(timedelta(hours=8))
    days = (datetime.now(tz).date() - buy).days
    if days < 0:
        return None
    current = None
    for r in rules:
        if days >= r["minDays"] and (r["maxDays"] is None or days <= r["maxDays"]):
            current = r
            break
    free_at = None
    for r in rules:
        if r["rate"] == 0:
            free_at = r["minDays"] if free_at is None else min(free_at, r["minDays"])
    next_tier = None
    if current and free_at is not None and days < free_at:
        candidates = [
            r for r in rules if r["minDays"] > days and r["minDays"] <= free_at and r["rate"] < current["rate"]
        ]
        if candidates:
            nt = min(candidates, key=lambda r: r["minDays"])
            next_tier = {"days": nt["minDays"], "rate": nt["rate"], "inDays": nt["minDays"] - days}
    return {
        "buyDate": buy_date,
        "holdDays": days,
        "feeNow": current["rate"] if current else None,
        "freeAtDays": free_at,
        "freeInDays": (free_at - days) if free_at is not None and days < free_at else 0,
        "nextTier": next_tier,
    }


def build_fund(entry, cache):
    """根据配置条目和缓存的公开净值，构建单只基金（含持仓计算）。"""
    code = str(entry.get("code", "")).strip()
    if not (code.isdigit() and len(code) == 6):
        print(f"[warn] 跳过非法基金代码: {code!r}", file=sys.stderr)
        return None

    if code not in cache:
        try:
            history = fetch_history(code)
        except Exception as exc:  # noqa: BLE001
            print(f"[error] 拉取 {code} 历史净值失败: {exc}", file=sys.stderr)
            return None
        if not history:
            print(f"[warn] {code} 没有净值数据", file=sys.stderr)
            return None
        name = entry.get("name") or fetch_fund_name(code) or code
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
        redeem_rules = fee_info["rules"]
        share_class = str(entry.get("shareClass") or "").strip().upper() or ("C" if name.endswith("C") else "")
        cache[code] = {
            "code": code,
            "name": name,
            "shareClass": share_class or None,
            "nav": latest["nav"],
            "accNav": latest.get("accNav"),
            "navDate": latest["date"],
            "changePct": change_pct,
            "history": list(reversed(history)),
            "redeemRules": redeem_rules,
            "salesServiceRate": fee_info.get("salesServiceRate"),
        }
        rule_txt = " / ".join(f"{r['period']} {r['rate']}%" for r in redeem_rules) or "未获取"
        sales_txt = fee_info.get("salesServiceRate")
        print(
            f"[ok] {code} {name} [{share_class or '-'}类] {latest['date']} nav={latest['nav']} "
            f"change={change_pct} fee={rule_txt} sales={sales_txt}%/年"
        )

    base = cache[code]
    shares = parse_optional_number(entry.get("shares"))
    cost = parse_optional_number(entry.get("cost"))
    market_value = round(shares * base["nav"], 2) if shares is not None else None
    cost_value = round(shares * cost, 2) if shares is not None and cost is not None else None
    profit = round(market_value - cost_value, 2) if market_value is not None and cost_value is not None else None
    profit_pct = round((base["nav"] / cost - 1) * 100, 2) if cost else None

    redeem_holding = evaluate_redeem(base.get("redeemRules") or [], entry.get("buyDate"))

    fund = dict(base)
    fund.update(
        {
            "shares": shares,
            "cost": cost,
            "marketValue": market_value,
            "costValue": cost_value,
            "profit": profit,
            "profitPct": profit_pct,
            "redeem": redeem_holding,
        }
    )
    return fund


def build_platform(platform, cache):
    funds = []
    for entry in platform.get("funds") or []:
        fund = build_fund(entry, cache)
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
    fund_value = round(total_value, 2) if has_positions else 0.0
    total_assets = round(fund_value + (cash_balance or 0.0), 2)

    target_pct = parse_optional_number(platform.get("targetInvestPct"))
    suggested_invest = None
    if target_pct is not None and cash_balance is not None:
        target_value = total_assets * target_pct / 100
        gap = target_value - fund_value
        if gap > 0:
            gap = min(gap, cash_balance)
            suggested_invest = int(gap // 100) * 100

    return {
        "id": platform.get("id") or platform.get("name") or "default",
        "name": platform.get("name") or "默认平台",
        "sample": bool(platform.get("sample")),
        "cash": {"label": cash_label, "balance": round(cash_balance, 2) if cash_balance is not None else None},
        "totalAssets": total_assets,
        "targetInvestPct": target_pct,
        "suggestedInvest": suggested_invest,
        "funds": funds,
        "totalValue": round(total_value, 2) if has_positions else None,
        "totalCost": round(total_cost, 2) if total_cost else None,
        "totalProfit": total_profit,
        "profitPct": profit_pct,
    }


def main():
    config = json.loads(WATCHLIST.read_text(encoding="utf-8"))

    platform_defs = config.get("platforms")
    if not platform_defs:
        platform_defs = [{"id": "default", "name": "自选基金", "funds": config.get("funds") or []}]

    cache = {}
    platforms = [build_platform(p, cache) for p in platform_defs]

    all_values = [p["totalValue"] for p in platforms if p["totalValue"] is not None]
    all_profits = [p["totalProfit"] for p in platforms if p["totalProfit"] is not None]
    all_costs = [p["totalCost"] for p in platforms if p["totalCost"] is not None]
    all_cash = [p["cash"]["balance"] for p in platforms if p["cash"]["balance"] is not None]
    total_value = round(sum(all_values), 2) if all_values else None
    total_profit = round(sum(all_profits), 2) if all_profits else None
    total_cost = round(sum(all_costs), 2) if all_costs else None
    total_cash = round(sum(all_cash), 2) if all_cash else None
    total_assets = round((total_value or 0) + (total_cash or 0), 2)

    tz = timezone(timedelta(hours=8))
    output = {
        "updatedAt": datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S"),
        "source": "天天基金公开净值数据",
        "reminder": config.get("reminder"),
        "platforms": platforms,
        "totals": {
            "totalValue": total_value,
            "totalCash": total_cash,
            "totalAssets": total_assets,
            "totalCost": total_cost,
            "totalProfit": total_profit,
            "profitPct": round(total_profit / total_cost * 100, 2) if total_profit is not None and total_cost else None,
        },
    }
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {OUTPUT.relative_to(ROOT)}，共 {len(platforms)} 个平台，{len(cache)} 只基金")


if __name__ == "__main__":
    main()
