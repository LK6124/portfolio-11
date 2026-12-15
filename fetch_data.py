#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
portfolio-11 — 高换手年线下方 11 股等权组合数据抓取与净值计算

- 组合基准日: 2026-12-15 收盘价等权买入
- 数据源: 腾讯行情（日 K 前复权 web.ifzq.gtimg.cn / 实时快照 qt.gtimg.cn）
- 产出: docs/data.json + portfolio.csv + README 数据日期

用法:
    python fetch_data.py            # 更新 docs/data.json 与 portfolio.csv
    python fetch_data.py --init     # 首次初始化（仅写入基准日）

本脚本在 GitHub Actions 每日收盘后自动运行（见 .github/workflows/update.yml）。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "docs")
DATA_JSON = os.path.join(DOCS, "data.json")
PORTFOLIO_CSV = os.path.join(HERE, "portfolio.csv")

BASE_DATE = "2026-12-15"          # 基准日（等权买入日）
INITIAL_CAPITAL = 1_000_000.0      # 展示用初始资金（元）
BENCHMARK = {"sh000300": "沪深300", "sz399006": "创业板指"}
UA = {"User-Agent": "Mozilla/5.0 (portfolio-11 fetcher)"}

# 筛选得到的 11 只股票（代码, 简化腾讯代码, 简称, 板块, 2026-12-15 收盘价）
STOCKS = [
    ("300617.SZ", "sz300617", "安靠智电", "创业板", 28.39),
    ("001382.SZ", "sz001382", "新亚电缆", "主板", 14.55),
    ("300546.SZ", "sz300546", "雄帝科技", "创业板", 15.09),
    ("300892.SZ", "sz300892", "品渥食品", "创业板", 20.06),
    ("301638.SZ", "sz301638", "南网数字", "创业板", 18.85),
    ("300075.SZ", "sz300075", "数字政通", "创业板", 8.44),
    ("300881.SZ", "sz300881", "盛德鑫泰", "创业板", 23.05),
    ("600250.SH", "sh600250", "南京商旅", "主板", 7.89),
    ("300106.SZ", "sz300106", "西部牧业", "创业板", 8.53),
    ("301557.SZ", "sz301557", "常友科技", "创业板", 70.00),
    ("300302.SZ", "sz300302", "同有科技", "创业板", 21.89),
]

FILTERS = [
    "收盘价在250日均线（年线）下方运行",
    "近20日累计换手率 > 70%",
    "5日均量 / 60日均量 > 2",
    "近20个交易日未出现涨停",
    "收盘价在60日均线下方",
    "剔除北交所股票",
    "剔除ST股票",
]
# 基准日前用于展示历史走势的预热交易日数（等权回溯区间）
LOOKBACK_DAYS = 120


def http_get(url: str, tries: int = 3, timeout: int = 30) -> bytes:
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            if i + 1 < tries:
                time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"请求失败 {url}: {last}")


def fetch_kline(code: str, start: str = "2025-06-01", end: str = "2027-01-01", fq: str = "qfq"):
    """腾讯日 K 线: qfq 前复权 → qfqday；指数用不复权 → day。返回 [[date, open, close, high, low, vol], ...]"""
    url = (
        f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
        f"?param={code},day,{start},{end},640,{fq}"
    )
    j = json.loads(http_get(url).decode("utf-8"))
    d = j["data"][code]
    if "qfqday" in d:
        arr = d["qfqday"]
    else:
        arr = d["day"]
    out = []
    for row in arr:
        out.append({
            "date": row[0],
            "open": float(row[1]),
            "close": float(row[2]),
            "high": float(row[3]),
            "low": float(row[4]),
            "volume": float(row[5]) if len(row) > 5 else None,
        })
    return out


