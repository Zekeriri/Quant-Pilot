# Quant Pilot

面向策略研究、参数回测、风险指标与行情可视化的量化交易工作台。当前版本提供**自选基金每日看板**（按平台分组，含现金余额、交易批次与 7 天赎回倒计时）。

站点地址：https://zekeriri.github.io/Quant-Pilot/

## 功能

- **按平台分组**：蚂蚁财富、腾讯理财通各自独立展示，同一只基金在两个平台持有可分别记录份额和成本
- **现金余额**：每个平台可记录余额宝/理财通余额，自动计算总资产（基金市值 + 现金）与占比
- **交易流水与 7 天倒计时**：每笔买入单独记一笔，按先进先出追踪持有天数、当前赎回费率和免赎回费日期
- **可免费赎回份额**：每只基金自动汇总已满免费持有期的批次份额（约合市值）及未满期份额的最近免费日期
- **投资提醒**：配置每月提醒日，并按「目标投资比例」给出每平台建议投入金额
- 自选基金列表：最新单位净值、日涨跌幅、近 60 日走势、赎回费率分档与销售服务费
- 每日自动更新：GitHub Actions 每个工作日北京时间 21:30 拉取一次天天基金公开净值，写入 `data/funds-data.json` 并提交部署

## 交易记录（data/trades.json）

每笔买入/卖出记一条：

```json
{
  "trades": [
    { "id": "t1", "date": "2026-12-17", "time": "14:30", "platform": "ant", "code": "007531", "type": "buy", "amount": 1000 },
    { "id": "t2", "date": "2026-12-17", "time": "14:30", "platform": "tencent", "code": "009860", "type": "buy", "shares": 1000 }
  ]
}
```

- `date`：交易申请日（`YYYY-MM-DD`）；`time`：下单时间（可省略）
  - 15:00 前提交 → 按当日净值生效（T 日）
  - 15:00 后提交 → 顺延到下一交易日
  - 周末提交 → 顺延到周一（暂未考虑法定节假日）
- `platform`：`ant`（蚂蚁财富）或 `tencent`（腾讯理财通）
- `type`：`buy` 买入 / `sell` 卖出（卖出按先进先出消耗最早的买入批次）
- `amount`（金额，元）与 `shares`（份额）填一个即可；只填金额且当晚净值未公布时用最新净值估算份额，标记为待确认
- `sample`：`true` 表示演示数据，换成真实数据后删掉或设 `false`

> 持有天数按「生效日」到「今天」的自然日差计算；页面显示的免费日期 = 生效日 + 免费档位天数（C 类通常 7 天，004253 为 30 天全额免费）。实际以基金公司确认规则为准。

## 自选与余额配置（data/watchlist.json）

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
        { "code": "004253", "shareClass": "C" }
      ]
    }
  ]
}
```

- `code`：6 位基金代码（必填）
- `shareClass`：份额类别（如 `C`），页面显示 C 类标签及销售服务费率；不填则按基金名称末尾是否带 `C` 自动判断
- `cash.label` / `cash.balance`：平台现金名称和余额
- `targetInvestPct`：目标投资比例（%）。建议投入 = 总资产 × 目标比例 − 当前基金市值，向下取整到 100
- `sample`：`true` 时页面顶部显示「演示样例」提示；换成真实数据后设为 `false` 或删掉
- `shares` / `cost` / `buyDate`：仅在完全没有交易流水时作为手工兜底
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
- 费率：天天基金费率页 `fundf10.eastmoney.com/jjfl_<code>.html`
