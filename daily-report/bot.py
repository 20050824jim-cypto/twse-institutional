#!/usr/bin/env python3
"""
每日台美市場與總經自動推播機器人（單檔整合版｜零外部套件依賴）
- 資料來源（全免費官方／公開資料）：
  Yahoo Finance、TWSE 證交所、TAIFEX 期交所、國發會開放資料（景氣燈號／PMI）、
  美國財政部（美債殖利率）、紐約聯準銀行（EFFR/SOFR）、鉅亨網、中央社財經 RSS
- 推播管道：LINE Messaging API（只需要 LINE_CHANNEL_ACCESS_TOKEN，LINE_USER_ID 選填）
            亦支援 Gmail（有填 GMAIL_USER + GMAIL_APP_PASSWORD 會自動加寄）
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

# ===========================================================================
# 1. 可隨時修改的個人追蹤設定區
# ===========================================================================
US_GLOBAL_SYMBOLS = [
    ("^GSPC", "S&P 500"),
    ("^NDX", "那斯達克 100"),
    ("^DJI", "道瓊工業"),
    ("^SOX", "費城半導體"),
    ("TSM", "台積電 ADR"),
    ("NVDA", "輝達 NVDA"),
    ("^VIX", "恐慌指數 VIX"),
    ("TWD=X", "美元/台幣"),
    ("DX-Y.NYB", "美元指數 DXY"),
    ("GC=F", "黃金期貨"),
    ("CL=F", "WTI 原油"),
]

# 可以在這裡增減自己的台股持股或 ETF（上市加 .TW、上櫃加 .TWO）
TW_SYMBOLS = [
    ("^TWII", "台股加權指數"),
    ("2330.TW", "台積電 (2330)"),
    ("2454.TW", "聯發科 (2454)"),
    ("2317.TW", "鴻海 (2317)"),
    ("0050.TW", "元大台灣50 (0050)"),
]

ALERT_THRESHOLDS = {
    "sox_pct": 2.5,
    "gspc_pct": 1.5,
    "tsm_pct": 3.0,
    "twii_pct": 1.5,
    "vix_level": 20.0,
    "vix_spike_pct": 10.0,
    "foreign_spot_bn": 200.0,
    "foreign_fut_oi": 35000,
}

HIGH_IMPACT_KEYWORDS = {
    "Fed": 5, "聯準會": 5, "FOMC": 5, "鮑爾": 4, "降息": 4, "升息": 4,
    "CPI": 5, "PCE": 5, "非農": 5, "失業率": 4, "美債": 4, "殖利率": 4,
    "關稅": 5, "川普": 4, "貿易戰": 4, "央行": 4, "匯率": 3, "新台幣": 3,
    "景氣燈號": 5, "景氣對策信號": 5, "外銷訂單": 5, "進出口": 4, "出口": 3,
    "PMI": 5, "GDP": 4, "通膨": 4,
    "台積電": 4, "輝達": 4, "NVIDIA": 4, "費半": 4, "AI": 3, "半導體": 3,
    "外資": 3, "三大法人": 3, "台股": 3, "大盤": 3, "法說": 4, "財報": 4,
    "營收": 3, "展望": 3, "資本支出": 4,
}
NOISE_KEYWORDS = ["抽獎", "促銷", "優惠", "開箱", "星座", "美食", "旅遊", "房市廣告"]
MAX_NEWS_LINE = 6
MAX_NEWS_EMAIL = 10

# ===========================================================================
# 2. 共用工具與免費資料抓取
# ===========================================================================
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


def fetch_yahoo_quote(symbol: str, label: str) -> dict[str, Any]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=10d&interval=1d"
    try:
        data = json.loads(_http_get(url, timeout=8).decode("utf-8"))
        res = data["chart"]["result"][0]
        meta = res["meta"]
        timestamps = res.get("timestamp", [])
        closes_raw = res["indicators"]["quote"][0].get("close", [])
        valid_pairs = [(ts, c) for ts, c in zip(timestamps, closes_raw) if c is not None]

        price = meta.get("regularMarketPrice")
        if price is None and valid_pairs:
            price = valid_pairs[-1][1]

        mkt_ts = meta.get("regularMarketTime")
        prev_close = meta.get("previousClose")
        if prev_close is None and len(valid_pairs) >= 2:
            last_ts, last_close = valid_pairs[-1]
            same_day = bool(mkt_ts and abs(mkt_ts - last_ts) < 20 * 3600)
            same_val = bool(price is not None and abs(last_close - price) <= max(abs(price) * 1e-4, 0.01))
            prev_close = valid_pairs[-2][1] if (same_day or same_val) else last_close
        if prev_close is None:
            prev_close = meta.get("chartPreviousClose")

        change = (price - prev_close) if (price is not None and prev_close) else None
        pct = (change / prev_close * 100.0) if (change is not None and prev_close) else None
        trade_date = datetime.fromtimestamp(mkt_ts, tz=TZ_TW).strftime("%m/%d") if mkt_ts else ""
        return {"symbol": symbol, "label": label, "price": price, "pct": pct, "date": trade_date, "ok": price is not None}
    except Exception as exc:
        return {"symbol": symbol, "label": label, "ok": False, "error": str(exc)}


def fetch_all_quotes() -> dict[str, list[dict[str, Any]]]:
    items = [("us", s, l) for s, l in US_GLOBAL_SYMBOLS] + [("tw", s, l) for s, l in TW_SYMBOLS]
    us_res, tw_res = [], []
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = [(g, ex.submit(fetch_yahoo_quote, s, l)) for g, s, l in items]
        for g, f in futs:
            (us_res if g == "us" else tw_res).append(f.result())
    return {"us": us_res, "tw": tw_res}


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
                net_oi = _to_float(r.get("OpenInterest(Net)"))
                net_vol = _to_float(r.get("TradingVolume(Net)"))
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
            latest = main_rows[-1]
            ym = latest["Date"].strip()
            sig = latest["景氣對策信號"].strip()
            streak = 0
            for r in reversed(main_rows):
                if r["景氣對策信號"].strip() == sig:
                    streak += 1
                else:
                    break
            leads = [v for r in main_rows if (v := _to_float(r.get("領先指標不含趨勢指數"))) is not None]
            ratios = [round(l / g * 100.0, 2) for r in main_rows if (l := _to_float(r.get("領先指標不含趨勢指數"))) and (g := _to_float(r.get("落後指標不含趨勢指數")))]
            result["cycle"] = {
                "ym": f"{ym[:4]}-{ym[4:]}",
                "score": int(float(latest["景氣對策信號綜合分數"])),
                "signal": sig,
                "signal_streak": streak,
                "leading": round(leads[-1], 2) if leads else None,
                "lead_lag_ratio": ratios[-1] if ratios else None,
                "lead_lag_down_streak": _count_streak(ratios, "down") if ratios else 0,
                "lead_lag_up_streak": _count_streak(ratios, "up") if ratios else 0,
            }
            result["ok"] = True

        lead_c = read_csv("領先指標構成項目.csv")
        if s := _calc_yoy(lead_c, "名目半導體設備進口(新臺幣百萬元)"):
            result["semi_equip_import"] = s
        coinc_c = read_csv("同時指標構成項目.csv")
        if e := _calc_yoy(coinc_c, "海關出口值(十億元)"):
            result["customs_export"] = e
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
                "ym": f"{ym[:4]}-{ym[4:]}",
                "pmi": pmi,
                "pmi_diff": round(pmi - ppmi, 1) if (pmi is not None and ppmi is not None) else None,
                "nmi": _to_float(latest.get("NMI")),
            }
            result["ok"] = True
    except Exception:
        pass
    return result


def fetch_us_macro() -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "treasury": {}, "rates": {}}
    yr_now = datetime.now(tz=TZ_TW).year
    for yr in (yr_now, yr_now - 1):
        try:
            url = f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{yr}/all?type=daily_treasury_yield_curve&field_tdr_date_value={yr}&page&_format=csv"
            rows = list(csv.DictReader(io.StringIO(_http_get(url, timeout=10).decode("utf-8-sig", errors="replace"))))
            if rows:
                lat, prv = rows[0], (rows[1] if len(rows) > 1 else {})
                y2, y10, p10 = _to_float(lat.get("2 Yr")), _to_float(lat.get("10 Yr")), _to_float(prv.get("10 Yr"))
                result["treasury"] = {
                    "date": lat.get("Date", ""),
                    "y2": y2,
                    "y10": y10,
                    "y10_bps": round((y10 - p10) * 100, 1) if (y10 is not None and p10 is not None) else None,
                    "spread_10_2": round(y10 - y2, 2) if (y10 is not None and y2 is not None) else None,
                }
                result["ok"] = True
                break
        except Exception:
            pass
    try:
        d = json.loads(_http_get("https://markets.newyorkfed.org/api/rates/unsecured/effr/last/2.json", timeout=8).decode("utf-8"))
        if d.get("refRates"):
            result["rates"]["effr"] = {"date": d["refRates"][0].get("effectiveDate", ""), "rate": d["refRates"][0].get("percentRate")}
            result["ok"] = True
    except Exception:
        pass
    return result


def _score_news(title: str, bonus: int = 0) -> int:
    if any(b in title for b in NOISE_KEYWORDS):
        return -100
    tu = title.upper()
    return bonus + sum(w for k, w in HIGH_IMPACT_KEYWORDS.items() if k.upper() in tu)


def fetch_important_news(limit: int = 10) -> list[dict[str, Any]]:
    raw_items: list[dict[str, Any]] = []
    for cat, src, bonus in [("tw_stock", "鉅亨台股", 1), ("us_stock", "鉅亨美股", 2), ("wd_macro", "鉅亨總經", 3)]:
        try:
            d = json.loads(_http_get(f"https://api.cnyes.com/media/api/v1/newslist/category/{cat}?limit=15", timeout=8).decode("utf-8"))
            for it in d.get("items", {}).get("data", []):
                if it.get("magazine") or it.get("columnists"):
                    continue
                title, nid, ts = (it.get("title") or "").strip(), it.get("newsId"), it.get("publishAt") or 0
                if title and nid:
                    raw_items.append({
                        "title": title,
                        "url": f"https://news.cnyes.com/news/id/{nid}",
                        "source": src,
                        "ts": ts,
                        "score": _score_news(title, bonus + (2 if it.get("isCategoryHeadline") else 0)),
                    })
        except Exception:
            pass
    try:
        root = ET.fromstring(_http_get("https://feeds.feedburner.com/rsscna/finance", timeout=8))
        for it in root.findall(".//item")[:20]:
            title, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
            ts = 0
            if pd := (it.findtext("pubDate") or ""):
                try:
                    ts = int(parsedate_to_datetime(pd).timestamp())
                except Exception:
                    pass
            if title and link:
                raw_items.append({"title": title, "url": link, "source": "中央社財經", "ts": ts, "score": _score_news(title, 3)})
    except Exception:
        pass

    cutoff = int(datetime.now(tz=TZ_TW).timestamp()) - 72 * 3600
    filtered = [x for x in raw_items if x["score"] > 0 and (x["ts"] == 0 or x["ts"] >= cutoff)]
    filtered.sort(key=lambda x: (x["score"], x["ts"]), reverse=True)
    deduped, seen = [], set()
    for item in filtered:
        key = item["title"][:14]
        if key not in seen:
            seen.add(key)
            deduped.append(item)
            if len(deduped) >= limit:
                break
    return deduped


def collect_all_data(mode: str = "all") -> dict[str, Any]:
    now = datetime.now(tz=TZ_TW)
    twse_box: dict[str, Any] = {"data": {"ok": False, "institutional": [], "margin": {}, "market_turnover_bn": None}}
    twse_thread = threading.Thread(target=lambda: twse_box.__setitem__("data", fetch_twse_chips()), daemon=True)
    twse_thread.start()

    with ThreadPoolExecutor(max_workers=5) as ex:
        f_q = ex.submit(fetch_all_quotes)
        f_t = ex.submit(fetch_taifex)
        f_tm = ex.submit(fetch_taiwan_macro)
        f_um = ex.submit(fetch_us_macro)
        f_n = ex.submit(fetch_important_news, MAX_NEWS_EMAIL)
        quotes, taifex, tw_macro, us_macro, news = f_q.result(20), f_t.result(20), f_tm.result(20), f_um.result(20), f_n.result(20)

    twse_thread.join(timeout=8)
    return {
        "generated_at": now.strftime("%Y-%m-%d %H:%M (台灣時間)"),
        "date_str": now.strftime("%Y/%m/%d"),
        "mode": mode,
        "quotes": quotes,
        "twse": twse_box["data"],
        "taifex": taifex,
        "tw_macro": tw_macro,
        "us_macro": us_macro,
        "news": news,
    }


# ===========================================================================
# 3. 報告組裝與重大異動提醒
# ===========================================================================
def _fmt_num(val: float | None, digits: int = 2, signed: bool = False) -> str:
    return "—" if val is None else f"{{:{'+' if signed else ''},.{digits}f}}".format(val)


def _fmt_pct(val: float | None) -> str:
    return "—" if val is None else f"{'+' if val > 0 else ''}{val:.2f}%"


def _arrow(val: float | None) -> str:
    return "▬" if (val is None or abs(val) < 1e-9) else ("▲" if val > 0 else "▼")


def _find_q(quotes: list[dict[str, Any]], sym: str) -> dict[str, Any] | None:
    return next((q for q in quotes if q.get("symbol") == sym and q.get("ok")), None)


def build_alerts(data: dict[str, Any]) -> list[str]:
    alerts: list[str] = []
    us_q, tw_q = data["quotes"]["us"], data["quotes"]["tw"]
    for sym, name, k in [("^SOX", "費城半導體", "sox_pct"), ("^GSPC", "S&P 500", "gspc_pct"), ("TSM", "台積電 ADR", "tsm_pct")]:
        q = _find_q(us_q, sym)
        if q and q.get("pct") is not None and abs(q["pct"]) >= ALERT_THRESHOLDS[k]:
            alerts.append(f"{name} 單日大幅波動 {_fmt_pct(q['pct'])}（收 {_fmt_num(q['price'])}）")
    if vix := _find_q(us_q, "^VIX"):
        if (vix.get("price") or 0) >= ALERT_THRESHOLDS["vix_level"]:
            alerts.append(f"恐慌指數 VIX 升至 {_fmt_num(vix['price'])}（警戒區 ≥ {ALERT_THRESHOLDS['vix_level']:.0f}）")
    if twii := _find_q(tw_q, "^TWII"):
        if twii.get("pct") is not None and abs(twii["pct"]) >= ALERT_THRESHOLDS["twii_pct"]:
            alerts.append(f"台股加權指數波動 {_fmt_pct(twii['pct'])}（收 {_fmt_num(twii['price'], 0)}）")
    for inst in data["twse"].get("institutional", []):
        if "外資及陸資(不含" in inst["name"] and abs(inst["diff_bn"]) >= ALERT_THRESHOLDS["foreign_spot_bn"]:
            alerts.append(f"外資現貨單日{'大買' if inst['diff_bn'] > 0 else '大賣'} {abs(inst['diff_bn']):.1f} 億元")
    if f_tx := data["taifex"].get("tx_oi", {}).get("外資及陸資"):
        if abs(f_tx["net_oi"]) >= ALERT_THRESHOLDS["foreign_fut_oi"]:
            alerts.append(f"外資台指期{'淨多單' if f_tx['net_oi'] > 0 else '淨空單'}達 {abs(f_tx['net_oi']):,} 口")
    if cyc := data["tw_macro"].get("cycle"):
        if cyc["signal"] == "紅" and cyc["signal_streak"] >= 3:
            alerts.append(f"台灣景氣燈號紅燈（{cyc['score']}分）連 {cyc['signal_streak']} 個月，留意高檔控倉")
        if cyc.get("lead_lag_down_streak", 0) >= 3:
            alerts.append(f"景氣「領先÷落後」連 {cyc['lead_lag_down_streak']} 月下降（{cyc['lead_lag_ratio']}）")
    return alerts


def format_line_message(data: dict[str, Any]) -> str:
    mode, d = data["mode"], data["date_str"]
    title = (
        f"☀️ 盤前財經雷達｜{d}（美股＋總經＋新聞）" if mode == "morning"
        else f"🌇 台股盤後雷達｜{d}（大盤＋籌碼＋總經）" if mode == "afternoon"
        else f"📊 每日台美市場與總經報告｜{d}"
    )
    lines = [title, f"更新：{data['generated_at']}", ""]

    if alerts := build_alerts(data):
        lines.append("🚨【重大異動與風控提醒】")
        lines.extend(f"• {a}" for a in alerts[:5])
        lines.append("")

    if mode in ("morning", "all"):
        lines.append("🌎【美股、匯率與原物料】")
        for q in data["quotes"]["us"]:
            if q.get("ok"):
                dig = 3 if q["symbol"] == "TWD=X" else 2
                lines.append(f"• {q['label']}：{_fmt_num(q['price'], dig)} ({_arrow(q['pct'])}{_fmt_pct(q['pct'])})")
        lines.append("")

    if mode in ("afternoon", "all"):
        lines.append("🇹🇼【台股大盤與核心權值】")
        for q in data["quotes"]["tw"]:
            if q.get("ok"):
                dig = 0 if q["symbol"] == "^TWII" else 1
                lines.append(f"• {q['label']}：{_fmt_num(q['price'], dig)} ({_arrow(q['pct'])}{_fmt_pct(q['pct'])})")
        if (tv := data["twse"].get("market_turnover_bn")) is not None:
            lines.append(f"• 大盤成交值：{tv:,.1f} 億元")
        lines.append("")

    twse, taifex = data["twse"], data["taifex"]
    if mode in ("afternoon", "all") or taifex.get("ok"):
        lines.append("🏦【台股法人籌碼與情緒】")
        for inst in twse.get("institutional", []):
            name = inst["name"].replace("外資及陸資(不含外資自營商)", "外資").replace("自營商(自行買賣)", "自營(自行)").replace("自營商(避險)", "自營(避險)")
            if "外資自營商" not in name:
                lines.append(f"• 現貨 {name}：{_fmt_num(inst['diff_bn'], 1, signed=True)} 億")
        if "margin_diff_bn" in twse.get("margin", {}):
            m = twse["margin"]
            lines.append(f"• 融資餘額：{m['margin_balance_bn']:,.1f} 億 ({_fmt_num(m['margin_diff_bn'], 1, signed=True)} 億)")
        for k, sk in [("外資及陸資", "外資"), ("投信", "投信"), ("自營商", "自營")]:
            if k in taifex.get("tx_oi", {}):
                v = taifex["tx_oi"][k]
                lines.append(f"• 台指期 {sk}淨未平倉：{v['net_oi']:+,d} 口（日變動 {v['net_vol']:+,d}）[{taifex.get('date', '')}]")
        if (pcr := taifex.get("pcr", {})).get("oi_ratio") is not None:
            lines.append(f"• 選擇權 Put/Call OI比：{pcr['oi_ratio']:.2f}%（前日 {pcr.get('prev_oi_ratio', 0):.2f}%）")
        lines.append("")

    lines.append("🧭【台美總經關鍵雷達】")
    tr = data["us_macro"].get("treasury", {})
    if tr.get("y10") is not None:
        bps = f" ({tr['y10_bps']:+.1f}bp)" if tr.get("y10_bps") is not None else ""
        lines.append(f"• 美債 10Y：{tr['y10']:.2f}%{bps}｜2Y：{tr.get('y2', 0):.2f}%｜10Y-2Y：{tr.get('spread_10_2', 0):+.2f}%")
    if effr := data["us_macro"].get("rates", {}).get("effr"):
        lines.append(f"• Fed 有效利率 (EFFR)：{effr['rate']:.2f}% ({effr['date']})")
    if cyc := data["tw_macro"].get("cycle"):
        lines.append(f"• 台灣景氣燈號：{cyc['signal']}燈 {cyc['score']}分（連{cyc['signal_streak']}月｜{cyc['ym']}）")
        if cyc.get("lead_lag_ratio") is not None:
            st = f"連{cyc['lead_lag_down_streak']}月降" if cyc.get("lead_lag_down_streak") else f"連{cyc['lead_lag_up_streak']}月升"
            lines.append(f"• 領先指標：{cyc['leading']}｜領先÷落後：{cyc['lead_lag_ratio']}（{st}）")
    if (pmi := data["tw_macro"].get("pmi")) and pmi.get("pmi") is not None:
        ds = f" ({pmi['pmi_diff']:+.1f})" if pmi.get("pmi_diff") is not None else ""
        lines.append(f"• 台灣 PMI：{pmi['pmi']:.1f}{ds}｜NMI：{pmi.get('nmi', 0):.1f} ({pmi['ym']})")
    parts = []
    if exp := data["tw_macro"].get("customs_export"):
        parts.append(f"海關出口 YoY {exp['yoy_pct']:+.1f}%")
    if semi := data["tw_macro"].get("semi_equip_import"):
        parts.append(f"半導體設備進口 YoY {semi['yoy_pct']:+.1f}%")
    if parts:
        lines.append("• " + "｜".join(parts))
    lines.append("")

    if news := data["news"][:MAX_NEWS_LINE]:
        lines.append("📰【重要財經新聞精選】")
        for idx, n in enumerate(news, 1):
            lines.append(f"{idx}. [{n['source']}] {n['title']}\n   {n['url']}")

    return "\n".join(lines).strip()


# ===========================================================================
# 4. LINE Messaging API 推播（支援 push 與免 User ID 的 broadcast）+ 選用 Gmail
# ===========================================================================
def send_line(text: str) -> bool:
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    user_id = os.getenv("LINE_USER_ID", "").strip()
    if not token:
        print("[LINE] 尚未設定 LINE_CHANNEL_ACCESS_TOKEN，略過推播。")
        return False

    # 切段避免超過 LINE 單則 5000 字限制
    chunks, cur = [], []
    cur_len = 0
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

    if user_id:
        endpoint, payload, label = "https://api.line.me/v2/bot/message/push", {"to": user_id, "messages": messages}, "push"
    else:
        endpoint, payload, label = "https://api.line.me/v2/bot/message/broadcast", {"messages": messages}, "broadcast"

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(f"[LINE] 推播成功（{label}，HTTP {resp.status}）")
            return True
    except urllib.error.HTTPError as exc:
        print(f"[LINE] 推播失敗（HTTP {exc.code}）：{exc.read().decode('utf-8', errors='ignore')}")
        return False


def send_email_if_configured(subject: str, text_body: str) -> bool:
    user = os.getenv("GMAIL_USER", "").strip()
    pw = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    to_raw = os.getenv("EMAIL_TO", user).strip()
    if not user or not pw or not to_raw:
        return False
    recipients = [a.strip() for a in to_raw.split(",") if a.strip()]
    msg = MIMEMultipart("alternative")
    msg["From"] = f"每日財經雷達 <{user}>"
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = Header(subject, "utf-8")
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
    parser.add_argument("--mode", choices=["morning", "afternoon", "all"], default="all")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    data = collect_all_data(mode=args.mode)
    msg = format_line_message(data)
    if args.dry_run:
        print(msg)
        return
    line_ok = send_line(msg)
    send_email_if_configured(msg.splitlines()[0], msg)
    if not line_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