def fetch_quote(codes: list[str]) -> dict:
    """实时快照（GBK 文本）。返回 code -> {name, price, prev_close, time, pct}"""
    url = "https://qt.gtimg.cn/q=" + ",".join(codes)
    text = http_get(url).decode("gbk", errors="replace")
    out = {}
    for line in text.strip().split(";"):
        line = line.strip()
        if "~" not in line:
            continue
        f = line.split("~")
        try:
            code = f[2]
            out[code] = {
                "name": f[1],
                "price": float(f[3]),
                "prev_close": float(f[4]),
                "time": f[30],
                "pct": float(f[32]) if f[32] not in ("", "-") else None,
            }
        except Exception:  # noqa: BLE001
            continue
    return out


def fetch_minute(code: str) -> dict:
    """腾讯分时（当日每分钟价格）。返回 {date, points: [{t, price, vol, amount}]}"""
    url = f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={code}"
    j = json.loads(http_get(url).decode("utf-8"))
    m = j["data"][code].get("data", {})
    rows = m.get("data", [])
    pts = []
    for row in rows:
        p = row.split(" ")
        if len(p) < 2:
            continue
        try:
            pts.append({
                "t": p[0],
                "price": float(p[1]),
                "vol": float(p[2]) if len(p) > 2 else None,
                "amount": float(p[3]) if len(p) > 3 else None,
            })
        except ValueError:
            continue
    return {"date": m.get("date"), "points": pts}


def biz_dates(stocks_kline: dict) -> list[str]:
    """以第一只股票为交易日历（全市场同一交易日历），截止到最新可用日期。"""
    first = next(iter(stocks_kline.values()))
    return [r["date"] for r in first]


def build_daily_nav(stocks_kline: dict, lookback: int = LOOKBACK_DAYS) -> dict:
    """
    等权组合每日净值:
      - 以 2026-12-15 收盘为基准日，净值 = 1.0
      - 基准日之后: 净值 = 平均(close_i(t) / close_i(BASE_DATE))
      - 基准日前 (lookback): 用同样方法反推等权回溯曲线，便于观察组合历史走势
    返回 {"dates": [...], "nav": [...], "pre_base": bool list, "per_stock": {...}}
    """
    dates = biz_dates(stocks_kline)
    if BASE_DATE in dates:
        base_idx = dates.index(BASE_DATE)
    else:
        raise RuntimeError(f"K 线中缺少基准日 {BASE_DATE}")

    # 每只票: date -> close
    maps = {}
    for code, _, _, _, base_close in STOCKS:
        rows = stocks_kline[code]
        maps[code] = {r["date"]: r["close"] for r in rows}
        if abs(maps[code].get(BASE_DATE, base_close) - base_close) > 1e-6:
            # 基准日复权价与筛选文件收盘价不一致时，按复权价修正（基准日 qfq == 当日不复权，一般不会触发）
            pass

    start_idx = max(0, base_idx - lookback)
    out_dates = dates[start_idx:]
    navs = []
    per_stock = {code: [] for code, *_ in STOCKS}
    for d in out_dates:
        vals = []
        for code, _, _, _, _ in STOCKS:
            base_c = maps[code].get(BASE_DATE)
            c = maps[code].get(d)
            if base_c is None or c is None:
                vals = None
                break
            v = c / base_c
            vals.append(v)
            per_stock[code].append(round(v, 6))
        if vals is None:
            navs.append(None)
        else:
            navs.append(round(sum(vals) / len(vals), 6))

    # 清理: 如果序列头部存在 None 就截掉
    while navs and navs[0] is None:
        navs.pop(0)
        out_dates.pop(0)
    for code in per_stock:
        per_stock[code] = per_stock[code][-len(out_dates):]

    return {
        "dates": out_dates,
        "nav": navs,
        "base_index": out_dates.index(BASE_DATE) if BASE_DATE in out_dates else -1,
        "per_stock": per_stock,
    }


def build_benchmark(bench_kline: dict, dates: list[str]) -> dict:
    """基准指标（沪深300 / 创业板指），与组合同一基准日归一化为 1.0"""
    out = {}
    for code, name in BENCHMARK.items():
        rows = bench_kline.get(code, [])
        m = {r["date"]: r["close"] for r in rows}
        base = m.get(BASE_DATE)
        if not base:
            continue
        series = []
        for d in dates:
            c = m.get(d)
            series.append(round(c / base, 6) if c else None)
        out[code] = {"name": name, "nav": series, "base": base}
    return out


