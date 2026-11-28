#!/usr/bin/env python3
"""
視覺化圖表＋每日輪替美國經濟專題＋LINE 互動卡片戰情室 v4（單檔版）
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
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

BREAKING_ALERT_KEYWORDS = ["開戰", "空襲", "飛彈", "導彈", "轟炸", "核武", "荷姆茲", "封鎖台海", "緊急升息", "緊急降息", "熔斷", "全面關稅", "對等關稅"]
NOISE_KEYWORDS = ["抽獎", "促銷", "優惠", "開箱", "星座", "美食", "旅遊", "頭獎", "今彩", "樂透", "威力彩", "大樂透", "杜金龍", "這幾檔", "飆股", "汽柴油", "市長", "議員", "縣長", "罷免"]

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
        return {
            "symbol": symbol, "label": label, "price": price, "pct_1d": pct_1d, "pct_5d": pct_5d,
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


def fetch_diversified_news() -> dict[str, Any]:
    fin_buckets: dict[str, list[dict[str, Any]]] = {"總經/央行": [], "美股/科技": [], "台股焦點": [], "匯率/債市": [], "原物料/產業": []}
    war_items: list[dict[str, Any]] = []
    now_ts = int(datetime.now(tz=TZ_TW).timestamp())

    clean = lambda t: bool(t) and not any(b in t for b in NOISE_KEYWORDS)
    def war_match(title: str) -> tuple[str, str, int] | None:
        for reg, col, kws in WAR_REGIONS:
            if hits := sum(1 for k in kws if k in title):
                return (reg, col, hits)
        return None

    for cat, bucket, color in [("wd_macro", "總經/央行", "#0284c7"), ("us_stock", "美股/科技", "#7c3aed"), ("tw_stock", "台股焦點", "#dc2626"), ("forex", "匯率/債市", "#0d9488"), ("future", "原物料/產業", "#d97706")]:
        try:
            d = json.loads(_http_get(f"https://api.cnyes.com/media/api/v1/newslist/category/{cat}?limit=12", timeout=8).decode("utf-8"))
            for it in d.get("items", {}).get("data", []):
                if it.get("magazine") or it.get("columnists"):
                    continue
                title, nid, ts = (it.get("title") or "").strip(), it.get("newsId"), it.get("publishAt") or 0
                if not nid or not clean(title) or (ts and ts < now_ts - 72 * 3600):
                    continue
                url = f"https://news.cnyes.com/news/id/{nid}"
                if wm := war_match(title):
                    war_items.append({"tag": wm[0], "color": wm[1], "title": title, "url": url, "ts": ts, "score": wm[2] + 2, "breaking": any(bk in title for bk in BREAKING_ALERT_KEYWORDS)})
                fin_buckets[bucket].append({"tag": bucket, "color": color, "title": title, "url": url, "ts": ts})
        except Exception:
            pass

    for url_rss, is_fin in [("https://feeds.feedburner.com/rsscna/intworld", False), ("https://feeds.feedburner.com/rsscna/mainland", False), ("https://feeds.bbci.co.uk/zhongwen/trad/rss.xml", False), ("https://feeds.feedburner.com/rsscna/finance", True)]:
        try:
            root = ET.fromstring(_http_get(url_rss, timeout=8))
            for it in root.findall(".//item")[:25]:
                title, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
                if not link.startswith("http") or not clean(title):
                    continue
                ts = 0
                if pd := (it.findtext("pubDate") or ""):
                    try:
                        ts = int(parsedate_to_datetime(pd).timestamp())
                    except Exception:
                        pass
                if ts and ts < now_ts - 72 * 3600:
                    continue
                if wm := war_match(title):
                    war_items.append({"tag": wm[0], "color": wm[1], "title": title, "url": link, "ts": ts, "score": wm[2] + 4, "breaking": any(bk in title for bk in BREAKING_ALERT_KEYWORDS)})
                elif is_fin:
                    fin_buckets["總經/央行"].append({"tag": "財經政策", "color": "#0284c7", "title": title, "url": link, "ts": ts})
        except Exception:
            pass

    finance_picked, seen_f = [], set()
    for _ in range(3):
        for bucket in ["總經/央行", "美股/科技", "台股焦點", "匯率/債市", "原物料/產業"]:
            for item in fin_buckets[bucket]:
                if item["title"][:12] not in seen_f:
                    seen_f.add(item["title"][:12])
                    finance_picked.append(item)
                    break
            if len(finance_picked) >= 6:
                break
        if len(finance_picked) >= 6:
            break

    war_items.sort(key=lambda x: (x["score"], x["ts"]), reverse=True)
    war_picked, seen_w, seen_reg = [], set(), set()
    for item in war_items:
        key = item["title"][:12]
        if key not in seen_w and (item["tag"] not in seen_reg or len(war_picked) >= 3):
            seen_w.add(key)
            seen_reg.add(item["tag"])
            war_picked.append(item)
            if len(war_picked) >= 5:
                break
    for item in war_items:
        if len(war_picked) >= 5:
            break
        if item["title"][:12] not in seen_w:
            seen_w.add(item["title"][:12])
            war_picked.append(item)

    return {"finance": finance_picked[:6], "war": war_picked[:5], "breaking_4h": [x for x in war_items if x["breaking"] and x["ts"] >= now_ts - 4 * 3600][:3]}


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

    twse_box: dict[str, Any] = {"data": {"ok": False, "institutional": {}, "margin": {}, "turnover_bn": None}}
    t_twse = threading.Thread(target=lambda: twse_box.__setitem__("data", fetch_twse_chips()), daemon=True)
    t_twse.start()
    with ThreadPoolExecutor(max_workers=5) as ex:
        f_mkt, f_tai, f_twm, f_usm, f_nws = ex.submit(fetch_all_markets), ex.submit(fetch_taifex), ex.submit(fetch_taiwan_macro), ex.submit(fetch_us_macro), ex.submit(fetch_diversified_news)
        markets, taifex, tw_macro, us_macro, news = f_mkt.result(20), f_tai.result(20), f_twm.result(20), f_usm.result(20), f_nws.result(20)
    t_twse.join(timeout=8)
    return {
        "ts": int(now.timestamp()), "generated_at": now.strftime("%Y-%m-%d %H:%M"), "date_str": now.strftime("%Y/%m/%d"),
        "mode": mode, "theme_key": theme_key, "theme_title": theme_title,
        "markets": markets, "twse": twse_box["data"], "taifex": taifex, "tw_macro": tw_macro, "us_macro": us_macro, "news": news,
    }


def _find(items: list[dict[str, Any]], sym: str) -> dict[str, Any] | None:
    return next((x for x in items if x.get("symbol") == sym and x.get("ok")), None)


def _fmt_pct(v: float | None) -> str:
    return "—" if v is None else f"{'+' if v > 0 else ''}{v:.2f}%"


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
        lines.append(f"🇺🇸 通膨焦點：CPI {bls.get('cpi', {}).get('yoy', '—')}%・PPI {bls.get('ppi', {}).get('yoy', '—')}%・核心PCE {bea.get('core_pce', {}).get('yoy', '—')}%・時薪 {bls.get('wage', {}).get('yoy', '—')}%")
    elif tk == "labor":
        lines.append(f"🇺🇸 就業焦點：失業率 {bls.get('unemp', {}).get('val', '—')}%・非農 {bls.get('nonfarm_k', {}).get('diff', 0):+.0f}K・JOLTS職缺 {bls.get('jolts_m', {}).get('val', '—')}M")
    elif tk == "yields":
        lines.append(f"🇺🇸 利率焦點：10Y {tr.get('y10', '—')}%・2Y {tr.get('y2', '—')}%・10Y-2Y {tr.get('spread_10_2', 0):+.2f}%・EFFR {us_m.get('rates', {}).get('effr', '—')}%")
    elif tk == "growth":
        lines.append(f"🇺🇸 消費成長：實質GDP {bea.get('gdp', {}).get('val', '—'):+}%・個人消費 {bea.get('consumption', {}).get('val', '—'):+}%・儲蓄率 {bea.get('saving_rate', {}).get('val', '—')}%")
    else:
        rut = _find(idx, "^RUT")
        lines.append(f"🇺🇸 財政廣度：美債總額 ${fis.get('debt_t', '—')}兆・平均利率 {fis.get('avg_rate', '—')}%・羅素2000 {_fmt_pct(rut['pct_1d']) if rut else '—'}")

    war_regs = list(dict.fromkeys(w["tag"] for w in data["news"]["war"]))[:3]
    lines.append("🌍 戰爭避險：" + "・".join(x for x in [f"VIX {vix['price']:.1f}" if vix and vix.get("price") else "", f"金 {_fmt_pct(gold['pct_1d'])}" if gold else "", f"油 ${oil['price']:.0f}" if oil and oil.get("price") else "", f"焦點:{'、'.join(war_regs)}" if war_regs else "暫無升級"] if x))
    return {"level": level, "color": color, "advice": advice, "points": lines}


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
        ax.set_title(f"美國非農就業月增人數（最新 {bls.get('nonfarm_k', {}).get('diff', 0):+.0f} 千人）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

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
            ("非農月增就業", f"{bls.get('nonfarm_k', {}).get('diff', 0):+.0f} 千人", "100K 以上屬穩健擴張", BLUE),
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
            ax.plot(xt, [h["y10"] for h in th], color=RED, linewidth=2.3, label=f"10Y ({tr.get('y10', 0):.2f}%)")
            ax.plot(xt, [h["y2"] for h in th], color=BLUE, linewidth=1.9, linestyle="--", label=f"2Y ({tr.get('y2', 0):.2f}%)")
            if effr := usm.get("rates", {}).get("effr"):
                ax.axhline(effr, color=GREEN, linestyle=":", linewidth=1.3, label=f"Fed EFFR ({effr:.2f}%)")
            ticks = list(range(0, len(th), max(1, len(th) // 5)))
            ax.set_xticks(ticks)
            ax.set_xticklabels([th[i]["date"] for i in ticks])
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
        ax.set_title("美債 10Y / 2Y vs Fed 政策利率走勢", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        draw_kpi_grid(axes[1, 1], "利率與流動性判讀卡", [
            ("10 年期美債殖利率", f"{tr.get('y10', '—')}%", f"日變動 {tr.get('y10_bps', 0):+.1f} bps", RED),
            ("2Y / 30Y 殖利率", f"{tr.get('y2', '—')}% / {tr.get('y30', '—')}%", "2Y 反映 Fed 降息預期", BLUE),
            ("10Y-2Y / 10Y-3M", f"{tr.get('spread_10_2', 0):+.2f}% / {tr.get('spread_10_3m', 0):+.2f}%", "正利差＝未倒掛", GOLD),
            ("Fed EFFR / SOFR", f"{usm.get('rates', {}).get('effr', '—')}% / {usm.get('rates', {}).get('sofr', '—')}%", "銀行間真實資金成本", GREEN),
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
        ax.set_title(f"美國實質 GDP 季增年率（最新 {bea.get('gdp', {}).get('val', '—'):+}%｜{bea.get('gdp', {}).get('period', '')}）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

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
        ax.set_title(f"GDP 七成引擎：美國個人消費季增年率（最新 {bea.get('consumption', {}).get('val', '—'):+}%）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        ax = axes[1, 0]
        if ser := beah.get("saving_rate"):
            xs, vs = range(len(ser)), [v for _, v in ser]
            ax.plot(xs, vs, color=GOLD, linewidth=2.4, marker="o", markersize=3.5, label=f"個人儲蓄率 ({vs[-1]:.1f}%)")
            ax.fill_between(xs, vs, min(vs) * 0.9, color=GOLD, alpha=0.14)
            ax.axhline(5.0, color=MUTED, linestyle="--", linewidth=1.0, label="歷史常態參考 5%")
            ax.set_xticks(list(xs)[::3])
            ax.set_xticklabels([ser[i][0] for i in range(0, len(ser), 3)])
            ax.legend(facecolor=CARD, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper right")
        ax.set_title(f"消費者底氣：美國個人儲蓄率 18 月走勢（最新 {bea.get('saving_rate', {}).get('val', '—')}%）", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

        draw_kpi_grid(axes[1, 1], "美國成長與消費判讀卡", [
            ("實質 GDP 季增年率", f"{bea.get('gdp', {}).get('val', '—'):+}%", f"季度 {bea.get('gdp', {}).get('period', '')}", GREEN),
            ("個人消費季增年率", f"{bea.get('consumption', {}).get('val', '—'):+}%", "消費強勁＝軟著陸支撐", BLUE),
            ("美國個人儲蓄率", f"{bea.get('saving_rate', {}).get('val', '—')}%", "偏低代表靠信用支撐消費", GOLD),
            ("核心 PCE / 失業率", f"{bea.get('core_pce', {}).get('yoy', '—')}% / {bls.get('unemp', {}).get('val', '—')}%", "成長與通膨的拔河", RED),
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

    # 圖 2：macro_radar.png（台灣經濟數據照舊＋台美核心總覽）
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
        ax.set_title(f"美國公債殖利率走勢｜10Y-2Y 利差 {data['us_macro']['treasury'].get('spread_10_2', 0):+.2f}%", color=TXT, fontsize=11.5, fontweight="bold", loc="left", pad=8)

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
        ("美國 CPI / 核心PCE", f"{bls.get('cpi', {}).get('yoy', '—')}% / {bea.get('core_pce', {}).get('yoy', '—')}%", f"PPI {bls.get('ppi', {}).get('yoy', '—')}%｜Fed {effr:.2f}%" if effr else "", RED),
        ("美國 GDP / 就業", f"GDP {bea['gdp']['val']:+}%" if "gdp" in bea else "—", f"失業 {bls.get('unemp', {}).get('val', '—')}%｜非農 {bls.get('nonfarm_k', {}).get('diff', 0):+.0f}K", BLUE),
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
                kpi_box("美債 10Y", f"{y10:.2f}%" if y10 is not None else "—", f"利差 {data['us_macro'].get('treasury', {}).get('spread_10_2', 0):+.2f}%", "#0f172a"),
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
    tw_txt = f"台股 {twii['price']:,.0f}({_fmt_pct(twii['pct_1d'])})" if twii else "台美戰情"
    return {"type": "flex", "altText": f"{s['level']}｜{tw_txt}｜{data['theme_title']}"[:390], "contents": {"type": "carousel", "contents": [b1, b2, b3]}}


def build_breaking_alert(data: dict[str, Any]) -> list[dict[str, Any]] | None:
    fresh_cut = data["ts"] - 4 * 3600
    reasons: list[str] = []
    for sym, name, th in [("^TWII", "台股加權", 2.5), ("^SOX", "費城半導體", 4.0), ("^GSPC", "S&P 500", 2.5)]:
        q = _find(data["markets"]["indices"], sym)
        if q and q.get("mkt_ts", 0) >= fresh_cut and q.get("pct_1d") is not None and abs(q["pct_1d"]) >= th:
            reasons.append(f"• {name} 劇烈波動 {_fmt_pct(q['pct_1d'])}（{q['price']:,.1f}）")
    for sym, name, th in [("CL=F", "WTI原油", 4.0), ("GC=F", "黃金", 2.5), ("^VIX", "VIX恐慌", 15.0)]:
        q = _find(data["markets"]["macro_assets"], sym)
        if q and q.get("mkt_ts", 0) >= fresh_cut and q.get("pct_1d") is not None and q["pct_1d"] >= th:
            reasons.append(f"• {name} 急漲 {_fmt_pct(q['pct_1d'])}（{q['price']:,.2f}）")
    brk = data["news"]["breaking_4h"]
    if not reasons and not brk:
        return None
    lines = [f"🚨【突發戰事／行情快訊】{data['generated_at']}", ""]
    if reasons:
        lines.extend(["⚡ 市場急變：", *reasons, ""])
    if brk:
        lines.append("🌍 突發地緣／戰爭快訊：")
        lines.extend(f"• [{n['tag']}] {n['title']}\n  {n['url']}" for n in brk)
    return [{"type": "text", "text": "\n".join(lines).strip()}]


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
        if args.image_base_url and any(m.get("type") == "flex" for m in msgs):
            base, ts = args.image_base_url.rstrip("/"), int(time.time())
            img_msgs = [{"type": "image", "originalContentUrl": f"{base}/{fn}?v={ts}", "previewImageUrl": f"{base}/{fn}?v={ts}"} for fn in chart_files]
            msgs = (img_msgs + [m for m in msgs if m.get("type") != "image"])[:5]
        if not push_line_messages(msgs):
            raise SystemExit(1)
        return

    data = collect_all_data(mode=args.mode, theme_override=args.theme)
    if args.mode == "alert":
        msgs = build_breaking_alert(data)
        if not msgs:
            print("[Alert] 目前無突發戰事或極端行情異動，維持靜音。")
            return
        if args.generate_only:
            Path(args.payload_file).write_text(json.dumps(msgs, ensure_ascii=False), encoding="utf-8")
            return
        if not push_line_messages(msgs):
            raise SystemExit(1)
        return

    generate_charts(data, Path(args.charts_dir))
    msgs = [build_flex_carousel(data)]
    if args.image_base_url:
        base, ts = args.image_base_url.rstrip("/"), data["ts"]
        msgs = [{"type": "image", "originalContentUrl": f"{base}/{fn}?v={ts}", "previewImageUrl": f"{base}/{fn}?v={ts}"} for fn in chart_files] + msgs

    if args.generate_only:
        Path(args.payload_file).write_text(json.dumps(msgs, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 已生成 3 張高畫質圖表（含專題 {data['theme_key']}）至 {args.charts_dir}")
        return
    if not push_line_messages(msgs):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
