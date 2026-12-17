# Quant Pilot

面向策略研究、参数回测、风险指标与行情可视化的量化交易工作台。当前版本提供**自选基金每日看板**（按平台分组，含现金余额与投资提醒）。

站点地址：https://zekeriri.github.io/Quant-Pilot/

## 功能

- **按平台分组**：蚂蚁财富、腾讯理财通各自独立展示，同一只基金在两个平台持有可分别记录份额和成本
- **现金余额**：每个平台可记录余额宝/理财通余额，自动计算总资产（基金市值 + 现金）与占比
- **投资提醒**：配置每月提醒日，并按「目标投资比例」给出每平台建议投入金额
- 自选基金列表：最新单位净值、日涨跌幅、近 60 日走势
- 每日自动更新：GitHub Actions 每个工作日北京时间 21:30 拉取一次天天基金公开净值，写入 `data/funds-data.json` 并提交部署

## 如何维护

编辑 `data/watchlist.json`：

```json
{
  "reminder": { "day": 15, "text": "每月 15 日检查一次：看余额，按建议投入转入基金。" },
  "platforms": [
    {
      "id": "ant",
      "name": "蚂蚁财富",
      "sample": false,
      "cash": { "label": "余额宝", "balance": 5000 },
      "targetInvestPct": 80,
      "funds": [
        { "code": "004253", "shares": 3000, "cost": 2.75 }
      ]
    }
  ]
}
```

- `code`：6 位基金代码（必填）
- `shares`：持有份额，不填或 `null` 则只做自选展示
- `cost`：持仓成本单价（单位净值），不填则不显示盈亏
- `buyDate`：最近一次买入日期（`YYYY-MM-DD`），用于计算持有天数和赎回费。脚本会自动抓取该基金赎回费率分档，页面显示当前费率及免赎回费倒计时（按先进先出规则）；不填则只展示费率规则
- `shareClass`：份额类别（如 `C`），页面显示 C 类标签及销售服务费率；不填则按基金名称末尾是否带 `C` 自动判断
- `cash.label` / `cash.balance`：平台现金名称和余额
- `targetInvestPct`：目标投资比例（%）。建议投入 = 总资产 × 目标比例 − 当前基金市值，向下取整到 100
- `sample`：`true` 时页面顶部显示「演示样例」提示；换成真实数据后设为 `false` 或删掉
- `reminder`：每月提醒日和提醒文案

> 以上计算仅为示例，不构成投资建议。

## 本地运行

```bash
python scripts/fetch_funds.py
npx serve .
```

## 数据来源

- 历史净值：天天基金公开接口 `api.fund.eastmoney.com/f10/lsjz`
- 基金名称：天天基金搜索接口 `fundsuggest.eastmoney.com`
