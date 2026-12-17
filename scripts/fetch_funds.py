# -*- coding: utf-8 -*-
"""每日拉取自选基金的公开净值数据，写入 data/funds-data.json。

数据来源：天天基金公开接口（东方财富）
- 历史净值：https://api.fund.eastmoney.com/f10/lsjz
- 基金搜索/名称：https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx
只依赖 Python 标准库，便于在 GitHub Actions 中直接运行。
"""
import json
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


def main():
    config = json.loads(WATCHLIST.read_text(encoding="utf-8"))
    entries = config.get("funds") or []

    funds = []
    for entry in entries:
        code = str(entry.get("code", "")).strip()
        if not (code.isdigit() and len(code) == 6):
            print(f"[warn] 跳过非法基金代码: {code!r}", file=sys.stderr)
            continue
        try:
            history = fetch_history(code)
        except Exception as exc:  # noqa: BLE001
            print(f"[error] 拉取 {code} 历史净值失败: {exc}", file=sys.stderr)
            continue
        if not history:
            print(f"[warn] {code} 没有净值数据", file=sys.stderr)
            continue

        latest = history[0]
        prev = history[1] if len(history) > 1 else None
        change_pct = latest.get("changePct")
        if change_pct is None and prev and prev["nav"]:
            change_pct = round((latest["nav"] / prev["nav"] - 1) * 100, 2)

        name = entry.get("name") or fetch_fund_name(code) or code
        shares = parse_optional_number(entry.get("shares"))
        cost = parse_optional_number(entry.get("cost"))
        market_value = round(shares * latest["nav"], 2) if shares is not None else None
        profit = round((latest["nav"] - cost) * shares, 2) if shares is not None and cost is not None else None
        profit_pct = round((latest["nav"] / cost - 1) * 100, 2) if cost else None

        funds.append(
            {
                "code": code,
                "name": name,
                "shares": shares,
                "cost": cost,
                "nav": latest["nav"],
                "accNav": latest.get("accNav"),
                "navDate": latest["date"],
                "changePct": change_pct,
                "marketValue": market_value,
                "profit": profit,
                "profitPct": profit_pct,
                "history": list(reversed(history)),
            }
        )
        print(f"[ok] {code} {name} {latest['date']} nav={latest['nav']} change={change_pct}")

    tz = timezone(timedelta(hours=8))
    output = {
        "updatedAt": datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S"),
        "source": "天天基金公开净值数据",
        "funds": funds,
    }
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {OUTPUT.relative_to(ROOT)}，共 {len(funds)} 只基金")


if __name__ == "__main__":
    main()