def fetch_all():
    stocks_kline = {}
    for full_code, tx_code, name, board, base_close in STOCKS:
        print(f"[kline] {full_code} {name}")
        stocks_kline[full_code] = fetch_kline(tx_code)
        time.sleep(0.15)

    bench_kline = {}
    for tx_code, name in BENCHMARK.items():
        print(f"[kline] {tx_code} {name}")
        bench_kline[tx_code] = fetch_kline(tx_code, fq="")
        time.sleep(0.15)

    print("[quote] 实时快照")
    try:
        quotes = fetch_quote([tx for _, tx, *_ in STOCKS] + list(BENCHMARK))
    except Exception as e:  # noqa: BLE001
        print("实时快照失败（非致命）:", e)
        quotes = {}
    return stocks_kline, bench_kline, quotes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", action="store_true", help="仅初始化（仍会抓取全部数据）")
    args = ap.parse_args()

    os.makedirs(DOCS, exist_ok=True)
    stocks_kline, bench_kline, quotes = fetch_all()

    daily = build_daily_nav(stocks_kline)
    dates = daily["dates"]
    nav = daily["nav"]
    bench = build_benchmark(bench_kline, dates)

    base_nav = 1.0
    # 最新值
    last_date = dates[-1]
    last_nav = nav[-1]
    ret_since_base = (last_nav / base_nav - 1.0) * 100.0

    # 最新收盘价
    last_close = {}
    for code, tx, name, board, base_close in STOCKS:
        rows = stocks_kline[code]
        last_close[code] = rows[-1]["close"]
        # 若最新交易日不是基准日，补“最新收盘日期”
    
    # 等权权重
    n = len(STOCKS)
    stocks_meta = []
    for code, tx, name, board, base_close in STOCKS:
        alloc = INITIAL_CAPITAL / n
        shares = int(alloc // (base_close * 100)) * 100
        cost = shares * base_close
        stocks_meta.append({
            "code": code,
            "tx": tx,
            "name": name,
            "board": board,
            "base_close": base_close,
            "last_close": round(last_close[code], 4),
            "weight": round(1.0 / n, 6),
            # 100 万元示例：每只分配 INITIAL_CAPITAL/n，按 100 股取整
            "alloc_100k": round(alloc, 2),
            "shares_100k": shares,
            "cost_100k": round(cost, 2),
            "cash_100k": round(alloc - cost, 2),
        })

    data = {
        "updated_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S"),
        "base_date": BASE_DATE,
        "latest_date": last_date,
        "initial_capital": INITIAL_CAPITAL,
        "n": n,
        "filters": FILTERS,
        "stocks": stocks_meta,
        "quotes": quotes,
        "daily": daily,
        "benchmarks": bench,
        "summary": {
            "last_nav": last_nav,
            "ret_since_base_pct": round(ret_since_base, 3),
            "base_nav": base_nav,
        },
        "source": "腾讯行情 web.ifzq.gtimg.cn / qt.gtimg.cn",
    }

    tmp = DATA_JSON + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, DATA_JSON)

    # portfolio.csv（基准日等权建仓明细 + 100 万资金示例）
    with open(PORTFOLIO_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["股票代码", "股票简称", "板块", "买入价(2026-12-15收盘)", "权重", "资金分配(元)", "可买股数(100股取整)", "花费(元)", "余现金(元)"])
        for s in stocks_meta:
            alloc = INITIAL_CAPITAL / n
            shares = int(alloc // (s["base_close"] * 100)) * 100
            cost = shares * s["base_close"]
            w.writerow([s["code"], s["name"], s["board"], s["base_close"], f"{s['weight']*100:.2f}%", f"{alloc:.2f}", shares, f"{cost:.2f}", f"{alloc-cost:.2f}"])

    print(f"OK: {DATA_JSON} ({os.path.getsize(DATA_JSON)} bytes), dates={len(dates)}, latest={last_date} nav={last_nav}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print("FATAL:", exc, file=sys.stderr)
        raise
