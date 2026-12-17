# Quant Pilot

面向策略研究、参数回测、风险指标与行情可视化的量化交易工作台。当前版本提供**自选基金每日看板**（按平台分组）。

站点地址：https://zekeriri.github.io/Quant-Pilot/

## 功能

- **按平台分组**：蚂蚁财富、腾讯理财通各自独立展示，同一只基金在两个平台持有可分别记录份额和成本
- 自选基金列表：最新单位净值、日涨跌幅、近 60 日走势
- 持仓汇总：每平台小计 + 全局总计（市值、盈亏、盈亏率）
- 每日自动更新：GitHub Actions 每个工作日北京时间 21:30 拉取一次天天基金公开净值，写入 `data/funds-data.json` 并提交部署

## 如何维护自选

编辑 `data/watchlist.json`：

```json
{
  "platforms": [
    {
      "id": "ant",
      "name": "蚂蚁财富",
      "sample": false,
      "funds": [
        { "code": "004253", "shares": 3000, "cost": 2.75 }
      ]
    },
    {
      "id": "tencent",
      "name": "腾讯理财通",
      "sample": false,
      "funds": [
        { "code": "007531", "shares": 5000, "cost": 1.55 },
        { "code": "009860", "shares": null, "cost": null }
      ]
    }
  ]
}
```

- `code`：6 位基金代码（必填）
- `shares`：持有份额，不填或 `null` 则只做自选展示
- `cost`：持仓成本单价（单位净值），不填则不显示盈亏
- `name`：可选，不填会自动从接口获取基金名称
- `sample`：`true` 时页面顶部显示「演示样例」提示；换成真实数据后设为 `false` 或删掉

提交后，下一次定时任务或手动触发 `每日更新基金净值` 工作流即可生效。

## 本地运行

```bash
python scripts/fetch_funds.py
npx serve .
```

## 数据来源

- 历史净值：天天基金公开接口 `api.fund.eastmoney.com/f10/lsjz`
- 基金名称：天天基金搜索接口 `fundsuggest.eastmoney.com`
