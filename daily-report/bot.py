#!/usr/bin/env python3
"""
視覺化圖表＋每日輪替美國專題＋近 7 日經濟日曆＋白話盤勢解說＋24H 突發即時快訊 v6（單檔版）
每次例行推播（共 5 個 LINE 物件，只扣 1 則免費額度）：
  1. market_trend.png   ：台美大盤走勢＋月季線＋VIX油金戰爭避險＋台股法人籌碼
  2. macro_radar.png    ：台灣經濟數據照舊（景氣五色燈號、PMI/領先÷落後）＋美債2Y/10Y＋台美核心KPI
  3. us_daily_focus.png ：每日輪替「美國深度經濟專題圖」（週一通膨 / 週二就業 / 週三美債曲線 / 週四GDP消費 / 週五國債廣度）
  4. LINE Flex 4張互動卡片：今日情勢總評 ＋ 6 則多元財經 ＋ 5 則戰爭與地緣政治 ＋ 📅 近 7 日台美重要經濟數據公布日曆
  5. 🎙️ 今日盤勢與經濟局勢白話解說：盤面技術與籌碼、台美經濟、近一週數據前瞻、戰爭風險與操作策略
每 30 分鐘全天候（24/7）突發巡邏（--mode alert）：
  - 偵測即時戰爭爆發、重大央行／關稅／金融災變新聞與即時行情劇烈異動，內建 alert_state.json 防重複洗版；平常完全靜音。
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
    ("inflation rate yoy", "CPI 消費者物價年增"),
    ("inflation rate mom", "CPI 消費者物價月增"),
    ("producer prices index yoy", "PPI 生產者物價年增"),
    ("ppi yoy", "PPI 生產者物價年增"),
    ("ppi mom", "PPI 生產者物價月增"),
    ("core ppi", "核心 PPI 生產者物價"),
    ("ism manufacturing pmi", "ISM 製造業 PMI"),
    ("ism services pmi", "ISM 服務業 PMI"),
    ("s&p global manufacturing pmi", "S&P 製造業 PMI"),
    ("s&p global services pmi", "S&P 服務業 PMI"),
    ("nbs manufacturing pmi", "中國官方製造業 PMI"),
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


def fetch_us_macro() -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "treasury_hist": [], "yield_curves": {}, "treasury": {}, "rates": {}, "bls": {}, "bls_hist": {}, "bea": {}, "bea_hist": {}, "fiscal": {}}
    yr_now = datetime.now(tz=TZ_TW).year
    tenors = [("1 Mo", "1M"), ("3 Mo", "3M"), ("6 Mo", "6M"), ("1 Yr", "1Y"), ("2 Yr", "2Y"), ("5 Yr", "5Y"), ("10 Yr", "10Y"), ("30 Yr", "30Y")]

    for yr in (yr_now, yr_now - 1):
        try:
            url = f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{yr}/all?type=daily_treasury_yield_curve&field_tdr_date_value={yr}&page&_format=csv"
            rows = list(csv.DictReader(io.StringIO(_http_get(url, timeout=10).decode("utf-8-sig", errors="replace"))))
            if rows:
                hist = []
                for r in reversed(rows[:130]):
                    y3m, y2, y10 = _to_float(r.get("3 Mo")), _to_float(r.get("2 Yr")), _to_float(r.get("10 Yr"))
                    if y2 is not None and y10 is not None:
                        parts = r.get("Date", "").split("/")
                        hist.append({"date": f"{parts[0]}/{parts[1]}" if len(parts) >= 2 else r.get("Date", ""), "y3m": y3m, "y2": y2, "y10": y10})
                result["treasury_hist"] = hist
                extract = lambda row: {"date": row.get("Date", ""), "labels": [lbl for _, lbl in tenors], "values": [_to_float(row.get(k)) for k, _ in tenors]}
                result["yield_curves"] = {"now": extract(rows[0]), "m1": extract(rows[min(21, len(rows) - 1)]), "m6": extract(rows[min(125, len(rows) - 1)])}
                lat, prv = rows[0], (rows[1] if len(rows) > 1 else {})
                y3m, y2, y10, y30, p10 = _to_float(lat.get("3 Mo")), _to_float(lat.get("2 Yr")), _to_float(lat.get("10 Yr")), _to_float(lat.get("30 Yr")), _to_float(prv.get("10 Yr"))
                result["treasury"] = {
                    "date": lat.get("Date", ""), "y3m": y3m, "y2": y2, "y10": y10, "y30": y30,
                    "y10_bps": round((y10 - p10) * 100, 1) if (y10 is not None and p10 is not None) else None,
                    "spread_10_2": round(y10 - y2, 2) if (y10 is not None and y2 is not None) else None,
                    "spread_10_3m": round(y10 - y3m, 2) if (y10 is not None and y3m is not None) else None,
                }
                result["ok"] = True
                break
        except Exception:
            pass

    for k, url in [("effr", "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/2.json"), ("sofr", "https://markets.newyorkfed.org/api/rates/secured/sofr/last/2.json")]:
        try:
            d = json.loads(_http_get(url, timeout=8).decode("utf-8"))
            if d.get("refRates"):
                result["rates"][k] = d["refRates"][0].get("percentRate")
                result["ok"] = True
        except Exception:
            pass

    try:
        sids = ["CUSR0000SA0", "CUSR0000SA0L1E", "WPSFD4", "CES0500000003", "LNS14000000", "LNS11300000", "CES0000000001", "JTS000000000000000JOL"]
        payload = json.dumps({"seriesid": sids, "startyear": str(yr_now - 2), "endyear": str(yr_now)}).encode("utf-8")
        req = urllib.request.Request("https://api.bls.gov/publicAPI/v2/timeseries/data/", data=payload, headers={"Content-Type": "application/json", "User-Agent": HEADERS["User-Agent"]}, method="POST")
        with urllib.request.urlopen(req, timeout=12, context=_ssl_context(True)) as resp:
            bls = json.loads(resp.read().decode("utf-8"))
        if bls.get("status") == "REQUEST_SUCCEEDED":
            for s in bls.get("Results", {}).get("series", []):
                sid = s["seriesID"]
                pts_asc = list(reversed([(p["year"], p["period"][1:], v) for p in s.get("data", []) if p.get("period", "").startswith("M") and p.get("period") != "M13" and (v := _to_float(p.get("value"))) is not None]))
                if not pts_asc:
                    continue
                by_ym = {f"{y}-{m}": v for y, m, v in pts_asc}
                yoy_s = [(f"{y[2:]}/{m}", round((v / py - 1.0) * 100.0, 2)) for y, m, v in pts_asc if (py := by_ym.get(f"{int(y) - 1}-{m}"))][-18:]
                if sid == "CUSR0000SA0":
                    result["bls_hist"]["cpi_yoy"] = yoy_s
                    if yoy_s:
                        result["bls"]["cpi"] = {"ym": yoy_s[-1][0], "yoy": yoy_s[-1][1]}
                elif sid == "CUSR0000SA0L1E":
                    result["bls_hist"]["core_cpi_yoy"] = yoy_s
                    if yoy_s:
                        result["bls"]["core_cpi"] = {"ym": yoy_s[-1][0], "yoy": yoy_s[-1][1]}
                elif sid == "WPSFD4":
                    result["bls_hist"]["ppi_yoy"] = yoy_s
                    if yoy_s:
                        result["bls"]["ppi"] = {"ym": yoy_s[-1][0], "yoy": yoy_s[-1][1]}
                elif sid == "CES0500000003":
                    result["bls_hist"]["wage_yoy"] = yoy_s
                    if yoy_s:
                        result["bls"]["wage"] = {"ym": yoy_s[-1][0], "yoy": yoy_s[-1][1], "hr": pts_asc[-1][2]}
                elif sid == "LNS14000000":
                    ser = [(f"{y[2:]}/{m}", v) for y, m, v in pts_asc[-18:]]
                    result["bls_hist"]["unemp"], result["bls"]["unemp"] = ser, {"ym": ser[-1][0], "val": ser[-1][1]}
                elif sid == "LNS11300000":
                    ser = [(f"{y[2:]}/{m}", v) for y, m, v in pts_asc[-18:]]
                    result["bls_hist"]["lfpr"], result["bls"]["lfpr"] = ser, {"ym": ser[-1][0], "val": ser[-1][1]}
                elif sid == "CES0000000001":
                    diffs = [(f"{pts_asc[i][0][2:]}/{pts_asc[i][1]}", round(pts_asc[i][2] - pts_asc[i - 1][2], 0)) for i in range(1, len(pts_asc))][-18:]
                    result["bls_hist"]["nonfarm_k"] = diffs
                    if diffs:
                        result["bls"]["nonfarm_k"] = {"ym": diffs[-1][0], "diff": diffs[-1][1]}
                elif sid == "JTS000000000000000JOL":
                    ser = [(f"{y[2:]}/{m}", round(v / 1000.0, 2)) for y, m, v in pts_asc[-18:]]
                    result["bls_hist"]["jolts_m"], result["bls"]["jolts_m"] = ser, {"ym": ser[-1][0], "val": ser[-1][1]}
            result["ok"] = True
    except Exception:
        pass

    for key, path in [("gdp", "BEA/NIPA-T10101/A191RL-Q"), ("consumption", "BEA/NIPA-T10101/DPCERL-Q"), ("saving_rate", "BEA/NIPA-T20600/A072RC-M"), ("core_pce_idx", "BEA/NIPA-T20804/DPCCRG-M")]:
        try:
            d = json.loads(_http_get(f"https://api.db.nomics.world/v22/series/{path}?observations=1", timeout=8).decode("utf-8"))
            doc = d["series"]["docs"][0]
            pairs = [(p, float(v)) for p, v in zip(doc["period"], doc["value"]) if isinstance(v, (int, float))]
            if not pairs:
                continue
            if key == "core_pce_idx":
                by_ym = dict(pairs)
                yoy_ser = [(f"{ym[2:4]}/{ym[5:]}", round((val / py - 1.0) * 100.0, 2)) for ym, val in pairs if len(ym) == 7 and (py := by_ym.get(f"{int(ym[:4]) - 1}{ym[4:]}"))][-18:]
                result["bea_hist"]["core_pce_yoy"] = yoy_ser
                if yoy_ser:
                    result["bea"]["core_pce"] = {"ym": yoy_ser[-1][0], "yoy": yoy_ser[-1][1]}
            elif key == "saving_rate":
                ser = [(f"{p[2:4]}/{p[5:]}", round(v, 1)) for p, v in pairs[-18:]]
                result["bea_hist"]["saving_rate"], result["bea"]["saving_rate"] = ser, {"ym": ser[-1][0], "val": ser[-1][1]}
            else:
                ser = [(p[2:], round(v, 1)) for p, v in pairs[-12:]]
                result["bea_hist"][key], result["bea"][key] = ser, {"period": pairs[-1][0], "val": round(pairs[-1][1], 1)}
            result["ok"] = True
        except Exception:
            pass

    try:
        rows = json.loads(_http_get("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/accounting/od/debt_to_penny?sort=-record_date&page[size]=60", timeout=8).decode("utf-8")).get("data", [])
        if rows:
            ser = [(r["record_date"][5:].replace("-", "/"), round(float(r["tot_pub_debt_out_amt"]) / 1e12, 2)) for r in reversed(rows) if _to_float(r.get("tot_pub_debt_out_amt"))]
            result["fiscal"]["debt_hist_t"], result["fiscal"]["debt_t"], result["fiscal"]["debt_date"] = ser, ser[-1][1], rows[0]["record_date"]
    except Exception:
        pass
    try:
        rows = json.loads(_http_get("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/accounting/od/avg_interest_rates?filter=security_desc:eq:Total%20Interest-bearing%20Debt&sort=-record_date&page[size]=18", timeout=8).decode("utf-8")).get("data", [])
        if rows:
            ser = [(r["record_date"][2:7].replace("-", "/"), round(float(r["avg_interest_rate_amt"]), 2)) for r in reversed(rows) if _to_float(r.get("avg_interest_rate_amt"))]
            result["fiscal"]["avg_rate_hist"], result["fiscal"]["avg_rate"] = ser, ser[-1][1]
    except Exception:
        pass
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
    for cat, bucket, color in cnyes_cats:
        try:
            d = json.loads(_http_get(f"https://api.cnyes.com/media/api/v1/newslist/category/{cat}?limit=12", timeout=8).decode("utf-8"))
            for it in d.get("items", {}).get("data", []):
                if it.get("magazine") or it.get("columnists"):
                    continue
                title, nid, ts = (it.get("title") or "").strip(), it.get("newsId"), it.get("publishAt") or 0
                if not nid or not clean(title) or (ts and ts < now_ts - 72 * 3600):
                    continue
                url = f"https://news.cnyes.com/news/id/{nid}"
                brk = _match_breaking(title)
                if brk and ts >= now_ts - 3 * 3600:
                    breaking_candidates.append({"tag": brk[0], "color": brk[1], "title": title, "url": url, "ts": ts, "src": "鉅亨網"})
                if not alert_only:
                    if wm := war_match(title):
                        war_items.append({"tag": wm[0], "color": wm[1], "title": title, "url": url, "ts": ts, "score": wm[2] + 2})
                    if cat != "headline":
                        fin_buckets[bucket].append({"tag": bucket, "color": color, "title": title, "url": url, "ts": ts})
        except Exception:
            pass

    rss_feeds = [
        ("https://feeds.feedburner.com/rsscna/intworld", False, "中央社", False),
        ("https://feeds.feedburner.com/rsscna/mainland", False, "中央社", False),
        ("https://feeds.bbci.co.uk/zhongwen/trad/rss.xml", False, "BBC中文", False),
        ("https://feeds.feedburner.com/rsscna/finance", True, "中央社", False),
        ("https://news.google.com/rss/headlines/section/topic/WORLD?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", False, "國際快訊", True),
        ("https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", False, "財經快訊", True),
    ]
    for url_rss, is_fin, src_lbl, is_gnews in rss_feeds:
        try:
            root = ET.fromstring(_http_get(url_rss, timeout=8))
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
                    breaking_candidates.append({"tag": brk[0], "color": brk[1], "title": title, "url": link, "ts": ts, "src": src_lbl})
                if not alert_only:
                    if (wm := war_match(title)) and not is_gnews:
                        war_items.append({"tag": wm[0], "color": wm[1], "title": title, "url": link, "ts": ts, "score": wm[2] + 4})
                    elif is_fin:
                        fin_buckets["總經/央行"].append({"tag": "財經政策", "color": "#0284c7", "title": title, "url": link, "ts": ts})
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
    for _ in range(3):
        for bucket in ["總經/央行", "美股/科技", "台股焦點", "匯率/債市", "原物料/產業"]:
            for item in fin_buckets[bucket]:
                if not any(_is_similar_title(item["title"], s) for s in seen_f):
                    seen_f.append(item["title"])
                    finance_picked.append(item)
                    break
            if len(finance_picked) >= 6:
                break
        if len(finance_picked) >= 6:
            break

    war_items.sort(key=lambda x: (x["score"], x["ts"]), reverse=True)
    war_picked, seen_w, seen_reg = [], [], set()
    for item in war_items:
        if not any(_is_similar_title(item["title"], s) for s in seen_w) and (item["tag"] not in seen_reg or len(war_picked) >= 3):
            seen_w.append(item["title"])
            seen_reg.add(item["tag"])
            war_picked.append(item)
            if len(war_picked) >= 5:
                break
    for item in war_items:
        if len(war_picked) >= 5:
            break
        if not any(_is_similar_title(item["title"], s) for s in seen_w):
            seen_w.append(item["title"])
            war_picked.append(item)

    return {"finance": finance_picked[:6], "war": war_picked[:5], "breaking_instant": breaking_dedup}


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

            country_lbl, base_col = flag_map.get(cc, (cc, "#475569"))
            events.append({
                "ts": int(dt_tw.timestamp()),
                "country": cc,
                "country_lbl": country_lbl,
                "color": base_col if tier >= 3 else "#d97706",
                "tier": tier,
                "tier_lbl": "重磅" if tier >= 3 else "關鍵",
                "date_lbl": f"{dt_tw.strftime('%m/%d')}({TW_WEEKDAYS[dt_tw.weekday()]}) {dt_tw.strftime('%H:%M')}",
                "title": zh_title,
                "raw_title": raw_t,
                "forecast": _fmt_econ_val(it.get("forecast"), it.get("unit"), it.get("scale")),
                "previous": _fmt_econ_val(it.get("previous"), it.get("unit"), it.get("scale")),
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
                events.append({
                    "ts": int(dt_tw.timestamp()), "country": "US", "country_lbl": "🇺🇸 美國",
                    "color": "#dc2626" if tier >= 3 else "#d97706", "tier": tier,
                    "tier_lbl": "重磅" if tier >= 3 else "關鍵",
                    "date_lbl": f"{dt_tw.strftime('%m/%d')}({TW_WEEKDAYS[dt_tw.weekday()]}) {dt_tw.strftime('%H:%M')}",
                    "title": _translate_econ_title("US", it.get("title", "")), "raw_title": it.get("title", ""),
                    "forecast": it.get("forecast") or "—", "previous": it.get("previous") or "—",
                })
        except Exception:
            pass

    # Keep top 10 prioritized (US/TW tier 3 first, then tier 2), then sort chronologically
    events.sort(key=lambda x: (-x["tier"], 0 if x["country"] in ("US", "TW") else 1, x["ts"]))
    picked = events[:10]
    picked.sort(key=lambda x: (x["ts"], -x["tier"]))
    return picked


def collect_all_data(mode: str = "all", theme_override: str = "auto") -> dict[str, Any]:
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

    # Fast path for 24/7 breaking alert patrol (~3-5 seconds)
    if mode == "alert":
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_mkt, f_nws = ex.submit(fetch_all_markets), ex.submit(fetch_diversified_news, True)
            markets, news = f_mkt.result(15), f_nws.result(15)
        return {
            "ts": int(now.timestamp()), "generated_at": now.strftime("%Y-%m-%d %H:%M"), "date_str": now.strftime("%Y/%m/%d"),
            "mode": mode, "theme_key": theme_key, "theme_title": theme_title,
            "markets": markets, "twse": {"ok": False, "institutional": {}, "margin": {}, "turnover_bn": None},
            "taifex": {"ok": False, "tx_oi": {}, "pcr": {}}, "tw_macro": {"ok": False}, "us_macro": {"ok": False},
            "news": news, "econ_calendar": [],
        }

    twse_box: dict[str, Any] = {"data": {"ok": False, "institutional": {}, "margin": {}, "turnover_bn": None}}
    t_twse = threading.Thread(target=lambda: twse_box.__setitem__("data", fetch_twse_chips()), daemon=True)
    t_twse.start()
    with ThreadPoolExecutor(max_workers=6) as ex:
        f_mkt = ex.submit(fetch_all_markets)
        f_tai = ex.submit(fetch_taifex)
        f_twm = ex.submit(fetch_taiwan_macro)
        f_usm = ex.submit(fetch_us_macro)
        f_nws = ex.submit(fetch_diversified_news, False)
        f_cal = ex.submit(fetch_upcoming_econ_calendar, 7)
        markets, taifex, tw_macro, us_macro, news, econ_cal = (
            f_mkt.result(20), f_tai.result(20), f_twm.result(20), f_usm.result(20), f_nws.result(20), f_cal.result(15)
        )
    t_twse.join(timeout=8)
    return {
        "ts": int(now.timestamp()), "generated_at": now.strftime("%Y-%m-%d %H:%M"), "date_str": now.strftime("%Y/%m/%d"),
        "mode": mode, "theme_key": theme_key, "theme_title": theme_title,
        "markets": markets, "twse": twse_box["data"], "taifex": taifex, "tw_macro": tw_macro, "us_macro": us_macro,
        "news": news, "econ_calendar": econ_cal,
    }


def _find(items: list[dict[str, Any]], sym: str) -> dict[str, Any] | None:
    return next((x for x in items if x.get("symbol") == sym and x.get("ok")), None)


def _fmt_pct(v: float | None) -> str:
    return "—" if v is None else f"{'+' if v > 0 else ''}{v:.2f}%"


def _fmt_num(v: float | int | None, fmt: str = "+.1f", suffix: str = "") -> str:
    return "—" if v is None else f"{v:{fmt}}{suffix}"


def summarize_situation(data: dict[str, Any]) -> dict[str, Any]:
    idx, mac = data["markets"]["indices"], data["markets"]["macro_assets"]
    twii, sox = _find(idx, "^TWII"), _find(idx, "^SOX")
    vix, gold, oil = _find(mac, "^VIX"), _find(mac, "GC=F"), _find(mac, "CL=F")
    twse, taifex, tw_m, us_m = data["twse"], data["taifex"], data["tw_macro"], data["us_macro"]

    risk = 0
    if twii and (twii.get("bias_60") or 0) < 0:
        risk += 2
    if vix and (vix.get("price") or 0) >= 20:
        risk += 1
    if (f_oi := taifex.get("tx_oi", {}).get("外資及陸資", {}).get("net_oi")) is not None and f_oi <= -40000:
        risk += 2
    if (y10 := us_m.get("treasury", {}).get("y10")) is not None and y10 >= 4.5:
        risk += 1
    if (cyc := tw_m.get("cycle")) and cyc["signal"] == "紅" and cyc.get("ratio_down", 0) >= 3:
        risk += 1

    if risk >= 5:
        level, color, advice = "🔴 偏防禦・高波動警戒", "#dc2626", "反彈先看月線壓力，控管倉位、勿融資追高"
    elif risk >= 3:
        level, color, advice = "🟡 震盪整理・審慎操作", "#d97706", "多空訊號分歧，中性持股並緊盯季線與外資期貨"
    else:
        level, color, advice = "🟢 偏多穩健・順勢偏多", "#16a34a", "均線與波動結構健康，順勢持有留意美債變化"

    lines = []
    if twii:
        pos = "月季線下方" if (twii.get("bias_60") or 0) < 0 else ("季線上整理" if (twii.get("bias_20") or 0) < 0 else "月季線多頭")
        lines.append(f"📈 大盤：{pos}（距季線 {_fmt_pct(twii['bias_60'])}）｜費半 {_fmt_pct(sox['pct_1d']) if sox else '—'}")
    f_spot, pcr = twse.get("institutional", {}).get("foreign"), taifex.get("pcr", {}).get("oi_ratio")
    if f_oi is not None or f_spot is not None:
        lines.append("🏦 外資：" + "・".join(x for x in [f"現貨 {f_spot:+.0f}億" if f_spot is not None else "", f"期貨 {f_oi:+,d}口" if f_oi is not None else "", f"P/C {pcr:.0f}%" if pcr is not None else ""] if x))

    bls, bea, fis, tr = us_m.get("bls", {}), us_m.get("bea", {}), us_m.get("fiscal", {}), us_m.get("treasury", {})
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
    lines.append("🌍 戰爭避險：" + "・".join(x for x in [f"VIX {vix['price']:.1f}" if vix and vix.get("price") else "", f"金 {_fmt_pct(gold['pct_1d'])}" if gold else "", f"油 ${oil['price']:.0f}" if oil and oil.get("price") else "", f"焦點:{'、'.join(war_regs)}" if war_regs else "暫無升級"] if x))
    return {"level": level, "color": color, "advice": advice, "points": lines, "risk": risk}


# ===========================================================================
# 🆕 白話盤勢與經濟局勢解說生成器（文字闡述，搭配 3 張圖表一起讀）
# ===========================================================================
def build_narrative_commentary(data: dict[str, Any]) -> str:
    s = summarize_situation(data)
    idx, mac = data["markets"]["indices"], data["markets"]["macro_assets"]
    twii, tsmc, gspc, sox, tsm_adr, rut = (
        _find(idx, "^TWII"), _find(idx, "2330.TW"), _find(idx, "^GSPC"),
        _find(idx, "^SOX"), _find(idx, "TSM"), _find(idx, "^RUT"),
    )
    vix, gold, oil, twd = _find(mac, "^VIX"), _find(mac, "GC=F"), _find(mac, "CL=F"), _find(mac, "TWD=X")
    twse, taifex, tw_m, us_m = data["twse"], data["taifex"], data["tw_macro"], data["us_macro"]
    bls, bea, tr, fis = us_m.get("bls", {}), us_m.get("bea", {}), us_m.get("treasury", {}), us_m.get("fiscal", {})
    hour_tw = datetime.fromtimestamp(data["ts"], tz=TZ_TW).hour
    session_tag = "早盤前瞻" if hour_tw < 14 else "盤後解讀"

    # 1. 股票盤面解讀（台股技術＋台積電＋美股連動＋法人籌碼與匯率）
    stock_paras: list[str] = []
    if twii:
        p, m20, m60 = twii["price"], twii.get("ma20"), twii.get("ma60")
        p1, p5, dd = twii.get("pct_1d"), twii.get("pct_5d"), twii.get("dd_6m")
        tsmc_s = f"，權值指標台積電報 {tsmc['price']:,.0f} 元（{_fmt_pct(tsmc['pct_1d'])}）" if tsmc else ""
        if m20 and m60 and p < m20 and p < m60:
            reb = f"近 5 日雖出現 {_fmt_pct(p5)} 反彈，" if (p5 or 0) >= 2.0 else f"近 5 日走勢 {_fmt_pct(p5)}，"
            stock_paras.append(
                f"台股加權目前收 {p:,.0f} 點（日 {_fmt_pct(p1)}、距半年高點回檔 {_fmt_pct(dd)}）{tsmc_s}，整體仍落在月線（{m20:,.0f}）與季線（{m60:,.0f}）下方的修正架構。{reb}短線先以「跌深反彈」看待，後續必須帶量站回月線 {m20:,.0f} 點之上，盤勢才有機會轉強。"
            )
        elif m20 and m60 and p >= m60 and p < m20:
            stock_paras.append(
                f"台股收 {p:,.0f} 點（日 {_fmt_pct(p1)}）{tsmc_s}，雖跌破月線（{m20:,.0f}）但仍守在季線（{m60:,.0f}）上方，屬於中期多頭中的高檔震盪整理盤，季線可視為波段關鍵防守位。"
            )
        elif m20 and m60:
            stock_paras.append(
                f"台股收 {p:,.0f} 點（日 {_fmt_pct(p1)}）{tsmc_s}，穩站月線（{m20:,.0f}）與季線（{m60:,.0f}）之上，維持多頭排列格局，只要不爆量跌破月線都可偏多看待。"
            )
        else:
            stock_paras.append(f"台股加權最新報 {p:,.0f} 點（日 {_fmt_pct(p1)}）{tsmc_s}。")

    if sox and gspc:
        sox_1d, gspc_1d = sox.get("pct_1d") or 0, gspc.get("pct_1d") or 0
        adr_s = f"、台積電 ADR {_fmt_pct(tsm_adr['pct_1d'])}" if tsm_adr else ""
        if sox_1d >= 2.0:
            pos_note = "不過費半本身仍壓在季線之下，若早盤開高切忌盲目追價，先看權值股能否延續買氣。" if (sox.get("bias_60") or 0) < 0 else "科技多頭氣勢強勁，有助帶動台股電子權值續攻。"
            stock_paras.append(f"美股連動面，隔夜 S&P 500 {_fmt_pct(gspc_1d)}、費城半導體大漲 {_fmt_pct(sox_1d)}{adr_s}，明顯提振市場情緒；{pos_note}")
        elif sox_1d <= -2.0:
            stock_paras.append(f"美股隔夜承壓，S&P 500 {_fmt_pct(gspc_1d)}、費半重挫 {_fmt_pct(sox_1d)}{adr_s}，台股電子權值短線賣壓較重，建議先等盤中量縮止穩再評估。")
        else:
            stock_paras.append(f"美股隔夜走勢平穩（S&P 500 {_fmt_pct(gspc_1d)}、費半 {_fmt_pct(sox_1d)}{adr_s}），台股盤面將回歸內外資籌碼角力。")

    f_spot = twse.get("institutional", {}).get("foreign")
    t_spot = twse.get("institutional", {}).get("trust")
    f_oi = taifex.get("tx_oi", {}).get("外資及陸資", {}).get("net_oi")
    pcr = taifex.get("pcr", {}).get("oi_ratio")
    m_diff = twse.get("margin", {}).get("diff_bn")
    twd_s = f"搭配台幣匯率報 {twd['price']:.2f} 元（{'偏弱反映外資匯出壓力' if twd['price'] >= 32.3 else '相對持穩'}），" if twd and twd.get("price") else ""

    if f_spot is not None and f_oi is not None:
        if f_spot < -100 and f_oi <= -35000:
            trust_note = f"投信雖逢低承接 +{t_spot:.0f} 億護盤，" if (t_spot or 0) > 15 else ""
            marg_note = f"所幸融資同步減肥 {m_diff:+.1f} 億清洗浮額，" if (m_diff or 0) < -10 else ""
            pcr_note = f"選擇權 P/C 比僅 {pcr:.1f}%（偏空），" if (pcr is not None and pcr < 85) else ""
            stock_paras.append(
                f"籌碼面是目前最大壓力：外資現貨賣超 {abs(f_spot):.0f} 億，台指期更握有 {abs(f_oi):,} 口巨額淨空單，{pcr_note}{twd_s}{trust_note}{marg_note}屬於標準「外資避險偏空、內資逢低承接」的土洋對作盤，在外資空單明顯回補前，大盤上檔容易遇壓。"
            )
        elif f_spot > 100 and f_oi > -20000:
            stock_paras.append(
                f"籌碼面明顯轉多：外資現貨回補 +{f_spot:.0f} 億、期貨淨口數 {f_oi:+,d} 口，{twd_s}外資資金回流有助大盤站穩腳步。"
            )
        else:
            t_txt = f"、投信 {t_spot:+.0f} 億" if t_spot is not None else ""
            stock_paras.append(
                f"籌碼面暫屬中性：外資現貨 {f_spot:+.0f} 億{t_txt}，外資台指期淨口數 {f_oi:+,d} 口，{twd_s}後續緊盯外資空單是否收斂。"
            )
    elif f_oi is not None:
        tone = "避險空單水位偏高，指數上攻仍有阻力" if f_oi <= -35000 else "期貨籌碼結構相對平穩"
        pcr_note = f"、選擇權 P/C 比 {pcr:.1f}%" if pcr is not None else ""
        stock_paras.append(f"期權籌碼方面，外資台指期淨口數 {f_oi:+,d} 口{pcr_note}，{twd_s}{tone}。")

    # 2. 經濟局勢解說（美國＋台灣＋今日輪替專題白話翻譯）
    macro_paras: list[str] = []
    cpi_v, ppi_v, pce_v = bls.get("cpi", {}).get("yoy"), bls.get("ppi", {}).get("yoy"), bea.get("core_pce", {}).get("yoy")
    gdp_v, unemp_v, nf_v, y10 = bea.get("gdp", {}).get("val"), bls.get("unemp", {}).get("val"), bls.get("nonfarm_k", {}).get("diff"), tr.get("y10")
    if y10 is not None:
        growth_bits = "、".join(x for x in [
            f"實質 GDP {_fmt_num(gdp_v, '+.1f', '%')}" if gdp_v is not None else "",
            f"失業率 {_fmt_num(unemp_v, '.1f', '%')}" if unemp_v is not None else "",
            f"非農 {_fmt_num(nf_v, '+.0f', 'K')}" if nf_v is not None else "",
        ] if x)
        infl_bits = "、".join(x for x in [
            f"CPI {_fmt_num(cpi_v, '.2f', '%')}" if cpi_v is not None else "",
            f"核心 PCE {_fmt_num(pce_v, '.2f', '%')}" if pce_v is not None else "",
            f"上游 PPI {_fmt_num(ppi_v, '.2f', '%')}" if ppi_v is not None else "",
        ] if x)
        if (ppi_v or 0) >= 3.5 or (cpi_v or 0) >= 3.0 or (pce_v or 0) >= 2.8:
            macro_paras.append(
                f"美國經濟目前並非衰退問題（{growth_bits or '基本面尚穩'}），真正的核心壓力是「通膨黏著甚至回溫」——{infl_bits}，這直接把 10 年期美債殖利率推到 {y10:.2f}% 高檔，壓縮聯準會降息空間並牽制科技股估值。"
            )
        elif (unemp_v or 0) >= 4.5:
            macro_paras.append(f"美國就業市場出現降溫（失業率升至 {unemp_v:.1f}%），雖有助通膨回落與聯準會轉鴿，但市場重心正轉向擔憂景氣放緩（美債 10Y 報 {y10:.2f}%）。")
        else:
            macro_paras.append(f"美國總經維持溫和擴張（{growth_bits}；{infl_bits}），美債 10Y 報 {y10:.2f}%，整體偏向軟著陸格局。")

    cyc = tw_m.get("cycle")
    exp_v, semi_v = tw_m.get("export", {}).get("yoy"), tw_m.get("semi_imp", {}).get("yoy")
    if cyc:
        tw_bits = "、".join(x for x in [
            f"海關出口年增 {_fmt_num(exp_v, '+.1f', '%')}" if exp_v is not None else "",
            f"半導體設備進口 {_fmt_num(semi_v, '+.1f', '%')}" if semi_v is not None else "",
        ] if x)
        if cyc["signal"] == "紅" and cyc.get("ratio_down", 0) >= 3:
            macro_paras.append(
                f"台灣呈現典型的「實體火熱、領先鈍化」：AI 供應鏈帶動{tw_bits or '出口暢旺'}，景氣已連亮 {cyc['streak']} 顆紅燈（{cyc['score']} 分）；但衡量成長斜率的『領先÷落後』卻連 {cyc['ratio_down']} 個月下滑，顯示景氣進入高原中後段——這正是為何基本面亮眼，股市卻更容易出現高檔利多鈍化與洗盤。"
            )
        elif cyc["signal"] == "藍":
            macro_paras.append(f"台灣景氣亮藍燈（{cyc['score']} 分），實體雖處谷底，但歷史經驗往往是中長線分批布局的甜蜜區。")
        else:
            pmi_v = tw_m.get("pmi", {}).get("pmi")
            macro_paras.append(f"台灣景氣維持{cyc['signal']}燈（{cyc['score']} 分），{tw_bits or '出口持穩'}、製造業 PMI {_fmt_num(pmi_v, '.1f')}，基本面支撐穩健。")

    # 今日美國專題補充白話解讀
    tk = data["theme_key"]
    if tk == "inflation":
        macro_paras.append(f"📌 今日美國專題解讀：上游 PPI（{_fmt_num(ppi_v, '.2f', '%')}）已明顯高於終端 CPI，若未來幾個月成本轉嫁到消費者身上，將成壓抑股市估值的最大風險；所幸時薪年增（{_fmt_num(bls.get('wage', {}).get('yoy'), '.2f', '%')}）尚在可控區間。")
    elif tk == "labor":
        macro_paras.append(f"📌 今日美國專題解讀：非農 {_fmt_num(nf_v, '+.0f', 'K')} 搭配 JOLTS 職缺 {_fmt_num(bls.get('jolts_m', {}).get('val'), '.2f', ' 百萬人')}，顯示美國企業並未大規模裁員、就業底氣足，但同時也代表聯準會不必急著救市降息。")
    elif tk == "yields":
        macro_paras.append(f"📌 今日美國專題解讀：從 1M→30Y 殖利率曲線來看，整條曲線半年來明顯上移，10Y-2Y 利差 {_fmt_num(tr.get('spread_10_2'), '+.2f', '%')} 雖無倒掛，但長端利率偏高對高本益比成長股仍是逆風。")
    elif tk == "growth":
        macro_paras.append(f"📌 今日美國專題解讀：佔美國 GDP 七成的個人消費仍維持 {_fmt_num(bea.get('consumption', {}).get('val'), '+.1f', '%')} 擴張，但個人儲蓄率降至 {_fmt_num(bea.get('saving_rate', {}).get('val'), '.1f', '%')} 偏低水位，後續須留意高利率是否侵蝕消費續航力。")
    else:
        rut_s = f"羅素 2000（{_fmt_pct(rut['pct_1d'])}）" if rut else "中小型股"
        macro_paras.append(f"📌 今日美國專題解讀：美國國債規模達 ${_fmt_num(fis.get('debt_t'), '.2f', ' 兆')}、平均利率 {_fmt_num(fis.get('avg_rate'), '.2f', '%')}，龐大發債需求會讓長債殖利率易漲難跌；同時觀察 {rut_s} 能否跟上大型股，藉此判斷美股是全面轉強還是僅靠權值撐盤。")

    # 3. 戰爭地緣風險與操作策略
    geo_paras: list[str] = []
    war_regs = list(dict.fromkeys(w["tag"] for w in data["news"]["war"]))[:3]
    vix_p = vix["price"] if vix else None
    gold_1d, oil_p = (gold["pct_1d"] if gold else None), (oil["price"] if oil else None)
    geo_tone = []
    if vix_p is not None:
        geo_tone.append(f"恐慌指數 VIX 報 {vix_p:.1f}（{'仍處 20 以上警戒區，市場神經緊繃' if vix_p >= 20 else '落在 20 以下相對平穩'}）")
    if gold_1d is not None and abs(gold_1d) >= 1.2:
        geo_tone.append(f"黃金單日 {_fmt_pct(gold_1d)}（{'避險資金積極進場' if gold_1d > 0 else '避險買盤短線降溫'}）")
    if oil_p is not None:
        geo_tone.append(f"WTI 原油 {oil_p:.1f} 美元（{'若因中東戰事衝破 90 美元將引爆二次通膨憂慮' if oil_p >= 80 else '暫未引爆能源通膨危機'}）")
    reg_str = f"國際地緣焦點集中在「{'、'.join(war_regs)}」。" if war_regs else "近期國際戰事暫無重大突發升級。"
    geo_paras.append(reg_str + (f"避險指標顯示：{'；'.join(geo_tone)}。" if geo_tone else ""))

    if s["risk"] >= 5:
        m20_s = f"{twii['ma20']:,.0f} 點" if (twii and twii.get("ma20")) else "月線"
        geo_paras.append(
            f"🎯 操作定調（{s['level']}）：現階段建議降低槓桿、多留現金，反彈接近月線（{m20_s}）壓力區不追高；真正轉樂觀需同時看到「台股帶量站回月線 ＋ VIX 跌破 20 ＋ 美債 10Y 回落」，在此之前以分批低接績優權值股、嚴設停損為主。"
        )
    elif s["risk"] >= 3:
        geo_paras.append(f"🎯 操作定調（{s['level']}）：多空訊號拉鋸，建議維持 5～6 成中性水位、選股不追高，緊盯季線支撐與外資期貨空單是否回補。")
    else:
        geo_paras.append(f"🎯 操作定調（{s['level']}）：均線與風險結構配合良好，可順勢偏多持有並以月線作為移動停利參考。")

    # 4. 近一週將公布的重要經濟數據前瞻
    cal_lines: list[str] = []
    cal_items = data.get("econ_calendar", [])
    top_cal = [e for e in cal_items if e.get("tier", 0) >= 3][:7] or cal_items[:7]
    for ev in top_cal:
        vals = "｜".join(x for x in [
            f"預期 {ev['forecast']}" if ev.get("forecast") and ev["forecast"] != "—" else "",
            f"前值 {ev['previous']}" if ev.get("previous") and ev["previous"] != "—" else "",
        ] if x)
        val_txt = f"（{vals}）" if vals else ""
        cal_lines.append(f"▸ {ev['date_lbl']} {ev['country_lbl']} {ev['title']}{val_txt}")
    if cal_lines:
        titles_joined = " ".join(e["title"] for e in top_cal)
        focus_tips = []
        if "非農" in titles_joined or "失業率" in titles_joined:
            focus_tips.append("非農與失業率將直接牽動美債殖利率與聯準會降息預期")
        if "CPI" in titles_joined or "PCE" in titles_joined or "PPI" in titles_joined:
            focus_tips.append("通膨數據若高於預期恐再壓抑科技股估值")
        if "利率決策" in titles_joined:
            focus_tips.append("央行利率會議與會後聲明為本週最大波動來源")
        if "PMI" in titles_joined:
            focus_tips.append("製造業／服務業 PMI 關注是否穩守 50 榮枯線之上")
        if "出口" in titles_joined or "外銷訂單" in titles_joined:
            focus_tips.append("台灣出口與外銷訂單可驗證 AI 拉貨動能是否續強")
        if focus_tips:
            cal_lines.append(f"📌 觀察重點：{'；'.join(focus_tips[:2])}。")

    def fmt_block(paras: list[str]) -> str:
        return "\n".join(p if p.startswith(("📌", "🎯")) else f"▸ {p}" for p in paras if p)

    sections = [
        f"🎙️【今日盤勢與經濟局勢解說｜{session_tag}】{data['date_str']}",
        "",
        "📊 股票盤面解讀",
        fmt_block(stock_paras),
        "",
        "🧭 經濟局勢解說",
        fmt_block(macro_paras),
    ]
    if cal_lines:
        sections.extend(["", "📅 近 7 日重要經濟數據預告（台灣時間）", "\n".join(cal_lines)])
    sections.extend([
        "",
        "🌍 地緣風險與操作建議",
        fmt_block(geo_paras),
    ])
    return "\n".join(sections)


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

    fig, axes = plt.subplots(2, 2, figsize=(13, 8.2), dpi=130, facecolor=BG)
    fig.suptitle(f"美國深度經濟雷達｜{data['theme_title']} ({data['date_str']})", color=TXT, fontsize=15.5, fontweight="bold", y=0.97)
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

    plt.tight_layout(rect=[0.01, 0.02, 0.99, 0.93])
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


def _news_row(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "box", "layout": "vertical", "margin": "md", "paddingAll": "8px",
        "backgroundColor": "#f8fafc", "cornerRadius": "8px",
        "action": {"type": "uri", "uri": item["url"]},
        "contents": [
            {"type": "box", "layout": "horizontal", "justifyContent": "center", "backgroundColor": item.get("color", "#0284c7"), "cornerRadius": "4px", "paddingStart": "6px", "paddingEnd": "6px", "paddingTop": "2px", "paddingBottom": "2px", "width": "88px",
             "contents": [{"type": "text", "text": item["tag"], "size": "xxs", "weight": "bold", "color": "#ffffff", "align": "center", "wrap": False}]},
            {"type": "text", "text": item["title"], "size": "xs", "weight": "bold", "color": "#0f172a", "wrap": True, "maxLines": 2, "margin": "xs"},
        ],
    }


def build_flex_carousel(data: dict[str, Any]) -> dict[str, Any]:
    s = summarize_situation(data)
    idx, mac = data["markets"]["indices"], data["markets"]["macro_assets"]
    twii, sox = _find(idx, "^TWII"), _find(idx, "^SOX")
    vix, gold, oil = _find(mac, "^VIX"), _find(mac, "GC=F"), _find(mac, "CL=F")
    y10 = data["us_macro"].get("treasury", {}).get("y10")

    def kpi_box(lbl: str, val: str, sub: str, col: str) -> dict[str, Any]:
        return {"type": "box", "layout": "vertical", "flex": 1, "paddingAll": "8px", "backgroundColor": "#f1f5f9", "cornerRadius": "8px",
                "contents": [{"type": "text", "text": lbl, "size": "xxs", "color": "#64748b"}, {"type": "text", "text": val, "size": "sm", "weight": "bold", "color": "#0f172a", "margin": "xs"}, {"type": "text", "text": sub, "size": "xxs", "weight": "bold", "color": col}]}

    b1 = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": s["color"], "paddingAll": "14px", "contents": [
            {"type": "text", "text": f"🧭 每日市場情勢｜{data['date_str']}", "color": "#ffffff", "size": "sm", "weight": "bold"},
            {"type": "text", "text": s["level"], "color": "#ffffff", "size": "md", "weight": "bold", "margin": "xs"},
            {"type": "text", "text": f"🇺🇸 {data['theme_title']}", "color": "#fef9c3", "size": "xxs", "margin": "xs", "wrap": True},
        ]},
        "body": {"type": "box", "layout": "vertical", "spacing": "sm", "paddingAll": "14px", "contents": [
            {"type": "box", "layout": "horizontal", "spacing": "sm", "contents": [
                kpi_box("台股加權", f"{twii['price']:,.0f}" if twii else "—", _fmt_pct(twii["pct_1d"]) if twii else "—", "#dc2626" if (twii and (twii["pct_1d"] or 0) >= 0) else "#16a34a"),
                kpi_box("費城半導體", f"{sox['price']:,.0f}" if sox else "—", _fmt_pct(sox["pct_1d"]) if sox else "—", "#dc2626" if (sox and (sox["pct_1d"] or 0) >= 0) else "#16a34a"),
            ]},
            {"type": "box", "layout": "horizontal", "spacing": "sm", "contents": [
                kpi_box("美債 10Y", f"{y10:.2f}%" if y10 is not None else "—", f"利差 {_fmt_num(data['us_macro'].get('treasury', {}).get('spread_10_2'), '+.2f', '%')}", "#0f172a"),
                kpi_box("恐慌 VIX", f"{vix['price']:.1f}" if vix else "—", _fmt_pct(vix["pct_1d"]) if vix else "—", "#dc2626" if (vix and (vix["price"] or 0) >= 20) else "#16a34a"),
            ]},
            {"type": "separator", "margin": "md"},
            *[{"type": "text", "text": pt, "size": "xs", "color": "#1e293b", "wrap": True} for pt in s["points"]],
            {"type": "box", "layout": "vertical", "margin": "md", "paddingAll": "10px", "backgroundColor": "#fef3c7", "cornerRadius": "8px",
             "contents": [{"type": "text", "text": f"💡 操作定調：{s['advice']}", "size": "xs", "weight": "bold", "color": "#92400e", "wrap": True}]},
        ]},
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

    def _econ_row(ev: dict[str, Any]) -> dict[str, Any]:
        vals = " ｜ ".join(x for x in [
            f"預期 {ev['forecast']}" if ev.get("forecast") and ev["forecast"] != "—" else "",
            f"前值 {ev['previous']}" if ev.get("previous") and ev["previous"] != "—" else "",
        ] if x) or "待市場共識更新"
        return {
            "type": "box", "layout": "vertical", "margin": "sm", "paddingAll": "8px",
            "backgroundColor": "#f8fafc", "cornerRadius": "8px",
            "contents": [
                {"type": "box", "layout": "horizontal", "alignItems": "center", "spacing": "sm", "contents": [
                    {"type": "box", "layout": "horizontal", "justifyContent": "center", "backgroundColor": ev.get("color", "#1e40af"), "cornerRadius": "4px", "paddingStart": "6px", "paddingEnd": "6px", "paddingTop": "2px", "paddingBottom": "2px", "flex": 0,
                     "contents": [{"type": "text", "text": f"{ev['country_lbl']}・{ev['tier_lbl']}", "size": "xxs", "weight": "bold", "color": "#ffffff", "wrap": False}]},
                    {"type": "text", "text": ev["date_lbl"], "size": "xxs", "weight": "bold", "color": "#475569", "align": "end", "flex": 1},
                ]},
                {"type": "text", "text": ev["title"], "size": "xs", "weight": "bold", "color": "#0f172a", "wrap": True, "margin": "xs"},
                {"type": "text", "text": vals, "size": "xxs", "color": "#64748b", "margin": "xs", "wrap": True},
            ],
        }

    cal_rows = [_econ_row(ev) for ev in data.get("econ_calendar", [])[:9]]
    b4 = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": "#1e3a8a", "paddingAll": "14px", "contents": [
            {"type": "text", "text": "📅 近 7 日重要經濟數據公布", "color": "#ffffff", "size": "sm", "weight": "bold"},
            {"type": "text", "text": "台美與主要央行重磅數據・台灣時間 (UTC+8)", "color": "#bfdbfe", "size": "xxs", "margin": "xs"},
        ]},
        "body": {"type": "box", "layout": "vertical", "paddingAll": "12px", "contents": cal_rows or [{"type": "text", "text": "未來 7 日暫無排定重大經濟數據公布", "size": "xs", "color": "#64748b"}]},
    }

    tw_txt = f"台股 {twii['price']:,.0f}({_fmt_pct(twii['pct_1d'])})" if twii else "台美戰情"
    return {"type": "flex", "altText": f"{s['level']}｜{tw_txt}｜{data['theme_title']}"[:390], "contents": {"type": "carousel", "contents": [b1, b2, b3, b4]}}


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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["all", "alert"], default="all")
    parser.add_argument("--theme", choices=["auto", "inflation", "labor", "yields", "growth", "debt_breadth"], default="auto")
    parser.add_argument("--charts-dir", default="daily-report/charts")
    parser.add_argument("--image-base-url", default="")
    parser.add_argument("--generate-only", action="store_true")
    parser.add_argument("--payload-file", default="/tmp/line_payload.json")
    parser.add_argument("--send-payload", action="store_true")
    parser.add_argument("--state-file", default="daily-report/alert_state.json")
    args = parser.parse_args()
    chart_files = ("market_trend.png", "macro_radar.png", "us_daily_focus.png")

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
            msgs = (img_msgs + [m for m in msgs if m.get("type") != "image"])[:5]
        if not push_line_messages(msgs):
            raise SystemExit(1)
        return

    data = collect_all_data(mode=args.mode, theme_override=args.theme)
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
        if not push_line_messages(msgs):
            raise SystemExit(1)
        if state_path:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps(new_state, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[Alert] 已更新防重複狀態檔：{state_path}")
        return

    generate_charts(data, Path(args.charts_dir))
    commentary_msg = {"type": "text", "text": build_narrative_commentary(data)}
    msgs = [build_flex_carousel(data), commentary_msg]
    if args.image_base_url:
        base, ts = args.image_base_url.rstrip("/"), data["ts"]
        msgs = [{"type": "image", "originalContentUrl": f"{base}/{fn}?v={ts}", "previewImageUrl": f"{base}/{fn}?v={ts}"} for fn in chart_files] + msgs

    if args.generate_only:
        Path(args.payload_file).write_text(json.dumps(msgs, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 已生成 3 張圖表 ＋ 4 頁互動卡片（含近 7 日經濟日曆）＋ 白話盤勢解說（專題：{data['theme_key']}）")
        return
    if not push_line_messages(msgs):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
