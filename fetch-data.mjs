// 抓取台股三大法人買賣金額 + 加權指數歷史資料 (2004-04-07 至今)
// 歷史批次透過 FinMind API (來源為 TWSE BFI82U)，並以 TWSE API 補齊最新交易日
// 用法: node fetch-data.mjs [起始日期 YYYY-MM-DD]   (預設 2004-04-07)
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const DIR = path.dirname(fileURLToPath(import.meta.url));
const CACHE = path.join(DIR, 'data', 'cache.json');
const OUT_JS = path.join(DIR, 'data', 'data.js');
const DEFAULT_START = '2004-04-07'; // TWSE BFI82U 最早提供日期 (民國93年4月7日)

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const num = (s) => Number(String(s).replace(/,/g, '')) || 0;
const fmt = (d) => d.toISOString().slice(0, 10);
const ymd = (s) => s.replace(/-/g, '');

fs.mkdirSync(path.dirname(CACHE), { recursive: true });
const cache = fs.existsSync(CACHE)
  ? JSON.parse(fs.readFileSync(CACHE, 'utf8'))
  : { days: {}, noTrade: {}, taiex: {}, taiexMonths: {} };

const startArg = process.argv[2] || DEFAULT_START;
cache.start = cache.start && cache.start < startArg ? cache.start : startArg;

async function getJSON(url, tries = 4) {
  for (let i = 0; i < tries; i++) {
    try {
      const res = await fetch(url, { headers: { 'User-Agent': 'Mozilla/5.0', Accept: 'application/json' } });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return await res.json();
    } catch (e) {
      const wait = 3000 * (i + 1);
      console.warn(`  請求失敗 (${e.message})，${wait / 1000}s 後重試...`);
      await sleep(wait);
    }
  }
  throw new Error('多次重試失敗: ' + url);
}

function save() {
  const rows = Object.keys(cache.days)
    .sort()
    .map((d) => ({ d, ...cache.days[d], ix: cache.taiex[d] ?? null }));
  const rowsJson = JSON.stringify(rows);
  let prevRowsJson = null;
  if (fs.existsSync(OUT_JS)) {
    try {
      const prev = JSON.parse(
        fs.readFileSync(OUT_JS, 'utf8').replace(/^window\.TWSE_DATA\s*=\s*/, '').replace(/;\s*$/, '')
      );
      prevRowsJson = JSON.stringify(prev.rows || []);
    } catch {}
  }
  if (prevRowsJson === rowsJson) {
    console.log('資料內容未變動，略過寫入 data.js / cache.json');
    return;
  }
  fs.writeFileSync(CACHE, JSON.stringify(cache));
  const payload = { updated: new Date().toISOString(), rows };
  fs.writeFileSync(OUT_JS, 'window.TWSE_DATA = ' + JSON.stringify(payload) + ';\n');
}

const today = new Date(Date.now() + 8 * 3600e3); // 台灣時間
const todayStr = fmt(today);

// 計算 FinMind 抓取起點：若已有歷史資料，只需補抓最後日期前 10 天；若想往前補更早資料則從 startArg 開始
const existingDates = Object.keys(cache.days).sort();
const earliestExisting = existingDates[0];
const latestExisting = existingDates.at(-1);
let fetchStart = startArg;
if (earliestExisting && earliestExisting <= startArg && latestExisting) {
  const d = new Date(latestExisting + 'T00:00:00Z');
  d.setUTCDate(d.getUTCDate() - 10);
  fetchStart = fmt(d);
}

