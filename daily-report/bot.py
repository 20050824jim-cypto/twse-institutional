#!/usr/bin/env python3
"""
每日台美總經、大盤走勢與地緣情勢分析機器人 v2（單檔整合版｜零外部套件依賴）
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import json
import os
import smtplib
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
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import parsedate_to_datetime
from typing import Any

INDEX_SYMBOLS = [
    ("^TWII", "台股加權", "tw"),
    ("2330.TW", "台積電2330", "tw"),
    ("^GSPC", "S&P 500", "us"),
    ("^NDX", "那斯達克100", "us"),
    ("^SOX", "費城半導體", "us"),
    ("^DJI", "道瓊工業", "us"),
    ("TSM", "台積電ADR", "us"),
]

MACRO_MARKET_SYMBOLS = [
    ("^VIX", "恐慌指數 VIX"),
    ("DX-Y.NYB", "美元指數 DXY"),
    ("TWD=X", "美元/台幣"),
    ("GC=F", "黃金期貨"),
    ("CL=F", "WTI 原油"),
]

WAR_GEO_KEYWORDS = {
    "開戰": 8, "空襲": 7, "飛彈": 7, "導彈": 7, "砲擊": 7, "轟炸": 7, "停火": 6,
    "戰爭": 6, "軍事衝突": 7, "軍演": 6, "封鎖": 6, "核武": 7, "核威脅": 7,
    "中東": 5, "伊朗": 5, "以色列": 5, "黎巴嫩": 5, "加薩": 5, "紅海": 6, "荷姆茲": 7,
    "俄烏": 5, "烏克蘭": 5, "俄羅斯": 4, "普丁": 4, "北約": 5,
    "台海": 6, "共軍": 6, "南海": 5, "朝鮮": 5, "北韓": 5,
    "制裁": 5, "關稅": 6, "貿易戰": 6, "出口管制": 6, "晶片禁令": 6,
}

MACRO_NEWS_KEYWORDS = {
    "Fed": 6, "聯準會": 6, "FOMC": 7, "鮑爾": 5, "升息": 6, "降息": 6,
    "CPI": 6, "PCE": 6, "非農": 6, "失業率": 5, "衰退": 6, "通膨": 5,
    "美債": 5, "殖利率": 5, "央行": 5, "景氣燈號": 6, "外銷訂單": 5, "GDP": 5,
    "崩盤": 7, "熔斷": 8, "金融危機": 7,
}

BREAKING_ALERT_KEYWORDS = [
    "開戰", "空襲", "飛彈", "導彈", "轟炸", "核武", "荷姆茲", "封鎖台海",
    "緊急升息", "緊急降息", "熔斷", "全面關稅", "對等關稅",
]

NOISE_KEYWORDS = [
    "抽獎", "促銷", "優惠", "開箱", "星座", "美食", "旅遊", "頭獎", "今彩", "樂透",
    "威力彩", "大樂透", "法說", "買進評級", "買入評級", "杜金龍", "這幾檔", "飆股",
    "存股", "高股息", "汽柴油", "選舉", "市長", "議員", "縣長", "投票", "罷免",
]

MAX_NEWS_TOTAL = 3
TZ_TW = timezone(timedelta(hours=8))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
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


def fetch_yahoo_trend(symbol: str, label: str, group: str = "") -> dict[str, Any]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=6mo&interval=1d"
    try:
        data = json.loads(_http_get(url, timeout=8).decode("utf-8"))
        res = data["chart"]["result"][0]
        meta = res["meta"]
        timestamps = res.get("timestamp", [])
        closes_raw = res["indicators"]["quote"][0].get("close", [])
        valid_pairs = [(ts, c) for ts, c in zip(timestamps, closes_raw) if c is not None]
        closes = [c for _, c in valid_pairs]

        price = meta.get("regularMarketPrice")
        if price is None and closes:
            price = closes[-1]

        mkt_ts = meta.get("regularMarketTime")
        prev_close = meta.get("previousClose")
        if prev_close is None and len(valid_pairs) >= 2:
            last_ts, last_close = valid_pairs[-1]
            same_day = bool(mkt_ts and abs(mkt_ts - last_ts) < 20 * 3600)
            same_val = bool(price is not None and abs(last_close - price) <= max(abs(price) * 1e-4, 0.01))
            prev_close = valid_pairs[-2][1] if (same_day or same_val) else last_close
        if prev_close is None:
            prev_close = meta.get("chartPreviousClose")

        pct_1d = ((price - prev_close) / prev_close * 100.0) if (price is not None and prev_close) else None
        pct_5d = ((price - closes[-6]) / closes[-6] * 100.0) if (price is not None and len(closes) >= 6) else None
        ma20 = (sum(closes[-20:]) / 20.0) if len(closes) >= 20 else None
        ma60 = (sum(closes[-60:]) / 60.0) if len(closes) >= 60 else None
        bias_20 = ((price - ma20) / ma20 * 100.0) if (price is not None and ma20) else None
        bias_60 = ((price - ma60) / ma60 * 100.0) if (price is not None and ma60) else None
        high_6m = max(closes) if closes else None
        drawdown_6m = ((price - high_6m) / high_6m * 100.0) if (price is not None and high_6m) else None

        trend_tag = ""
        if price is not None and ma20 and ma60:
            if price >= ma20 and ma20 >= ma60:
                trend_tag = "多頭排列"
            elif price >= ma20 and price < ma60:
                trend_tag = "季線下反彈"
            elif price >= ma60 and price < ma20:
                trend_tag = "月線下整理"
            else:
                trend_tag = "月季線下方偏弱"

        trade_date = datetime.fromtimestamp(mkt_ts, tz=TZ_TW).strftime("%m/%d") if mkt_ts else ""
        return {
            "symbol": symbol, "label": label, "group": group, "price": price,
            "pct_1d": pct_1d, "pct_5d": pct_5d, "bias_20": bias_20, "bias_60": bias_60,
            "drawdown_6m": drawdown_6m, "trend_tag": trend_tag, "date": trade_date,
            "mkt_ts": mkt_ts or 0, "ok": price is not None,
        }
    except Exception as exc:
        return {"symbol": symbol, "label": label, "group": group, "ok": False, "error": str(exc)}


def fetch_all_markets() -> dict[str, list[dict[str, Any]]]:
    idx_res, macro_res = [], []
    with ThreadPoolExecutor(max_workers=12) as ex:
        f_idx = [ex.submit(fetch_yahoo_trend, s, l, g) for s, l, g in INDEX_SYMBOLS]
        f_mac = [ex.submit(fetch_yahoo_trend, s, l, "macro") for s, l in MACRO_MARKET_SYMBOLS]
        idx_res = [f.result() for f in f_idx]
        macro_res = [f.result() for f in f_mac]
    return {"indices": idx_res, "macro_assets": macro_res}


def fetch_twse_chips() -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "institutional": [], "margin": {}, "market_turnover_bn": None}
    try:
        d = json.loads(_http_get("https://www.twse.com.tw/rwd/zh/fund/BFI82U?response=json", timeout=5, verify=False).decode("utf-8"))
        if d.get("stat") == "OK" and d.get("data"):
            result["date"] = d.get("date", "")
            for row in d["data"]:
                diff = _to_float(row[3])
                if diff is not None:
                    result["institutional"].append({"name": row[0].strip(), "diff_bn": round(diff / 1e8, 2)})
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
                        result["margin"]["margin_balance_bn"] = round(c / 1e5, 2)
                        result["margin"]["margin_diff_bn"] = round((c - p) / 1e5, 2)
    except Exception:
        pass

    time.sleep(0.8)
    try:
        rows = json.loads(_http_get("https://openapi.twse.com.tw/v1/exchangeReport/FMTQIK", timeout=5, verify=False).decode("utf-8"))
        if rows:
            tv = _to_float(rows[-1].get("TradeValue"))
            if tv:
                result["market_turnover_bn"] = round(tv / 1e8, 2)
    except Exception:
        pass
    return result


def fetch_taifex() -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "tx_oi": {}, "pcr": {}}
    try:
        rows = json.loads(_http_get("https://openapi.taifex.com.tw/v1/MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate", timeout=10, verify=False).decode("utf-8"))
        for r in rows:
            if r.get("ContractCode") == "臺股期貨":
                net_oi, net_vol = _to_float(r.get("OpenInterest(Net)")), _to_float(r.get("TradingVolume(Net)"))
                if net_oi is not None:
                    result["date"] = r.get("Date", "")
                    result["tx_oi"][r.get("Item", "")] = {"net_oi": int(net_oi), "net_vol": int(net_vol or 0)}
                    result["ok"] = True
    except Exception:
        pass
    try:
        rows = json.loads(_http_get("https://openapi.taifex.com.tw/v1/PutCallRatio", timeout=10, verify=False).decode("utf-8"))
        if rows:
            prev = rows[1] if len(rows) > 1 else {}
            result["pcr"] = {
                "date": rows[0].get("Date", ""),
                "oi_ratio": _to_float(rows[0].get("PutCallOIRatio%")),
                "prev_oi_ratio": _to_float(prev.get("PutCallOIRatio%")),
            }
            result["ok"] = True
    except Exception:
        pass
    return result


def _count_streak(values: list[float], direction: str) -> int:
    streak = 0
    for i in range(len(values) - 1, 0, -1):
        if (direction == "up" and values[i] > values[i - 1]) or (direction == "down" and values[i] < values[i - 1]):
            streak += 1
        else:
            break
    return streak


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
    if not prev:
        return None
    return {"ym": f"{ym[:4]}-{ym[4:]}", "yoy_pct": round((val / prev - 1.0) * 100.0, 1)}


def fetch_taiwan_macro() -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False}
    try:
        meta = json.loads(_http_get("https://data.gov.tw/api/v2/rest/dataset/6099", timeout=10, verify=False).decode("utf-8"))
        zf = zipfile.ZipFile(io.BytesIO(_http_get(meta["result"]["distribution"][0]["resourceDownloadUrl"], timeout=15, verify=False)))

        def read_csv(name: str) -> list[dict[str, str]]:
            return list(csv.DictReader(io.StringIO(zf.read(name).decode("utf-8-sig", errors="replace"))))

        main_rows = [r for r in read_csv("景氣指標與燈號.csv") if _to_float(r.get("景氣對策信號綜合分數")) is not None]
        if main_rows:
            latest, prev = main_rows[-1], (main_rows[-2] if len(main_rows) >= 2 else {})
            ym, sig = latest["Date"].strip(), latest["景氣對策信號"].strip()
            streak = 0
            for r in reversed(main_rows):
                if r["景氣對策信號"].strip() == sig:
                    streak += 1
                else:
                    break
            leads = [v for r in main_rows if (v := _to_float(r.get("領先指標不含趨勢指數"))) is not None]
            coincs = [v for r in main_rows if (v := _to_float(r.get("同時指標不含趨勢指數"))) is not None]
            ratios = [round(l / g * 100.0, 2) for r in main_rows if (l := _to_float(r.get("領先指標不含趨勢指數"))) and (g := _to_float(r.get("落後指標不含趨勢指數")))]
            score = int(float(latest["景氣對策信號綜合分數"]))
            prev_score = int(float(prev["景氣對策信號綜合分數"])) if prev else score
            result["cycle"] = {
                "ym": f"{ym[:4]}-{ym[4:]}", "score": score, "score_diff": score - prev_score,
                "signal": sig, "signal_streak": streak,
                "leading": round(leads[-1], 2) if leads else None,
                "coincident": round(coincs[-1], 2) if coincs else None,
                "lead_lag_ratio": ratios[-1] if ratios else None,
                "lead_lag_down": _count_streak(ratios, "down") if ratios else 0,
                "lead_lag_up": _count_streak(ratios, "up") if ratios else 0,
            }
            result["ok"] = True

        lead_c = read_csv("領先指標構成項目.csv")
        if s := _calc_yoy(lead_c, "名目半導體設備進口(新臺幣百萬元)"):
            result["semi_equip_import"] = s
        if m1b := _calc_yoy(lead_c, "貨幣總計數M1B(百萬元)"):
            result["m1b_yoy"] = m1b
        eo = [(r["Date"].strip(), v) for r in lead_c if (v := _to_float(r.get("外銷訂單動向指數(以家數計)"))) is not None]
        if eo:
            result["export_order_idx"] = {"ym": f"{eo[-1][0][:4]}-{eo[-1][0][4:]}", "value": round(eo[-1][1], 1)}

        coinc_c = read_csv("同時指標構成項目.csv")
        if e := _calc_yoy(coinc_c, "海關出口值(十億元)"):
            result["customs_export"] = e
        if ipi := _calc_yoy(coinc_c, "工業生產指數(Index2021=100)"):
            result["industrial_prod"] = ipi

        lag_c = read_csv("落後指標構成項目.csv")
        un = [(r["Date"].strip(), v) for r in lag_c if (v := _to_float(r.get("失業率(%)"))) is not None]
        if un:
            result["unemployment"] = {"ym": f"{un[-1][0][:4]}-{un[-1][0][4:]}", "value": round(un[-1][1], 2)}
    except Exception:
        pass

    try:
        meta = json.loads(_http_get("https://data.gov.tw/api/v2/rest/dataset/6100", timeout=10, verify=False).decode("utf-8"))
        text = _http_get(meta["result"]["distribution"][0]["resourceDownloadUrl"], timeout=10, verify=False).decode("utf-8-sig", errors="replace")
        rows = [r for r in csv.DictReader(io.StringIO(text)) if _to_float(r.get("PMI")) is not None]
        if rows:
            latest, prev = rows[-1], (rows[-2] if len(rows) >= 2 else {})
            pmi, ppmi = _to_float(latest.get("PMI")), _to_float(prev.get("PMI"))
            ym = latest["Date"].strip()
            result["pmi"] = {
                "ym": f"{ym[:4]}-{ym[4:]}", "pmi": pmi,
                "pmi_diff": round(pmi - ppmi, 1) if (pmi is not None and ppmi is not None) else None,
                "nmi": _to_float(latest.get("NMI")),
            }
            result["ok"] = True
    except Exception:
        pass
    return result


def fetch_us_macro() -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "treasury": {}, "rates": {}, "bls": {}, "bea": {}}
    yr_now = datetime.now(tz=TZ_TW).year

    for yr in (yr_now, yr_now - 1):
        try:
            url = f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{yr}/all?type=daily_treasury_yield_curve&field_tdr_date_value={yr}&page&_format=csv"
            rows = list(csv.DictReader(io.StringIO(_http_get(url, timeout=10).decode("utf-8-sig", errors="replace"))))
            if rows:
                lat, prv1 = rows[0], (rows[1] if len(rows) > 1 else {})
                prv5 = rows[5] if len(rows) > 5 else prv1
                y3m, y2, y10, y30 = _to_float(lat.get("3 Mo")), _to_float(lat.get("2 Yr")), _to_float(lat.get("10 Yr")), _to_float(lat.get("30 Yr"))
                p10_1d, p10_5d = _to_float(prv1.get("10 Yr")), _to_float(prv5.get("10 Yr"))
                result["treasury"] = {
                    "date": lat.get("Date", ""), "y3m": y3m, "y2": y2, "y10": y10, "y30": y30,
                    "y10_1d_bps": round((y10 - p10_1d) * 100, 1) if (y10 is not None and p10_1d is not None) else None,
                    "y10_5d_bps": round((y10 - p10_5d) * 100, 1) if (y10 is not None and p10_5d is not None) else None,
                    "spread_10_2": round(y10 - y2, 2) if (y10 is not None and y2 is not None) else None,
                    "spread_10_3m": round(y10 - y3m, 2) if (y10 is not None and y3m is not None) else None,
                }
                result["ok"] = True
                break
        except Exception:
            pass

    for k, url in [
        ("effr", "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/2.json"),
        ("sofr", "https://markets.newyorkfed.org/api/rates/secured/sofr/last/2.json"),
    ]:
        try:
            d = json.loads(_http_get(url, timeout=8).decode("utf-8"))
            if d.get("refRates"):
                result["rates"][k] = {"date": d["refRates"][0].get("effectiveDate", ""), "rate": d["refRates"][0].get("percentRate")}
                result["ok"] = True
        except Exception:
            pass

    try:
        payload = json.dumps({
            "seriesid": ["CUSR0000SA0", "CUSR0000SA0L1E", "LNS14000000", "CES0000000001"],
            "startyear": str(yr_now - 1), "endyear": str(yr_now),
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://api.bls.gov/publicAPI/v2/timeseries/data/", data=payload,
            headers={"Content-Type": "application/json", "User-Agent": HEADERS["User-Agent"]}, method="POST",
        )
        with urllib.request.urlopen(req, timeout=10, context=_ssl_context(True)) as resp:
            bls = json.loads(resp.read().decode("utf-8"))

        if bls.get("status") == "REQUEST_SUCCEEDED":
            for s in bls.get("Results", {}).get("series", []):
                sid = s["seriesID"]
                pts = [(p["year"], p["period"][1:], v) for p in s.get("data", []) if p.get("period", "").startswith("M") and p.get("period") != "M13" and (v := _to_float(p.get("value"))) is not None]
                if not pts:
                    continue
                by_ym = {f"{y}-{m}": v for y, m, v in pts}
                lat_y, lat_m, lat_v = pts[0]
                lat_ym, prev_m_v = f"{lat_y}-{lat_m}", (pts[1][2] if len(pts) > 1 else None)

                def latest_yoy() -> tuple[str, float, float | None] | None:
                    for idx, (y, m, v) in enumerate(pts):
                        py = by_ym.get(f"{int(y) - 1}-{m}")
                        if py:
                            mom = round((v / pts[idx + 1][2] - 1.0) * 100.0, 2) if idx + 1 < len(pts) else None
                            return (f"{y}-{m}", round((v / py - 1.0) * 100.0, 2), mom)
                    return None

                if sid == "CUSR0000SA0":
                    if yoy_info := latest_yoy():
                        ym_yoy, yoy_v, mom_v = yoy_info
                        latest_mom = round((lat_v / prev_m_v - 1.0) * 100.0, 2) if prev_m_v else mom_v
                        result["bls"]["cpi_yoy"] = {"ym": ym_yoy, "yoy": yoy_v, "mom": latest_mom}
                elif sid == "CUSR0000SA0L1E":
                    if yoy_info := latest_yoy():
                        result["bls"]["core_cpi_yoy"] = {"ym": yoy_info[0], "yoy": yoy_info[1]}
                elif sid == "LNS14000000":
                    result["bls"]["unemployment"] = {"ym": lat_ym, "value": lat_v, "prev": prev_m_v}
                elif sid == "CES0000000001" and prev_m_v is not None:
                    result["bls"]["nonfarm_k"] = {"ym": lat_ym, "diff_k": round(lat_v - prev_m_v, 0)}
            result["ok"] = True
    except Exception:
        pass

    try:
        d = json.loads(_http_get("https://api.db.nomics.world/v22/series/BEA/NIPA-T10101/A191RL-Q?observations=1", timeout=8).decode("utf-8"))
        doc = d["series"]["docs"][0]
        pairs = [(p, v) for p, v in zip(doc["period"], doc["value"]) if isinstance(v, (int, float))]
        if pairs:
            result["bea"]["gdp_qoq"] = {"period": pairs[-1][0], "value": round(pairs[-1][1], 1)}
            result["ok"] = True
    except Exception:
        pass

    try:
        d = json.loads(_http_get("https://api.db.nomics.world/v22/series/BEA/NIPA-T20804/DPCCRG-M?observations=1", timeout=8).decode("utf-8"))
        doc = d["series"]["docs"][0]
        pairs = [(p, v) for p, v in zip(doc["period"], doc["value"]) if isinstance(v, (int, float))]
        by_ym = dict(pairs)
        if pairs:
            ym, val = pairs[-1]
            if prev_yr := by_ym.get(f"{int(ym[:4]) - 1}{ym[4:]}"):
                result["bea"]["core_pce_yoy"] = {"ym": ym, "yoy": round((val / prev_yr - 1.0) * 100.0, 2)}
                result["ok"] = True
    except Exception:
        pass

    return result


def _classify_news(title: str, source_bonus: int = 0) -> tuple[str, int, bool]:
    if any(b in title for b in NOISE_KEYWORDS):
        return ("", -100, False)
    tu = title.upper()
    war_score = sum(w for k, w in WAR_GEO_KEYWORDS.items() if k.upper() in tu)
    mac_score = sum(w for k, w in MACRO_NEWS_KEYWORDS.items() if k.upper() in tu)
    if war_score == 0 and mac_score == 0:
        return ("", 0, False)
    is_breaking = any(bk in title for bk in BREAKING_ALERT_KEYWORDS)
    if war_score >= mac_score:
        return ("戰爭/地緣", war_score + mac_score // 2 + source_bonus, is_breaking)
    return ("總經/央行", mac_score + war_score // 2 + source_bonus, is_breaking)


def fetch_geopolitics_and_macro_news(limit: int = MAX_NEWS_TOTAL) -> dict[str, Any]:
    raw_items: list[dict[str, Any]] = []
    for src, url, bonus in [
        ("中央社國際", "https://feeds.feedburner.com/rsscna/intworld", 3),
        ("中央社兩岸", "https://feeds.feedburner.com/rsscna/mainland", 2),
        ("中央社財經", "https://feeds.feedburner.com/rsscna/finance", 2),
        ("BBC中文", "https://feeds.bbci.co.uk/zhongwen/trad/rss.xml", 3),
    ]:
        try:
            root = ET.fromstring(_http_get(url, timeout=8))
            for it in root.findall(".//item")[:25]:
                title, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
                ts = 0
                if pd := (it.findtext("pubDate") or ""):
                    try:
                        ts = int(parsedate_to_datetime(pd).timestamp())
                    except Exception:
                        pass
                if title and link:
                    tag, score, is_brk = _classify_news(title, bonus)
                    if score >= 6:
                        raw_items.append({"title": title, "url": link, "source": src, "tag": tag, "ts": ts, "score": score, "breaking": is_brk})
        except Exception:
            pass

    try:
        d = json.loads(_http_get("https://api.cnyes.com/media/api/v1/newslist/category/wd_macro?limit=15", timeout=8).decode("utf-8"))
        for it in d.get("items", {}).get("data", []):
            if it.get("magazine") or it.get("columnists"):
                continue
            title, nid, ts = (it.get("title") or "").strip(), it.get("newsId"), it.get("publishAt") or 0
            if title and nid:
                tag, score, is_brk = _classify_news(title, 2)
                if score >= 6:
                    raw_items.append({"title": title, "url": f"https://news.cnyes.com/news/id/{nid}", "source": "鉅亨總經", "tag": tag, "ts": ts, "score": score, "breaking": is_brk})
    except Exception:
        pass

    now_ts = int(datetime.now(tz=TZ_TW).timestamp())
    recent = [x for x in raw_items if x["ts"] == 0 or x["ts"] >= now_ts - 72 * 3600]
    recent.sort(key=lambda x: (x["score"], x["ts"]), reverse=True)
    deduped, seen = [], set()
    for item in recent:
        key = item["title"][:12]
        if key not in seen:
            seen.add(key)
            deduped.append(item)

    war_items = [x for x in deduped if x["tag"] == "戰爭/地緣"]
    mac_items = [x for x in deduped if x["tag"] == "總經/央行"]
    picked = war_items[:2] + mac_items[:1]
    for item in deduped:
        if len(picked) >= limit:
            break
        if item not in picked:
            picked.append(item)
    return {"picked": picked[:limit], "war_topics": war_items[:4], "breaking_3h": [x for x in deduped if x["breaking"] and x["ts"] >= now_ts - 4 * 3600][:3]}


def collect_all_data(mode: str = "all") -> dict[str, Any]:
    now = datetime.now(tz=TZ_TW)
    twse_box: dict[str, Any] = {"data": {"ok": False, "institutional": [], "margin": {}, "market_turnover_bn": None}}
    twse_thread = threading.Thread(target=lambda: twse_box.__setitem__("data", fetch_twse_chips()), daemon=True)
    twse_thread.start()

    with ThreadPoolExecutor(max_workers=5) as ex:
        f_mkt = ex.submit(fetch_all_markets)
        f_tai = ex.submit(fetch_taifex)
        f_twm = ex.submit(fetch_taiwan_macro)
        f_usm = ex.submit(fetch_us_macro)
        f_nws = ex.submit(fetch_geopolitics_and_macro_news, MAX_NEWS_TOTAL)
        markets, taifex, tw_macro, us_macro, news_pkg = f_mkt.result(20), f_tai.result(20), f_twm.result(20), f_usm.result(20), f_nws.result(20)

    twse_thread.join(timeout=8)
    return {
        "generated_at": now.strftime("%Y-%m-%d %H:%M (台灣時間)"), "date_str": now.strftime("%Y/%m/%d"),
        "mode": mode, "markets": markets, "twse": twse_box["data"],
        "taifex": taifex, "tw_macro": tw_macro, "us_macro": us_macro, "news_pkg": news_pkg,
    }


def _find(items: list[dict[str, Any]], sym: str) -> dict[str, Any] | None:
    return next((x for x in items if x.get("symbol") == sym and x.get("ok")), None)


def _fmt_num(val: float | None, digits: int = 2, signed: bool = False) -> str:
    return "—" if val is None else f"{{:{'+' if signed else ''},.{digits}f}}".format(val)


def _fmt_pct(val: float | None) -> str:
    return "—" if val is None else f"{'+' if val > 0 else ''}{val:.2f}%"


def _arrow(val: float | None) -> str:
    return "▬" if (val is None or abs(val) < 1e-9) else ("▲" if val > 0 else "▼")


def analyze_situation(data: dict[str, Any]) -> tuple[str, list[str]]:
    indices, assets = data["markets"]["indices"], data["markets"]["macro_assets"]
    twse, taifex, tw_m, us_m = data["twse"], data["taifex"], data["tw_macro"], data["us_macro"]
    war_topics = data["news_pkg"]["war_topics"]
    risk_points, bullets = 0, []

    twii, sox, gspc = _find(indices, "^TWII"), _find(indices, "^SOX"), _find(indices, "^GSPC")
    t_parts = []
    if twii:
        if (twii.get("bias_60") or 0) < 0:
            risk_points += 2
            t_parts.append(f"台股仍在月季線下方（距季線 {_fmt_pct(twii['bias_60'])}、距半年高點 {_fmt_pct(twii['drawdown_6m'])}），屬修正後震盪／反彈格局")
        elif (twii.get("bias_20") or 0) < 0:
            risk_points += 1
            t_parts.append(f"台股跌破月線但守季線（季線乖離 {_fmt_pct(twii['bias_60'])}），進入中段整理")
        else:
            t_parts.append(f"台股站穩月季線之上（{twii['trend_tag']}），趨勢偏多")
    if sox and gspc:
        sox_t = sox.get("trend_tag", "")
        if (sox.get("pct_1d") or 0) >= 2.0:
            t_parts.append(f"隔夜費半強彈 {_fmt_pct(sox['pct_1d'])}（{sox_t}），短線有利台股電子權值開盤情緒")
        elif (sox.get("pct_1d") or 0) <= -2.0:
            risk_points += 1
            t_parts.append(f"隔夜費半重挫 {_fmt_pct(sox['pct_1d'])}（{sox_t}），留意科技股賣壓")
        else:
            t_parts.append(f"S&P500 屬「{gspc.get('trend_tag', '震盪')}」、費半屬「{sox_t}」")
    if t_parts:
        bullets.append("• 【大盤位階】" + "；".join(t_parts) + "。")

    c_parts = []
    f_spot = next((x["diff_bn"] for x in twse.get("institutional", []) if "外資及陸資(不含" in x["name"]), None)
    t_spot = next((x["diff_bn"] for x in twse.get("institutional", []) if x["name"] == "投信"), None)
    f_oi = taifex.get("tx_oi", {}).get("外資及陸資", {}).get("net_oi")
    pcr = taifex.get("pcr", {}).get("oi_ratio")
    if f_spot is not None:
        if f_spot <= -150:
            risk_points += 1
            c_parts.append(f"外資現貨大幅提款 {abs(f_spot):.0f} 億")
        elif f_spot >= 150:
            c_parts.append(f"外資現貨大舉回補 +{f_spot:.0f} 億")
        else:
            c_parts.append(f"外資現貨 {f_spot:+.0f} 億")
    if t_spot is not None and abs(t_spot) >= 20:
        c_parts.append(f"投信{'逢低承接' if t_spot > 0 else '減碼'} {t_spot:+.0f} 億")
    if f_oi is not None:
        if f_oi <= -40000:
            risk_points += 2
            c_parts.append(f"外資台指期淨空單高達 {abs(f_oi):,} 口（空方避險沉重）")
        elif f_oi >= 10000:
            c_parts.append(f"外資台指期淨多單 {f_oi:+,d} 口偏多")
        else:
            c_parts.append(f"外資台指期淨口數 {f_oi:+,d} 口")
    if pcr is not None:
        if pcr < 85:
            risk_points += 1
            c_parts.append(f"選擇權 P/C 比僅 {pcr:.1f}%（偏空方結構）")
        elif pcr > 115:
            c_parts.append(f"選擇權 P/C 比 {pcr:.1f}%（下檔支撐強）")
    if c_parts:
        bullets.append("• 【籌碼結構】" + "，".join(c_parts) + "。")

    e_parts = []
    if cyc := tw_m.get("cycle"):
        if cyc["signal"] == "紅":
            risk_points += 1
            e_parts.append(f"台灣景氣紅燈連 {cyc['signal_streak']} 月（{cyc['score']}分）")
            if cyc.get("lead_lag_down", 0) >= 3:
                risk_points += 1
                e_parts.append(f"領先÷落後連 {cyc['lead_lag_down']} 月降（實體火熱但動能鈍化）")
        elif cyc["signal"] == "藍":
            e_parts.append(f"台灣景氣藍燈（{cyc['score']}分），處於長線低基期布局區")
        else:
            e_parts.append(f"台灣景氣{cyc['signal']}燈（{cyc['score']}分）")
    tr, bls, bea = us_m.get("treasury", {}), us_m.get("bls", {}), us_m.get("bea", {})
    if tr.get("y10") is not None:
        if tr["y10"] >= 4.5:
            risk_points += 1
            e_parts.append(f"美債 10Y 處於 {tr['y10']:.2f}% 高檔壓抑估值")
        else:
            e_parts.append(f"美債 10Y 報 {tr['y10']:.2f}%")
    cpi_v, pce_v = bls.get("cpi_yoy", {}).get("yoy"), bea.get("core_pce_yoy", {}).get("yoy")
    if cpi_v is not None or pce_v is not None:
        inf_s = "／".join(p for p in [f"美CPI {cpi_v:.2f}%" if cpi_v is not None else "", f"核心PCE {pce_v:.2f}%" if pce_v is not None else ""] if p)
        if (cpi_v or 0) >= 3.0 or (pce_v or 0) >= 2.8:
            risk_points += 1
            e_parts.append(f"{inf_s} 偏黏著，壓縮 Fed 寬鬆空間")
        else:
            e_parts.append(f"{inf_s} 相對受控")
    if e_parts:
        bullets.append("• 【經濟利率】" + "；".join(e_parts) + "。")

    vix, gold, oil = _find(assets, "^VIX"), _find(assets, "GC=F"), _find(assets, "CL=F")
    g_parts = []
    if vix and vix.get("price") is not None:
        if vix["price"] >= 25:
            risk_points += 2
            g_parts.append(f"VIX 高達 {vix['price']:.1f}（高度恐慌）")
        elif vix["price"] >= 20:
            risk_points += 1
            g_parts.append(f"VIX 報 {vix['price']:.1f}（高於 20 警戒線）")
        else:
            g_parts.append(f"VIX 報 {vix['price']:.1f}（波動溫和）")
    if gold and (gold.get("pct_1d") or 0) >= 1.5:
        g_parts.append(f"黃金急漲 {_fmt_pct(gold['pct_1d'])}（避險升溫）")
    if oil and (oil.get("pct_1d") or 0) >= 2.5:
        risk_points += 1
        g_parts.append(f"原油飆升 {_fmt_pct(oil['pct_1d'])}（留意戰爭供應與通膨風險）")
    elif oil and oil.get("price") is not None:
        g_parts.append(f"WTI 原油 {oil['price']:.1f} 美元")
    all_w = " ".join(w["title"] for w in war_topics)
    hot = [r for r, kws in [
        ("中東局勢", ["中東", "伊朗", "以色列", "加薩", "黎巴嫩", "紅海", "荷姆茲"]),
        ("俄烏戰事", ["俄烏", "烏克蘭", "俄羅斯", "普丁", "北約"]),
        ("台海/印太", ["台海", "共軍", "南海", "北韓", "朝鮮"]),
        ("美中關稅/出口管制", ["關稅", "貿易戰", "出口管制", "制裁", "晶片禁令"]),
    ] if any(k in all_w for k in kws)]
    g_parts.append(f"近期焦點：{'、'.join(hot)}" if hot else "近 48 小時暫無重大新增戰事升級頭條")
    bullets.append("• 【戰爭避險】" + "；".join(g_parts) + "。")

    if risk_points >= 6:
        regime = "🔴 偏防禦／高波動警戒（建議降槓桿、控倉位）"
        action = "技術面、籌碼與高利率／高 VIX 同時承壓，反彈先看月線壓力，切忌融資追高，保留充足現金並嚴設停損。"
    elif risk_points >= 3:
        regime = "🟡 震盪警戒／審慎操作（多空交戰、不追高）"
        action = "基本面與短線籌碼訊號分歧，維持中性倉位，重點觀察月季線攻防與外資期貨空單變化。"
    else:
        regime = "🟢 偏多穩健／順勢持有"
        action = "均線架構、波動率與總經環境整體配合，可維持偏多部位並留意美債與地緣突變即可。"
    bullets.append(f"• 【操作定調】{action}")
    return regime, bullets


def format_line_report(data: dict[str, Any]) -> str:
    mode, d = data["mode"], data["date_str"]
    header = f"☀️ 盤前總經與大盤情勢｜{d}" if mode == "morning" else (f"🌇 盤後籌碼與總經情勢｜{d}" if mode == "afternoon" else f"📊 台美總經、大盤與情勢報告｜{d}")
    regime, bullets = analyze_situation(data)
    lines = [header, f"更新：{data['generated_at']}", "", f"🧭【目前情勢總評】{regime}", *bullets, ""]

    lines.append("📈【台美大盤走勢與均線位階】")
    for q in data["markets"]["indices"]:
        if not q.get("ok"):
            continue
        dig = 0 if q["symbol"] in ("^TWII", "^DJI") else (1 if q["symbol"] in ("^NDX", "^SOX") else 2)
        tag = f"[{q['trend_tag']}]" if q.get("trend_tag") else ""
        lines.append(f"• {q['label']}：{_fmt_num(q['price'], dig)} ({_arrow(q['pct_1d'])}{_fmt_pct(q['pct_1d'])}) {tag}")
        sub = "｜".join(p for p in [f"5日{_fmt_pct(q['pct_5d'])}" if q.get("pct_5d") is not None else "", f"月線{_fmt_pct(q['bias_20'])}" if q.get("bias_20") is not None else "", f"季線{_fmt_pct(q['bias_60'])}" if q.get("bias_60") is not None else ""] if p)
        if sub:
            lines.append(f"   ↳ {sub}")
    if (tv := data["twse"].get("market_turnover_bn")) is not None:
        lines.append(f"• 台股集中成交值：{tv:,.0f} 億元")
    lines.append("")

    lines.append("🛡️【避險、匯率與油金（戰爭/資金雷達）】")
    for q in data["markets"]["macro_assets"]:
        if q.get("ok"):
            dig = 3 if q["symbol"] == "TWD=X" else 2
            d5 = f"｜5日 {_fmt_pct(q['pct_5d'])}" if q.get("pct_5d") is not None else ""
            lines.append(f"• {q['label']}：{_fmt_num(q['price'], dig)} ({_arrow(q['pct_1d'])}{_fmt_pct(q['pct_1d'])}{d5})")
    lines.append("")

    twse, taifex = data["twse"], data["taifex"]
    if twse.get("ok") or taifex.get("ok"):
        lines.append("🏦【台股法人籌碼與期權】")
        spot = []
        for inst in twse.get("institutional", []):
            n = inst["name"]
            if "外資及陸資(不含" in n:
                spot.append(f"外資 {inst['diff_bn']:+.1f}億")
            elif n == "投信":
                spot.append(f"投信 {inst['diff_bn']:+.1f}億")
            elif n == "合計":
                spot.append(f"三大合計 {inst['diff_bn']:+.1f}億")
        if spot:
            lines.append("• 現貨：" + "｜".join(spot))
        if "margin_diff_bn" in twse.get("margin", {}):
            m = twse["margin"]
            lines.append(f"• 融資餘額：{m['margin_balance_bn']:,.1f} 億（日變動 {m['margin_diff_bn']:+.1f} 億）")
        if tx := taifex.get("tx_oi", {}):
            if f_oi := tx.get("外資及陸資"):
                lines.append(f"• 台指期外資淨未平倉：{f_oi['net_oi']:+,d} 口（日 {f_oi['net_vol']:+,d}）")
            if t_oi := tx.get("投信"):
                lines.append(f"• 台指期投信淨未平倉：{t_oi['net_oi']:+,d} 口（日 {t_oi['net_vol']:+,d}）")
        if (pcr := taifex.get("pcr", {})).get("oi_ratio") is not None:
            lines.append(f"• 選擇權 Put/Call OI比：{pcr['oi_ratio']:.2f}%（前日 {pcr.get('prev_oi_ratio', 0):.2f}%）")
        lines.append("")

    us_m = data["us_macro"]
    lines.append("🇺🇸【美國核心經濟與利率數據】")
    tr = us_m.get("treasury", {})
    if tr.get("y10") is not None:
        b1 = f"{tr['y10_1d_bps']:+.1f}bp" if tr.get("y10_1d_bps") is not None else ""
        b5 = f" / 5日{tr['y10_5d_bps']:+.0f}bp" if tr.get("y10_5d_bps") is not None else ""
        lines.append(f"• 美債殖利率({tr.get('date', '')})：10Y {tr['y10']:.2f}% ({b1}{b5})｜2Y {tr.get('y2', 0):.2f}%｜30Y {tr.get('y30', 0):.2f}%")
        lines.append(f"• 殖利率利差：10Y-2Y {tr.get('spread_10_2', 0):+.2f}%｜10Y-3M {tr.get('spread_10_3m', 0):+.2f}%")
    if rates := us_m.get("rates"):
        e, s = rates.get("effr", {}).get("rate"), rates.get("sofr", {}).get("rate")
        if e is not None:
            lines.append(f"• Fed 基準利率：EFFR {e:.2f}%｜SOFR {s:.2f}%" if s is not None else f"• Fed EFFR：{e:.2f}%")
    bls, bea = us_m.get("bls", {}), us_m.get("bea", {})
    if cpi := bls.get("cpi_yoy"):
        cc = bls.get("core_cpi_yoy", {}).get("yoy")
        cc_s = f"｜核心CPI {cc:.2f}%" if cc is not None else ""
        mom_s = f" (月增{cpi['mom']:+.2f}%)" if cpi.get("mom") is not None else ""
        lines.append(f"• 美國 CPI({cpi['ym']})：年增 {cpi['yoy']:.2f}%{mom_s}{cc_s}")
    if pce := bea.get("core_pce_yoy"):
        lines.append(f"• 美國核心 PCE({pce['ym']})：年增 {pce['yoy']:.2f}%（Fed 基準目標 2%）")
    jobs = [p for p in [
        f"失業率 {bls['unemployment']['value']:.1f}%({bls['unemployment']['ym']})" if "unemployment" in bls else "",
        f"非農月增 {bls['nonfarm_k']['diff_k']:+.0f}千人" if "nonfarm_k" in bls else "",
        f"實質GDP季增年率 {bea['gdp_qoq']['value']:+.1f}%({bea['gdp_qoq']['period']})" if "gdp_qoq" in bea else "",
    ] if p]
    if jobs:
        lines.append("• 就業與成長：" + "｜".join(jobs))
    lines.append("")

    tw_m = data["tw_macro"]
    lines.append("🇹🇼【台灣核心經濟數據（國發會官方）】")
    if cyc := tw_m.get("cycle"):
        ds = f"({cyc['score_diff']:+d}分)" if cyc.get("score_diff") else ""
        st = f"連{cyc['lead_lag_down']}月降" if cyc.get("lead_lag_down") else f"連{cyc['lead_lag_up']}月升"
        lines.append(f"• 景氣對策信號({cyc['ym']})：{cyc['signal']}燈 {cyc['score']}分{ds}｜連 {cyc['signal_streak']} 個月")
        lines.append(f"• 領先指標：{cyc['leading']}｜同時：{cyc.get('coincident', '—')}｜領先÷落後：{cyc['lead_lag_ratio']} ({st})")
    if (pmi := tw_m.get("pmi")) and pmi.get("pmi") is not None:
        ds = f"({pmi['pmi_diff']:+.1f})" if pmi.get("pmi_diff") is not None else ""
        lines.append(f"• 採購經理人({pmi['ym']})：製造業 PMI {pmi['pmi']:.1f}{ds}｜非製造業 NMI {pmi.get('nmi', 0):.1f}")
    trade = [p for p in [
        f"海關出口 YoY {tw_m['customs_export']['yoy_pct']:+.1f}%" if "customs_export" in tw_m else "",
        f"半導體設備進口 YoY {tw_m['semi_equip_import']['yoy_pct']:+.1f}%" if "semi_equip_import" in tw_m else "",
    ] if p]
    if trade:
        lines.append("• 外貿動能：" + "｜".join(trade))
    extra = [p for p in [
        f"工業生產 YoY {tw_m['industrial_prod']['yoy_pct']:+.1f}%" if "industrial_prod" in tw_m else "",
        f"外銷訂單動向 {tw_m['export_order_idx']['value']}" if "export_order_idx" in tw_m else "",
        f"失業率 {tw_m['unemployment']['value']:.2f}%" if "unemployment" in tw_m else "",
        f"M1B YoY {tw_m['m1b_yoy']['yoy_pct']:+.1f}%" if "m1b_yoy" in tw_m else "",
    ] if p]
    if extra:
        lines.append("• 內外指標：" + "｜".join(extra))
    lines.append("")

    if picked := data["news_pkg"]["picked"]:
        lines.append("🌍【重磅地緣／戰爭與總經快訊（精選）】")
        for idx, n in enumerate(picked, 1):
            lines.append(f"{idx}. [{n['tag']}] {n['title']}\n   {n['url']}")

    return "\n".join(lines).strip()


def format_breaking_alert(data: dict[str, Any]) -> str | None:
    now_ts = int(datetime.now(tz=TZ_TW).timestamp())
    fresh_cut = now_ts - 4 * 3600
    reasons: list[str] = []
    for sym, name, th in [("^TWII", "台股加權", 2.5), ("^SOX", "費城半導體", 4.0), ("^GSPC", "S&P 500", 2.5)]:
        q = _find(data["markets"]["indices"], sym)
        if q and q.get("mkt_ts", 0) >= fresh_cut and q.get("pct_1d") is not None and abs(q["pct_1d"]) >= th:
            reasons.append(f"• {name} 劇烈波動 {_fmt_pct(q['pct_1d'])}（現報 {_fmt_num(q['price'], 1)}）")
    for sym, name, th in [("CL=F", "WTI 原油", 4.0), ("GC=F", "黃金期貨", 2.5), ("^VIX", "VIX 恐慌指數", 15.0)]:
        q = _find(data["markets"]["macro_assets"], sym)
        if q and q.get("mkt_ts", 0) >= fresh_cut and q.get("pct_1d") is not None and q["pct_1d"] >= th:
            reasons.append(f"• {name} 急漲 {_fmt_pct(q['pct_1d'])}（現報 {_fmt_num(q['price'], 2)}）")
    brk_news = data["news_pkg"]["breaking_3h"]
    if not reasons and not brk_news:
        return None
    lines = [f"🚨【突發重大情勢快訊】{data['generated_at']}", ""]
    if reasons:
        lines.extend(["⚡【市場劇烈異動】", *reasons, ""])
    if brk_news:
        lines.append("🌍【即時重大地緣／戰爭／政策快訊】")
        lines.extend(f"• [{n['tag']}] {n['title']}\n  {n['url']}" for n in brk_news)
    return "\n".join(lines).strip()


def send_line(text: str) -> bool:
    token, user_id = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip(), os.getenv("LINE_USER_ID", "").strip()
    if not token:
        print("[LINE] 尚未設定 LINE_CHANNEL_ACCESS_TOKEN，略過推播。")
        return False
    chunks, cur, cur_len = [], [], 0
    for ln in text.splitlines():
        if cur_len + len(ln) + 1 > 4500 and cur:
            chunks.append("\n".join(cur))
            cur, cur_len = [ln], len(ln)
        else:
            cur.append(ln)
            cur_len += len(ln) + 1
    if cur:
        chunks.append("\n".join(cur))
    messages = [{"type": "text", "text": c} for c in chunks[:5]]
    endpoint, payload, label = (
        ("https://api.line.me/v2/bot/message/push", {"to": user_id, "messages": messages}, "push")
        if user_id else
        ("https://api.line.me/v2/bot/message/broadcast", {"messages": messages}, "broadcast")
    )
    req = urllib.request.Request(endpoint, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(f"[LINE] 推播成功（{label}，HTTP {resp.status}）")
            return True
    except urllib.error.HTTPError as exc:
        print(f"[LINE] 推播失敗（HTTP {exc.code}）：{exc.read().decode('utf-8', errors='ignore')}")
        return False


def send_email_if_configured(subject: str, text_body: str) -> bool:
    user, pw = os.getenv("GMAIL_USER", "").strip(), os.getenv("GMAIL_APP_PASSWORD", "").strip()
    to_raw = os.getenv("EMAIL_TO", user).strip()
    if not user or not pw or not to_raw:
        return False
    recipients = [a.strip() for a in to_raw.split(",") if a.strip()]
    msg = MIMEMultipart("alternative")
    msg["From"], msg["To"], msg["Subject"] = f"每日財經雷達 <{user}>", ", ".join(recipients), Header(subject, "utf-8")
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(f"<pre style='font-family:sans-serif;line-height:1.6;white-space:pre-wrap;'>{html.escape(text_body)}</pre>", "html", "utf-8"))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=20) as srv:
            srv.login(user, pw)
            srv.sendmail(user, recipients, msg.as_string())
        print("[Email] 寄送成功")
        return True
    except Exception as exc:
        print(f"[Email] 寄送失敗：{exc}")
        return False


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["morning", "afternoon", "all", "alert"], default="all")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    data = collect_all_data(mode=args.mode)
    if args.mode == "alert":
        msg = format_breaking_alert(data)
        if not msg:
            print("[Alert] 目前無突發戰事／地緣或極端行情異動，維持靜音。")
            return
    else:
        msg = format_line_report(data)
    if args.dry_run:
        print(msg)
        return
    line_ok = send_line(msg)
    send_email_if_configured(msg.splitlines()[0], msg)
    if not line_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
