// Vercel Serverless Function: 即時抓取最近台股三大法人買賣超與加權指數 (FinMind + TWSE 官方雙來源)
// 當 GitHub Actions 排程尚未執行或延遲時，網站可直接透過 /api/latest 即時補齊今日盤後最新數據

const num = (s) => Number(String(s).replace(/,/g, '')) || 0;
const fmt = (d) => d.toISOString().slice(0, 10);
const ymd = (s) => s.replace(/-/g, '');

async function getJSON(url) {
  const res = await fetch(url, {
    headers: { 'User-Agent': 'Mozilla/5.0', Accept: 'application/json' },
    signal: AbortSignal.timeout(8000),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return await res.json();
}

function parseTwseDay(json) {
  const r = { ds: 0, dh: 0, it: 0, fi: 0, fd: 0, tot: 0 };
  for (const row of json.data || []) {
    const name = row[0] || '';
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

module.exports = async function handler(req, res) {
  try {
    const today = new Date(Date.now() + 8 * 3600e3); // 台灣時間 UTC+8
    const todayStr = fmt(today);

    const minDate = new Date(today.getTime() - 35 * 86400e3);
    const defaultStart = new Date(today.getTime() - 10 * 86400e3);
    let fetchStart = fmt(defaultStart);
    const since = typeof req.query?.since === 'string' ? req.query.since : '';
    if (/^\d{4}-\d{2}-\d{2}$/.test(since)) {
      const clamped = since < fmt(minDate) ? fmt(minDate) : since > todayStr ? todayStr : since;
      fetchStart = clamped;
    }

    const days = {};
    const taiex = {};

    // 1. 平行向 FinMind 抓取最近三大法人與加權指數
    const [fmInstRes, fmIxRes] = await Promise.allSettled([
      getJSON(
        `https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockTotalInstitutionalInvestors&start_date=${fetchStart}&end_date=${todayStr}`
      ),
      getJSON(
        `https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockPrice&data_id=TAIEX&start_date=${fetchStart}&end_date=${todayStr}`
      ),
    ]);

    if (fmInstRes.status === 'fulfilled' && fmInstRes.value?.status === 200 && Array.isArray(fmInstRes.value.data)) {
      for (const row of fmInstRes.value.data) {
        const d = row.date;
        if (!days[d]) days[d] = { ds: 0, dh: 0, it: 0, fi: 0, fd: 0, tot: 0 };
        const r = days[d];
        const diff = (Number(row.buy) || 0) - (Number(row.sell) || 0);
        if (row.name === 'Dealer_self' || row.name === 'Dealer') r.ds += diff;
        else if (row.name === 'Dealer_Hedging') r.dh += diff;
        else if (row.name === 'Investment_Trust') r.it += diff;
        else if (row.name === 'Foreign_Investor') r.fi += diff;
        else if (row.name === 'Foreign_Dealer_Self') r.fd += diff;
        else if (row.name === 'total') r.tot = diff;
      }
      for (const r of Object.values(days)) {
        if (r.tot === 0 && (r.fi || r.it || r.ds || r.dh)) {
          r.tot = r.fi + r.it + r.ds + r.dh;
        }
      }
    }

    if (fmIxRes.status === 'fulfilled' && fmIxRes.value?.status === 200 && Array.isArray(fmIxRes.value.data)) {
      for (const row of fmIxRes.value.data) {
        if (row.close != null) taiex[row.date] = Number(row.close);
      }
    }

    // 2. 若最近 3 個平日 FinMind 尚未同步，直接向 TWSE 官方 BFI82U + MI_5MINS_HIST 補齊
    const missingInst = [];
    const missingIx = [];
    for (let i = 3; i >= 0; i--) {
      const d = new Date(today.getTime() - i * 86400e3);
      const wd = d.getUTCDay();
      const k = fmt(d);
      if (wd !== 0 && wd !== 6) {
        if (!days[k]) missingInst.push(k);
        if (taiex[k] == null) missingIx.push(k);
      }
    }

    for (const k of missingInst) {
      try {
        const j = await getJSON(
          `https://www.twse.com.tw/rwd/zh/fund/BFI82U?type=day&dayDate=${ymd(k)}&response=json`
        );
        if (j.stat === 'OK' && j.data?.length) {
          days[k] = parseTwseDay(j);
        }
      } catch {}
    }

    if (missingInst.length || missingIx.length) {
      const months = [...new Set([...missingInst, ...missingIx].map((k) => k.slice(0, 7).replace('-', '')))];
      for (const ym of months) {
        try {
          const j = await getJSON(
            `https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date=${ym}01&response=json`
          );
          for (const row of j.data || []) {
            const [y, mo, da] = row[0].split('/');
            taiex[`${+y + 1911}-${mo}-${da}`] = num(row[4]);
          }
        } catch {}
      }
    }

    const rows = Object.keys(days)
      .sort()
      .map((d) => ({ d, ...days[d], ix: taiex[d] ?? null }));

    const force = req.query?.force === '1';
    res.setHeader(
      'Cache-Control',
      force ? 'no-store' : 'public, s-maxage=300, stale-while-revalidate=60'
    );
    res.status(200).json({ updated: new Date().toISOString(), rows });
  } catch (err) {
    res.setHeader('Cache-Control', 'no-store');
    res.status(502).json({ error: err.message || 'Upstream fetch failed', rows: [] });
  }
};
