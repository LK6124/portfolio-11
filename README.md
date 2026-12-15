# portfolio-11

**高换手 · 年线下方 11 股等权组合** 净值看板（GitHub Pages 静态页 + 腾讯实时行情）

- 筛选时点：2026-12-15
- 基准日：2026-12-15 收盘价等权买入
- 看板地址：https://lk6124.github.io/portfolio-11/

## 筛选条件

1. 收盘价在 250 日均线（年线）下方运行
2. 近 20 日累计换手率 > 70%
3. 5 日均量 / 60 日均量 > 2
4. 近 20 个交易日未出现涨停
5. 收盘价在 60 日均线下方
6. 剔除北交所股票
7. 剔除 ST 股票

> 仅用于组合观察，不构成投资建议。

## 数据与更新

- `docs/data.json`：页面静态数据（日线净值、基准、持仓、筛选条件）
- `docs/index.html`：净值看板（深色主题，ECharts 本地打包）
- 每日北京时间 16:35 后由 GitHub Actions 自动更新 `docs/data.json`（见 `.github/workflows/update.yml`）
- 交易时段页面每 15 秒直接从腾讯行情抓取实时快照与分时，画实时曲线

数据源：腾讯行情 `web.ifzq.gtimg.cn`（前复权日 K / 分时）、`qt.gtimg.cn`（实时快照）。

## 本地预览

```bash
python -m http.server 8000
# 打开 http://127.0.0.1:8000/docs/index.html
```

更新数据：

```bash
python fetch_data.py
```