console.log(`從 FinMind 抓取三大法人歷史資料 (${fetchStart} ~ ${todayStr})...`);
const fmInst = await getJSON(
  `https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockTotalInstitutionalInvestors&start_date=${fetchStart}&end_date=${todayStr}`
);
if (fmInst.status === 200 && Array.isArray(fmInst.data)) {
  const byDay = new Map();
  const seenNames = new Set();
  for (const row of fmInst.data) {
    const d = row.date;
    seenNames.add(row.name);
    if (!byDay.has(d)) byDay.set(d, { ds: 0, dh: 0, it: 0, fi: 0, fd: 0, tot: 0 });
    const r = byDay.get(d);
    const diff = (Number(row.buy) || 0) - (Number(row.sell) || 0);
    if (row.name === 'Dealer_self' || row.name === 'Dealer') r.ds += diff;
    else if (row.name === 'Dealer_Hedging') r.dh += diff;
    else if (row.name === 'Investment_Trust') r.it += diff;
    else if (row.name === 'Foreign_Investor') r.fi += diff;
    else if (row.name === 'Foreign_Dealer_Self') r.fd += diff;
    else if (row.name === 'total') r.tot = diff;
  }
  for (const [d, r] of byDay) {
    if (r.tot === 0 && (r.fi || r.it || r.ds || r.dh)) {
      r.tot = r.fi + r.it + r.ds + r.dh;
    }
    cache.days[d] = r;
  }
  console.log(`FinMind 三大法人完成：更新 ${byDay.size} 個交易日 (欄位: ${[...seenNames].join(', ')})`);
} else {
  console.warn('FinMind 三大法人抓取異常:', fmInst.msg);
}

console.log(`從 FinMind 抓取加權指數歷史資料 (${fetchStart} ~ ${todayStr})...`);
const fmIx = await getJSON(
  `https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockPrice&data_id=TAIEX&start_date=${fetchStart}&end_date=${todayStr}`
);
if (fmIx.status === 200 && Array.isArray(fmIx.data)) {
  for (const row of fmIx.data) {
    if (row.close != null) cache.taiex[row.date] = Number(row.close);
  }
  console.log(`FinMind 加權指數完成：更新 ${fmIx.data.length} 個交易日`);
} else {
  console.warn('FinMind 加權指數抓取異常:', fmIx.msg);
}

// 用 TWSE 官方 API 補抓最近 5 天（避免 FinMind 盤後尚未同步當天資料）
function parseTwseDay(json) {
  const r = { ds: 0, dh: 0, it: 0, fi: 0, fd: 0, tot: 0 };
  for (const row of json.data || []) {
    const name = row[0];
    const diff = num(row[3]);
    if (name.includes('自行買賣')) r.ds = diff;
    else if (name.includes('避險')) r.dh = diff;
    else if (name === '自營商') r.ds = diff;
    else if (name.includes('投信')) r.it = diff;
    else if (name.startsWith('外資自營商')) r.fd = diff;
    else if (name.includes('外資')) r.fi = diff;
    else if (name.includes('合計')) r.tot = diff;
  }
  return r;
}

const recentDays = [];
const recentMissingIx = [];
for (let i = 5; i >= 0; i--) {
  const d = new Date(today.getTime() - i * 86400e3);
  const wd = d.getUTCDay();
  const k = fmt(d);
  if (wd !== 0 && wd !== 6) {
    if (!cache.days[k]) recentDays.push(k);
    if (cache.taiex[k] == null) recentMissingIx.push(k);
  }
}
if (recentDays.length) {
  console.log(`以 TWSE 官方 API 檢查最新交易日 (${recentDays.join(', ')})...`);
  for (const k of recentDays) {
    try {
      const j = await getJSON(`https://www.twse.com.tw/rwd/zh/fund/BFI82U?type=day&dayDate=${ymd(k)}&response=json`, 2);
      if (j.stat === 'OK' && j.data?.length) {
        cache.days[k] = parseTwseDay(j);
        console.log(`TWSE ${k} 補齊 ✓`);
      }
      await sleep(1200);
    } catch {}
  }
}
if (recentDays.length || recentMissingIx.length) {
  const months = [...new Set([...recentDays, ...recentMissingIx].map((k) => k.slice(0, 7).replace('-', '')))];
  for (const ym of months) {
    try {
      const j = await getJSON(`https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date=${ym}01&response=json`, 2);
      for (const row of j.data || []) {
        const [y, mo, da] = row[0].split('/');
        cache.taiex[`${+y + 1911}-${mo}-${da}`] = num(row[4]);
      }
      await sleep(800);
    } catch {}
  }
}

save();
const allDates = Object.keys(cache.days).sort();
console.log(`完成！資料區間 ${allDates[0]} ~ ${allDates.at(-1)}，共 ${allDates.length} 個交易日。`);
