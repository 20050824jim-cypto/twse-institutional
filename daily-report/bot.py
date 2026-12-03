#!/usr/bin/env python3
"""
視覺化圖表＋每日三時段無重複專報（09:30早報／16:30盤後／22:30晚報）＋大人物社群雷達＋24H 突發快訊 v7（單檔版）
每日三報自動透過 report_state.json（36 小時指紋）去重，完全不重複洗版：
  - ☀️ 09:30 早報 (--edition morning)：總經文字速讀 → 3 張高畫質圖表（含近 7 日台美經濟數據圖＋每日輪替美國專題）→ 4 張互動卡（5 物件＝1 則額度）
  - 🌇 16:30 盤後 (--edition afternoon)：台灣盤後最新法人資金＆匯率 → 1 張台灣資金圖 → 3 張「午間新增」大人物／財經／戰事卡（3 物件＝1 則額度）
  - 🌙 22:30 晚報 (--edition evening)：歐美已公布經濟數據開獎＆倒數＋美盤資金脈動 → 1 張美盤脈動圖 → 3 張「晚間新增」動態卡（3 物件＝1 則額度）
每 30 分鐘全天候（24/7）突發巡邏（--mode alert）：
  - 偵測即時戰爭爆發、川普重磅發文、央行／關稅／金融災變與行情劇烈異動，內建 alert_state.json 防重複；平常完全靜音。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

TZ_TW = timezone(timedelta(hours=8))
TW_WEEKDAYS = ("一", "二", "三", "四", "五", "六", "日")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}

INDEX_SYMBOLS = [
    ("^TWII", "台股加權"), ("2330.TW", "台積電"), ("^GSPC", "S&P 500"),
    ("^NDX", "那斯達克100"), ("^SOX", "費城半導體"), ("TSM", "台積電ADR"), ("^RUT", "羅素2000"),
]

MACRO_MARKET_SYMBOLS = [
    ("^VIX", "VIX恐慌"), ("DX-Y.NYB", "美元指數"), ("TWD=X", "美元/台幣"), ("GC=F", "黃金期貨"), ("CL=F", "WTI原油"),
]

WAR_REGIONS = [
    ("中東", "#ef4444", ["中東", "伊朗", "以色列", "加薩", "黎巴嫩", "葉門", "紅海", "荷姆茲", "敘利亞"]),
    ("俄烏", "#f97316", ["俄烏", "烏克蘭", "俄羅斯", "普丁", "澤倫斯基", "北約", "無人機"]),
    ("台海/印太", "#eab308", ["台海", "共軍", "南海", "北韓", "朝鮮", "飛彈", "軍演", "解放軍"]),
    ("關稅/制裁", "#a855f7", ["關稅", "貿易戰", "出口管制", "晶片禁令", "制裁", "川普", "特朗普"]),
    ("戰事/地緣", "#dc2626", ["戰爭", "開戰", "空襲", "轟炸", "砲擊", "停火", "軍事", "衝突", "核武"]),
]

BREAKING_CATEGORIES = [
    ("🚨 突發戰事", "#dc2626", [
        "開戰", "宣戰", "空襲", "彈道飛彈", "飛彈襲擊", "發射飛彈", "飛彈攻擊", "飛彈", "導彈",
        "轟炸", "開火", "奇襲", "突襲", "斬首", "封鎖海峽", "封鎖台海", "荷姆茲", "紅海襲擊",
        "擊沉", "擊落", "停火破裂", "達成停火", "停火協議", "核武", "核威脅", "全面入侵",
        "武力犯台", "襲擊油輪", "動員令", "宣布戒嚴", "戒嚴",
    ]),
    ("📢 央行・重大政策", "#7c3aed", [
        "緊急升息", "緊急降息", "意外升息", "意外降息", "全面關稅", "對等關稅", "報復性關稅",
        "晶片禁令", "半導體禁令", "全面禁運", "主權違約", "政府關門",
    ]),
    ("⚡ 金融・重大急變", "#ea580c", [
        "觸發熔斷", "熔斷", "閃崩", "銀行倒閉", "擠兌", "聲請破產", "規模6", "規模7", "強震停工", "台積電停機",
    ]),
]

NOISE_KEYWORDS = [
    "抽獎", "促銷", "優惠", "開箱", "星座", "美食", "旅遊", "頭獎", "今彩", "樂透", "威力彩", "大樂透",
    "杜金龍", "這幾檔", "飆股", "汽柴油", "市長", "議員", "縣長", "罷免", "分析師", "投顧", "陳嘉偉",
    "一文看懂", "懶人包", "專欄", "觀點", "揭密", "內幕", "竟是", "歷史回顧", "Podcast", "週報",
]

ECON_TITLE_RULES: list[tuple[str, str]] = [
    ("non farm payrolls", "非農就業人數"),
    ("nonfarm payrolls", "非農就業人數"),
    ("unemployment rate", "失業率"),
    ("adp employment", "ADP 小非農就業"),
    ("initial jobless claims", "初領失業金人數"),
    ("jolts job openings", "JOLTS 職缺數"),
    ("average hourly earnings yoy", "平均時薪年增"),
    ("average hourly earnings mom", "平均時薪月增"),
    ("core pce price index yoy", "核心 PCE 物價年增"),
    ("core pce price index mom", "核心 PCE 物價月增"),
    ("pce price index yoy", "PCE 物價年增"),
    ("pce price index mom", "PCE 物價月增"),
    ("core inflation rate yoy", "核心 CPI 年增"),
    ("core inflation rate mom", "核心 CPI 月增"),
    ("inflation rate yoy", "CPI 物價年增"),
    ("inflation rate mom", "CPI 物價月增"),
    ("producer prices index yoy", "PPI 生產者物價年增"),
    ("ppi yoy", "PPI 生產者物價年增"),
    ("ppi mom", "PPI 生產者物價月增"),
    ("core ppi", "核心 PPI 生產者物價"),
    ("ism manufacturing pmi", "ISM 製造業 PMI"),
    ("ism services pmi", "ISM 服務業 PMI"),
    ("s&p global manufacturing pmi", "S&P 製造業 PMI"),
    ("s&p global services pmi", "S&P 服務業 PMI"),
    ("nbs manufacturing pmi", "官方製造業 PMI"),
    ("nbs non manufacturing pmi", "官方非製造業 PMI"),
    ("ratingdog manufacturing pmi", "財新製造業 PMI"),
    ("caixin manufacturing pmi", "財新製造業 PMI"),
    ("ratingdog services pmi", "財新服務業 PMI"),
    ("caixin services pmi", "財新服務業 PMI"),
    ("chicago pmi", "芝加哥 PMI"),
    ("michigan consumer sentiment", "密西根消費者信心"),
    ("cb consumer confidence", "諮商會消費者信心"),
    ("consumer confidence", "消費者信心指數"),
    ("retail sales mom", "零售銷售月增"),
    ("gdp growth rate qoq", "實質 GDP 季增年率"),
    ("prelim gdp", "實質 GDP 修正值"),
    ("durable goods orders", "耐久財訂單月增"),
    ("personal spending", "個人消費支出月增"),
    ("personal income", "個人所得月增"),
    ("fomc minutes", "FOMC 會議紀要"),
    ("interest rate", "央行利率決策"),
    ("fed chair", "聯準會主席談話"),
    ("existing home sales", "成屋銷售"),
    ("new home sales", "新屋銷售"),
    ("housing starts", "新屋開工"),
    ("building permits", "建築許可"),
    ("eia crude oil stocks", "EIA 原油庫存變動"),
    ("exports yoy", "海關出口年增"),
    ("imports yoy", "海關進口年增"),
    ("export orders yoy", "外銷訂單年增"),
    ("balance of trade", "貿易順差"),
    ("industrial production yoy", "工業生產年增"),
    ("foreign exchange reserves", "外匯存底"),
    ("m2 money supply yoy", "M2 貨幣供給年增"),
]

US_PROMOTED_MED_KEYWORDS = (
    "adp employment", "initial jobless claims", "average hourly earnings yoy",
    "eia crude oil stocks", "cb consumer confidence", "core pce", "fomc",
    "fed chair", "retail sales", "durable goods", "cpi", "ppi", "gdp",
    "ism manufacturing pmi", "ism services pmi",
)

TW_MAJOR_KEYWORDS = (
    "pmi", "inflation rate yoy", "core inflation rate yoy", "producer prices",
    "exports yoy", "export orders", "balance of trade", "industrial production",
    "interest rate", "unemployment rate", "gdp",
)
TW_KEY_KEYWORDS = ("foreign exchange reserves", "m2 money supply")

WEEKDAY_THEMES = {
    0: ("inflation", "週一專題｜美國通膨全景（CPI・核心CPI・PPI・PCE・薪資）"),
    1: ("labor", "週二專題｜美國就業市場（非農・失業率・勞參率・JOLTS職缺）"),
    2: ("yields", "週三專題｜美債全天期殖利率曲線（1M→30Y 變化與利差）"),
    3: ("growth", "週四專題｜美國 GDP 成長、個人消費與儲蓄動能"),
    4: ("debt_breadth", "週五專題｜美國國債利息壓力 × 美股市場廣度（羅素2000）"),
    5: ("inflation", "週末特輯｜美國通膨與薪資壓力全覽"),
    6: ("yields", "週日特輯｜美債殖利率曲線與下週利率前瞻"),
}


def _ssl_context(verify: bool = True) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _http_get(url: str, timeout: int = 10, verify: bool = True) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context(verify)) as resp:
        return resp.read()


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).replace(",", "").replace("%", "").strip()
    if not s or s in ("-", "--", "N/A", "."):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def fetch_yahoo_series(symbol: str, label: str) -> dict[str, Any]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=6mo&interval=1d"
    try:
        data = json.loads(_http_get(url, timeout=8).decode("utf-8"))
        res = data["chart"]["result"][0]
        meta = res["meta"]
        pairs = [(ts, c) for ts, c in zip(res.get("timestamp", []), res["indicators"]["quote"][0].get("close", [])) if c is not None]
        dates = [datetime.fromtimestamp(ts, tz=TZ_TW).strftime("%m/%d") for ts, _ in pairs]
        closes = [c for _, c in pairs]
        price = meta.get("regularMarketPrice") if meta.get("regularMarketPrice") is not None else (closes[-1] if closes else None)
        mkt_ts = meta.get("regularMarketTime") or 0
        prev_close = meta.get("previousClose")
        if prev_close is None and len(pairs) >= 2:
            last_ts, last_close = pairs[-1]
            same_day = bool(mkt_ts and abs(mkt_ts - last_ts) < 20 * 3600)
            same_val = bool(price is not None and abs(last_close - price) <= max(abs(price) * 1e-4, 0.01))
            prev_close = pairs[-2][1] if (same_day or same_val) else last_close
        if prev_close is None:
            prev_close = meta.get("chartPreviousClose")
        pct_1d = ((price - prev_close) / prev_close * 100.0) if (price is not None and prev_close) else None
        pct_5d = ((price - closes[-6]) / closes[-6] * 100.0) if (price is not None and len(closes) >= 6) else None
        ma20_s = [sum(closes[max(0, i - 19): i + 1]) / len(closes[max(0, i - 19): i + 1]) for i in range(len(closes))]
        ma60_s = [sum(closes[max(0, i - 59): i + 1]) / len(closes[max(0, i - 59): i + 1]) for i in range(len(closes))]
        ma20, ma60 = (ma20_s[-1] if len(closes) >= 20 else None), (ma60_s[-1] if len(closes) >= 60 else None)
        high_6m = max(closes) if closes else None
        dd_6m = ((price - high_6m) / high_6m * 100.0) if (price is not None and high_6m) else None
        return {
            "symbol": symbol, "label": label, "price": price, "pct_1d": pct_1d, "pct_5d": pct_5d,
            "ma20": ma20, "ma60": ma60, "dd_6m": dd_6m,
            "bias_20": ((price - ma20) / ma20 * 100.0) if (price is not None and ma20) else None,
            "bias_60": ((price - ma60) / ma60 * 100.0) if (price is not None and ma60) else None,
            "dates": dates, "closes": closes, "ma20_series": ma20_s, "ma60_series": ma60_s,
            "mkt_ts": mkt_ts, "ok": price is not None and len(closes) >= 5,
        }
    except Exception as exc:
        return {"symbol": symbol, "label": label, "ok": False, "error": str(exc)}


def fetch_all_markets() -> dict[str, list[dict[str, Any]]]:
    with ThreadPoolExecutor(max_workers=12) as ex:
        f_idx = [ex.submit(fetch_yahoo_series, s, l) for s, l in INDEX_SYMBOLS]
        f_mac = [ex.submit(fetch_yahoo_series, s, l) for s, l in MACRO_MARKET_SYMBOLS]
        return {"indices": [f.result() for f in f_idx], "macro_assets": [f.result() for f in f_mac]}


def fetch_twse_chips() -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "institutional": {}, "margin": {}, "turnover_bn": None}
    try:
        d = json.loads(_http_get("https://www.twse.com.tw/rwd/zh/fund/BFI82U?response=json", timeout=5, verify=False).decode("utf-8"))
        if d.get("stat") == "OK" and d.get("data"):
            for row in d["data"]:
                diff = _to_float(row[3])
                if diff is None:
                    continue
                name, bn = row[0].strip(), round(diff / 1e8, 1)
                if "外資及陸資(不含" in name:
                    result["institutional"]["foreign"] = bn
                elif name == "投信":
                    result["institutional"]["trust"] = bn
                elif "自營商(自行" in name:
                    result["institutional"]["dealer_self"] = bn
                elif name == "合計":
                    result["institutional"]["total"] = bn
            result["ok"] = True
    except Exception:
        return result
    time.sleep(0.8)
    try:
        d = json.loads(_http_get("https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?response=json&selectType=MS", timeout=5, verify=False).decode("utf-8"))
        for tbl in d.get("tables", []):
            for row in tbl.get("data", []):
                if row and "融資金額" in str(row[0]):
                    p, c = _to_float(row[4]), _to_float(row[5])
                    if p is not None and c is not None:
                        result["margin"] = {"bal_bn": round(c / 1e5, 1), "diff_bn": round((c - p) / 1e5, 1)}
    except Exception:
        pass
    time.sleep(0.8)
    try:
        rows = json.loads(_http_get("https://openapi.twse.com.tw/v1/exchangeReport/FMTQIK", timeout=5, verify=False).decode("utf-8"))
        if rows and (tv := _to_float(rows[-1].get("TradeValue"))):
            result["turnover_bn"] = round(tv / 1e8, 0)
    except Exception:
        pass
    return result


def fetch_taifex() -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "tx_oi": {}, "pcr": {}}
    try:
        rows = json.loads(_http_get("https://openapi.taifex.com.tw/v1/MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate", timeout=10, verify=False).decode("utf-8"))
        for r in rows:
            if r.get("ContractCode") == "臺股期貨" and (oi := _to_float(r.get("OpenInterest(Net)"))) is not None:
                result["tx_oi"][r.get("Item", "")] = {"net_oi": int(oi), "net_vol": int(_to_float(r.get("TradingVolume(Net)")) or 0)}
                result["ok"] = True
    except Exception:
        pass
    try:
        rows = json.loads(_http_get("https://openapi.taifex.com.tw/v1/PutCallRatio", timeout=10, verify=False).decode("utf-8"))
        if rows:
            result["pcr"] = {"oi_ratio": _to_float(rows[0].get("PutCallOIRatio%"))}
            result["ok"] = True
    except Exception:
        pass
    return result


def _count_streak(vals: list[float], direction: str) -> int:
    s = 0
    for i in range(len(vals) - 1, 0, -1):
        if (direction == "up" and vals[i] > vals[i - 1]) or (direction == "down" and vals[i] < vals[i - 1]):
            s += 1
        else:
            break
    return s


def _calc_yoy(rows: list[dict[str, str]], col: str) -> dict[str, Any] | None:
    by_ym, ordered = {}, []
    for r in rows:
        ym, v = r.get("Date", "").strip(), _to_float(r.get(col))
        if len(ym) == 6 and v is not None:
            by_ym[ym] = v
            ordered.append((ym, v))
    if not ordered:
        return None
    ym, val = ordered[-1]
    prev = by_ym.get(f"{int(ym[:4]) - 1}{ym[4:]}")
    return {"ym": f"{ym[:4]}-{ym[4:]}", "yoy": round((val / prev - 1.0) * 100.0, 1)} if prev else None


def fetch_taiwan_macro() -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "cycle_hist": [], "pmi_hist": []}
    try:
        meta = json.loads(_http_get("https://data.gov.tw/api/v2/rest/dataset/6099", timeout=10, verify=False).decode("utf-8"))
        zf = zipfile.ZipFile(io.BytesIO(_http_get(meta["result"]["distribution"][0]["resourceDownloadUrl"], timeout=15, verify=False)))

        def read_csv(name: str) -> list[dict[str, str]]:
            return list(csv.DictReader(io.StringIO(zf.read(name).decode("utf-8-sig", errors="replace"))))

        main_rows = [r for r in read_csv("景氣指標與燈號.csv") if _to_float(r.get("景氣對策信號綜合分數")) is not None]
        if main_rows:
            hist = []
            for r in main_rows[-18:]:
                ym = r["Date"].strip()
                l, g = _to_float(r.get("領先指標不含趨勢指數")), _to_float(r.get("落後指標不含趨勢指數"))
                hist.append({"ym": f"{ym[2:4]}/{ym[4:]}", "full_ym": f"{ym[:4]}-{ym[4:]}", "score": int(float(r["景氣對策信號綜合分數"])), "signal": r["景氣對策信號"].strip(), "ratio": round(l / g * 100.0, 2) if (l and g) else None})
            result["cycle_hist"] = hist
            sig = main_rows[-1]["景氣對策信號"].strip()
            streak = 0
            for r in reversed(main_rows):
                if r["景氣對策信號"].strip() == sig:
                    streak += 1
                else:
                    break
            ratios_all = [round(l / g * 100.0, 2) for r in main_rows if (l := _to_float(r.get("領先指標不含趨勢指數"))) and (g := _to_float(r.get("落後指標不含趨勢指數")))]
            result["cycle"] = {"ym": hist[-1]["full_ym"], "score": hist[-1]["score"], "signal": sig, "streak": streak, "ratio": ratios_all[-1] if ratios_all else None, "ratio_down": _count_streak(ratios_all, "down") if ratios_all else 0}
            result["ok"] = True

        lead_c = read_csv("領先指標構成項目.csv")
        if v := _calc_yoy(lead_c, "名目半導體設備進口(新臺幣百萬元)"):
            result["semi_imp"] = v
        if v := _calc_yoy(lead_c, "貨幣總計數M1B(百萬元)"):
            result["m1b"] = v
        eo = [_to_float(r.get("外銷訂單動向指數(以家數計)")) for r in lead_c if _to_float(r.get("外銷訂單動向指數(以家數計)")) is not None]
        if eo:
            result["export_order"] = round(eo[-1], 1)

        coinc_c = read_csv("同時指標構成項目.csv")
        if v := _calc_yoy(coinc_c, "海關出口值(十億元)"):
            result["export"] = v
        if v := _calc_yoy(coinc_c, "工業生產指數(Index2021=100)"):
            result["ipi"] = v

        lag_c = read_csv("落後指標構成項目.csv")
        un = [_to_float(r.get("失業率(%)")) for r in lag_c if _to_float(r.get("失業率(%)")) is not None]
        if un:
            result["unemp"] = round(un[-1], 2)
    except Exception:
        pass

    try:
        meta = json.loads(_http_get("https://data.gov.tw/api/v2/rest/dataset/6100", timeout=10, verify=False).decode("utf-8"))
        text = _http_get(meta["result"]["distribution"][0]["resourceDownloadUrl"], timeout=10, verify=False).decode("utf-8-sig", errors="replace")
        rows = [r for r in csv.DictReader(io.StringIO(text)) if _to_float(r.get("PMI")) is not None]
        if rows:
            result["pmi_hist"] = [{"ym": f"{r['Date'].strip()[2:4]}/{r['Date'].strip()[4:]}", "pmi": _to_float(r.get("PMI")), "nmi": _to_float(r.get("NMI"))} for r in rows[-18:]]
            result["pmi"] = result["pmi_hist"][-1]
            result["ok"] = True
    except Exception:
        pass
    return result


def _fetch_fred_csv(series_id: str, cosd: str, timeout: int = 8) -> list[tuple[str, float]]:
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd={cosd}"
    req = urllib.request.Request(url, headers={"User-Agent": "curl/8.5.0"})
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context(True)) as resp:
        text = resp.read().decode("utf-8-sig", errors="replace")
    out: list[tuple[str, float]] = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) >= 2 and row[0] != "observation_date" and row[1] not in ("", "."):
            if (v := _to_float(row[1])) is not None:
                out.append((row[0].strip(), v))
    return out


def fetch_us_macro(rates_only: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "treasury_hist": [], "yield_curves": {}, "treasury": {}, "rates": {}, "bls": {}, "bls_hist": {}, "bea": {}, "bea_hist": {}, "fiscal": {}}
    yr_now = datetime.now(tz=TZ_TW).year
    tenors = [("1 Mo", "1M"), ("3 Mo", "3M"), ("6 Mo", "6M"), ("1 Yr", "1Y"), ("2 Yr", "2Y"), ("5 Yr", "5Y"), ("10 Yr", "10Y"), ("30 Yr", "30Y")]

    def _get_treasury() -> dict[str, Any]:
        for yr in (yr_now, yr_now - 1):
            try:
                url = f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{yr}/all?type=daily_treasury_yield_curve&field_tdr_date_value={yr}&page&_format=csv"
                rows = list(csv.DictReader(io.StringIO(_http_get(url, timeout=8).decode("utf-8-sig", errors="replace"))))
                if rows:
                    hist = []
                    for r in reversed(rows[:130]):
                        y3m, y2, y10 = _to_float(r.get("3 Mo")), _to_float(r.get("2 Yr")), _to_float(r.get("10 Yr"))
                        if y2 is not None and y10 is not None:
                            parts = r.get("Date", "").split("/")
                            hist.append({"date": f"{parts[0]}/{parts[1]}" if len(parts) >= 2 else r.get("Date", ""), "y3m": y3m, "y2": y2, "y10": y10})
                    extract = lambda row: {"date": row.get("Date", ""), "labels": [lbl for _, lbl in tenors], "values": [_to_float(row.get(k)) for k, _ in tenors]}
                    yc = {"now": extract(rows[0]), "m1": extract(rows[min(21, len(rows) - 1)]), "m6": extract(rows[min(125, len(rows) - 1)])}
                    lat, prv = rows[0], (rows[1] if len(rows) > 1 else {})
                    y3m, y2, y10, y30, p10 = _to_float(lat.get("3 Mo")), _to_float(lat.get("2 Yr")), _to_float(lat.get("10 Yr")), _to_float(lat.get("30 Yr")), _to_float(prv.get("10 Yr"))
                    tr = {
                        "date": lat.get("Date", ""), "y3m": y3m, "y2": y2, "y10": y10, "y30": y30,
                        "y10_bps": round((y10 - p10) * 100, 1) if (y10 is not None and p10 is not None) else None,
                        "spread_10_2": round(y10 - y2, 2) if (y10 is not None and y2 is not None) else None,
                        "spread_10_3m": round(y10 - y3m, 2) if (y10 is not None and y3m is not None) else None,
                    }
                    return {"treasury_hist": hist, "yield_curves": yc, "treasury": tr}
            except Exception:
                pass
        # Fallback to FRED daily DGS10/DGS2/DGS3MO if Treasury.gov temporarily fails
        try:
            d10 = dict(_fetch_fred_csv("DGS10", f"{yr_now - 1}-06-01", timeout=6))
            d2 = dict(_fetch_fred_csv("DGS2", f"{yr_now - 1}-06-01", timeout=6))
            d3m = dict(_fetch_fred_csv("DGS3MO", f"{yr_now - 1}-06-01", timeout=6))
            dates = sorted(set(d10) & set(d2))[-130:]
            if dates:
                hist = [{"date": d[5:].replace("-", "/"), "y3m": d3m.get(d), "y2": d2[d], "y10": d10[d]} for d in dates]
                ld, pd_ = dates[-1], (dates[-2] if len(dates) > 1 else dates[-1])
                y10, y2, y3m, p10 = d10[ld], d2[ld], d3m.get(ld), d10[pd_]
                tr = {
                    "date": ld, "y3m": y3m, "y2": y2, "y10": y10, "y30": None,
                    "y10_bps": round((y10 - p10) * 100, 1),
                    "spread_10_2": round(y10 - y2, 2),
                    "spread_10_3m": round(y10 - y3m, 2) if y3m is not None else None,
                }
                return {"treasury_hist": hist, "yield_curves": {}, "treasury": tr}
        except Exception:
            pass
        return {}

    def _get_rates() -> dict[str, Any]:
        rates: dict[str, Any] = {}
        for k, url in [("effr", "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/2.json"), ("sofr", "https://markets.newyorkfed.org/api/rates/secured/sofr/last/2.json")]:
            try:
                d = json.loads(_http_get(url, timeout=6).decode("utf-8"))
                if d.get("refRates"):
                    rates[k] = d["refRates"][0].get("percentRate")
            except Exception:
                pass
        if "effr" not in rates:
            try:
                pts = _fetch_fred_csv("EFFR", f"{yr_now}-01-01", timeout=6)
                if pts:
                    rates["effr"] = pts[-1][1]
            except Exception:
                pass
        return rates

    def _get_fiscal() -> dict[str, Any]:
        fis: dict[str, Any] = {}
        try:
            rows = json.loads(_http_get("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/accounting/od/debt_to_penny?sort=-record_date&page[size]=60", timeout=7).decode("utf-8")).get("data", [])
            if rows:
                ser = [(r["record_date"][5:].replace("-", "/"), round(float(r["tot_pub_debt_out_amt"]) / 1e12, 2)) for r in reversed(rows) if _to_float(r.get("tot_pub_debt_out_amt"))]
                if ser:
                    fis["debt_hist_t"], fis["debt_t"], fis["debt_date"] = ser, ser[-1][1], rows[0]["record_date"]
        except Exception:
            pass
        try:
            rows = json.loads(_http_get("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/accounting/od/avg_interest_rates?filter=security_desc:eq:Total%20Interest-bearing%20Debt&sort=-record_date&page[size]=18", timeout=7).decode("utf-8")).get("data", [])
            if rows:
                ser = [(r["record_date"][2:7].replace("-", "/"), round(float(r["avg_interest_rate_amt"]), 2)) for r in reversed(rows) if _to_float(r.get("avg_interest_rate_amt"))]
                if ser:
                    fis["avg_rate_hist"], fis["avg_rate"] = ser, ser[-1][1]
        except Exception:
            pass
        return fis

    fred_specs = [] if rates_only else [
        ("CPIAUCSL", f"{yr_now - 3}-01-01"),
        ("CPILFESL", f"{yr_now - 3}-01-01"),
        ("PPIFIS", f"{yr_now - 3}-01-01"),
        ("CES0500000003", f"{yr_now - 3}-01-01"),
        ("UNRATE", f"{yr_now - 2}-01-01"),
        ("CIVPART", f"{yr_now - 2}-01-01"),
        ("PAYEMS", f"{yr_now - 2}-01-01"),
        ("JTSJOL", f"{yr_now - 2}-01-01"),
        ("PCEPILFE", f"{yr_now - 3}-01-01"),
        ("A191RL1Q225SBEA", f"{yr_now - 4}-01-01"),
        ("DPCERL1Q225SBEA", f"{yr_now - 4}-01-01"),
        ("PSAVERT", f"{yr_now - 2}-01-01"),
    ]

    with ThreadPoolExecutor(max_workers=12) as ex:
        f_tr = ex.submit(_get_treasury)
        f_rt = ex.submit(_get_rates)
        f_fi = ex.submit(_get_fiscal) if not rates_only else None
        f_fred = {sid: ex.submit(_fetch_fred_csv, sid, cosd, 8) for sid, cosd in fred_specs}

        try:
            tr_d = f_tr.result(10)
            if tr_d:
                result.update(tr_d)
                result["ok"] = True
        except Exception:
            pass
        try:
            rt_d = f_rt.result(10)
            if rt_d:
                result["rates"].update(rt_d)
                result["ok"] = True
        except Exception:
            pass
        if rates_only:
            return result
        if f_fi:
            try:
                fi_d = f_fi.result(10)
                if fi_d:
                    result["fiscal"].update(fi_d)
                    result["ok"] = True
            except Exception:
                pass

        fred_data: dict[str, list[tuple[str, float]]] = {}
        for sid, fut in f_fred.items():
            try:
                pts = fut.result(10)
                if pts:
                    fred_data[sid] = pts
            except Exception:
                pass

    def _yoy_from_monthly(pts: list[tuple[str, float]]) -> list[tuple[str, float]]:
        by_ym = {d[:7]: v for d, v in pts}
        out = []
        for d, v in pts:
            ym = d[:7]
            py = by_ym.get(f"{int(ym[:4]) - 1}{ym[4:]}")
            if py:
                out.append((f"{ym[2:4]}/{ym[5:7]}", round((v / py - 1.0) * 100.0, 2)))
        return out[-18:]

    def _q_lbl(d: str) -> str:
        q = (int(d[5:7]) - 1) // 3 + 1
        return f"{d[2:4]}Q{q}"

    if pts := fred_data.get("CPIAUCSL"):
        if ser := _yoy_from_monthly(pts):
            result["bls_hist"]["cpi_yoy"], result["bls"]["cpi"], result["ok"] = ser, {"ym": ser[-1][0], "yoy": ser[-1][1]}, True
    if pts := fred_data.get("CPILFESL"):
        if ser := _yoy_from_monthly(pts):
            result["bls_hist"]["core_cpi_yoy"], result["bls"]["core_cpi"], result["ok"] = ser, {"ym": ser[-1][0], "yoy": ser[-1][1]}, True
    if pts := fred_data.get("PPIFIS"):
        if ser := _yoy_from_monthly(pts):
            result["bls_hist"]["ppi_yoy"], result["bls"]["ppi"], result["ok"] = ser, {"ym": ser[-1][0], "yoy": ser[-1][1]}, True
    if pts := fred_data.get("CES0500000003"):
        if ser := _yoy_from_monthly(pts):
            result["bls_hist"]["wage_yoy"], result["bls"]["wage"], result["ok"] = ser, {"ym": ser[-1][0], "yoy": ser[-1][1], "hr": pts[-1][1]}, True
    if pts := fred_data.get("UNRATE"):
        ser = [(f"{d[2:4]}/{d[5:7]}", v) for d, v in pts[-18:]]
        result["bls_hist"]["unemp"], result["bls"]["unemp"], result["ok"] = ser, {"ym": ser[-1][0], "val": ser[-1][1]}, True
    if pts := fred_data.get("CIVPART"):
        ser = [(f"{d[2:4]}/{d[5:7]}", v) for d, v in pts[-18:]]
        result["bls_hist"]["lfpr"], result["bls"]["lfpr"], result["ok"] = ser, {"ym": ser[-1][0], "val": ser[-1][1]}, True
    if pts := fred_data.get("PAYEMS"):
        diffs = [(f"{pts[i][0][2:4]}/{pts[i][0][5:7]}", round(pts[i][1] - pts[i - 1][1], 0)) for i in range(1, len(pts))][-18:]
        if diffs:
            result["bls_hist"]["nonfarm_k"], result["bls"]["nonfarm_k"], result["ok"] = diffs, {"ym": diffs[-1][0], "diff": diffs[-1][1]}, True
    if pts := fred_data.get("JTSJOL"):
        ser = [(f"{d[2:4]}/{d[5:7]}", round(v / 1000.0, 2)) for d, v in pts[-18:]]
        result["bls_hist"]["jolts_m"], result["bls"]["jolts_m"], result["ok"] = ser, {"ym": ser[-1][0], "val": ser[-1][1]}, True
    if pts := fred_data.get("PCEPILFE"):
        if ser := _yoy_from_monthly(pts):
            result["bea_hist"]["core_pce_yoy"], result["bea"]["core_pce"], result["ok"] = ser, {"ym": ser[-1][0], "yoy": ser[-1][1]}, True
    if pts := fred_data.get("A191RL1Q225SBEA"):
        ser = [(_q_lbl(d), round(v, 1)) for d, v in pts[-12:]]
        result["bea_hist"]["gdp"], result["bea"]["gdp"], result["ok"] = ser, {"period": f"{pts[-1][0][:4]}-Q{(int(pts[-1][0][5:7])-1)//3+1}", "val": ser[-1][1]}, True
    if pts := fred_data.get("DPCERL1Q225SBEA"):
        ser = [(_q_lbl(d), round(v, 1)) for d, v in pts[-12:]]
        result["bea_hist"]["consumption"], result["bea"]["consumption"], result["ok"] = ser, {"period": f"{pts[-1][0][:4]}-Q{(int(pts[-1][0][5:7])-1)//3+1}", "val": ser[-1][1]}, True
    if pts := fred_data.get("PSAVERT"):
        ser = [(f"{d[2:4]}/{d[5:7]}", round(v, 1)) for d, v in pts[-18:]]
        result["bea_hist"]["saving_rate"], result["bea"]["saving_rate"], result["ok"] = ser, {"ym": ser[-1][0], "val": ser[-1][1]}, True
    return result


def _norm_title(title: str) -> str:
    t = re.sub(r"\s*[-–|｜]\s*[^-–|｜]{2,20}$", "", title.strip())
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", t.lower())


def _is_similar_title(t1: str, t2: str) -> bool:
    n1, n2 = _norm_title(t1), _norm_title(t2)
    if not n1 or not n2:
        return False
    if n1[:10] == n2[:10]:
        return True
    if len(n1) < 4 or len(n2) < 4:
        return n1 == n2
    g1 = {n1[i:i + 2] for i in range(len(n1) - 1)}
    g2 = {n2[i:i + 2] for i in range(len(n2) - 1)}
    return len(g1 & g2) / max(1, min(len(g1), len(g2))) >= 0.55


def _match_breaking(title: str) -> tuple[str, str] | None:
    for cat_lbl, col, kws in BREAKING_CATEGORIES:
        if any(k in title for k in kws):
            return (cat_lbl, col)
    return None


def fetch_diversified_news(alert_only: bool = False) -> dict[str, Any]:
    fin_buckets: dict[str, list[dict[str, Any]]] = {"總經/央行": [], "美股/科技": [], "台股焦點": [], "匯率/債市": [], "原物料/產業": []}
    war_items: list[dict[str, Any]] = []
    breaking_candidates: list[dict[str, Any]] = []
    now_ts = int(datetime.now(tz=TZ_TW).timestamp())

    clean = lambda t: bool(t) and not any(b in t for b in NOISE_KEYWORDS)

    def war_match(title: str) -> tuple[str, str, int] | None:
        for reg, col, kws in WAR_REGIONS:
            if hits := sum(1 for k in kws if k in title):
                return (reg, col, hits)
        return None

    cnyes_cats = (
        [("headline", "總經/央行", "#0284c7"), ("wd_macro", "總經/央行", "#0284c7"), ("us_stock", "美股/科技", "#7c3aed")]
        if alert_only else
        [("headline", "總經/央行", "#0284c7"), ("wd_macro", "總經/央行", "#0284c7"), ("us_stock", "美股/科技", "#7c3aed"), ("tw_stock", "台股焦點", "#dc2626"), ("forex", "匯率/債市", "#0d9488"), ("future", "原物料/產業", "#d97706")]
    )
    rss_feeds = [
        ("https://feeds.feedburner.com/rsscna/intworld", False, "中央社", False),
        ("https://feeds.feedburner.com/rsscna/mainland", False, "中央社", False),
        ("https://feeds.bbci.co.uk/zhongwen/trad/rss.xml", False, "BBC中文", False),
        ("https://feeds.feedburner.com/rsscna/finance", True, "中央社", False),
        ("https://news.google.com/rss/headlines/section/topic/WORLD?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", False, "國際快訊", True),
        ("https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", False, "財經快訊", True),
    ]

    def _fetch_cnyes(spec: tuple[str, str, str]) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        cat, bucket, color = spec
        loc_fin, loc_war, loc_brk = [], [], []
        try:
            d = json.loads(_http_get(f"https://api.cnyes.com/media/api/v1/newslist/category/{cat}?limit=12", timeout=6).decode("utf-8"))
            for it in d.get("items", {}).get("data", []):
                if it.get("magazine") or it.get("columnists"):
                    continue
                title, nid, ts = (it.get("title") or "").strip(), it.get("newsId"), it.get("publishAt") or 0
                if not nid or not clean(title) or (ts and ts < now_ts - 72 * 3600):
                    continue
                url = f"https://news.cnyes.com/news/id/{nid}"
                brk = _match_breaking(title)
                if brk and ts >= now_ts - 3 * 3600:
                    loc_brk.append({"tag": brk[0], "color": brk[1], "title": title, "url": url, "ts": ts, "src": "鉅亨網"})
                if not alert_only:
                    if wm := war_match(title):
                        loc_war.append({"tag": wm[0], "color": wm[1], "title": title, "url": url, "ts": ts, "score": wm[2] + 2})
                    if cat != "headline":
                        loc_fin.append({"tag": bucket, "color": color, "title": title, "url": url, "ts": ts})
        except Exception:
            pass
        return bucket, loc_fin, loc_war, loc_brk

    def _fetch_rss(spec: tuple[str, bool, str, bool]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        url_rss, is_fin, src_lbl, is_gnews = spec
        loc_fin, loc_war, loc_brk = [], [], []
        try:
            root = ET.fromstring(_http_get(url_rss, timeout=6))
            for it in root.findall(".//item")[:30]:
                raw_title, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
                title = re.sub(r"\s*[-–|｜]\s*[^-–|｜]{2,20}$", "", raw_title).strip() if is_gnews else raw_title
                if not link.startswith("http") or not clean(raw_title) or not clean(title):
                    continue
                ts = 0
                if pd := (it.findtext("pubDate") or ""):
                    try:
                        ts = int(parsedate_to_datetime(pd).timestamp())
                    except Exception:
                        pass
                if ts and ts < now_ts - 72 * 3600:
                    continue
                brk = _match_breaking(title)
                if brk and ts and ts >= now_ts - 3 * 3600:
                    loc_brk.append({"tag": brk[0], "color": brk[1], "title": title, "url": link, "ts": ts, "src": src_lbl})
                if not alert_only:
                    if (wm := war_match(title)) and not is_gnews:
                        loc_war.append({"tag": wm[0], "color": wm[1], "title": title, "url": link, "ts": ts, "score": wm[2] + 4})
                    elif is_fin:
                        loc_fin.append({"tag": "財經政策", "color": "#0284c7", "title": title, "url": link, "ts": ts})
        except Exception:
            pass
        return loc_fin, loc_war, loc_brk

    with ThreadPoolExecutor(max_workers=8) as ex:
        f_cn = [ex.submit(_fetch_cnyes, s) for s in cnyes_cats]
        f_rs = [ex.submit(_fetch_rss, s) for s in rss_feeds]
        for fut in f_cn:
            try:
                bucket, lf, lw, lb = fut.result(8)
                fin_buckets[bucket].extend(lf)
                war_items.extend(lw)
                breaking_candidates.extend(lb)
            except Exception:
                pass
        for fut in f_rs:
            try:
                lf, lw, lb = fut.result(8)
                fin_buckets["總經/央行"].extend(lf)
                war_items.extend(lw)
                breaking_candidates.extend(lb)
            except Exception:
                pass

    # Deduplicate breaking candidates by recency + title similarity
    breaking_candidates.sort(key=lambda x: x["ts"], reverse=True)
    breaking_dedup: list[dict[str, Any]] = []
    for item in breaking_candidates:
        if not any(_is_similar_title(item["title"], prev["title"]) for prev in breaking_dedup):
            breaking_dedup.append(item)
        if len(breaking_dedup) >= 5:
            break

    if alert_only:
        return {"finance": [], "war": [], "breaking_instant": breaking_dedup}

    finance_picked, seen_f = [], []
    for _ in range(5):
        for bucket in ["總經/央行", "美股/科技", "台股焦點", "匯率/債市", "原物料/產業"]:
            for item in fin_buckets[bucket]:
                if not any(_is_similar_title(item["title"], s) for s in seen_f):
                    seen_f.append(item["title"])
                    finance_picked.append(item)
                    break
            if len(finance_picked) >= 18:
                break
        if len(finance_picked) >= 18:
            break

    war_items.sort(key=lambda x: (x["score"], x["ts"]), reverse=True)
    war_picked, seen_w, seen_reg = [], [], set()
    for item in war_items:
        if not any(_is_similar_title(item["title"], s) for s in seen_w) and (item["tag"] not in seen_reg or len(war_picked) >= 3):
            seen_w.append(item["title"])
            seen_reg.add(item["tag"])
            war_picked.append(item)
            if len(war_picked) >= 15:
                break
    for item in war_items:
        if len(war_picked) >= 15:
            break
        if not any(_is_similar_title(item["title"], s) for s in seen_w):
            seen_w.append(item["title"])
            war_picked.append(item)

    return {"finance": finance_picked[:18], "war": war_picked[:15], "breaking_instant": breaking_dedup}


def _translate_econ_title(country: str, title: str) -> str:
    low = title.lower()
    if "interest rate" in low:
        return {"US": "聯準會 FOMC 利率決策", "TW": "台灣央行利率決策", "EU": "歐洲央行利率決策", "JP": "日本央行利率決策", "CN": "中國人行 LPR 利率"}.get(country, "央行利率決策")
    for pat, zh in ECON_TITLE_RULES:
        if pat in low:
            suffix = "（初值）" if "prel" in low or "flash" in low else ("（終值）" if "final" in low else "")
            return f"{zh}{suffix}"
    return title


def _fmt_econ_val(val: Any, unit: str | None, scale: str | None) -> str:
    if val is None or val == "":
        return "—"
    if isinstance(val, str):
        return val
    num_s = f"{round(float(val), 2):g}"
    sc = scale or ""
    u = unit or ""
    if u == "%":
        return f"{num_s}%"
    if u == "$":
        return f"${num_s}{sc}"
    return f"{num_s}{sc}{u}"


def fetch_upcoming_econ_calendar(days: int = 7) -> list[dict[str, Any]]:
    now = datetime.now(tz=TZ_TW)
    start_utc = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    end_utc = (now + timedelta(days=days)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    flag_map = {"US": ("🇺🇸 美國", "#dc2626"), "TW": ("🇹🇼 台灣", "#0284c7"), "EU": ("🇪🇺 歐元區", "#4f46e5"), "JP": ("🇯🇵 日本", "#0d9488"), "CN": ("🇨🇳 中國", "#b45309")}
    events: list[dict[str, Any]] = []

    try:
        url = f"https://economic-calendar.tradingview.com/events?from={start_utc}&to={end_utc}&countries=US,TW,EU,JP,CN"
        req = urllib.request.Request(url, headers={**HEADERS, "Origin": "https://www.tradingview.com", "Referer": "https://www.tradingview.com/"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw_items = json.loads(resp.read().decode("utf-8")).get("result", [])
        seen_keys: set[tuple[str, str, str]] = set()
        for it in raw_items:
            cc = it.get("country", "")
            raw_t = (it.get("title") or "").strip()
            low = raw_t.lower()
            imp = it.get("importance")
            imp = -1 if imp is None else int(imp)

            tier = 0
            if cc == "US":
                if imp >= 1:
                    tier = 3
                elif imp == 0 and any(k in low for k in US_PROMOTED_MED_KEYWORDS) and not any(b in low for b in ("auction", "usda", "mba", "ethanol", "gasoline", "baker hughes")):
                    tier = 2
            elif cc == "TW":
                if any(k in low for k in TW_MAJOR_KEYWORDS) and "nsa" not in low:
                    tier = 3
                elif any(k in low for k in TW_KEY_KEYWORDS):
                    tier = 2
            elif cc in ("EU", "JP", "CN") and imp >= 1:
                tier = 2

            if tier == 0 or not it.get("date"):
                continue
            try:
                dt_tw = datetime.fromisoformat(it["date"].replace("Z", "+00:00")).astimezone(TZ_TW)
            except Exception:
                continue
            if dt_tw < now - timedelta(minutes=30):
                continue

            zh_title = _translate_econ_title(cc, raw_t)
            dedup_key = (cc, dt_tw.strftime("%m/%d %H:%M"), zh_title)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            short_map = {"US": "美", "TW": "台", "EU": "歐", "JP": "日", "CN": "中"}
            country_lbl, base_col = flag_map.get(cc, (cc, "#475569"))
            events.append({
                "ts": int(dt_tw.timestamp()),
                "country": cc,
                "short_cc": short_map.get(cc, cc),
                "country_lbl": country_lbl,
                "color": base_col if tier >= 3 else "#d97706",
                "tier": tier,
                "tier_lbl": "重磅" if tier >= 3 else "關鍵",
                "date_lbl": f"{dt_tw.strftime('%m/%d')}({TW_WEEKDAYS[dt_tw.weekday()]}) {dt_tw.strftime('%H:%M')}",
                "title": zh_title,
                "raw_title": raw_t,
                "forecast": _fmt_econ_val(it.get("forecast"), it.get("unit"), it.get("scale")),
                "previous": _fmt_econ_val(it.get("previous"), it.get("unit"), it.get("scale")),
                "forecast_num": _to_float(it.get("forecast")),
                "previous_num": _to_float(it.get("previous")),
            })
    except Exception:
        pass

    # Fallback: ForexFactory public JSON if TradingView returned nothing
    if not events:
        try:
            ff = json.loads(_http_get("https://nfs.faireconomy.media/ff_calendar_thisweek.json", timeout=8).decode("utf-8"))
            for it in ff:
                if it.get("country") != "USD" or it.get("impact") not in ("High", "Medium"):
                    continue
                dt_tw = datetime.fromisoformat(it["date"]).astimezone(TZ_TW)
                if dt_tw < now or dt_tw > now + timedelta(days=days):
                    continue
                tier = 3 if it["impact"] == "High" else 2
                f_str, p_str = it.get("forecast") or "—", it.get("previous") or "—"
                events.append({
                    "ts": int(dt_tw.timestamp()), "country": "US", "short_cc": "美", "country_lbl": "🇺🇸 美國",
                    "color": "#dc2626" if tier >= 3 else "#d97706", "tier": tier,
                    "tier_lbl": "重磅" if tier >= 3 else "關鍵",
                    "date_lbl": f"{dt_tw.strftime('%m/%d')}({TW_WEEKDAYS[dt_tw.weekday()]}) {dt_tw.strftime('%H:%M')}",
                    "title": _translate_econ_title("US", it.get("title", "")), "raw_title": it.get("title", ""),
                    "forecast": f_str, "previous": p_str,
                    "forecast_num": _to_float(re.sub(r"[KMBTkmbt$]", "", f_str)),
                    "previous_num": _to_float(re.sub(r"[KMBTkmbt$]", "", p_str)),
                })
        except Exception:
            pass

    # Keep top 10 prioritized (US/TW tier 3 first, then tier 2), then sort chronologically
    events.sort(key=lambda x: (-x["tier"], 0 if x["country"] in ("US", "TW") else 1, x["ts"]))
    picked = events[:10]
    picked.sort(key=lambda x: (x["ts"], -x["tier"]))
    return picked


def _translate_to_zh(text: str) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if not clean:
        return ""
    try:
        u = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=zh-TW&dt=t&q=" + urllib.parse.quote(clean[:260])
        d = json.loads(_http_get(u, timeout=6).decode("utf-8"))
        out = "".join(seg[0] for seg in d[0] if seg and seg[0]).strip()
        return out or clean[:120]
    except Exception:
        return clean[:120]


def _first_sentence_snippet(text: str, max_len: int = 170) -> str:
    s = re.sub(r"\s+", " ", text).strip()
    if len(s) <= max_len:
        return s
    cut = s[:max_len]
    for sep in (". ", "! ", "? "):
        idx = cut.rfind(sep)
        if idx >= 55:
            return cut[:idx + 1]
    return cut.rsplit(" ", 1)[0] + "…"


def fetch_vip_statements(alert_only: bool = False) -> dict[str, Any]:
    now_ts = int(datetime.now(tz=TZ_TW).timestamp())
    trump_macro_kws = (
        "tariff", "trade", "china", "iran", "russia", "ukraine", "israel", "taiwan",
        "fed", "federal reserve", "powell", "interest rate", "inflation", "economy",
        "oil", "energy", "dollar", "treasury", "debt", "tax", "sanction", "ceasefire",
        "nuclear", "semiconductor", "chip", "export control", "jobs", "gdp", "opec",
    )
    trump_urgent_kws = (
        "tariff", "sanction", "ceasefire", "strike", "military", "war", "nuclear",
        "powell", "federal reserve", "interest rate", "oil", "iran", "taiwan", "embargo", "emergency",
    )
    trump_skip_kws = (
        "thanksgiving", "christmas", "foxnews", "fox news", "shannon bream", "golf",
        "fake news", "witch hunt", "video post from", "endorsement", "happy birthday", "ratings",
    )
    vip_noise = (
        *NOISE_KEYWORDS, "CMoney", "爆料同學會", "放大鏡", "投資網誌", "標題 :", "香米", "玉米", "球賽", "娛樂",
    )

    vip_buckets: dict[str, list[dict[str, Any]]] = {
        "川普・Truth": [], "馬斯克・X": [], "川普/白宮": [], "Fed/華爾街": [], "科技巨頭": [],
    }
    urgent_vip: list[dict[str, Any]] = []

    # 1. Donald Trump Truth Social direct public archive RSS (auto-translated to zh-TW)
    try:
        root = ET.fromstring(_http_get("https://trumpstruth.org/feed", timeout=8, verify=False))
        for it in root.findall(".//item")[:50]:
            raw_t = (it.findtext("title") or "").strip().replace("\n", " ")
            desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", it.findtext("description") or "")).strip()
            body = raw_t if (len(raw_t) > 35 and not raw_t.startswith("[No Title]")) else desc
            low = body.lower()
            if len(body) < 35 or any(b in low for b in trump_skip_kws) or not any(k in low for k in trump_macro_kws):
                continue
            ts = 0
            if pd := (it.findtext("pubDate") or ""):
                try:
                    ts = int(parsedate_to_datetime(pd).timestamp())
                except Exception:
                    pass
            link = (it.findtext("link") or "").strip()
            if not link.startswith("http"):
                continue
            if ts and ts >= now_ts - int(2.5 * 3600) and any(k in low for k in trump_urgent_kws):
                zh = _translate_to_zh(_first_sentence_snippet(body, 190))
                urgent_vip.append({"tag": "🗣️ 川普突發發文", "color": "#dc2626", "title": f"川普發文：{zh}", "url": link, "ts": ts, "src": "Truth Social"})
            if not alert_only and (not ts or ts >= now_ts - 120 * 3600) and len(vip_buckets["川普・Truth"]) < 4:
                zh = _translate_to_zh(_first_sentence_snippet(body, 175))
                vip_buckets["川普・Truth"].append({"tag": "川普・Truth", "color": "#dc2626", "title": zh, "url": link, "ts": ts})
    except Exception:
        pass

    if alert_only:
        return {"items": [], "urgent": urgent_vip[:3]}

    # 2. Federal Reserve Official Speeches & FOMC Press (auto-translated, freshest 2)
    try:
        fed_cands: list[dict[str, Any]] = []
        for furl in ("https://www.federalreserve.gov/feeds/press_monetary.xml", "https://www.federalreserve.gov/feeds/speeches.xml"):
            root = ET.fromstring(_http_get(furl, timeout=6))
            for it in root.findall(".//item")[:4]:
                t, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
                ts = 0
                if pd := (it.findtext("pubDate") or ""):
                    try:
                        ts = int(parsedate_to_datetime(pd).timestamp())
                    except Exception:
                        pass
                if t and link.startswith("http") and (not ts or ts >= now_ts - 7 * 86400):
                    fed_cands.append({"title": t, "url": link, "ts": ts})
        fed_cands.sort(key=lambda x: x["ts"], reverse=True)
        for top in fed_cands[:2]:
            vip_buckets["Fed/華爾街"].append({"tag": "Fed 官方", "color": "#0284c7", "title": _translate_to_zh(top["title"]), "url": top["url"], "ts": top["ts"]})
    except Exception:
        pass

    # 3. VIP X / Social & Macro Voices (Musk, Bessent, Powell, Dalio, Buffett, Dimon, Ackman, Jensen Huang, Altman)
    vip_queries = [
        ("馬斯克・X", "#0f172a", '(馬斯克 OR "Elon Musk") (發文 OR 貼文 OR X平台 OR 推特 OR 警告 OR 星鏈 OR AI OR 美國 OR 政府) when:4d'),
        ("川普/白宮", "#b91c1c", '(川普 OR 貝森特 OR 白宮) (關稅 OR 聯準會 OR 伊朗 OR 俄烏 OR 美債 OR 美元 OR 貿易) when:3d'),
        ("Fed/華爾街", "#7c3aed", '(鮑爾 OR 華勒 OR 達里歐 OR 巴菲特 OR 戴蒙 OR 阿克曼 OR 橋水 OR 貝森特) (降息 OR 升息 OR 通膨 OR 美債 OR 美元 OR 經濟 OR 警告) when:4d'),
        ("科技巨頭", "#0d9488", '(黃仁勳 OR 奧特曼 OR OpenAI OR 蘇姿丰) (晶片 OR AI OR 出口管制 OR 國會 OR 談話 OR 發文) when:3d'),
    ]

    def _fetch_vip_q(spec: tuple[str, str, str]) -> tuple[str, list[dict[str, Any]]]:
        grp, col, q = spec
        loc: list[dict[str, Any]] = []
        try:
            u = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
            root = ET.fromstring(_http_get(u, timeout=6, verify=False))
            for it in root.findall(".//item")[:18]:
                raw, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
                if not link.startswith("http") or any(b in raw for b in vip_noise):
                    continue
                title = re.sub(r"\s*[-–|｜]\s*[^-–|｜]{2,20}$", "", raw).strip()
                if len(title) < 10:
                    continue
                ts = 0
                if pd := (it.findtext("pubDate") or ""):
                    try:
                        ts = int(parsedate_to_datetime(pd).timestamp())
                    except Exception:
                        pass
                loc.append({"tag": grp, "color": col, "title": title, "url": link, "ts": ts})
                if len(loc) >= 4:
                    break
        except Exception:
            pass
        return grp, loc

    with ThreadPoolExecutor(max_workers=4) as ex:
        for fut in [ex.submit(_fetch_vip_q, s) for s in vip_queries]:
            try:
                grp, items_q = fut.result(8)
                vip_buckets[grp].extend(items_q)
            except Exception:
                pass

    # Balanced pool across all 5 VIP lanes (up to 16 candidates before cross-edition dedup)
    picked, seen = [], []
    for _ in range(4):
        for grp in ("川普・Truth", "馬斯克・X", "Fed/華爾街", "川普/白宮", "科技巨頭"):
            for item in vip_buckets[grp]:
                if not any(_is_similar_title(item["title"], s) for s in seen):
                    seen.append(item["title"])
                    picked.append(item)
                    break
            if len(picked) >= 16:
                break
        if len(picked) >= 16:
            break
    return {"items": picked[:16], "urgent": urgent_vip[:3]}


def fetch_recent_released_econ(hours: int = 24) -> list[dict[str, Any]]:
    now = datetime.now(tz=TZ_TW)
    start_utc = (now - timedelta(hours=hours)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    end_utc = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    flag_map = {"US": ("🇺🇸 美國", "美", "#dc2626"), "TW": ("🇹🇼 台灣", "台", "#0284c7"), "EU": ("🇪🇺 歐元區", "歐", "#4f46e5")}
    released: list[dict[str, Any]] = []
    try:
        url = f"https://economic-calendar.tradingview.com/events?from={start_utc}&to={end_utc}&countries=US,TW,EU"
        req = urllib.request.Request(url, headers={**HEADERS, "Origin": "https://www.tradingview.com", "Referer": "https://www.tradingview.com/"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw_items = json.loads(resp.read().decode("utf-8")).get("result", [])
        seen: set[tuple[str, str]] = set()
        for it in raw_items:
            if it.get("actual") is None:
                continue
            cc = it.get("country", "")
            raw_t = (it.get("title") or "").strip()
            low = raw_t.lower()
            imp = -1 if it.get("importance") is None else int(it.get("importance"))
            keep = (
                (cc == "US" and (imp >= 1 or (imp == 0 and any(k in low for k in US_PROMOTED_MED_KEYWORDS) and not any(b in low for b in ("auction", "usda", "mba", "ethanol", "gasoline", "baker hughes")))))
                or (cc == "TW" and any(k in low for k in (*TW_MAJOR_KEYWORDS, *TW_KEY_KEYWORDS)) and "nsa" not in low)
                or (cc == "EU" and imp >= 1)
            )
            if not keep or not it.get("date"):
                continue
            try:
                dt_tw = datetime.fromisoformat(it["date"].replace("Z", "+00:00")).astimezone(TZ_TW)
            except Exception:
                continue
            zh_title = _translate_econ_title(cc, raw_t)
            if (cc, zh_title) in seen:
                continue
            seen.add((cc, zh_title))
            act_num, fcst_num = _to_float(it.get("actual")), _to_float(it.get("forecast"))
            beat = "已公布"
            if act_num is not None and fcst_num is not None:
                diff = act_num - fcst_num
                beat = "符合預期" if abs(diff) <= 1e-6 else ("高於預期" if diff > 0 else "低於預期")
            clbl, scc, col = flag_map.get(cc, (cc, cc, "#475569"))
            released.append({
                "ts": int(dt_tw.timestamp()), "country": cc, "short_cc": scc, "country_lbl": clbl, "color": col,
                "date_lbl": f"{dt_tw.strftime('%m/%d')} {dt_tw.strftime('%H:%M')}",
                "title": zh_title, "beat": beat,
                "actual": _fmt_econ_val(it.get("actual"), it.get("unit"), it.get("scale")),
                "forecast": _fmt_econ_val(it.get("forecast"), it.get("unit"), it.get("scale")),
                "previous": _fmt_econ_val(it.get("previous"), it.get("unit"), it.get("scale")),
            })
    except Exception:
        pass
    released.sort(key=lambda x: x["ts"], reverse=True)
    return released[:8]


def _load_report_state(state_path: Path | None, now_ts: int) -> dict[str, int]:
    if not state_path or not state_path.exists():
        return {}
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        return {k: int(v) for k, v in raw.get("sent_items", {}).items() if isinstance(v, (int, float)) and now_ts - v < 36 * 3600}
    except Exception:
        return {}


def _filter_unseen_items(items: list[dict[str, Any]], seen_map: dict[str, int]) -> list[dict[str, Any]]:
    if not seen_map:
        return items
    seen_fps = list(seen_map.keys())
    fresh: list[dict[str, Any]] = []
    for it in items:
        url = it.get("url", "")
        fp = _norm_title(it.get("title", ""))[:26]
        if (url and url in seen_map) or (fp and fp in seen_map):
            continue
        if fp and any(_is_similar_title(it.get("title", ""), old) for old in seen_fps if not old.startswith("http")):
            continue
        fresh.append(it)
    return fresh


def _record_sent_items(state_path: Path | None, seen_map: dict[str, int], items: list[dict[str, Any]], now_ts: int) -> None:
    if not state_path:
        return
    updated = {k: v for k, v in seen_map.items() if now_ts - v < 36 * 3600}
    for it in items:
        if u := it.get("url"):
            updated[u] = now_ts
        if fp := _norm_title(it.get("title", ""))[:26]:
            updated[fp] = now_ts
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"sent_items": updated, "updated_at": now_ts}, ensure_ascii=False, indent=2), encoding="utf-8")


def _safe_result(fut: Any, timeout: float, default: Any) -> Any:
    if fut is None:
        return default
    try:
        return fut.result(timeout)
    except Exception:
        return default


def collect_all_data(mode: str = "all", theme_override: str = "auto", edition: str = "morning") -> dict[str, Any]:
    now = datetime.now(tz=TZ_TW)
    default_key, default_title = WEEKDAY_THEMES[now.weekday()]
    theme_map = {
        "inflation": "美國通膨全景（CPI・核心CPI・PPI・PCE・薪資）",
        "labor": "美國就業市場（非農・失業率・勞參率・JOLTS職缺）",
        "yields": "美債全天期殖利率曲線（1M→30Y 變化與利差）",
        "growth": "美國 GDP 成長、個人消費與儲蓄動能",
        "debt_breadth": "美國國債利息壓力 × 美股市場廣度（羅素2000）",
    }
    theme_key, theme_title = (theme_override, f"深度專題｜{theme_map[theme_override]}") if theme_override in theme_map else (default_key, default_title)

    # Fast path for 24/7 breaking alert patrol (~3-5 seconds, includes Trump Truth Social instant monitor!)
    if mode == "alert":
        with ThreadPoolExecutor(max_workers=3) as ex:
            f_mkt, f_nws, f_vip = ex.submit(fetch_all_markets), ex.submit(fetch_diversified_news, True), ex.submit(fetch_vip_statements, True)
            markets = _safe_result(f_mkt, 12, {"indices": [], "macro_assets": []})
            news = _safe_result(f_nws, 12, {"finance": [], "war": [], "breaking_instant": []})
            vip = _safe_result(f_vip, 12, {"items": [], "urgent": []})
        news["breaking_instant"] = (vip.get("urgent", []) + news.get("breaking_instant", []))[:6]
        return {
            "ts": int(now.timestamp()), "generated_at": now.strftime("%Y-%m-%d %H:%M"), "date_str": now.strftime("%Y/%m/%d"),
            "mode": mode, "edition": edition, "theme_key": theme_key, "theme_title": theme_title,
            "markets": markets, "twse": {"ok": False, "institutional": {}, "margin": {}, "turnover_bn": None},
            "taifex": {"ok": False, "tx_oi": {}, "pcr": {}}, "tw_macro": {"ok": False}, "us_macro": {"ok": False},
            "news": news, "econ_calendar": [], "recent_released": [], "vip": vip,
        }

    twse_box: dict[str, Any] = {"data": {"ok": False, "institutional": {}, "margin": {}, "turnover_bn": None}}
    need_twse = edition in ("morning", "afternoon")
    t_twse = None
    if need_twse:
        t_twse = threading.Thread(target=lambda: twse_box.__setitem__("data", fetch_twse_chips()), daemon=True)
        t_twse.start()

    with ThreadPoolExecutor(max_workers=8) as ex:
        f_mkt = ex.submit(fetch_all_markets)
        f_tai = ex.submit(fetch_taifex) if edition in ("morning", "afternoon") else None
        f_twm = ex.submit(fetch_taiwan_macro) if edition == "morning" else None
        f_usm = ex.submit(fetch_us_macro, edition == "evening") if edition in ("morning", "evening") else None
        f_nws = ex.submit(fetch_diversified_news, False)
        cal_days = 7 if edition == "morning" else (4 if now.weekday() >= 4 else 2)
        f_cal = ex.submit(fetch_upcoming_econ_calendar, cal_days)
        f_rel = ex.submit(fetch_recent_released_econ, 24) if edition in ("afternoon", "evening") else None
        f_vip = ex.submit(fetch_vip_statements, False)
        markets = _safe_result(f_mkt, 20, {"indices": [], "macro_assets": []})
        taifex = _safe_result(f_tai, 20, {"ok": False, "tx_oi": {}, "pcr": {}})
        tw_macro = _safe_result(f_twm, 20, {"ok": False})
        us_macro = _safe_result(f_usm, 20, {"ok": False})
        news = _safe_result(f_nws, 20, {"finance": [], "war": [], "breaking_instant": []})
        econ_cal = _safe_result(f_cal, 15, [])
        recent_rel = _safe_result(f_rel, 15, [])
        vip = _safe_result(f_vip, 20, {"items": [], "urgent": []})
    if t_twse:
        t_twse.join(timeout=8)

    return {
        "ts": int(now.timestamp()), "generated_at": now.strftime("%Y-%m-%d %H:%M"), "date_str": now.strftime("%Y/%m/%d"),
        "mode": mode, "edition": edition, "theme_key": theme_key, "theme_title": theme_title,
        "markets": markets, "twse": twse_box["data"], "taifex": taifex, "tw_macro": tw_macro, "us_macro": us_macro,
        "news": news, "econ_calendar": econ_cal, "recent_released": recent_rel, "vip": vip,
    }


def _find(items: list[dict[str, Any]], sym: str) -> dict[str, Any] | None:
    return next((x for x in items if x.get("symbol") == sym and x.get("ok")), None)


def _fmt_pct(v: float | None) -> str:
    return "—" if v is None else f"{'+' if v > 0 else ''}{v:.2f}%"


def _fmt_num(v: float | int | None, fmt: str = "+.1f", suffix: str = "") -> str:
    return "—" if v is None else f"{v:{fmt}}{suffix}"


def summarize_situation(data: dict[str, Any]) -> dict[str, Any]:
    idx, mac = data["markets"]["indices"], data["markets"]["macro_assets"]
    vix, gold, oil, twd = _find(mac, "^VIX"), _find(mac, "GC=F"), _find(mac, "CL=F"), _find(mac, "TWD=X")
    twse, taifex, tw_m, us_m = data["twse"], data["taifex"], data["tw_macro"], data["us_macro"]
    bls, bea, fis, tr = us_m.get("bls", {}), us_m.get("bea", {}), us_m.get("fiscal", {}), us_m.get("treasury", {})

    risk = 0
    if (y10 := tr.get("y10")) is not None and y10 >= 4.5:
        risk += 2
    if vix and (vix.get("price") or 0) >= 20:
        risk += 1
    if (f_oi := taifex.get("tx_oi", {}).get("外資及陸資", {}).get("net_oi")) is not None and f_oi <= -40000:
        risk += 2
    if (cyc := tw_m.get("cycle")) and cyc["signal"] == "紅" and cyc.get("ratio_down", 0) >= 3:
        risk += 1
    if (bls.get("ppi", {}).get("yoy") or 0) >= 3.5 or (bls.get("cpi", {}).get("yoy") or 0) >= 3.0:
        risk += 1

    if risk >= 5:
        level, color, advice = "🔴 防禦配置・資金保守", "#dc2626", "現金／短債拉高至 4～5 成，股票採定期定額或拉回分批慢買、不開槓桿"
    elif risk >= 3:
        level, color, advice = "🟡 均衡配置・分批佈局", "#d97706", "股債與現金採 6：4 均衡配置，依總經節奏分批承接核心資產"
    else:
        level, color, advice = "🟢 順勢配置・核心續抱", "#16a34a", "總經與資金環境友善，維持 7～8 成核心部位並逢回分批加碼"

    lines = []
    if cyc:
        exp_v = tw_m.get("export", {}).get("yoy")
        rd = cyc.get("ratio_down", 0)
        lines.append(f"🇹🇼 台灣總經：{cyc['signal']}燈 {cyc['score']}分(連{cyc['streak']}月)｜出口 {_fmt_num(exp_v, '+.1f', '%')}{f'｜領先÷落後連{rd}降' if rd >= 2 else ''}")
    f_spot = twse.get("institutional", {}).get("foreign")
    if f_oi is not None or f_spot is not None or twd:
        lines.append("💰 資金動向：" + "・".join(x for x in [
            f"外資現貨 {f_spot:+.0f}億" if f_spot is not None else "",
            f"期貨 {f_oi:+,d}口" if f_oi is not None else "",
            f"台幣 {twd['price']:.2f}" if twd and twd.get("price") else "",
        ] if x))

    tk = data["theme_key"]
    if tk == "inflation":
        lines.append(f"🇺🇸 通膨焦點：CPI {_fmt_num(bls.get('cpi', {}).get('yoy'), '.2f', '%')}・PPI {_fmt_num(bls.get('ppi', {}).get('yoy'), '.2f', '%')}・核心PCE {_fmt_num(bea.get('core_pce', {}).get('yoy'), '.2f', '%')}・時薪 {_fmt_num(bls.get('wage', {}).get('yoy'), '.2f', '%')}")
    elif tk == "labor":
        lines.append(f"🇺🇸 就業焦點：失業率 {_fmt_num(bls.get('unemp', {}).get('val'), '.1f', '%')}・非農 {_fmt_num(bls.get('nonfarm_k', {}).get('diff'), '+.0f', 'K')}・JOLTS職缺 {_fmt_num(bls.get('jolts_m', {}).get('val'), '.2f', 'M')}")
    elif tk == "yields":
        lines.append(f"🇺🇸 利率焦點：10Y {_fmt_num(tr.get('y10'), '.2f', '%')}・2Y {_fmt_num(tr.get('y2'), '.2f', '%')}・10Y-2Y {_fmt_num(tr.get('spread_10_2'), '+.2f', '%')}・EFFR {_fmt_num(us_m.get('rates', {}).get('effr'), '.2f', '%')}")
    elif tk == "growth":
        lines.append(f"🇺🇸 消費成長：實質GDP {_fmt_num(bea.get('gdp', {}).get('val'), '+.1f', '%')}・個人消費 {_fmt_num(bea.get('consumption', {}).get('val'), '+.1f', '%')}・儲蓄率 {_fmt_num(bea.get('saving_rate', {}).get('val'), '.1f', '%')}")
    else:
        rut = _find(idx, "^RUT")
        lines.append(f"🇺🇸 財政廣度：美債總額 ${_fmt_num(fis.get('debt_t'), '.2f', '兆')}・平均利率 {_fmt_num(fis.get('avg_rate'), '.2f', '%')}・羅素2000 {_fmt_pct(rut['pct_1d']) if rut else '—'}")

    war_regs = list(dict.fromkeys(w["tag"] for w in data["news"]["war"]))[:3]
    lines.append("🌍 情勢避險：" + "・".join(x for x in [f"VIX {vix['price']:.1f}" if vix and vix.get("price") else "", f"金 {_fmt_pct(gold['pct_1d'])}" if gold else "", f"油 ${oil['price']:.0f}" if oil and oil.get("price") else "", f"焦點:{'、'.join(war_regs)}" if war_regs else "暫無升級"] if x))
    return {"level": level, "color": color, "advice": advice, "points": lines, "risk": risk}


# ===========================================================================
# 🆕 精簡總經數據、情勢資金與操作方式解讀（最先傳送，不談短線盤面漲跌）
# ===========================================================================
def build_narrative_commentary(data: dict[str, Any]) -> str:
    s = summarize_situation(data)
    mac = data["markets"]["macro_assets"]
    vix, dxy, twd, gold, oil = (
        _find(mac, "^VIX"), _find(mac, "DX-Y.NYB"), _find(mac, "TWD=X"),
        _find(mac, "GC=F"), _find(mac, "CL=F"),
    )
    twse, taifex, tw_m, us_m = data["twse"], data["taifex"], data["tw_macro"], data["us_macro"]
    bls, bea, tr, fis = us_m.get("bls", {}), us_m.get("bea", {}), us_m.get("treasury", {}), us_m.get("fiscal", {})
    effr = us_m.get("rates", {}).get("effr")

    # 1. 情勢與資金流向（利率定價、匯率、外資資金態度、避險流向與地緣）
    flow_bits: list[str] = []
    y10 = tr.get("y10")
    if y10 is not None:
        rate_tone = "偏緊壓抑風險資產" if y10 >= 4.5 else ("中性觀望" if y10 >= 4.0 else "寬鬆友善")
        effr_s = f"／Fed {effr:.2f}%" if effr is not None else ""
        flow_bits.append(f"美債10Y {y10:.2f}%{effr_s}（資金環境{rate_tone}）")
    if twd and twd.get("price"):
        dxy_s = f"、美元指數 {dxy['price']:.1f}" if dxy and dxy.get("price") else ""
        flow_bits.append(f"台幣 {twd['price']:.2f}{dxy_s}{'（資金偏外流）' if twd['price'] >= 32.3 else '（匯市持穩）'}")

    f_spot = twse.get("institutional", {}).get("foreign")
    t_spot = twse.get("institutional", {}).get("trust")
    f_oi = taifex.get("tx_oi", {}).get("外資及陸資", {}).get("net_oi")
    if f_spot is not None and f_oi is not None:
        if f_spot < -100 and f_oi <= -35000:
            t_s = f"、內資投信承接 +{t_spot:.0f}億" if (t_spot or 0) > 15 else ""
            flow_bits.append(f"外資撤出 {abs(f_spot):.0f}億＋期貨避險空單 {abs(f_oi)/10000:.1f}萬口{t_s}")
        elif f_spot > 100 and f_oi > -20000:
            flow_bits.append(f"外資回流 +{f_spot:.0f}億（期貨 {f_oi:+,d}口），資金轉寬鬆")
        else:
            flow_bits.append(f"外資進出中性（現貨 {f_spot:+.0f}億、期貨 {f_oi:+,d}口）")
    elif f_oi is not None:
        flow_bits.append(f"外資期貨避險部位 {f_oi:+,d}口")

    war_regs = list(dict.fromkeys(w["tag"] for w in data["news"]["war"]))[:3]
    hedge_parts = [x for x in [
        f"VIX {vix['price']:.1f}" if vix and vix.get("price") else "",
        f"油 ${oil['price']:.0f}" if oil and oil.get("price") else "",
        f"地緣{'/'.join(war_regs)}" if war_regs else "",
    ] if x]
    if hedge_parts:
        flow_bits.append("避險情緒" + ("升溫" if (vix and (vix.get("price") or 0) >= 20) else "平穩") + f"（{'｜'.join(hedge_parts)}）")

    # 2. 總體經濟數據分析（美國＋台灣＋今日專題核心判讀）
    macro_bits: list[str] = []
    cpi_v, ppi_v, pce_v = bls.get("cpi", {}).get("yoy"), bls.get("ppi", {}).get("yoy"), bea.get("core_pce", {}).get("yoy")
    gdp_v, unemp_v, nf_v = bea.get("gdp", {}).get("val"), bls.get("unemp", {}).get("val"), bls.get("nonfarm_k", {}).get("diff")
    g_parts = [x for x in [
        f"GDP {_fmt_num(gdp_v, '+.1f', '%')}" if gdp_v is not None else "",
        f"失業 {_fmt_num(unemp_v, '.1f', '%')}" if unemp_v is not None else "",
        f"非農 {_fmt_num(nf_v, '+.0f', 'K')}" if nf_v is not None else "",
    ] if x]
    i_parts = [x for x in [
        f"CPI {_fmt_num(cpi_v, '.2f', '%')}" if cpi_v is not None else "",
        f"核心PCE {_fmt_num(pce_v, '.2f', '%')}" if pce_v is not None else "",
        f"PPI {_fmt_num(ppi_v, '.2f', '%')}" if ppi_v is not None else "",
    ] if x]
    g_str = f"（{'、'.join(g_parts)}）" if g_parts else ""
    i_str = f"（{'、'.join(i_parts)}）" if i_parts else ""

    if (ppi_v or 0) >= 3.5 or (cpi_v or 0) >= 3.0 or (pce_v or 0) >= 2.8:
        macro_bits.append(f"美國實體穩{g_str}但通膨偏黏{i_str}，壓縮降息空間")
    elif (unemp_v or 0) >= 4.5:
        macro_bits.append(f"美國就業降溫（失業率 {unemp_v:.1f}%），通膨緩解但須防放緩")
    elif g_parts or i_parts:
        macro_bits.append(f"美國溫和擴張{g_str}{i_str}，朝軟著陸發展")

    cyc = tw_m.get("cycle")
    exp_v, semi_v = tw_m.get("export", {}).get("yoy"), tw_m.get("semi_imp", {}).get("yoy")
    if cyc:
        exp_s = f"、出口 {_fmt_num(exp_v, '+.1f', '%')}" if exp_v is not None else ""
        if cyc["signal"] == "紅" and cyc.get("ratio_down", 0) >= 3:
            macro_bits.append(f"台灣連 {cyc['streak']} 紅燈({cyc['score']}分){exp_s}，但領先÷落後連 {cyc['ratio_down']} 降，景氣步入高原中後段")
        elif cyc["signal"] == "藍":
            macro_bits.append(f"台灣亮藍燈({cyc['score']}分)，處景氣谷底區，長線具佈局價值")
        else:
            macro_bits.append(f"台灣{cyc['signal']}燈({cyc['score']}分){exp_s}，景氣擴張穩健")

    tk = data["theme_key"]
    if tk == "inflation" and ppi_v is not None:
        macro_bits.append(f"專題：上游 PPI({ppi_v:.2f}%) 高於 CPI，留意成本傳導")
    elif tk == "labor" and bls.get("jolts_m", {}).get("val") is not None:
        macro_bits.append(f"專題：JOLTS 職缺 {bls['jolts_m']['val']:.2f}M 仍穩，Fed 不急降息")
    elif tk == "yields" and tr.get("spread_10_2") is not None:
        macro_bits.append(f"專題：美債曲線半年上移（10Y-2Y {tr['spread_10_2']:+.2f}%），高利率抽緊資金")
    elif tk == "growth" and bea.get("saving_rate", {}).get("val") is not None:
        macro_bits.append(f"專題：儲蓄率降至 {bea['saving_rate']['val']:.1f}%，留意消費續航力")
    elif tk == "debt_breadth" and fis.get("debt_t") is not None:
        macro_bits.append(f"專題：美債達 ${fis['debt_t']:.2f}兆，發債供給使長端利率易漲難跌")

    # 3. 操作方式（資產配置與進場節奏，不談短線價位）
    if s["risk"] >= 5:
        method = "採「防禦收息＋分批慢買」：現金／短債拉高至 4～5 成、零槓桿，股票僅用定期定額或拉回分批承接大型核心資產；待「通膨降溫＋美債回落＋外資回流」再拉高持股。"
    elif s["risk"] >= 3:
        method = "採「股債均衡＋紀律分批」：維持約 6 成核心股＋4 成現金／債券，不重押、依總經節奏分批定期定額。"
    else:
        method = "採「核心長抱＋逢回加碼」：總經與資金友善，維持 7～8 成核心部位（市值型／績優股），留 2～3 成現金逢回承接。"

    vip_items = data.get("vip", {}).get("items", [])
    vip_line = ""
    if vip_items:
        top_v = vip_items[0]
        short_v = top_v["title"][:44] + ("…" if len(top_v["title"]) > 44 else "")
        vip_line = f"🗣️ 大人物動向（{top_v['tag']}）：{short_v}"

    out_lines = [
        f"☀️【09:30 早報｜總經數據與資金情勢】{data['date_str']}",
        "",
        f"💰 情勢與資金：{'；'.join(flow_bits)}。",
        f"🧭 總經分析：{'；'.join(macro_bits)}。",
        f"🎯 操作方式（{s['level']}）：{method}",
    ]
    if vip_line:
        out_lines.append(vip_line)
    out_lines.extend(["", "👇 下方依序附 3 張數據圖表（含近 7 日經濟數據圖）與大人物／新聞卡"])
    return "\n".join(out_lines)


def build_afternoon_commentary(data: dict[str, Any]) -> str:
    mac = data["markets"]["macro_assets"]
    vix, twd, dxy, oil = _find(mac, "^VIX"), _find(mac, "TWD=X"), _find(mac, "DX-Y.NYB"), _find(mac, "CL=F")
    twse, taifex = data["twse"], data["taifex"]
    f_spot = twse.get("institutional", {}).get("foreign")
    t_spot = twse.get("institutional", {}).get("trust")
    m_diff = twse.get("margin", {}).get("diff_bn")
    f_oi = taifex.get("tx_oi", {}).get("外資及陸資", {}).get("net_oi")
    pcr = taifex.get("pcr", {}).get("oi_ratio")

    flow_bits = []
    if f_spot is not None:
        flow_bits.append(f"外資現貨 {'賣超 ' + str(abs(int(round(f_spot)))) if f_spot < 0 else '買超 +' + str(int(round(f_spot)))}億")
    if t_spot is not None:
        flow_bits.append(f"投信 {t_spot:+.0f}億")
    if f_oi is not None:
        flow_bits.append(f"外資期貨淨口數 {f_oi:+,d}口")
    if pcr is not None:
        flow_bits.append(f"選擇權 P/C 比 {pcr:.1f}%")
    if m_diff is not None:
        flow_bits.append(f"融資 {m_diff:+.1f}億")
    if twd and twd.get("price"):
        flow_bits.append(f"台幣 {twd['price']:.2f}")

    # Check if Taiwan released any macro data today (within 12h)
    tw_rel = [r for r in data.get("recent_released", []) if r["country"] == "TW" and data["ts"] - r["ts"] <= 12 * 3600]
    if tw_rel:
        tw_data_s = "；".join(f"{r['title']} 公布 {r['actual']}（前值 {r['previous']}）" for r in tw_rel[:3])
    else:
        next_tw = [e for e in data.get("econ_calendar", []) if e["country"] == "TW"][:2]
        tw_data_s = ("今日無新增台灣官方總經公布；下個台灣數據：" + "、".join(f"{e['date_lbl']} {e['title']}" for e in next_tw)) if next_tw else "今日無新增台灣官方總經數據，資金面依最新法人與匯市變化追蹤"

    # Allocation stance adjustment based on afternoon chips
    if (f_oi is not None and f_oi <= -40000) or (f_spot is not None and f_spot <= -150):
        act = "外資避險與匯出壓力仍在，維持防禦配置（現金／短債 4～5 成）、分批慢買不開槓桿。"
    elif f_spot is not None and f_spot >= 100 and (f_oi is None or f_oi > -20000):
        act = "外資資金回流改善，可依原定定期定額與核心配置節奏穩步承接。"
    else:
        act = "台灣資金動向偏中性整理，維持既定股債配置與分批紀律即可。"

    new_cnt = len(data["vip"].get("items", [])) + len(data["news"].get("finance", [])) + len(data["news"].get("war", []))
    fresh_note = f"（已自動過濾早報重複內容，共收錄 {new_cnt} 則午間新增動態）" if new_cnt else "（午間暫無新增重磅頭條，早報重複內容已自動隱藏）"
    eu_bits = [x for x in [f"VIX {vix['price']:.1f}" if vix else "", f"美元 {dxy['price']:.1f}" if dxy else "", f"油 ${oil['price']:.0f}" if oil else ""] if x]

    return "\n".join([
        f"🌇【16:30 盤後報｜台灣最新資金與數據更新】{data['date_str']}",
        "",
        f"💰 台灣最新資金：{'、'.join(flow_bits) if flow_bits else '待交易所更新'}。",
        f"🇹🇼 台灣數據／亞歐盤：{tw_data_s}" + (f"；亞歐避險（{'｜'.join(eu_bits)}）。" if eu_bits else "。"),
        f"🎯 配置檢核：{act}",
        "",
        f"👇 下方附「台灣盤後資金圖」與午間新增動態卡{fresh_note}",
    ])


def build_evening_commentary(data: dict[str, Any]) -> str:
    mac = data["markets"]["macro_assets"]
    vix, dxy, gold, oil = _find(mac, "^VIX"), _find(mac, "DX-Y.NYB"), _find(mac, "GC=F"), _find(mac, "CL=F")
    tr = data.get("us_macro", {}).get("treasury", {})
    y10 = tr.get("y10")

    # 1. Recently released US/EU data (last 18h)
    us_rel = [r for r in data.get("recent_released", []) if r["country"] in ("US", "EU") and data["ts"] - r["ts"] <= 18 * 3600]
    if us_rel:
        rel_str = "；".join(
            f"{r['country_lbl']}{r['title']} 實際 {r['actual']}" + (f" vs 預期 {r['forecast']}（{r['beat']}）" if r["forecast"] != "—" else f"（前值 {r['previous']}）")
            for r in us_rel[:3]
        )
    else:
        rel_str = "今晚尚未有新公布的歐美重磅經濟數據"

    # 2. Upcoming countdown within next 28 hours (e.g., 23:00 tonight or tomorrow night)
    soon = [e for e in data.get("econ_calendar", []) if e["ts"] - data["ts"] <= 30 * 3600][:3]
    if soon:
        soon_str = "；".join(f"{e['date_lbl']} {e['country_lbl']}{e['title']}" + (f"（預 {e['forecast']}／前 {e['previous']}）" if e["forecast"] != "—" else "") for e in soon)
    else:
        nxt = data.get("econ_calendar", [])[:3]
        soon_str = ("接下來重點數據：" + "、".join(f"{e['date_lbl']} {e['country_lbl']}{e['title']}" for e in nxt)) if nxt else "近期暫無排定重大歐美數據公布"

    # 3. US session funding & hedge pulse
    pulse_bits = [x for x in [
        f"美債10Y {y10:.2f}%" if y10 is not None else "",
        f"美元指數 {dxy['price']:.1f}" if dxy and dxy.get("price") else "",
        f"VIX {vix['price']:.1f}" if vix and vix.get("price") else "",
        f"金 ${gold['price']:,.0f}" if gold and gold.get("price") else "",
        f"油 ${oil['price']:.1f}" if oil and oil.get("price") else "",
    ] if x]

    vip_items = data.get("vip", {}).get("items", [])
    vip_note = f"\n🗣️ 晚間新增大人物（{vip_items[0]['tag']}）：{vip_items[0]['title'][:42]}{'…' if len(vip_items[0]['title']) > 42 else ''}" if vip_items else ""

    if (y10 or 0) >= 4.5 or (vix and (vix.get("price") or 0) >= 20):
        stance = "美盤資金成本與避險情緒仍偏高，夜間維持防禦配置與現金緩衝，待數據與殖利率回落再加碼。"
    else:
        stance = "美盤資金與波動環境相對平穩，維持原有核心配置與分批紀律即可。"

    new_cnt = len(vip_items) + len(data["news"].get("finance", [])) + len(data["news"].get("war", []))
    fresh_note = f"（已過濾早／午報重複內容，收錄 {new_cnt} 則晚間新增快訊）" if new_cnt else "（晚間暫無新增重磅頭條，前兩報重複項目已自動濾除）"

    return "\n".join([
        f"🌙【22:30 晚報｜美盤數據開獎與資金脈動】{data['date_str']}",
        "",
        f"📊 今晚數據開獎：{rel_str}。",
        f"⏰ 接力倒數預告：{soon_str}。",
        f"💰 美盤資金脈動：{'｜'.join(pulse_bits)}。{stance}{vip_note}",
        "",
        f"👇 下方附「美盤資金與數據脈動圖」與晚間新增動態卡{fresh_note}",
    ])


# ===========================================================================
# 3. 高畫質視覺圖表生成器（3 張圖表）
# ===========================================================================
def _setup_matplotlib_cjk() -> Any:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    for path in ["/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"]:
        if os.path.exists(path):
            font_manager.fontManager.addfont(path)
            plt.rcParams["font.sans-serif"] = [font_manager.FontProperties(fname=path).get_name(), "DejaVu Sans"]
            break
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def _style_axes(axes: Any) -> None:
    for ax in axes.flat:
        ax.set_facecolor("#111827")
        ax.tick_params(colors="#94a3b8", labelsize=9)
        ax.grid(color="#1f2937", linestyle="--", linewidth=0.7, alpha=0.8)
        for sp in ax.spines.values():
            sp.set_color("#1e293b")


def generate_us_daily_focus_chart(plt: Any, data: dict[str, Any], out_path: Path) -> None:
    from matplotlib.patches import FancyBboxPatch
    BG, CARD, GRID, TXT, MUTED = "#0b1120", "#111827", "#1f2937", "#f8fafc", "#94a3b8"
    RED, GREEN, BLUE, GOLD, PURPLE, ORANGE = "#ef4444", "#22c55e", "#38bdf8", "#facc15", "#c084fc", "#fb923c"
    tk, usm = data["theme_key"], data["us_macro"]
    bh, beah, fis = usm.get("bls_hist", {}), usm.get("bea_hist", {}), usm.get("fiscal", {})
    bls, bea, tr = usm.get("bls", {}), usm.get("bea", {}), usm.get("treasury", {})

    fig, axes = plt.subplots(3, 2, figsize=(13.2, 11.4), dpi=130, facecolor=BG, gridspec_kw={"height_ratios": [1.0, 1.0, 1.18]})
    fig.suptitle(f"美國深度經濟專題 ＋ 近 7 日重要經濟數據預告圖｜{data['date_str']}", color=TXT, fontsize=15.5, fontweight="bold", y=0.98)
    _style_axes(axes)

    def draw_kpi_grid(ax: Any, title: str, cards: list[tuple[str, str, str, str]]) -> None:
        ax.grid(False)
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.set_title(title, color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
        for i, (ct, cv, cs, cc) in enumerate(cards[:4]):
            ci, ri = i % 2, 1 - (i // 2)
            x0, y0 = 0.02 + ci * 0.495, 0.06 + ri * 0.46
            ax.add_patch(FancyBboxPatch((x0, y0), 0.465, 0.39, boxstyle="round,pad=0.015,rounding_size=0.03", facecolor="#1e293b", edgecolor="#334155", linewidth=1.0))
            ax.text(x0 + 0.03, y0 + 0.29, ct, color=MUTED, fontsize=9.5, fontweight="bold")
            ax.text(x0 + 0.03, y0 + 0.15, str(cv), color=cc, fontsize=16, fontweight="bold")
            ax.text(x0 + 0.03, y0 + 0.045, cs, color=TXT, fontsize=8.8)

    if tk == "inflation":
        ax = axes[0, 0]
        for key, lbl, col, ls in [("cpi_yoy", "美國 CPI", RED, "-"), ("core_cpi_yoy", "核心 CPI", GOLD, "--")]:
            if ser := bh.get(key):
                ax.plot(range(len(ser)), [v for _, v in ser], color=col, linewidth=2.2, linestyle=ls, marker="o", markersize=3, label=f"{lbl} ({ser[-1][1]:.2f}%)")
                ax.set_xticks(range(0, len(ser), 3))
                ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 3)])
        if pce := beah.get("core_pce_yoy"):
            ax.plot(range(len(pce)), [v for _, v in pce], color=BLUE, linewidth=2.2, label=f"核心 PCE ({pce[-1][1]:.2f}%)")
        ax.axhline(2.0, color=GREEN, linestyle=":", linewidth=1.3, label="Fed 目標 2.0%")
        ax.set_title("美國消費者通膨三指標 18 個月走勢 (YoY %)", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
        ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left", ncol=2)

        ax = axes[0, 1]
        if ser := bh.get("ppi_yoy"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.bar(xs, vs, color=[RED if v >= 3.0 else (GOLD if v >= 2.0 else GREEN) for v in vs], width=0.65, alpha=0.9)
            ax.axhline(2.0, color=MUTED, linestyle="--", linewidth=1.0)
            ax.set_ylim(0, max(vs) * 1.16)
            ax.set_xticks(list(xs)[::3])
            ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 3)])
            for i in range(max(0, len(ser) - 3), len(ser)):
                ax.text(i, vs[i] + max(vs) * 0.03, f"{vs[i]:.1f}%", ha="center", color=TXT, fontsize=8.5, fontweight="bold")
        ax.set_title(f"上游壓力：美國生產者物價 PPI 年增率（最新 {bls.get('ppi', {}).get('yoy', '—')}%）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        ax = axes[1, 0]
        if ser := bh.get("wage_yoy"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.plot(xs, vs, color=PURPLE, linewidth=2.4, marker="o", markersize=3.5, label=f"平均時薪 YoY ({vs[-1]:.2f}%)")
            ax.fill_between(xs, vs, min(vs) * 0.9, color=PURPLE, alpha=0.14)
            ax.axhline(3.5, color=ORANGE, linestyle="--", linewidth=1.1, label="Fed 舒適區 ~3.5%")
            ax.set_xticks(list(xs)[::3])
            ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 3)])
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper right")
        ax.set_title(f"薪資通膨：美國非農平均時薪年增（現報 ${bls.get('wage', {}).get('hr', '—')}/hr）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        draw_kpi_grid(axes[1, 1], "通膨專題核心判讀卡", [
            ("美國 CPI / 核心CPI", f"{bls.get('cpi', {}).get('yoy', '—')}% / {bls.get('core_cpi', {}).get('yoy', '—')}%", "距離 Fed 2% 目標仍偏高" if (bls.get("cpi", {}).get("yoy") or 0) >= 3 else "溫和可控區間", RED),
            ("Fed 最看重：核心 PCE", f"{bea.get('core_pce', {}).get('yoy', '—')}%", f"資料月 {bea.get('core_pce', {}).get('ym', '')}", BLUE),
            ("上游 PPI / 薪資年增", f"{bls.get('ppi', {}).get('yoy', '—')}% / {bls.get('wage', {}).get('yoy', '—')}%", "觀察通膨是否二次傳導", GOLD),
            ("聯準會政策利率 EFFR", f"{usm.get('rates', {}).get('effr', '—')}%", f"10Y 美債 {tr.get('y10', '—')}%", PURPLE),
        ])

    elif tk == "labor":
        ax = axes[0, 0]
        if ser := bh.get("nonfarm_k"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.bar(xs, vs, color=[BLUE if v >= 150 else (GOLD if v >= 80 else RED) for v in vs], width=0.65, alpha=0.92)
            ax.axhline(100, color=ORANGE, linestyle="--", linewidth=1.0, label="景氣警戒線 100K")
            ax.set_xticks(list(xs)[::3])
            ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 3)])
            for i in range(max(0, len(ser) - 3), len(ser)):
                ax.text(i, vs[i] + max(vs) * 0.04, f"{vs[i]:+.0f}K", ha="center", color=TXT, fontsize=8.5, fontweight="bold")
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
        ax.set_title(f"美國非農就業月增人數（最新 {_fmt_num(bls.get('nonfarm_k', {}).get('diff'), '+.0f')} 千人）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        ax = axes[0, 1]
        if ser := bh.get("unemp"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.plot(xs, vs, color=RED, linewidth=2.4, marker="o", markersize=3.5, label=f"失業率 ({vs[-1]:.1f}%)")
            ax.axhline(4.5, color=ORANGE, linestyle="--", linewidth=1.1, label="衰退警戒 4.5%")
            ax.set_xticks(list(xs)[::3])
            ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 3)])
            ax.set_ylabel("失業率 %", color=RED, fontsize=9)
            if lfpr := bh.get("lfpr"):
                ax2 = ax.twinx()
                ax2.tick_params(colors=BLUE, labelsize=8.5)
                for sp in ax2.spines.values():
                    sp.set_visible(False)
                ax2.plot(range(len(lfpr)), [v for _, v in lfpr], color=BLUE, linewidth=1.8, linestyle="--", label=f"勞參率 ({lfpr[-1][1]:.1f}%)")
                h1, l1 = ax.get_legend_handles_labels()
                h2, l2 = ax2.get_legend_handles_labels()
                ax.legend(h1 + h2, l1 + l2, facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8, loc="upper left")
        ax.set_title("美國失業率 vs 勞動參與率（就業結構體檢）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        ax = axes[1, 0]
        if ser := bh.get("jolts_m"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.plot(xs, vs, color=GOLD, linewidth=2.4, marker="s", markersize=3.5, label=f"JOLTS 職缺 ({vs[-1]:.2f}M)")
            ax.fill_between(xs, vs, min(vs) * 0.95, color=GOLD, alpha=0.14)
            ax.set_xticks(list(xs)[::3])
            ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 3)])
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper right")
        ax.set_title(f"企業招募需求：美國 JOLTS 職缺數（最新 {bls.get('jolts_m', {}).get('val', '—')} 百萬人）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        draw_kpi_grid(axes[1, 1], "就業市場核心判讀卡", [
            ("美國失業率", f"{bls.get('unemp', {}).get('val', '—')}%", f"資料月 {bls.get('unemp', {}).get('ym', '')}", GREEN if (bls.get("unemp", {}).get("val") or 5) < 4.5 else RED),
            ("非農月增就業", f"{_fmt_num(bls.get('nonfarm_k', {}).get('diff'), '+.0f')} 千人", "100K 以上屬穩健擴張", BLUE),
            ("JOLTS 職缺數", f"{bls.get('jolts_m', {}).get('val', '—')} 百萬", "反映企業真實招工熱度", GOLD),
            ("平均時薪年增", f"{bls.get('wage', {}).get('yoy', '—')}%", f"勞參率 {bls.get('lfpr', {}).get('val', '—')}%", PURPLE),
        ])

    elif tk == "yields":
        ax = axes[0, 0]
        yc = usm.get("yield_curves", {})
        if now_c := yc.get("now"):
            xs = range(len(now_c["labels"]))
            ax.plot(xs, now_c["values"], color=RED, linewidth=2.6, marker="o", markersize=5, label=f"最新 ({now_c['date']})")
            if m1 := yc.get("m1"):
                ax.plot(xs, m1["values"], color=GOLD, linewidth=1.8, linestyle="--", label=f"1個月前 ({m1['date']})")
            if m6 := yc.get("m6"):
                ax.plot(xs, m6["values"], color=BLUE, linewidth=1.6, linestyle=":", label=f"6個月前 ({m6['date']})")
            ax.set_xticks(list(xs))
            ax.set_xticklabels(now_c["labels"], color=TXT, fontsize=9.5)
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="lower right")
        ax.set_title("美國公債全天期殖利率曲線（1M → 30Y 結構對比）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        ax = axes[0, 1]
        th = usm.get("treasury_hist", [])
        if th:
            xt = range(len(th))
            sp10_2 = [h["y10"] - h["y2"] for h in th]
            sp10_3m = [h["y10"] - h["y3m"] for h in th if h.get("y3m") is not None]
            ax.plot(xt, sp10_2, color=GOLD, linewidth=2.2, label=f"10Y-2Y ({sp10_2[-1]:+.2f}%)")
            if len(sp10_3m) == len(th):
                ax.plot(xt, sp10_3m, color=BLUE, linewidth=1.8, linestyle="--", label=f"10Y-3M ({sp10_3m[-1]:+.2f}%)")
            ax.axhline(0, color=RED, linestyle="--", linewidth=1.1, label="倒掛警戒 0%")
            ax.fill_between(xt, sp10_2, 0, where=[v < 0 for v in sp10_2], color=RED, alpha=0.22, interpolate=True)
            ticks = list(range(0, len(th), max(1, len(th) // 5)))
            ax.set_xticks(ticks)
            ax.set_xticklabels([th[i]["date"] for i in ticks])
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
        ax.set_title("景氣衰退溫度計：美債 10Y-2Y 與 10Y-3M 利差", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        ax = axes[1, 0]
        if th:
            xt = range(len(th))
            ax.plot(xt, [h["y10"] for h in th], color=RED, linewidth=2.3, label=f"10Y ({_fmt_num(tr.get('y10'), '.2f', '%')})")
            ax.plot(xt, [h["y2"] for h in th], color=BLUE, linewidth=1.9, linestyle="--", label=f"2Y ({_fmt_num(tr.get('y2'), '.2f', '%')})")
            if effr := usm.get("rates", {}).get("effr"):
                ax.axhline(effr, color=GREEN, linestyle=":", linewidth=1.3, label=f"Fed EFFR ({effr:.2f}%)")
            ticks = list(range(0, len(th), max(1, len(th) // 5)))
            ax.set_xticks(ticks)
            ax.set_xticklabels([th[i]["date"] for i in ticks])
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
        ax.set_title("美債 10Y / 2Y vs Fed 政策利率走勢", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        draw_kpi_grid(axes[1, 1], "利率與流動性判讀卡", [
            ("10 年期美債殖利率", f"{_fmt_num(tr.get('y10'), '.2f', '%')}", f"日變動 {_fmt_num(tr.get('y10_bps'), '+.1f', ' bps')}", RED),
            ("2Y / 30Y 殖利率", f"{_fmt_num(tr.get('y2'), '.2f', '%')} / {_fmt_num(tr.get('y30'), '.2f', '%')}", "2Y 反映 Fed 降息預期", BLUE),
            ("10Y-2Y / 10Y-3M", f"{_fmt_num(tr.get('spread_10_2'), '+.2f', '%')} / {_fmt_num(tr.get('spread_10_3m'), '+.2f', '%')}", "正利差＝未倒掛", GOLD),
            ("Fed EFFR / SOFR", f"{_fmt_num(usm.get('rates', {}).get('effr'), '.2f', '%')} / {_fmt_num(usm.get('rates', {}).get('sofr'), '.2f', '%')}", "銀行間真實資金成本", GREEN),
        ])

    elif tk == "growth":
        ax = axes[0, 0]
        if ser := beah.get("gdp"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.bar(xs, vs, color=[GREEN if v >= 2.0 else (GOLD if v >= 0 else RED) for v in vs], width=0.62, alpha=0.92)
            ax.axhline(0, color=MUTED, linewidth=1.0)
            ax.set_ylim(min(0, min(vs)) * 1.18, max(vs) * 1.18)
            ax.set_xticks(list(xs)[::2])
            ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 2)], rotation=25)
            for i in range(max(0, len(ser) - 4), len(ser)):
                ax.text(i, vs[i] + max(vs) * 0.035, f"{vs[i]:+.1f}%", ha="center", color=TXT, fontsize=8.5, fontweight="bold")
        ax.set_title(f"美國實質 GDP 季增年率（最新 {_fmt_num(bea.get('gdp', {}).get('val'), '+.1f', '%')}｜{bea.get('gdp', {}).get('period', '')}）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        ax = axes[0, 1]
        if ser := beah.get("consumption"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.bar(xs, vs, color=BLUE, width=0.62, alpha=0.88)
            ax.axhline(2.0, color=GOLD, linestyle="--", linewidth=1.0, label="長期均線 ~2%")
            ax.set_ylim(min(0, min(vs)) * 1.18, max(vs) * 1.18)
            ax.set_xticks(list(xs)[::2])
            ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 2)], rotation=25)
            for i in range(max(0, len(ser) - 4), len(ser)):
                ax.text(i, vs[i] + max(vs) * 0.035, f"{vs[i]:+.1f}%", ha="center", color=TXT, fontsize=8.5, fontweight="bold")
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
        ax.set_title(f"GDP 七成引擎：美國個人消費季增年率（最新 {_fmt_num(bea.get('consumption', {}).get('val'), '+.1f', '%')}）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        ax = axes[1, 0]
        if ser := beah.get("saving_rate"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.plot(xs, vs, color=GOLD, linewidth=2.4, marker="o", markersize=3.5, label=f"個人儲蓄率 ({vs[-1]:.1f}%)")
            ax.fill_between(xs, vs, min(vs) * 0.9, color=GOLD, alpha=0.14)
            ax.axhline(5.0, color=MUTED, linestyle="--", linewidth=1.0, label="歷史常態參考 5%")
            ax.set_xticks(list(xs)[::3])
            ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 3)])
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper right")
        ax.set_title(f"消費者底氣：美國個人儲蓄率 18 月走勢（最新 {_fmt_num(bea.get('saving_rate', {}).get('val'), '.1f', '%')}）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        draw_kpi_grid(axes[1, 1], "美國成長與消費判讀卡", [
            ("實質 GDP 季增年率", _fmt_num(bea.get("gdp", {}).get("val"), "+.1f", "%"), f"季度 {bea.get('gdp', {}).get('period', '')}", GREEN),
            ("個人消費季增年率", _fmt_num(bea.get("consumption", {}).get("val"), "+.1f", "%"), "消費強勁＝軟著陸支撐", BLUE),
            ("美國個人儲蓄率", _fmt_num(bea.get("saving_rate", {}).get("val"), ".1f", "%"), "偏低代表靠信用支撐消費", GOLD),
            ("核心 PCE / 失業率", f"{_fmt_num(bea.get('core_pce', {}).get('yoy'), '.2f', '%')} / {_fmt_num(bls.get('unemp', {}).get('val'), '.1f', '%')}", "成長與通膨的拔河", RED),
        ])

    else:
        ax = axes[0, 0]
        if ser := fis.get("debt_hist_t"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.plot(xs, vs, color=RED, linewidth=2.4)
            ax.fill_between(xs, vs, min(vs) * 0.998, color=RED, alpha=0.16)
            ticks = list(range(0, len(ser), max(1, len(ser) // 5)))
            ax.set_xticks(ticks)
            ax.set_xticklabels([ser[i][0] for i in ticks])
        ax.set_title(f"美國聯邦國債總規模（最新 ${fis.get('debt_t', '—')} 兆美元）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        ax = axes[0, 1]
        if ser := fis.get("avg_rate_hist"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.plot(xs, vs, color=ORANGE, linewidth=2.4, marker="o", markersize=3.5)
            ax.fill_between(xs, vs, min(vs) * 0.98, color=ORANGE, alpha=0.14)
            ax.set_xticks(list(xs)[::3])
            ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 3)])
        ax.set_title(f"美國國債平均利息成本（最新 {fis.get('avg_rate', '—')}%）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        ax = axes[1, 0]
        idx, dts_b = data["markets"]["indices"], None
        for sym, lbl, col in [("^GSPC", "S&P 500 (大型股)", BLUE), ("^RUT", "羅素 2000 (中小內需)", GOLD), ("^NDX", "那斯達克 100", PURPLE)]:
            q = _find(idx, sym)
            if q and len(q["closes"]) >= 10:
                n = min(65, len(q["closes"]))
                base = q["closes"][-n]
                ax.plot(range(n), [(v / base - 1.0) * 100.0 for v in q["closes"][-n:]], color=col, linewidth=2.1, label=f"{lbl} ({_fmt_pct(q['pct_1d'])})")
                dts_b = q["dates"][-n:]
        ax.axhline(0, color=MUTED, linewidth=0.9, alpha=0.6)
        if dts_b:
            ticks = list(range(0, len(dts_b), max(1, len(dts_b) // 5)))
            ax.set_xticks(ticks)
            ax.set_xticklabels([dts_b[i] for i in ticks])
        ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
        ax.set_title("美股市場廣度：大型科技 vs 中小型內需 (60日%)", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        rut = _find(idx, "^RUT")
        est_int_t = f"~${(fis['debt_t'] * fis['avg_rate'] / 100.0):.2f} 兆/年" if (fis.get("debt_t") and fis.get("avg_rate")) else "—"
        dxy = _find(data["markets"]["macro_assets"], "DX-Y.NYB")
        draw_kpi_grid(axes[1, 1], "美國財政與市場廣度判讀卡", [
            ("美國國債總額", f"${fis.get('debt_t', '—')} 兆", f"統計日 {fis.get('debt_date', '')}", RED),
            ("美債平均利率 / 年息", f"{fis.get('avg_rate', '—')}%", f"估算年息支出 {est_int_t}", ORANGE),
            ("羅素 2000 (中小股)", f"{rut['price']:,.0f}" if rut else "—", f"日 {_fmt_pct(rut['pct_1d'])}｜5日 {_fmt_pct(rut['pct_5d'])}" if rut else "", GOLD),
            ("10Y 美債 / 美元指數", f"{tr.get('y10', '—')}%", f"DXY {dxy['price']:.1f}" if dxy else "", BLUE),
        ])

    # Row 2：近 7 日台美重要經濟數據視覺化日曆（左：公布時程卡｜右：市場預期 vs 前值變動圖）
    cal_items = data.get("econ_calendar", [])[:9]
    ax_tl = axes[2, 0]
    ax_tl.grid(False)
    ax_tl.set_xticks([])
    ax_tl.set_yticks([])
    for sp in ax_tl.spines.values():
        sp.set_visible(False)
    ax_tl.set_xlim(0, 1)
    ax_tl.set_ylim(0, 1)
    ax_tl.set_title("近 7 日台美重要經濟數據公布時程（台灣時間）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
    if cal_items:
        n_rows = len(cal_items)
        row_h = min(0.102, 0.92 / max(n_rows, 1))
        gap = (0.95 - row_h * n_rows) / max(n_rows - 1, 1) if n_rows > 1 else 0.0
        for i, ev in enumerate(cal_items):
            y0 = 0.965 - (i + 1) * row_h - i * gap
            yc = y0 + row_h * 0.5
            badge_col = RED if (ev["country"] == "US" and ev["tier"] >= 3) else (BLUE if ev["country"] == "TW" else ORANGE)
            ax_tl.add_patch(FancyBboxPatch((0.01, y0), 0.98, row_h * 0.88, boxstyle="round,pad=0.003,rounding_size=0.016", facecolor="#1e293b", edgecolor="#334155", linewidth=0.8))
            ax_tl.add_patch(FancyBboxPatch((0.01, y0), 0.012, row_h * 0.88, boxstyle="round,pad=0.0,rounding_size=0.006", facecolor=badge_col, edgecolor="none"))
            ax_tl.add_patch(FancyBboxPatch((0.032, y0 + row_h * 0.13), 0.13, row_h * 0.62, boxstyle="round,pad=0.003,rounding_size=0.011", facecolor=badge_col, edgecolor="none"))
            ax_tl.text(0.097, yc - 0.004, f"{ev.get('short_cc', ev['country'])}・{ev['tier_lbl']}", ha="center", va="center", color="#ffffff", fontsize=7.6, fontweight="bold")
            ax_tl.text(0.178, yc - 0.004, ev["date_lbl"], ha="left", va="center", color="#cbd5e1", fontsize=8.1, fontweight="bold")
            t_show = ev["title"][:12] + ("…" if len(ev["title"]) > 12 else "")
            ax_tl.text(0.422, yc - 0.004, t_show, ha="left", va="center", color=TXT, fontsize=8.6, fontweight="bold")
            val_parts = []
            if ev.get("forecast") and ev["forecast"] != "—":
                val_parts.append(f"預 {ev['forecast']}")
            if ev.get("previous") and ev["previous"] != "—":
                val_parts.append(f"前 {ev['previous']}")
            val_s = " / ".join(val_parts) if val_parts else "待公布"
            ax_tl.text(0.976, yc - 0.004, val_s, ha="right", va="center", color=GOLD if val_parts else MUTED, fontsize=8.0, fontweight="bold")
    else:
        ax_tl.text(0.5, 0.5, "未來 7 日暫無排定重大經濟數據公布", ha="center", va="center", color=MUTED, fontsize=11)

    ax_cmp = axes[2, 1]
    cmp_items = []
    for ev in cal_items:
        fn, pn = ev.get("forecast_num"), ev.get("previous_num")
        if fn is not None and pn is not None and abs(pn) > 1e-6:
            dp = (fn - pn) / abs(pn) * 100.0
            cmp_items.append((ev, dp))
    if cmp_items:
        cmp_items = cmp_items[:8]
        ypos = list(range(len(cmp_items)))
        lbls = [f"{ev['date_lbl'][:5]} {ev['title'].replace(' ', '')[:10]}" for ev, _ in cmp_items]
        raw_d = [dp for _, dp in cmp_items]
        # Nonlinear signed bar length so both -45% and -0.9% remain visually clear while labels show exact values
        plot_v = [(1.0 if d >= 0 else -1.0) * (min(abs(d), 60.0) ** 0.65) if abs(d) > 0.05 else 0.0 for d in raw_d]
        cols = [RED if d > 0.05 else (GREEN if d < -0.05 else MUTED) for d in raw_d]
        ax_cmp.barh(ypos, plot_v, color=cols, height=0.56, alpha=0.9)
        ax_cmp.axvline(0, color=MUTED, linewidth=1.1, linestyle="--")
        ax_cmp.set_yticks(ypos)
        ax_cmp.set_yticklabels(lbls, color=TXT, fontsize=8.8, fontweight="bold")
        ax_cmp.invert_yaxis()
        lim = max([abs(v) for v in plot_v] + [3.0]) * 2.15
        ax_cmp.set_xlim(-lim, lim)
        ax_cmp.set_xticks([-lim * 0.62, 0, lim * 0.62])
        ax_cmp.set_xticklabels(["← 預期較前值回落", "持平", "預期較前值走高 →"], color=MUTED, fontsize=8.5)
        for y, pv, d, (ev, _) in zip(ypos, plot_v, raw_d, cmp_items):
            d_txt = "持平" if abs(d) < 0.05 else f"{d:+.1f}%"
            note = f"{ev['previous']}→{ev['forecast']} ({d_txt})"
            if pv >= 0:
                ax_cmp.text(pv + lim * 0.04, y, note, va="center", ha="left", color=TXT, fontsize=8.2, fontweight="bold")
            else:
                ax_cmp.text(pv - lim * 0.04, y, note, va="center", ha="right", color=TXT, fontsize=8.2, fontweight="bold")
        ax_cmp.set_title("市場預期 vs 前值變動圖（紅升溫・綠降溫）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
    else:
        ax_cmp.grid(False)
        ax_cmp.set_xticks([])
        ax_cmp.set_yticks([])
        for sp in ax_cmp.spines.values():
            sp.set_visible(False)
        ax_cmp.text(0.5, 0.5, "本週數據暫無市場預期值可對比", ha="center", va="center", color=MUTED, fontsize=10.5)
        ax_cmp.set_title("市場預期 vs 前值變動圖", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

    plt.tight_layout(rect=[0.01, 0.015, 0.99, 0.955])
    fig.savefig(out_path, facecolor=BG)
    plt.close(fig)


def generate_charts(data: dict[str, Any], out_dir: Path) -> list[Path]:
    plt = _setup_matplotlib_cjk()
    from matplotlib.patches import FancyBboxPatch
    out_dir.mkdir(parents=True, exist_ok=True)
    BG, CARD, GRID, TXT, MUTED = "#0b1120", "#111827", "#1f2937", "#f8fafc", "#94a3b8"
    RED, GREEN, BLUE, GOLD, PURPLE = "#ef4444", "#22c55e", "#38bdf8", "#facc15", "#c084fc"
    idx, mac = data["markets"]["indices"], data["markets"]["macro_assets"]
    created: list[Path] = []

    # 圖 1：market_trend.png
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.2), dpi=130, facecolor=BG)
    fig.suptitle(f"台美大盤走勢、避險與法人籌碼戰情圖｜{data['generated_at']} (台灣時間)", color=TXT, fontsize=16, fontweight="bold", y=0.97)
    _style_axes(axes)

    ax = axes[0, 0]
    if twii := _find(idx, "^TWII"):
        n = min(65, len(twii["closes"]))
        x, c, m20, m60, dts = list(range(n)), twii["closes"][-n:], twii["ma20_series"][-n:], twii["ma60_series"][-n:], twii["dates"][-n:]
        ax.plot(x, c, color=BLUE, linewidth=2.3, label="收盤價")
        ax.plot(x, m20, color=GOLD, linewidth=1.5, linestyle="--", label="月線 20MA")
        ax.plot(x, m60, color=RED, linewidth=1.5, linestyle=":", label="季線 60MA")
        ax.fill_between(x, c, min(c) * 0.985, color=BLUE, alpha=0.08)
        ticks = list(range(0, n, max(1, n // 5)))
        ax.set_xticks(ticks)
        ax.set_xticklabels([dts[i] for i in ticks])
        ax.scatter([x[-1]], [c[-1]], color=RED if (twii["pct_1d"] or 0) >= 0 else GREEN, s=45, zorder=5)
        ax.set_title(f"台股加權 {twii['price']:,.0f} ({_fmt_pct(twii['pct_1d'])})｜季線乖離 {_fmt_pct(twii['bias_60'])}", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
        ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper right")

    ax = axes[0, 1]
    dts_u = None
    for sym, lbl, col in [("^GSPC", "S&P 500", BLUE), ("^SOX", "費城半導體", RED), ("TSM", "台積電ADR", GOLD)]:
        q = _find(idx, sym)
        if q and len(q["closes"]) >= 10:
            n = min(65, len(q["closes"]))
            base = q["closes"][-n]
            ax.plot(range(n), [(v / base - 1.0) * 100.0 for v in q["closes"][-n:]], color=col, linewidth=2.0, label=f"{lbl} ({_fmt_pct(q['pct_1d'])})")
            dts_u = q["dates"][-n:]
    ax.axhline(0, color=MUTED, linewidth=0.9, alpha=0.6)
    if dts_u:
        ticks = list(range(0, len(dts_u), max(1, len(dts_u) // 5)))
        ax.set_xticks(ticks)
        ax.set_xticklabels([dts_u[i] for i in ticks])
    ax.set_title("美股與半導體 60 日累計漲跌幅對比 (%)", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
    ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")

    ax = axes[1, 0]
    vix, gold, oil = _find(mac, "^VIX"), _find(mac, "GC=F"), _find(mac, "CL=F")
    if vix:
        n = min(65, len(vix["closes"]))
        xv, vc, dts_v = range(n), vix["closes"][-n:], vix["dates"][-n:]
        ax.plot(xv, vc, color=RED, linewidth=2.2, label=f"VIX {vix['price']:.1f}")
        ax.axhline(20, color="#fb923c", linestyle="--", linewidth=1.2, label="警戒線 20")
        ax.fill_between(xv, vc, 20, where=[v >= 20 for v in vc], color=RED, alpha=0.22, interpolate=True)
        ax.set_ylim(min(vc) * 0.88, max(vc) * 1.24)
        ticks = list(range(0, n, max(1, n // 5)))
        ax.set_xticks(ticks)
        ax.set_xticklabels([dts_v[i] for i in ticks])
        ax.set_ylabel("VIX 指數", color=RED, fontsize=9)
        ax2 = ax.twinx()
        ax2.tick_params(colors=GOLD, labelsize=8.5)
        for sp in ax2.spines.values():
            sp.set_visible(False)
        ax2_vals = []
        if gold and len(gold["closes"]) >= n:
            g_rel = [(v / gold["closes"][-n] - 1) * 100 for v in gold["closes"][-n:]]
            ax2.plot(xv, g_rel, color=GOLD, linewidth=1.6, alpha=0.9, label=f"黃金 {_fmt_pct(gold['pct_1d'])}")
            ax2_vals.extend(g_rel)
        if oil and len(oil["closes"]) >= n:
            o_rel = [(v / oil["closes"][-n] - 1) * 100 for v in oil["closes"][-n:]]
            ax2.plot(xv, o_rel, color=PURPLE, linewidth=1.4, linestyle="-.", alpha=0.85, label=f"原油 ${oil['price']:.0f}")
            ax2_vals.extend(o_rel)
        if ax2_vals:
            lo, hi = min(ax2_vals), max(ax2_vals)
            span = max(hi - lo, 5.0)
            ax2.set_ylim(lo - span * 0.1, hi + span * 0.35)
        ax2.set_ylabel("金/油 60日漲跌%", color=GOLD, fontsize=8.5)
        h1, l1 = ax.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8, loc="upper left", ncol=2)
    ax.set_title("戰爭與市場避險雷達（VIX 恐慌＋黃金／原油）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

    ax = axes[1, 1]
    inst = data["twse"].get("institutional", {})
    bars_lbl, bars_val = [], []
    for k, lbl in [("foreign", "外資現貨(億)"), ("trust", "投信現貨(億)"), ("dealer_self", "自營自行(億)"), ("total", "三大合計(億)")]:
        if k in inst:
            bars_lbl.append(lbl)
            bars_val.append(inst[k])
    if (f_oi := data["taifex"].get("tx_oi", {}).get("外資及陸資", {}).get("net_oi")) is not None:
        bars_lbl.append("外資期貨(千口)")
        bars_val.append(round(f_oi / 1000.0, 1))
    if (t_oi := data["taifex"].get("tx_oi", {}).get("投信", {}).get("net_oi")) is not None:
        bars_lbl.append("投信期貨(千口)")
        bars_val.append(round(t_oi / 1000.0, 1))
    if bars_val:
        ypos = range(len(bars_lbl))
        ax.barh(ypos, bars_val, color=[RED if v >= 0 else GREEN for v in bars_val], height=0.58, alpha=0.9)
        ax.axvline(0, color=MUTED, linewidth=1.0)
        ax.set_yticks(ypos)
        ax.set_yticklabels(bars_lbl, color=TXT, fontsize=9.5)
        ax.invert_yaxis()
        mx = max(abs(v) for v in bars_val) or 10
        ax.set_xlim(-mx * 1.32, mx * 1.32)
        for y, v in zip(ypos, bars_val):
            ax.text(v + (mx * 0.04 if v >= 0 else -mx * 0.04), y, f"{v:+.1f}", va="center", ha="left" if v >= 0 else "right", color=TXT, fontsize=9.5, fontweight="bold")
    pcr = data["taifex"].get("pcr", {}).get("oi_ratio")
    ax.set_title(f"台股籌碼動向（紅買/多・綠賣/空）{f'｜P/C比 {pcr:.1f}%' if pcr is not None else ''}", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

    plt.tight_layout(rect=[0.01, 0.02, 0.99, 0.93])
    p1 = out_dir / "market_trend.png"
    fig.savefig(p1, facecolor=BG)
    plt.close(fig)
    created.append(p1)

    # 圖 2：macro_radar.png
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.2), dpi=130, facecolor=BG)
    fig.suptitle(f"台灣經濟（照舊全套）與台美核心總覽｜{data['generated_at']} (台灣時間)", color=TXT, fontsize=16, fontweight="bold", y=0.97)
    _style_axes(axes)

    ax = axes[0, 0]
    chist = data["tw_macro"].get("cycle_hist", [])
    if chist:
        sig_col = {"紅": "#ef4444", "黃紅": "#f97316", "綠": "#22c55e", "黃藍": "#eab308", "藍": "#3b82f6"}
        xs, scores = range(len(chist)), [h["score"] for h in chist]
        ax.bar(xs, scores, color=[sig_col.get(h["signal"], BLUE) for h in chist], width=0.68, alpha=0.92)
        for lv, col in [(38, "#ef4444"), (23, "#22c55e"), (16, "#3b82f6")]:
            ax.axhline(lv, color=col, linestyle="--", linewidth=0.9, alpha=0.65)
        ax.set_ylim(0, 48)
        ax.set_xticks(list(xs)[::2])
        ax.set_xticklabels([chist[i]["ym"] for i in range(0, len(chist), 2)], rotation=30, fontsize=8.5)
        for i in range(max(0, len(chist) - 4), len(chist)):
            ax.text(i, scores[i] + 1.0, str(scores[i]), ha="center", color=TXT, fontsize=8.5, fontweight="bold")
        cyc = data["tw_macro"]["cycle"]
        ax.set_title(f"台灣景氣燈號：{cyc['signal']}燈 {cyc['score']}分（連{cyc['streak']}月｜{cyc['ym']}）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

    ax = axes[0, 1]
    phist = data["tw_macro"].get("pmi_hist", [])
    if phist:
        xp, pmis = range(len(phist)), [p["pmi"] for p in phist]
        ax.plot(xp, pmis, color=BLUE, linewidth=2.3, marker="o", markersize=3.5, label=f"製造業 PMI ({pmis[-1]:.1f})")
        ax.axhline(50, color=MUTED, linestyle="--", linewidth=1.0, label="PMI 50 榮枯線")
        ax.set_xticks(list(xp)[::2])
        ax.set_xticklabels([phist[i]["ym"] for i in range(0, len(phist), 2)], rotation=30, fontsize=8.5)
        ax.set_ylabel("PMI", color=BLUE, fontsize=9)
        ax2 = ax.twinx()
        ax2.tick_params(colors=GOLD, labelsize=8.5)
        for sp in ax2.spines.values():
            sp.set_visible(False)
        ratios = [h["ratio"] for h in chist if h.get("ratio") is not None]
        if len(ratios) >= 4:
            ax2.plot(range(len(phist) - len(ratios), len(phist)), ratios, color=GOLD, linewidth=2.0, linestyle="--", label=f"領先÷落後 ({ratios[-1]:.1f})")
            ax2.set_ylabel("領先÷落後", color=GOLD, fontsize=9)
        h1, l1 = ax.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
    rd = data["tw_macro"].get("cycle", {}).get("ratio_down", 0)
    ax.set_title(f"台灣景氣動能：PMI 與 領先÷落後{f'（連{rd}月降）' if rd >= 2 else ''}", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

    ax = axes[1, 0]
    thist = data["us_macro"].get("treasury_hist", [])
    if thist:
        xt, y10s, y2s = range(len(thist)), [h["y10"] for h in thist], [h["y2"] for h in thist]
        ax.plot(xt, y10s, color=RED, linewidth=2.2, label=f"10Y 美債 ({y10s[-1]:.2f}%)")
        ax.plot(xt, y2s, color=BLUE, linewidth=1.8, linestyle="--", label=f"2Y 美債 ({y2s[-1]:.2f}%)")
        ax.fill_between(xt, y10s, y2s, color=RED, alpha=0.12)
        ticks = list(range(0, len(thist), max(1, len(thist) // 5)))
        ax.set_xticks(ticks)
        ax.set_xticklabels([thist[i]["date"] for i in ticks])
        ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
        ax.set_title(f"美國公債殖利率走勢｜10Y-2Y 利差 {_fmt_num(data['us_macro']['treasury'].get('spread_10_2'), '+.2f', '%')}", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

    ax = axes[1, 1]
    ax.grid(False)
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_title("台美核心經濟數據總覽（官方最新）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
    bls, bea, twm = data["us_macro"].get("bls", {}), data["us_macro"].get("bea", {}), data["tw_macro"]
    effr = data["us_macro"].get("rates", {}).get("effr")
    cards = [
        ("美國 CPI / 核心PCE", f"{_fmt_num(bls.get('cpi', {}).get('yoy'), '.2f', '%')} / {_fmt_num(bea.get('core_pce', {}).get('yoy'), '.2f', '%')}", f"PPI {_fmt_num(bls.get('ppi', {}).get('yoy'), '.2f', '%')}｜Fed {effr:.2f}%" if effr else "", RED),
        ("美國 GDP / 就業", f"GDP {_fmt_num(bea.get('gdp', {}).get('val'), '+.1f', '%')}" if "gdp" in bea else "—", f"失業 {_fmt_num(bls.get('unemp', {}).get('val'), '.1f', '%')}｜非農 {_fmt_num(bls.get('nonfarm_k', {}).get('diff'), '+.0f', 'K')}", BLUE),
        ("台灣海關出口 YoY", f"{twm['export']['yoy']:+.1f}%" if "export" in twm else "—", f"資料月 {twm.get('export', {}).get('ym', '')}", RED),
        ("半導體設備進口 YoY", f"{twm['semi_imp']['yoy']:+.1f}%" if "semi_imp" in twm else "—", "科技資本支出領先指標", GOLD),
        ("台灣工業生產 / 外銷動向", f"{twm['ipi']['yoy']:+.1f}%" if "ipi" in twm else "—", f"外銷訂單動向指數 {twm.get('export_order', '—')}", GREEN),
        ("台灣失業率 / M1B", f"{twm.get('unemp', '—')}%", f"M1B 貨幣年增 {twm['m1b']['yoy']:+.1f}%" if "m1b" in twm else "", PURPLE),
    ]
    for i, (ctitle, cval, csub, ccol) in enumerate(cards):
        col_i, row_i = i % 2, 2 - (i // 2)
        x0, y0 = 0.02 + col_i * 0.495, 0.04 + row_i * 0.32
        ax.add_patch(FancyBboxPatch((x0, y0), 0.465, 0.27, boxstyle="round,pad=0.015,rounding_size=0.03", facecolor="#1e293b", edgecolor="#334155", linewidth=1.0))
        ax.text(x0 + 0.025, y0 + 0.20, ctitle, color=MUTED, fontsize=9, fontweight="bold")
        ax.text(x0 + 0.025, y0 + 0.105, str(cval), color=ccol, fontsize=13.5, fontweight="bold")
        ax.text(x0 + 0.025, y0 + 0.03, csub, color=TXT, fontsize=8.2)

    plt.tight_layout(rect=[0.01, 0.02, 0.99, 0.93])
    p2 = out_dir / "macro_radar.png"
    fig.savefig(p2, facecolor=BG)
    plt.close(fig)
    created.append(p2)

    # 圖 3：us_daily_focus.png
    p3 = out_dir / "us_daily_focus.png"
    generate_us_daily_focus_chart(plt, data, p3)
    created.append(p3)
    return created


def generate_afternoon_chart(data: dict[str, Any], out_dir: Path) -> Path:
    plt = _setup_matplotlib_cjk()
    from matplotlib.patches import FancyBboxPatch
    out_dir.mkdir(parents=True, exist_ok=True)
    BG, CARD, GRID, TXT, MUTED = "#0b1120", "#111827", "#1f2937", "#f8fafc", "#94a3b8"
    RED, GREEN, BLUE, GOLD, PURPLE, ORANGE = "#ef4444", "#22c55e", "#38bdf8", "#facc15", "#c084fc", "#fb923c"
    mac = data["markets"]["macro_assets"]
    twd, vix, gold, oil = _find(mac, "TWD=X"), _find(mac, "^VIX"), _find(mac, "GC=F"), _find(mac, "CL=F")

    fig, axes = plt.subplots(2, 2, figsize=(13, 8.2), dpi=130, facecolor=BG)
    fig.suptitle(f"16:30 盤後專報｜台灣資金流向與亞歐盤避險更新（{data['generated_at']}）", color=TXT, fontsize=15.5, fontweight="bold", y=0.97)
    _style_axes(axes)

    # TL: Taiwan institutional spot & futures
    ax = axes[0, 0]
    inst = data["twse"].get("institutional", {})
    bars_lbl, bars_val = [], []
    for k, lbl in [("foreign", "外資現貨(億)"), ("trust", "投信現貨(億)"), ("dealer_self", "自營自行(億)"), ("total", "三大合計(億)")]:
        if k in inst:
            bars_lbl.append(lbl)
            bars_val.append(inst[k])
    if (f_oi := data["taifex"].get("tx_oi", {}).get("外資及陸資", {}).get("net_oi")) is not None:
        bars_lbl.append("外資期貨(千口)")
        bars_val.append(round(f_oi / 1000.0, 1))
    if (t_oi := data["taifex"].get("tx_oi", {}).get("投信", {}).get("net_oi")) is not None:
        bars_lbl.append("投信期貨(千口)")
        bars_val.append(round(t_oi / 1000.0, 1))
    if bars_val:
        ypos = range(len(bars_lbl))
        ax.barh(ypos, bars_val, color=[RED if v >= 0 else GREEN for v in bars_val], height=0.58, alpha=0.9)
        ax.axvline(0, color=MUTED, linewidth=1.0)
        ax.set_yticks(ypos)
        ax.set_yticklabels(bars_lbl, color=TXT, fontsize=9.5)
        ax.invert_yaxis()
        mx = max(abs(v) for v in bars_val) or 10
        ax.set_xlim(-mx * 1.35, mx * 1.35)
        for y, v in zip(ypos, bars_val):
            ax.text(v + (mx * 0.04 if v >= 0 else -mx * 0.04), y, f"{v:+.1f}", va="center", ha="left" if v >= 0 else "right", color=TXT, fontsize=9.5, fontweight="bold")
    pcr = data["taifex"].get("pcr", {}).get("oi_ratio")
    ax.set_title(f"台灣今日最新法人資金動向（紅買/多・綠賣/空）{f'｜P/C {pcr:.1f}%' if pcr is not None else ''}", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

    # TR: USD/TWD 60-day capital flow thermometer
    ax = axes[0, 1]
    if twd and len(twd["closes"]) >= 10:
        n = min(65, len(twd["closes"]))
        xs, vs, dts = range(n), twd["closes"][-n:], twd["dates"][-n:]
        ax.plot(xs, vs, color=GOLD, linewidth=2.4, label=f"美元/台幣 ({twd['price']:.2f})")
        ax.fill_between(xs, vs, min(vs) * 0.996, color=GOLD, alpha=0.14)
        ax.axhline(sum(vs) / len(vs), color=MUTED, linestyle="--", linewidth=1.0, label=f"60日均價 ({sum(vs)/len(vs):.2f})")
        lo_t, hi_t = min(vs), max(vs)
        sp_t = max(hi_t - lo_t, 0.1)
        ax.set_ylim(lo_t - sp_t * 0.12, hi_t + sp_t * 0.34)
        ticks = list(range(0, n, max(1, n // 5)))
        ax.set_xticks(ticks)
        ax.set_xticklabels([dts[i] for i in ticks])
        ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
    ax.set_title("外資匯出入溫度計：美元／台幣匯率 60 日走勢（走升＝台幣貶／資金外流）", color=TXT, fontsize=11, fontweight="bold", loc="left", pad=8)

    # BL: VIX + Gold + Oil hedge pulse
    ax = axes[1, 0]
    if vix and len(vix["closes"]) >= 10:
        n = min(65, len(vix["closes"]))
        xv, vc, dts_v = range(n), vix["closes"][-n:], vix["dates"][-n:]
        ax.plot(xv, vc, color=RED, linewidth=2.2, label=f"VIX {vix['price']:.1f}")
        ax.axhline(20, color=ORANGE, linestyle="--", linewidth=1.1, label="警戒線 20")
        ax.fill_between(xv, vc, 20, where=[v >= 20 for v in vc], color=RED, alpha=0.22, interpolate=True)
        ax.set_ylim(min(vc) * 0.88, max(vc) * 1.24)
        ticks = list(range(0, n, max(1, n // 5)))
        ax.set_xticks(ticks)
        ax.set_xticklabels([dts_v[i] for i in ticks])
        ax.set_ylabel("VIX 指數", color=RED, fontsize=9)
        ax2 = ax.twinx()
        ax2.tick_params(colors=GOLD, labelsize=8.5)
        for sp in ax2.spines.values():
            sp.set_visible(False)
        ax2_vals = []
        if gold and len(gold["closes"]) >= n:
            g_rel = [(v / gold["closes"][-n] - 1) * 100 for v in gold["closes"][-n:]]
            ax2.plot(xv, g_rel, color=GOLD, linewidth=1.6, label=f"黃金 {_fmt_pct(gold['pct_1d'])}")
            ax2_vals.extend(g_rel)
        if oil and len(oil["closes"]) >= n:
            o_rel = [(v / oil["closes"][-n] - 1) * 100 for v in oil["closes"][-n:]]
            ax2.plot(xv, o_rel, color=PURPLE, linewidth=1.4, linestyle="-.", label=f"原油 ${oil['price']:.0f}")
            ax2_vals.extend(o_rel)
        if ax2_vals:
            lo, hi = min(ax2_vals), max(ax2_vals)
            span = max(hi - lo, 5.0)
            ax2.set_ylim(lo - span * 0.1, hi + span * 0.35)
        h1, l1 = ax.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8, loc="upper left", ncol=2)
    ax.set_title("亞歐盤避險與通膨風向（VIX ＋ 黃金／原油）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

    # BR: Afternoon KPI card
    ax = axes[1, 1]
    ax.grid(False)
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_title("盤後資金流向與籌碼體檢卡", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
    m_bal = data["twse"].get("margin", {}).get("bal_bn")
    m_diff = data["twse"].get("margin", {}).get("diff_bn")
    f_spot = inst.get("foreign")
    t_spot = inst.get("trust")
    cards = [
        ("外資現貨 / 投信現貨", f"{_fmt_num(f_spot, '+.0f', '億')} / {_fmt_num(t_spot, '+.0f', '億')}", "外資動向決定資金水位", RED if (f_spot or 0) >= 0 else GREEN),
        ("外資台指期淨口數", f"{_fmt_num(f_oi, '+,d', '口')}", f"選擇權 P/C 比 {_fmt_num(pcr, '.1f', '%')}", GREEN if (f_oi or 0) <= -35000 else BLUE),
        ("大盤融資餘額 / 增減", f"{_fmt_num(m_bal, ',.0f', '億')}", f"日變動 {_fmt_num(m_diff, '+.1f', '億')}", GOLD),
        ("美元/台幣 匯率", f"{twd['price']:.2f}" if twd and twd.get("price") else "—", "32.3 以上偏向資金外流", ORANGE),
    ]
    for i, (ct, cv, cs, cc) in enumerate(cards):
        ci, ri = i % 2, 1 - (i // 2)
        x0, y0 = 0.02 + ci * 0.495, 0.06 + ri * 0.46
        ax.add_patch(FancyBboxPatch((x0, y0), 0.465, 0.39, boxstyle="round,pad=0.015,rounding_size=0.03", facecolor="#1e293b", edgecolor="#334155", linewidth=1.0))
        ax.text(x0 + 0.03, y0 + 0.29, ct, color=MUTED, fontsize=9.5, fontweight="bold")
        ax.text(x0 + 0.03, y0 + 0.15, str(cv), color=cc, fontsize=14.5, fontweight="bold")
        ax.text(x0 + 0.03, y0 + 0.045, cs, color=TXT, fontsize=8.8)

    plt.tight_layout(rect=[0.01, 0.02, 0.99, 0.93])
    out_path = out_dir / "afternoon_funds.png"
    fig.savefig(out_path, facecolor=BG)
    plt.close(fig)
    return out_path


def generate_evening_chart(data: dict[str, Any], out_dir: Path) -> Path:
    plt = _setup_matplotlib_cjk()
    from matplotlib.patches import FancyBboxPatch
    out_dir.mkdir(parents=True, exist_ok=True)
    BG, CARD, GRID, TXT, MUTED = "#0b1120", "#111827", "#1f2937", "#f8fafc", "#94a3b8"
    RED, GREEN, BLUE, GOLD, PURPLE, ORANGE = "#ef4444", "#22c55e", "#38bdf8", "#facc15", "#c084fc", "#fb923c"
    mac = data["markets"]["macro_assets"]
    dxy, vix, gold, oil = _find(mac, "DX-Y.NYB"), _find(mac, "^VIX"), _find(mac, "GC=F"), _find(mac, "CL=F")
    tr = data.get("us_macro", {}).get("treasury", {})
    effr = data.get("us_macro", {}).get("rates", {}).get("effr")

    fig, axes = plt.subplots(2, 2, figsize=(13, 8.2), dpi=130, facecolor=BG)
    fig.suptitle(f"22:30 晚報｜美盤資金脈動與歐美數據開獎・倒數圖（{data['generated_at']}）", color=TXT, fontsize=15.5, fontweight="bold", y=0.97)
    _style_axes(axes)

    # TL: Recently released data (last 24h) OR US funding rate KPI card when quiet
    ax = axes[0, 0]
    ax.grid(False)
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    rel = data.get("recent_released", [])[:6]
    if rel:
        ax.set_title("近 24 小時已公布經濟數據開獎（實際 vs 預期）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
        n_r = len(rel)
        rh = min(0.145, 0.90 / max(n_r, 1))
        gap = (0.94 - rh * n_r) / max(n_r - 1, 1) if n_r > 1 else 0.0
        for i, r in enumerate(rel):
            y0 = 0.96 - (i + 1) * rh - i * gap
            yc = y0 + rh * 0.5
            bcol = RED if r["beat"] == "高於預期" else (GREEN if r["beat"] == "低於預期" else BLUE)
            beat_s = {"高於預期": "高於", "低於預期": "低於", "符合預期": "符合", "已公布": "公布"}.get(r["beat"], "公布")
            ax.add_patch(FancyBboxPatch((0.01, y0), 0.98, rh * 0.88, boxstyle="round,pad=0.004,rounding_size=0.02", facecolor="#1e293b", edgecolor="#334155", linewidth=0.9))
            ax.add_patch(FancyBboxPatch((0.025, y0 + rh * 0.15), 0.14, rh * 0.58, boxstyle="round,pad=0.003,rounding_size=0.012", facecolor=bcol, edgecolor="none"))
            ax.text(0.095, yc - 0.004, f"{r['short_cc']}・{beat_s}", ha="center", va="center", color="#ffffff", fontsize=8.0, fontweight="bold")
            ax.text(0.185, yc - 0.004, r["title"][:13], ha="left", va="center", color=TXT, fontsize=9.0, fontweight="bold")
            val_s = f"實 {r['actual']} / 預 {r['forecast']}" if r["forecast"] != "—" else f"實 {r['actual']} / 前 {r['previous']}"
            ax.text(0.975, yc - 0.004, val_s, ha="right", va="center", color=GOLD, fontsize=8.6, fontweight="bold")
    else:
        ax.set_title("美盤即時利率與資金環境（近 24H 無重大新數據）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
        cards = [
            ("10Y 美債殖利率", f"{_fmt_num(tr.get('y10'), '.2f', '%')}", f"2Y {_fmt_num(tr.get('y2'), '.2f', '%')}｜利差 {_fmt_num(tr.get('spread_10_2'), '+.2f', '%')}", RED),
            ("Fed 政策利率 EFFR", f"{_fmt_num(effr, '.2f', '%')}", "資金基準定價", BLUE),
            ("美元指數 DXY", f"{dxy['price']:.2f}" if dxy and dxy.get("price") else "—", f"日 {_fmt_pct(dxy['pct_1d'])}" if dxy else "", GOLD),
            ("恐慌指數 VIX", f"{vix['price']:.1f}" if vix and vix.get("price") else "—", "20 以上屬警戒區", ORANGE),
        ]
        for i, (ct, cv, cs, cc) in enumerate(cards):
            ci, ri = i % 2, 1 - (i // 2)
            x0, y0 = 0.02 + ci * 0.495, 0.06 + ri * 0.46
            ax.add_patch(FancyBboxPatch((x0, y0), 0.465, 0.39, boxstyle="round,pad=0.015,rounding_size=0.03", facecolor="#1e293b", edgecolor="#334155", linewidth=1.0))
            ax.text(x0 + 0.03, y0 + 0.29, ct, color=MUTED, fontsize=9.5, fontweight="bold")
            ax.text(x0 + 0.03, y0 + 0.15, str(cv), color=cc, fontsize=15.5, fontweight="bold")
            ax.text(x0 + 0.03, y0 + 0.045, cs, color=TXT, fontsize=8.8)

    # TR: Upcoming countdown
    ax = axes[0, 1]
    ax.grid(False)
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_title("接下來重要經濟數據倒數（台灣時間）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)
    cal = data.get("econ_calendar", [])[:6]
    if cal:
        n_c = len(cal)
        ch = min(0.145, 0.90 / max(n_c, 1))
        gap = (0.94 - ch * n_c) / max(n_c - 1, 1) if n_c > 1 else 0.0
        for i, ev in enumerate(cal):
            y0 = 0.96 - (i + 1) * ch - i * gap
            yc = y0 + ch * 0.5
            bcol = RED if (ev["country"] == "US" and ev["tier"] >= 3) else (BLUE if ev["country"] == "TW" else ORANGE)
            ax.add_patch(FancyBboxPatch((0.01, y0), 0.98, ch * 0.88, boxstyle="round,pad=0.004,rounding_size=0.02", facecolor="#1e293b", edgecolor="#334155", linewidth=0.9))
            ax.add_patch(FancyBboxPatch((0.025, y0 + ch * 0.15), 0.135, ch * 0.58, boxstyle="round,pad=0.003,rounding_size=0.012", facecolor=bcol, edgecolor="none"))
            ax.text(0.092, yc - 0.004, f"{ev.get('short_cc', ev['country'])}・{ev['tier_lbl']}", ha="center", va="center", color="#ffffff", fontsize=7.8, fontweight="bold")
            ax.text(0.175, yc - 0.004, ev["date_lbl"], ha="left", va="center", color="#cbd5e1", fontsize=8.1, fontweight="bold")
            t_show = ev["title"][:14] + ("…" if len(ev["title"]) > 14 else "")
            ax.text(0.425, yc - 0.004, t_show, ha="left", va="center", color=TXT, fontsize=8.6, fontweight="bold")
            val_parts = [p for p in [f"預 {ev['forecast']}" if ev.get("forecast") and ev["forecast"] != "—" else "", f"前 {ev['previous']}" if ev.get("previous") and ev["previous"] != "—" else ""] if p]
            val_s = " / ".join(val_parts) if val_parts else "待公布"
            ax.text(0.975, yc - 0.004, val_s, ha="right", va="center", color=GOLD if val_parts else MUTED, fontsize=8.0, fontweight="bold")
    else:
        ax.text(0.5, 0.5, "近期暫無排定重大經濟數據公布", ha="center", va="center", color=MUTED, fontsize=10.5)

    # BL: DXY vs VIX 60-day
    ax = axes[1, 0]
    if dxy and len(dxy["closes"]) >= 10:
        n = min(65, len(dxy["closes"]))
        xd, vd, dts = range(n), dxy["closes"][-n:], dxy["dates"][-n:]
        ax.plot(xd, vd, color=BLUE, linewidth=2.2, label=f"美元指數 DXY ({dxy['price']:.1f})")
        lo_d, hi_d = min(vd), max(vd)
        sp_d = max(hi_d - lo_d, 0.5)
        ax.set_ylim(lo_d - sp_d * 0.12, hi_d + sp_d * 0.36)
        ax.set_ylabel("美元指數", color=BLUE, fontsize=9)
        ticks = list(range(0, n, max(1, n // 5)))
        ax.set_xticks(ticks)
        ax.set_xticklabels([dts[i] for i in ticks])
        if vix and len(vix["closes"]) >= n:
            ax2 = ax.twinx()
            ax2.tick_params(colors=RED, labelsize=8.5)
            for sp in ax2.spines.values():
                sp.set_visible(False)
            vv = vix["closes"][-n:]
            ax2.plot(xd, vv, color=RED, linewidth=1.8, linestyle="--", label=f"VIX ({vix['price']:.1f})")
            lo_v, hi_v = min(vv), max(vv)
            sp_v = max(hi_v - lo_v, 2.0)
            ax2.set_ylim(lo_v - sp_v * 0.12, hi_v + sp_v * 0.36)
            ax2.set_ylabel("VIX 恐慌", color=RED, fontsize=9)
            h1, l1 = ax.get_legend_handles_labels()
            h2, l2 = ax2.get_legend_handles_labels()
            ax.legend(h1 + h2, l1 + l2, facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left", ncol=2)
        else:
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
    ax.set_title("美盤資金風向：美元指數 DXY vs 恐慌指數 VIX (60日)", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

    # BR: Gold vs WTI Oil 60-day
    ax = axes[1, 1]
    if gold and len(gold["closes"]) >= 10:
        n = min(65, len(gold["closes"]))
        xg, vg, dts = range(n), gold["closes"][-n:], gold["dates"][-n:]
        ax.plot(xg, vg, color=GOLD, linewidth=2.2, label=f"黃金 ${gold['price']:,.0f}")
        lo_g, hi_g = min(vg), max(vg)
        sp_g = max(hi_g - lo_g, 20.0)
        ax.set_ylim(lo_g - sp_g * 0.12, hi_g + sp_g * 0.36)
        ax.set_ylabel("黃金 (USD)", color=GOLD, fontsize=9)
        ticks = list(range(0, n, max(1, n // 5)))
        ax.set_xticks(ticks)
        ax.set_xticklabels([dts[i] for i in ticks])
        if oil and len(oil["closes"]) >= n:
            ax2 = ax.twinx()
            ax2.tick_params(colors=PURPLE, labelsize=8.5)
            for sp in ax2.spines.values():
                sp.set_visible(False)
            vo = oil["closes"][-n:]
            ax2.plot(xg, vo, color=PURPLE, linewidth=1.8, linestyle="-.", label=f"WTI原油 ${oil['price']:.1f}")
            lo_o, hi_o = min(vo), max(vo)
            sp_o = max(hi_o - lo_o, 2.0)
            ax2.set_ylim(lo_o - sp_o * 0.12, hi_o + sp_o * 0.36)
            ax2.set_ylabel("原油 (USD)", color=PURPLE, fontsize=9)
            h1, l1 = ax.get_legend_handles_labels()
            h2, l2 = ax2.get_legend_handles_labels()
            ax.legend(h1 + h2, l1 + l2, facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left", ncol=2)
        else:
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
    ax.set_title("避險與二次通膨雷達：黃金 vs WTI 原油 (60日)", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

    plt.tight_layout(rect=[0.01, 0.02, 0.99, 0.93])
    out_path = out_dir / "evening_us_pulse.png"
    fig.savefig(out_path, facecolor=BG)
    plt.close(fig)
    return out_path


def _news_row(item: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {
        "type": "box", "layout": "vertical", "margin": "md", "paddingAll": "8px",
        "backgroundColor": "#f8fafc", "cornerRadius": "8px",
        "contents": [
            {"type": "box", "layout": "horizontal", "justifyContent": "center", "backgroundColor": item.get("color", "#0284c7"), "cornerRadius": "4px", "paddingStart": "6px", "paddingEnd": "6px", "paddingTop": "2px", "paddingBottom": "2px", "width": "98px",
             "contents": [{"type": "text", "text": item["tag"], "size": "xxs", "weight": "bold", "color": "#ffffff", "align": "center", "wrap": False}]},
            {"type": "text", "text": item["title"], "size": "xs", "weight": "bold", "color": "#0f172a", "wrap": True, "maxLines": 2, "margin": "xs"},
        ],
    }
    if item.get("url", "").startswith("http") and len(item["url"]) <= 950:
        row["action"] = {"type": "uri", "uri": item["url"]}
    return row


def build_flex_carousel(data: dict[str, Any]) -> dict[str, Any]:
    s = summarize_situation(data)
    idx, mac = data["markets"]["indices"], data["markets"]["macro_assets"]
    vix, dxy, twd, gold, oil = _find(mac, "^VIX"), _find(mac, "DX-Y.NYB"), _find(mac, "TWD=X"), _find(mac, "GC=F"), _find(mac, "CL=F")
    y10 = data["us_macro"].get("treasury", {}).get("y10")
    cyc = data["tw_macro"].get("cycle")

    def kpi_box(lbl: str, val: str, sub: str, col: str) -> dict[str, Any]:
        return {"type": "box", "layout": "vertical", "flex": 1, "paddingAll": "8px", "backgroundColor": "#f1f5f9", "cornerRadius": "8px",
                "contents": [{"type": "text", "text": lbl, "size": "xxs", "color": "#64748b"}, {"type": "text", "text": val, "size": "sm", "weight": "bold", "color": "#0f172a", "margin": "xs"}, {"type": "text", "text": sub, "size": "xxs", "weight": "bold", "color": col}]}

    b1 = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": s["color"], "paddingAll": "14px", "contents": [
            {"type": "text", "text": f"🧭 總經與資金情勢｜{data['date_str']}", "color": "#ffffff", "size": "sm", "weight": "bold"},
            {"type": "text", "text": s["level"], "color": "#ffffff", "size": "md", "weight": "bold", "margin": "xs"},
            {"type": "text", "text": f"🇺🇸 {data['theme_title']}", "color": "#fef9c3", "size": "xxs", "margin": "xs", "wrap": True},
        ]},
        "body": {"type": "box", "layout": "vertical", "spacing": "sm", "paddingAll": "14px", "contents": [
            {"type": "box", "layout": "horizontal", "spacing": "sm", "contents": [
                kpi_box("美債 10Y", f"{y10:.2f}%" if y10 is not None else "—", f"利差 {_fmt_num(data['us_macro'].get('treasury', {}).get('spread_10_2'), '+.2f', '%')}", "#dc2626" if (y10 or 0) >= 4.5 else "#0f172a"),
                kpi_box("台灣景氣燈號", f"{cyc['signal']}燈 {cyc['score']}分" if cyc else "—", f"連{cyc['streak']}月" if cyc else "—", "#dc2626" if (cyc and cyc["signal"] == "紅") else "#0284c7"),
            ]},
            {"type": "box", "layout": "horizontal", "spacing": "sm", "contents": [
                kpi_box("美元／台幣", f"{twd['price']:.2f}" if twd and twd.get("price") else "—", f"DXY {dxy['price']:.1f}" if dxy and dxy.get("price") else "匯率資金", "#0f172a"),
                kpi_box("避險 VIX", f"{vix['price']:.1f}" if vix else "—", f"油 ${oil['price']:.0f}" if oil and oil.get("price") else "避險水位", "#dc2626" if (vix and (vix["price"] or 0) >= 20) else "#16a34a"),
            ]},
            {"type": "separator", "margin": "md"},
            *[{"type": "text", "text": pt, "size": "xs", "color": "#1e293b", "wrap": True} for pt in s["points"]],
            {"type": "box", "layout": "vertical", "margin": "md", "paddingAll": "10px", "backgroundColor": "#fef3c7", "cornerRadius": "8px",
             "contents": [{"type": "text", "text": f"💡 操作方式：{s['advice']}", "size": "xs", "weight": "bold", "color": "#92400e", "wrap": True}]},
        ]},
    }
    vip_items = data.get("vip", {}).get("items", [])
    b_vip = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": "#312e81", "paddingAll": "14px", "contents": [
            {"type": "text", "text": "🗣️ 大人物社群與重磅發言（點看全文）", "color": "#ffffff", "size": "sm", "weight": "bold"},
            {"type": "text", "text": "川普 Truth 直譯・馬斯克 X・Fed・華爾街・科技巨頭", "color": "#c7d2fe", "size": "xxs", "margin": "xs"},
        ]},
        "body": {"type": "box", "layout": "vertical", "paddingAll": "12px", "contents": [_news_row(v) for v in vip_items] or [{"type": "text", "text": "近期暫無新增大人物重大發言", "size": "xs", "color": "#64748b"}]},
    }
    b2 = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": "#0f172a", "paddingAll": "14px", "contents": [
            {"type": "text", "text": "📰 多元財經焦點（點標題看全文）", "color": "#ffffff", "size": "sm", "weight": "bold"},
            {"type": "text", "text": "總經央行・美股科技・台股・匯債・原物料", "color": "#94a3b8", "size": "xxs", "margin": "xs"},
        ]},
        "body": {"type": "box", "layout": "vertical", "paddingAll": "12px", "contents": [_news_row(n) for n in data["news"]["finance"]] or [{"type": "text", "text": "暫無最新財經快訊", "size": "xs", "color": "#64748b"}]},
    }
    hedge = "｜".join(p for p in [f"黃金 ${gold['price']:,.0f}({_fmt_pct(gold['pct_1d'])})" if gold else "", f"原油 ${oil['price']:.1f}({_fmt_pct(oil['pct_1d'])})" if oil else ""] if p)
    b3 = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": "#7f1d1d", "paddingAll": "14px", "contents": [
            {"type": "text", "text": "🌍 戰爭與地緣政治雷達（點擊看全文）", "color": "#ffffff", "size": "sm", "weight": "bold"},
            {"type": "text", "text": hedge or "中東・俄烏・台海・美中關稅即時監控", "color": "#fecaca", "size": "xxs", "margin": "xs"},
        ]},
        "body": {"type": "box", "layout": "vertical", "paddingAll": "12px", "contents": [_news_row(n) for n in data["news"]["war"]] or [{"type": "text", "text": "近期暫無重大新增戰事頭條", "size": "xs", "color": "#64748b"}]},
    }

    y10_txt = f"美債10Y {y10:.2f}%" if y10 is not None else "台美總經"
    return {"type": "flex", "altText": f"{s['level']}｜{y10_txt}｜{data['theme_title']}"[:390], "contents": {"type": "carousel", "contents": [b1, b_vip, b2, b3]}}


def build_edition_flex(data: dict[str, Any], edition: str) -> dict[str, Any]:
    if edition == "morning":
        return build_flex_carousel(data)
    is_aft = edition == "afternoon"
    slot_lbl = "午間新增" if is_aft else "晚間新增"
    empty_lbl = "自早報以來暫無新增頭條（已自動過濾重複項目）" if is_aft else "自午報以來暫無新增頭條（已自動過濾重複項目）"
    vip_items = data.get("vip", {}).get("items", [])[:6]
    fin_items = data["news"].get("finance", [])[:6]
    war_items = data["news"].get("war", [])[:5]

    b_vip = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": "#312e81", "paddingAll": "14px", "contents": [
            {"type": "text", "text": f"🗣️ {slot_lbl}・大人物社群與發言", "color": "#ffffff", "size": "sm", "weight": "bold"},
            {"type": "text", "text": "只列本時段新出現動態・絕不重複前報", "color": "#c7d2fe", "size": "xxs", "margin": "xs"},
        ]},
        "body": {"type": "box", "layout": "vertical", "paddingAll": "12px", "contents": [_news_row(v) for v in vip_items] or [{"type": "text", "text": empty_lbl, "size": "xs", "color": "#64748b", "wrap": True}]},
    }
    b_fin = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": "#0f172a", "paddingAll": "14px", "contents": [
            {"type": "text", "text": f"📰 {slot_lbl}・財經與總經快訊", "color": "#ffffff", "size": "sm", "weight": "bold"},
            {"type": "text", "text": "只列本時段新出現新聞・點標題看全文", "color": "#94a3b8", "size": "xxs", "margin": "xs"},
        ]},
        "body": {"type": "box", "layout": "vertical", "paddingAll": "12px", "contents": [_news_row(n) for n in fin_items] or [{"type": "text", "text": empty_lbl, "size": "xs", "color": "#64748b", "wrap": True}]},
    }
    b_war = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": "#7f1d1d", "paddingAll": "14px", "contents": [
            {"type": "text", "text": f"🌍 {slot_lbl}・戰爭與地緣動態", "color": "#ffffff", "size": "sm", "weight": "bold"},
            {"type": "text", "text": "只列本時段新進展・不重複洗版", "color": "#fecaca", "size": "xxs", "margin": "xs"},
        ]},
        "body": {"type": "box", "layout": "vertical", "paddingAll": "12px", "contents": [_news_row(n) for n in war_items] or [{"type": "text", "text": empty_lbl, "size": "xs", "color": "#64748b", "wrap": True}]},
    }
    hdr = f"🌇 16:30 盤後更新｜{data['date_str']}" if is_aft else f"🌙 22:30 晚報更新｜{data['date_str']}"
    return {"type": "flex", "altText": hdr, "contents": {"type": "carousel", "contents": [b_vip, b_fin, b_war]}}


def _load_alert_state(state_path: Path | None, now_ts: int) -> dict[str, Any]:
    state: dict[str, Any] = {"sent_news": {}, "sent_shocks": {}}
    if state_path and state_path.exists():
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
            state["sent_news"] = {k: v for k, v in loaded.get("sent_news", {}).items() if isinstance(v, (int, float)) and now_ts - v < 24 * 3600}
            state["sent_shocks"] = {k: v for k, v in loaded.get("sent_shocks", {}).items() if isinstance(v, dict) and now_ts - v.get("ts", 0) < 12 * 3600}
        except Exception:
            pass
    return state


def build_breaking_alert(data: dict[str, Any], state_path: Path | None = None) -> tuple[list[dict[str, Any]] | None, dict[str, Any]]:
    now_ts = data["ts"]
    state = _load_alert_state(state_path, now_ts)
    fresh_cut = now_ts - int(2.5 * 3600)

    shocks: list[dict[str, Any]] = []
    shock_specs = [
        ("indices", "^TWII", "台股加權", 2.2, True),
        ("indices", "^SOX", "費城半導體", 3.5, True),
        ("indices", "^GSPC", "S&P 500", 2.0, True),
        ("indices", "^NDX", "那斯達克100", 2.5, True),
        ("indices", "TSM", "台積電ADR", 4.0, True),
        ("macro_assets", "CL=F", "WTI原油", 4.0, True),
        ("macro_assets", "GC=F", "黃金期貨", 2.5, True),
        ("macro_assets", "TWD=X", "美元/台幣", 1.0, True),
        ("macro_assets", "^VIX", "VIX恐慌", 15.0, False),
    ]
    for group, sym, name, th, both_dirs in shock_specs:
        q = _find(data["markets"][group], sym)
        if not q or q.get("mkt_ts", 0) < fresh_cut or q.get("pct_1d") is None:
            continue
        pct = q["pct_1d"]
        triggered = (abs(pct) >= th) if both_dirs else (pct >= th or (sym == "^VIX" and (q.get("price") or 0) >= 28.0))
        if not triggered:
            continue
        prev = state["sent_shocks"].get(sym)
        if prev and (now_ts - prev.get("ts", 0) < 6 * 3600) and abs(pct - prev.get("pct", 0)) < 2.0:
            continue
        shocks.append({"sym": sym, "name": name, "price": q["price"], "pct": pct})
        state["sent_shocks"][sym] = {"ts": now_ts, "pct": round(pct, 2)}

    # Filter instant breaking news against persistent 24h sent_news fingerprints
    new_brk: list[dict[str, Any]] = []
    sent_fps = list(state["sent_news"].keys())
    for item in data["news"].get("breaking_instant", []):
        fp = _norm_title(item["title"])[:24] or item["url"]
        if item["url"] in state["sent_news"] or fp in state["sent_news"]:
            continue
        if any(_is_similar_title(item["title"], old_fp) for old_fp in sent_fps):
            continue
        new_brk.append(item)
        state["sent_news"][fp] = now_ts
        state["sent_news"][item["url"]] = now_ts
        sent_fps.append(fp)
        if len(new_brk) >= 4:
            break

    if not shocks and not new_brk:
        return None, state

    # Build urgent red LINE Flex Alert Card (1 single LINE message object)
    headline_tag = new_brk[0]["tag"] if new_brk else "⚡ 市場劇烈波動警報"
    header_color = new_brk[0]["color"] if new_brk else "#dc2626"
    body_contents: list[dict[str, Any]] = []

    if new_brk:
        body_contents.append({"type": "text", "text": "🌍 最新突發事件（點擊看即時全文）", "size": "xs", "weight": "bold", "color": "#991b1b"})
        for n in new_brk:
            age_m = max(1, (now_ts - n["ts"]) // 60) if n.get("ts") else 0
            age_s = f"{age_m} 分鐘前" if age_m < 120 else f"{age_m // 60} 小時前"
            row: dict[str, Any] = {
                "type": "box", "layout": "vertical", "margin": "sm", "paddingAll": "8px",
                "backgroundColor": "#fef2f2", "cornerRadius": "8px",
                "contents": [
                    {"type": "box", "layout": "horizontal", "alignItems": "center", "contents": [
                        {"type": "box", "layout": "horizontal", "justifyContent": "center", "backgroundColor": n["color"], "cornerRadius": "4px", "paddingStart": "6px", "paddingEnd": "6px", "paddingTop": "2px", "paddingBottom": "2px", "flex": 0,
                         "contents": [{"type": "text", "text": n["tag"], "size": "xxs", "weight": "bold", "color": "#ffffff", "wrap": False}]},
                        {"type": "text", "text": f"{n.get('src', '快訊')}・{age_s}" if age_m else n.get("src", "快訊"), "size": "xxs", "color": "#64748b", "align": "end", "flex": 1},
                    ]},
                    {"type": "text", "text": n["title"], "size": "xs", "weight": "bold", "color": "#0f172a", "wrap": True, "maxLines": 3, "margin": "xs"},
                ],
            }
            if n.get("url", "").startswith("http") and len(n["url"]) <= 950:
                row["action"] = {"type": "uri", "uri": n["url"]}
            body_contents.append(row)

    if shocks:
        if body_contents:
            body_contents.append({"type": "separator", "margin": "md"})
        body_contents.append({"type": "text", "text": "⚡ 即時行情劇烈異動", "size": "xs", "weight": "bold", "color": "#9a3412", "margin": "sm"})
        for sh in shocks:
            col = "#dc2626" if sh["pct"] >= 0 else "#16a34a"
            body_contents.append({
                "type": "box", "layout": "horizontal", "margin": "xs",
                "contents": [
                    {"type": "text", "text": f"• {sh['name']}", "size": "xs", "weight": "bold", "color": "#0f172a", "flex": 2},
                    {"type": "text", "text": f"{sh['price']:,.2f} ({_fmt_pct(sh['pct'])})", "size": "xs", "weight": "bold", "color": col, "align": "end", "flex": 3},
                ],
            })

    # Compact live hedge snapshot footer
    idx, mac = data["markets"]["indices"], data["markets"]["macro_assets"]
    vix, gold, oil, sox = _find(mac, "^VIX"), _find(mac, "GC=F"), _find(mac, "CL=F"), _find(idx, "^SOX")
    snap_bits = [x for x in [
        f"VIX {vix['price']:.1f}" if vix else "",
        f"黃金 {_fmt_pct(gold['pct_1d'])}" if gold else "",
        f"原油 ${oil['price']:.1f}" if oil else "",
        f"費半 {_fmt_pct(sox['pct_1d'])}" if sox else "",
    ] if x]
    if snap_bits:
        body_contents.append({"type": "box", "layout": "vertical", "margin": "md", "paddingAll": "8px", "backgroundColor": "#f1f5f9", "cornerRadius": "8px", "contents": [
            {"type": "text", "text": "📊 避險即時快照：" + "｜".join(snap_bits), "size": "xxs", "color": "#334155", "wrap": True},
        ]})

    bubble = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": header_color, "paddingAll": "14px", "contents": [
            {"type": "text", "text": f"{headline_tag}｜即時快訊", "color": "#ffffff", "size": "md", "weight": "bold"},
            {"type": "text", "text": f"偵測時間：{data['generated_at']} (台灣時間)", "color": "#fee2e2", "size": "xxs", "margin": "xs"},
        ]},
        "body": {"type": "box", "layout": "vertical", "spacing": "xs", "paddingAll": "14px", "contents": body_contents},
    }
    alt_summary = new_brk[0]["title"] if new_brk else f"{shocks[0]['name']} {_fmt_pct(shocks[0]['pct'])}"
    return [{"type": "flex", "altText": f"🚨 即時快訊｜{alt_summary}"[:390], "contents": bubble}], state


def push_line_messages(messages: list[dict[str, Any]]) -> bool:
    token, user_id = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip(), os.getenv("LINE_USER_ID", "").strip()
    if not token:
        print("[LINE] 尚未設定 LINE_CHANNEL_ACCESS_TOKEN，略過推播。")
        return False
    endpoint, payload, label = (
        ("https://api.line.me/v2/bot/message/push", {"to": user_id, "messages": messages}, "push")
        if user_id else
        ("https://api.line.me/v2/bot/message/broadcast", {"messages": messages}, "broadcast")
    )
    req = urllib.request.Request(endpoint, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            print(f"[LINE] 推播成功（{label}，HTTP {resp.status}，含 {len(messages)} 個物件）")
            return True
    except urllib.error.HTTPError as exc:
        print(f"[LINE] 推播失敗（HTTP {exc.code}）：{exc.read().decode('utf-8', errors='ignore')}")
        return False


_DISCORD_CHART_TITLES: dict[str, str] = {
    "market_trend.png": "📊 資金與避險情緒趨勢",
    "macro_radar.png": "🌐 台美總經雷達",
    "us_daily_focus.png": "🇺🇸 美國總經專題與近7日財經行事曆",
    "afternoon_funds.png": "🌇 台股盤後資金流向",
    "evening_us_pulse.png": "🌙 美股盤前總經脈動",
}


def _extract_flex_lines(node: Any, out: list[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _extract_flex_lines(item, out)
        return
    if not isinstance(node, dict):
        return
    t = node.get("type")
    if t == "box":
        act = node.get("action") or {}
        if act.get("type") == "uri" and act.get("uri"):
            sub: list[str] = []
            _extract_flex_lines(node.get("contents", []), sub)
            uri = str(act["uri"]).strip()
            if sub:
                headline = sub[-1].replace("[", "「").replace("]", "」")
                if len(sub) >= 2:
                    meta = " · ".join(sub[:-1])
                    out.append(f"• **【{meta}】** [{headline}]({uri})")
                else:
                    out.append(f"• [{headline}]({uri})")
            return
    if t == "text":
        txt = str(node.get("text", "")).strip()
        if not txt:
            return
        act = node.get("action") or {}
        uri = act.get("uri", "") if act.get("type") == "uri" else ""
        if uri:
            safe_txt = txt.replace("[", "「").replace("]", "」")
            out.append(f"[{safe_txt}]({uri})")
        else:
            out.append(txt)
        return
    if t == "button":
        act = node.get("action") or {}
        if act.get("type") == "uri" and act.get("uri"):
            lbl = (act.get("label") or "查看來源").replace("[", "「").replace("]", "」")
            out.append(f"🔗 [{lbl}]({act['uri']})")
        return
    for key in ("contents", "header", "body", "footer"):
        if key in node:
            _extract_flex_lines(node[key], out)


def _post_discord_webhook(webhook_url: str, payload: dict[str, Any]) -> bool:
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; MacroReportBot/1.0)",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            print(f"[Discord] 推播成功（HTTP {resp.status}）")
            return True
    except urllib.error.HTTPError as exc:
        print(f"[Discord] 推播失敗（HTTP {exc.code}）：{exc.read().decode('utf-8', errors='ignore')}")
        return False
    except Exception as exc:
        print(f"[Discord] 推播例外：{exc}")
        return False


def push_discord_messages(messages: list[dict[str, Any]]) -> bool:
    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook_url:
        return False

    ok = True
    # 1. Text first (respects user preference: concise text before charts)
    for m in messages:
        if m.get("type") == "text":
            txt = str(m.get("text", "")).strip()
            while txt:
                chunk = txt[:1900]
                if len(txt) > 1900 and "\n" in chunk:
                    chunk = chunk.rsplit("\n", 1)[0]
                ok = _post_discord_webhook(webhook_url, {"content": chunk}) and ok
                txt = txt[len(chunk):].lstrip("\n")

    # 2. Chart images as clean embeds
    chart_embeds: list[dict[str, Any]] = []
    for m in messages:
        if m.get("type") == "image":
            img_url = str(m.get("originalContentUrl", "")).strip()
            if not img_url:
                continue
            fname = img_url.split("?")[0].rsplit("/", 1)[-1]
            chart_embeds.append({
                "title": _DISCORD_CHART_TITLES.get(fname, "📈 宏觀圖表"),
                "color": 0x1E40AF,
                "image": {"url": img_url},
            })
    if chart_embeds:
        ok = _post_discord_webhook(webhook_url, {"embeds": chart_embeds[:10]}) and ok

    # 3. Flex cards (daily carousel or 24/7 breaking alert bubble) as embeds
    flex_embeds: list[dict[str, Any]] = []
    for m in messages:
        if m.get("type") != "flex":
            continue
        contents = m.get("contents") or {}
        bubbles = contents.get("contents", []) if contents.get("type") == "carousel" else [contents]
        is_alert = contents.get("type") == "bubble"
        for b in bubbles:
            if not isinstance(b, dict):
                continue
            hdr_lines: list[str] = []
            _extract_flex_lines(b.get("header"), hdr_lines)
            body_lines: list[str] = []
            _extract_flex_lines(b.get("body"), body_lines)
            title = (hdr_lines[0] if hdr_lines else m.get("altText", "宏觀重點"))[:240]
            subtitle = " ｜ ".join(hdr_lines[1:]) if len(hdr_lines) > 1 else ""
            desc_parts = ([f"*{subtitle}*"] if subtitle else []) + body_lines
            # Truncate cleanly on line boundary so Markdown links never get cut mid-URL
            acc: list[str] = []
            total = 0
            for ln in desc_parts:
                if total + len(ln) + 1 > 3800:
                    break
                acc.append(ln)
                total += len(ln) + 1
            desc = "\n".join(acc).strip()
            if desc:
                flex_embeds.append({
                    "title": title,
                    "description": desc,
                    "color": 0xDC2626 if is_alert else 0x0F766E,
                })
    if flex_embeds:
        # Respect Discord's 6000-char total embed limit per webhook request
        batch: list[dict[str, Any]] = []
        batch_len = 0
        for emb in flex_embeds:
            elen = len(emb.get("title", "")) + len(emb.get("description", ""))
            if batch and (len(batch) >= 10 or batch_len + elen > 5400):
                ok = _post_discord_webhook(webhook_url, {"embeds": batch}) and ok
                batch, batch_len = [], 0
            batch.append(emb)
            batch_len += elen
        if batch:
            ok = _post_discord_webhook(webhook_url, {"embeds": batch}) and ok
    return ok


def _push_all_channels(messages: list[dict[str, Any]]) -> bool:
    line_ok = push_line_messages(messages)
    discord_ok = push_discord_messages(messages)
    return line_ok or discord_ok


EDITION_CHARTS: dict[str, tuple[str, ...]] = {
    "morning": ("market_trend.png", "macro_radar.png", "us_daily_focus.png"),
    "afternoon": ("afternoon_funds.png",),
    "evening": ("evening_us_pulse.png",),
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["all", "alert"], default="all")
    parser.add_argument("--edition", choices=["morning", "afternoon", "evening"], default="morning")
    parser.add_argument("--theme", choices=["auto", "inflation", "labor", "yields", "growth", "debt_breadth"], default="auto")
    parser.add_argument("--charts-dir", default="daily-report/charts")
    parser.add_argument("--image-base-url", default="")
    parser.add_argument("--generate-only", action="store_true")
    parser.add_argument("--payload-file", default="/tmp/line_payload.json")
    parser.add_argument("--send-payload", action="store_true")
    parser.add_argument("--state-file", default="daily-report/alert_state.json")
    parser.add_argument("--report-state-file", default="daily-report/report_state.json")
    args = parser.parse_args()
    chart_files = EDITION_CHARTS[args.edition]

    if args.send_payload:
        p = Path(args.payload_file)
        if not p.exists():
            print("[LINE] 無待發送 payload，結束。")
            return
        msgs = json.loads(p.read_text(encoding="utf-8"))
        if not msgs:
            return
        is_daily_carousel = any(m.get("type") == "flex" and m.get("contents", {}).get("type") == "carousel" for m in msgs)
        if args.image_base_url and is_daily_carousel:
            base, ts = args.image_base_url.rstrip("/"), int(time.time())
            img_msgs = [{"type": "image", "originalContentUrl": f"{base}/{fn}?v={ts}", "previewImageUrl": f"{base}/{fn}?v={ts}"} for fn in chart_files]
            text_msgs = [m for m in msgs if m.get("type") == "text"]
            flex_msgs = [m for m in msgs if m.get("type") == "flex"]
            msgs = (text_msgs + img_msgs + flex_msgs)[:5]
        if not _push_all_channels(msgs):
            raise SystemExit(1)
        return

    data = collect_all_data(mode=args.mode, theme_override=args.theme, edition=args.edition)
    if args.mode == "alert":
        state_path = Path(args.state_file) if args.state_file else None
        msgs, new_state = build_breaking_alert(data, state_path=state_path)
        if not msgs:
            print("[Alert] 目前無新增突發戰事、即時重大事件或極端行情異動，維持靜音。")
            return
        if args.generate_only:
            Path(args.payload_file).write_text(json.dumps(msgs, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[Alert] 偵測到突發事件，已輸出 payload 至 {args.payload_file}")
            return
        if not _push_all_channels(msgs):
            raise SystemExit(1)
        if state_path:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps(new_state, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[Alert] 已更新防重複狀態檔：{state_path}")
        return

    # Cross-edition deduplication so 09:30 / 16:30 / 22:30 never repeat the same headlines or VIP posts
    report_state_path = Path(args.report_state_file) if args.report_state_file else None
    seen_map = _load_report_state(report_state_path, data["ts"])
    if args.edition in ("afternoon", "evening"):
        fresh_cut = data["ts"] - 24 * 3600
        only_recent = lambda lst: [it for it in lst if not it.get("ts") or it["ts"] >= fresh_cut]
        data["vip"]["items"] = only_recent(_filter_unseen_items(data["vip"].get("items", []), seen_map))[:6]
        data["news"]["finance"] = only_recent(_filter_unseen_items(data["news"].get("finance", []), seen_map))[:6]
        data["news"]["war"] = only_recent(_filter_unseen_items(data["news"].get("war", []), seen_map))[:5]
    else:
        # Morning prefers overnight unseen items, with graceful fallback only if all lists were emptied (e.g. manual re-run)
        f_vip = _filter_unseen_items(data["vip"].get("items", []), seen_map)[:6]
        f_fin = _filter_unseen_items(data["news"].get("finance", []), seen_map)[:6]
        f_war = _filter_unseen_items(data["news"].get("war", []), seen_map)[:5]
        data["vip"]["items"] = f_vip if f_vip else data["vip"].get("items", [])[:3]
        data["news"]["finance"] = f_fin if f_fin else data["news"].get("finance", [])[:3]
        data["news"]["war"] = f_war if f_war else data["news"].get("war", [])[:3]

    out_dir = Path(args.charts_dir)
    if args.edition == "morning":
        generate_charts(data, out_dir)
        commentary_txt = build_narrative_commentary(data)
    elif args.edition == "afternoon":
        generate_afternoon_chart(data, out_dir)
        commentary_txt = build_afternoon_commentary(data)
    else:
        generate_evening_chart(data, out_dir)
        commentary_txt = build_evening_commentary(data)

    commentary_msg = {"type": "text", "text": commentary_txt}
    flex_msg = build_edition_flex(data, args.edition)
    if args.image_base_url:
        base, ts = args.image_base_url.rstrip("/"), data["ts"]
        img_msgs = [{"type": "image", "originalContentUrl": f"{base}/{fn}?v={ts}", "previewImageUrl": f"{base}/{fn}?v={ts}"} for fn in chart_files]
        msgs = [commentary_msg, *img_msgs, flex_msg]
    else:
        msgs = [commentary_msg, flex_msg]

    sent_batch = [*data["vip"].get("items", []), *data["news"].get("finance", []), *data["news"].get("war", [])]
    _record_sent_items(report_state_path, seen_map, sent_batch, data["ts"])

    if args.generate_only:
        Path(args.payload_file).write_text(json.dumps(msgs, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] [{args.edition}] 已生成：文字速讀 → {len(chart_files)} 張圖表 → 互動卡（本批記錄 {len(sent_batch)} 則防重複指紋）")
        return
    if not _push_all_channels(msgs):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
