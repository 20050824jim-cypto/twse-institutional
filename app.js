(() => {
  const DATA = window.TWSE_DATA;
  const WHO = { fi: '外資', it: '投信', dl: '自營商', tot: '三大法人合計' };
  const PERIOD = { day: '日', week: '週', month: '月' };
  const $ = (s) => document.querySelector(s);

  if (!DATA || !DATA.rows?.length) {
    $('#chart').innerHTML = '<div class="empty">尚無資料，請先執行「更新資料.bat」(node fetch-data.mjs)</div>';
    return;
  }

  // ---- 資料整理 (億元) ----
  const days = DATA.rows.map((r) => ({
    d: r.d,
    fi: r.fi / 1e8,
    it: r.it / 1e8,
    dl: (r.ds + r.dh) / 1e8,
    ds: r.ds / 1e8,
    dh: r.dh / 1e8,
    tot: r.tot / 1e8,
    ix: r.ix,
  }));

  function weekKey(d) {
    const dt = new Date(d + 'T00:00:00Z');
    const wd = (dt.getUTCDay() + 6) % 7; // 週一 = 0
    dt.setUTCDate(dt.getUTCDate() - wd);
    return dt.toISOString().slice(0, 10);
  }
  function aggregate(period) {
    if (period === 'day') return days.map((r) => ({ ...r, label: r.d, n: 1 }));
    const map = new Map();
    for (const r of days) {
      const k = period === 'week' ? weekKey(r.d) : r.d.slice(0, 7);
      if (!map.has(k)) map.set(k, { label: k, d: r.d, from: r.d, fi: 0, it: 0, dl: 0, ds: 0, dh: 0, tot: 0, ix: null, n: 0 });
      const a = map.get(k);
      a.fi += r.fi; a.it += r.it; a.dl += r.dl; a.ds += r.ds; a.dh += r.dh; a.tot += r.tot; a.n++;
      a.d = r.d;
      if (r.ix != null) a.ix = r.ix;
    }
    return [...map.values()];
  }

  // 產生未來時間留白（仿 TradingView，可自由把最新資料拖到畫面中央觀察與往未來畫線）
  function generateFutureSlots(lastRow, period) {
    const out = [];
    if (period === 'day') {
      const dt = new Date(lastRow.d + 'T00:00:00Z');
      let count = 0;
      while (count < 260) {
        dt.setUTCDate(dt.getUTCDate() + 1);
        const wd = dt.getUTCDay();
        if (wd === 0 || wd === 6) continue;
        const s = dt.toISOString().slice(0, 10);
        out.push({ d: s, label: s, empty: true });
        count++;
      }
    } else if (period === 'week') {
      const dt = new Date(lastRow.label + 'T00:00:00Z');
      for (let i = 0; i < 104; i++) {
        dt.setUTCDate(dt.getUTCDate() + 7);
        const s = dt.toISOString().slice(0, 10);
        out.push({ d: s, label: s, empty: true });
      }
    } else {
      const [y, m] = lastRow.label.split('-').map(Number);
      for (let i = 1; i <= 36; i++) {
        const dt = new Date(Date.UTC(y, m - 1 + i, 1));
        const s = dt.toISOString().slice(0, 7);
        out.push({ d: s + '-01', label: s, empty: true });
      }
    }
    return out;
  }

  // ---- 狀態 ----
  const state = Object.assign(
    { who: 'fi', period: 'day', tPeriod: 'day', unit: 'yi', range: 6, index: true, cum: false, color: 'intl', log: false },
    JSON.parse(localStorage.getItem('twse-inst-state') || '{}')
  );
  const persist = () => localStorage.setItem('twse-inst-state', JSON.stringify(state));
  const yBounds = { 0: null, 1: null, 2: null };
  const colors = () => (state.color === 'tw' ? { buy: '#f6465d', sell: '#0ecb81' } : { buy: '#0ecb81', sell: '#f6465d' });
  const f2 = (v) => (v > 0 ? '+' : '') + v.toLocaleString('zh-TW', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const colorOf = (v) => (v > 0 ? colors().buy : v < 0 ? colors().sell : '#9aa0ad');

  $('#updated').textContent = `資料區間 ${days[0].d} ~ ${days.at(-1).d}（共 ${days.length} 個交易日）`;

  // ---- 統計卡片 ----
  function renderCards() {
    const sum = (k, n) => days.slice(-n).reduce((s, r) => s + r[k], 0);
    const ixCard = (() => {
      const ixAt = (n) => days[Math.max(0, days.length - 1 - n)].ix;
      const last = days.at(-1).ix;
      if (last == null) return '';
      const row = (t, n) => {
        const base = ixAt(n);
        const v = last - base, p = (v / base) * 100;
        return `<div class="row"><span>${t}</span><span style="color:${colorOf(v)}">${v > 0 ? '+' : ''}${v.toFixed(2)} (${p > 0 ? '+' : ''}${p.toFixed(2)}%)</span></div>`;
      };
      return `<div class="card ix"><div class="name"><span>加權指數・${days.at(-1).d}</span></div>
        <div class="big" style="color:#f0b90b">${last.toLocaleString('zh-TW', { minimumFractionDigits: 2 })}</div>
        ${row('較前日', 1)}${row('近 20 日', 20)}${row('近 60 日', 60)}</div>`;
    })();
    $('#cards').innerHTML = ixCard + Object.entries(WHO)
      .map(([k, name]) => {
        const last = days.at(-1)[k];
        let streak = 0;
        const sign = Math.sign(last);
        for (let i = days.length - 1; i >= 0 && sign !== 0 && Math.sign(days[i][k]) === sign; i--) streak++;
        const streakTxt = sign === 0 ? '—' : `連${sign > 0 ? '買' : '賣'} ${streak} 日`;
        const row = (t, v) => `<div class="row"><span>${t}</span><span style="color:${colorOf(v)}">${f2(v)} 億</span></div>`;
        return `<div class="card ${state.who === k ? 'active' : ''}" data-who="${k}">
          <div class="name"><span>${name}・${days.at(-1).d}</span><span class="streak" style="color:${colorOf(sign)}">${streakTxt}</span></div>
          <div class="big" style="color:${colorOf(last)}">${f2(last)} 億</div>
          ${row('近 5 日', sum(k, 5))}${row('近 20 日', sum(k, 20))}${row('近 60 日', sum(k, 60))}
        </div>`;
      })
      .join('');
    document.querySelectorAll('.card[data-who]').forEach((c) => (c.onclick = () => setWho(c.dataset.who)));
  }

  // ---- 圖表 ----
  const chartEl = $('#chart');
  const chart = echarts.init(chartEl, null, { renderer: 'canvas' });
  let realSeries = []; // 真實資料列
  let paddedSeries = []; // 真實資料 + 未來空白區

  function labelFor(r) {
    if (state.period === 'week') return r.label.slice(0, 7).replace('-', '/') + ' W';
    return r.label;
  }

  function renderChart(keepZoom) {
    realSeries = aggregate(state.period);
    const future = generateFutureSlots(realSeries.at(-1), state.period);
    paddedSeries = [...realSeries, ...future];

    const k = state.who;
    const c = colors();
    let acc = 0;
    const cum = paddedSeries.map((r) => (r.empty ? null : +(acc += r[k]).toFixed(2)));
    const x = paddedSeries.map(labelFor);

    let zoom = {};
    if (keepZoom) {
      const dz = chart.getOption()?.dataZoom?.[0];
      if (dz) zoom = { start: dz.start, end: dz.end };
    } else zoom = rangeZoom();

    chart.setOption(
      {
        backgroundColor: 'transparent',
        animation: false,
        legend: {
          top: 0,
          textStyle: { color: '#9aa0ad' },
          data: ['買超', '賣超', ...(state.index ? ['加權指數'] : []), ...(state.cum ? ['累計買賣超'] : [])],
        },
        grid: { left: 70, right: 82, top: 40, bottom: 80 },
        tooltip: {
          trigger: 'axis',
          axisPointer: { type: 'cross', crossStyle: { color: '#4a5266' } },
          backgroundColor: '#1c2030', borderColor: '#2a2f3b', textStyle: { color: '#d1d4dc' },
          formatter: (ps) => {
            if (!ps?.length) return '';
            const i = ps[0].dataIndex;
            const r = paddedSeries[i];
            if (!r || r.empty) return '';
            const title = state.period === 'day' ? r.d : `${r.from} ~ ${r.d}（${r.n} 日）`;
            let h = `<div style="min-width:210px"><b>${title}</b>`;
            const tipRow = (label, valHtml, bold) =>
              `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:2px"><span style="${bold ? 'color:#fff;font-weight:700' : ''}">${label}</span><span>${valHtml}</span></div>`;
            for (const [kk, nm] of Object.entries(WHO)) {
              const v = r[kk];
              h += tipRow(nm, `<span style="color:${colorOf(v)}">${f2(v)} 億</span>`, kk === k);
            }
            if (state.cum && cum[i] != null) h += tipRow(`累計(${WHO[k]})`, `<span style="color:${colorOf(cum[i])}">${f2(cum[i])} 億</span>`);
            if (r.ix != null) h += tipRow('加權指數', `<span style="color:#f0b90b">${r.ix.toLocaleString()}</span>`);
            return h + '</div>';
          },
        },
        xAxis: {
          type: 'category', data: x,
          axisLine: { lineStyle: { color: '#2a2f3b' } }, axisLabel: { color: '#7d8394' },
        },
        yAxis: [
          {
            type: 'value', name: '億元', nameTextStyle: { color: '#7d8394' },
            min: yBounds[0] ? yBounds[0][0] : null,
            max: yBounds[0] ? yBounds[0][1] : null,
            axisLabel: { color: '#7d8394', formatter: (v) => Math.round(v).toLocaleString() },
            splitLine: { lineStyle: { color: '#1f2431' } },
          },
          {
            type: state.log ? 'log' : 'value', scale: true, show: state.index, position: 'right',
            min: yBounds[1] ? yBounds[1][0] : null,
            max: yBounds[1] ? yBounds[1][1] : null,
            axisLabel: { color: '#f0b90b', formatter: (v) => Math.round(v).toLocaleString() },
            splitLine: { show: false },
          },
          {
            type: 'value', show: false, scale: false,
            min: yBounds[2] ? yBounds[2][0] : null,
            max: yBounds[2] ? yBounds[2][1] : null,
          },
        ],
        dataZoom: [
          { type: 'inside', minValueSpan: 8, zoomOnMouseWheel: true, moveOnMouseMove: true, moveOnMouseWheel: false, ...zoom },
          { type: 'slider', height: 24, bottom: 20, minValueSpan: 8, borderColor: '#2a2f3b', textStyle: { color: '#7d8394' },
            fillerColor: 'rgba(240,185,11,0.12)', dataBackground: { lineStyle: { color: '#3a4152' }, areaStyle: { color: '#1f2431' } }, ...zoom },
        ],
        series: [
          { name: '買超', type: 'bar', stack: 'v', large: true, barMaxWidth: 14, itemStyle: { color: c.buy },
            data: paddedSeries.map((r) => (!r.empty && r[k] > 0 ? +r[k].toFixed(2) : '-')) },
          { name: '賣超', type: 'bar', stack: 'v', large: true, barMaxWidth: 14, itemStyle: { color: c.sell },
            data: paddedSeries.map((r) => (!r.empty && r[k] < 0 ? +r[k].toFixed(2) : '-')) },
          ...(state.index ? [{ name: '加權指數', type: 'line', yAxisIndex: 1, showSymbol: false, smooth: false,
            lineStyle: { color: '#f0b90b', width: 1.7 }, itemStyle: { color: '#f0b90b' }, connectNulls: true,
            data: paddedSeries.map((r) => (r.empty ? null : r.ix)) }] : []),
          ...(state.cum ? [{ name: '累計買賣超', type: 'line', yAxisIndex: 2, showSymbol: false,
            lineStyle: { color: '#5b9cff', width: 1.6, type: 'dashed' }, itemStyle: { color: '#5b9cff' },
            data: cum }] : []),
        ],
      },
      { notMerge: true }
    );
    renderTable();
    requestAnimationFrame(renderDrawings);
  }

  // 預設在右側自動保留 ~22% 未來留白空間，讓最新資料不會貼死右邊界
  function rangeZoom() {
    if (!realSeries.length) return { start: 0, end: 100 };
    const lastIdx = realSeries.length - 1;
    let startIdx = 0;
    if (state.range) {
      const lastD = new Date(days.at(-1).d + 'T00:00:00Z');
      lastD.setUTCMonth(lastD.getUTCMonth() - state.range);
      const from = lastD.toISOString().slice(0, 10);
      startIdx = realSeries.findIndex((r) => r.d >= from);
      if (startIdx < 0) startIdx = 0;
    }
    const span = Math.max(12, lastIdx - startIdx);
    const padRight = Math.min(paddedSeries.length - 1 - lastIdx, Math.max(4, Math.round(span * 0.24)));
    return { startValue: startIdx, endValue: lastIdx + padRight };
  }

  // ---- 表格 (Coinglass 風格) ----
  const TABLE_ROWS = 30;
  function renderTable() {
    const rows = aggregate(state.tPeriod);
    const div = state.unit === 'bn' ? 10 : 1;
    $('#tableUpdated').textContent = `更新時間：${new Date(DATA.updated).toLocaleString('zh-TW', { hour12: false })}　單位：${state.unit === 'bn' ? '十億元' : '億元'}`;
    const fmtV = (v) => {
      v = v / div;
      if (Math.abs(v) < 0.005) return '0';
      return (v > 0 ? '+' : '') + v.toLocaleString('zh-TW', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    };
    const cell = (v) => `<td style="color:${colorOf(v)}">${fmtV(v)}</td>`;
    const keys = ['fi', 'it', 'ds', 'dh', 'dl', 'tot'];
    const sumOf = (arr) => {
      const s = Object.fromEntries(keys.map((k) => [k, 0]));
      for (const r of arr) for (const k of keys) s[k] += r[k];
      return s;
    };
    const label = (r) => (state.tPeriod === 'day' ? r.d : state.tPeriod === 'month' ? r.label : `${r.from}<br/>${r.d}`);

    const chg = rows.map((r, i) => (i > 0 && r.ix != null && rows[i - 1].ix != null ? r.ix - rows[i - 1].ix : null));
    const recent = rows.slice(-TABLE_ROWS).reverse();
    const recentChg = chg.slice(-TABLE_ROWS).reverse();
    const older = rows.slice(0, Math.max(0, rows.length - TABLE_ROWS));

    const tw = state.color === 'tw' ? ' tw' : '';
    let html = recent
      .map((r, i) => {
        const c = recentChg[i];
        const cls = i === 0 ? `latest${r.tot < 0 ? ' neg' : ''}${tw}` : '';
        return `<tr class="${cls}"><td>${label(r)}</td>${keys.map((k) => cell(r[k])).join('')}
          <td>${r.ix?.toLocaleString('zh-TW', { minimumFractionDigits: 2 }) ?? '-'}</td>
          <td style="color:${colorOf(c ?? 0)}">${c == null ? '-' : (c > 0 ? '+' : '') + c.toFixed(2)}</td></tr>`;
      })
      .join('');
    if (older.length) {
      const s = sumOf(older);
      html += `<tr class="sub"><td>${older.at(-1).d}<br/>${older[0].from || older[0].d}</td>${keys.map((k) => cell(s[k])).join('')}<td>-</td><td>-</td></tr>`;
    }
    const all = sumOf(rows);
    const ixChg = days.at(-1).ix != null && days[0].ix != null ? days.at(-1).ix - days[0].ix : null;
    html += `<tr class="sum"><td>總計</td>${keys.map((k) => cell(all[k])).join('')}<td>-</td>
      <td style="color:${colorOf(ixChg ?? 0)}">${ixChg == null ? '-' : (ixChg > 0 ? '+' : '') + ixChg.toFixed(2)}</td></tr>`;
    $('#tbody').innerHTML = html;
  }

  // ---- TradingView 風格縱軸／時間軸自由縮放與平移 ----
  const btnLog = $('#btnLog');
  const btnAuto = $('#btnAuto');
  const yAxisRightEl = $('#yAxisRight');
  const yAxisLeftEl = $('#yAxisLeft');
  const xAxisDragEl = $('#xAxisDrag');

  function syncAxisUi() {
    const isAuto = !yBounds[0] && !yBounds[1] && !yBounds[2];
    btnAuto.classList.toggle('active', isAuto);
    btnLog.classList.toggle('active', !!state.log);
    yAxisRightEl.style.display = state.index ? '' : 'none';
    btnLog.style.display = state.index ? '' : 'none';
  }

  function getAxisExtent(idx) {
    if (yBounds[idx]) return [...yBounds[idx]];
    try {
      const ext = chart.getModel().getComponent('yAxis', idx)?.axis?.scale?.getExtent();
      if (ext && Number.isFinite(ext[0]) && Number.isFinite(ext[1]) && ext[1] > ext[0]) return [ext[0], ext[1]];
    } catch {}
    return idx === 1 ? [10000, 50000] : [-3000, 3000];
  }

  function applyYBounds() {
    const upd = [
      yBounds[0] ? { min: yBounds[0][0], max: yBounds[0][1] } : { min: null, max: null },
      yBounds[1] ? { min: yBounds[1][0], max: yBounds[1][1] } : { min: null, max: null },
      yBounds[2] ? { min: yBounds[2][0], max: yBounds[2][1] } : { min: null, max: null },
    ];
    chart.setOption({ yAxis: upd });
    syncAxisUi();
    renderDrawings();
  }

  function scaleExtent(ext, factor, isLog) {
    if (isLog) {
      const a = Math.log(Math.max(ext[0], 100));
      const b = Math.log(Math.max(ext[1], 101));
      const mid = (a + b) / 2;
      const half = Math.max(0.02, ((b - a) / 2) * factor);
      return [Math.max(100, Math.exp(mid - half)), Math.exp(mid + half)];
    }
    const mid = (ext[0] + ext[1]) / 2;
    const half = Math.max(1, ((ext[1] - ext[0]) / 2) * factor);
    return [mid - half, mid + half];
  }

  function panExtent(ext, dy, plotH, isLog) {
    const ratio = dy / Math.max(plotH, 100);
    if (isLog) {
      const a = Math.log(Math.max(ext[0], 100));
      const b = Math.log(Math.max(ext[1], 101));
      const d = (b - a) * ratio;
      return [Math.max(100, Math.exp(a + d)), Math.exp(b + d)];
    }
    const d = (ext[1] - ext[0]) * ratio;
    return [ext[0] + d, ext[1] + d];
  }

  function bindYAxisControl(el, idx) {
    let drag = null;
    el.addEventListener('contextmenu', (e) => e.preventDefault());
    el.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 && e.button !== 2) return;
      e.preventDefault();
      el.setPointerCapture(e.pointerId);
      el.classList.add('dragging');
      drag = {
        y0: e.clientY,
        ext0: getAxisExtent(0),
        ext1: state.index ? getAxisExtent(1) : null,
        ext2: state.cum ? getAxisExtent(2) : null,
        syncAll: idx === 1,
        pan: e.shiftKey || e.button === 2,
        h: el.clientHeight,
      };
    });
    el.addEventListener('pointermove', (e) => {
      if (!drag) return;
      const dy = e.clientY - drag.y0;
      const factor = Math.exp(dy * 0.006);
      if (drag.syncAll) {
        if (drag.pan) {
          yBounds[0] = panExtent(drag.ext0, dy, drag.h, false);
          if (drag.ext1) yBounds[1] = panExtent(drag.ext1, dy, drag.h, state.log);
          if (drag.ext2) yBounds[2] = panExtent(drag.ext2, dy, drag.h, false);
        } else {
          yBounds[0] = scaleExtent(drag.ext0, factor, false);
          if (drag.ext1) yBounds[1] = scaleExtent(drag.ext1, factor, state.log);
          if (drag.ext2) yBounds[2] = scaleExtent(drag.ext2, factor, false);
        }
      } else {
        yBounds[0] = drag.pan ? panExtent(drag.ext0, dy, drag.h, false) : scaleExtent(drag.ext0, factor, false);
      }
      applyYBounds();
    });
    const endDrag = () => { drag = null; el.classList.remove('dragging'); };
    el.addEventListener('pointerup', endDrag);
    el.addEventListener('pointercancel', endDrag);
    el.addEventListener('wheel', (e) => {
      e.preventDefault();
      const factor = Math.exp(e.deltaY * 0.0012);
      if (idx === 1) {
        yBounds[0] = scaleExtent(getAxisExtent(0), factor, false);
        if (state.index) yBounds[1] = scaleExtent(getAxisExtent(1), factor, state.log);
        if (state.cum) yBounds[2] = scaleExtent(getAxisExtent(2), factor, false);
      } else {
        yBounds[0] = scaleExtent(getAxisExtent(0), factor, false);
      }
      applyYBounds();
    }, { passive: false });
    el.addEventListener('dblclick', () => {
      yBounds[0] = null; yBounds[1] = null; yBounds[2] = null;
      applyYBounds();
    });
  }
  bindYAxisControl(yAxisLeftEl, 0);
  bindYAxisControl(yAxisRightEl, 1);

  // 下方時間軸左右拖曳縮放（仿 TradingView 底部時間軸）
  (() => {
    let xDrag = null;
    xAxisDragEl.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      xAxisDragEl.setPointerCapture(e.pointerId);
      xAxisDragEl.classList.add('dragging');
      const dz = chart.getOption()?.dataZoom?.[0] || { start: 0, end: 100 };
      xDrag = { x0: e.clientX, start0: dz.start ?? 0, end0: dz.end ?? 100 };
    });
    xAxisDragEl.addEventListener('pointermove', (e) => {
      if (!xDrag) return;
      const dx = e.clientX - xDrag.x0;
      // 往右拖拉寬（放大）、往左拖壓縮（看更長區間）
      const factor = Math.exp(-dx * 0.004);
      const mid = (xDrag.start0 + xDrag.end0) / 2;
      const minSpan = (8 / Math.max(1, paddedSeries.length)) * 100;
      const half = Math.max(minSpan / 2, Math.min(50, ((xDrag.end0 - xDrag.start0) / 2) * factor));
      let s = mid - half, en = mid + half;
      if (s < 0) { en -= s; s = 0; }
      if (en > 100) { s = Math.max(0, s - (en - 100)); en = 100; }
      chart.dispatchAction({ type: 'dataZoom', start: s, end: en });
      renderDrawings();
    });
    const end = () => { xDrag = null; xAxisDragEl.classList.remove('dragging'); };
    xAxisDragEl.addEventListener('pointerup', end);
    xAxisDragEl.addEventListener('pointercancel', end);
    xAxisDragEl.addEventListener('dblclick', () => {
      chart.dispatchAction({ type: 'dataZoom', ...rangeZoom() });
      renderDrawings();
    });
  })();

  // ---- 畫圖工具系統（仿 TradingView，鎖定真實數據座標） ----
  const drawCanvas = $('#drawCanvas');
  const ctx = drawCanvas.getContext('2d');
  let activeTool = 'pan'; // pan | hline | trend | ray | rect | measure
  let drawColor = '#ffffff';
  let draft = null; // 繪製中的第二點預覽
  let selectedId = null;

  const DRAW_KEY = 'sss-drawings-v1';
  let drawings = [];
  try { drawings = JSON.parse(localStorage.getItem(DRAW_KEY) || '[]'); } catch { drawings = []; }
  const saveDrawings = () => localStorage.setItem(DRAW_KEY, JSON.stringify(drawings));
  const currentDrawings = () => drawings.filter((d) => d.period === state.period);

  function setTool(tool) {
    activeTool = tool;
    draft = null;
    document.querySelectorAll('#drawBar button[data-tool]').forEach((b) => b.classList.toggle('active', b.dataset.tool === tool));
    drawCanvas.classList.toggle('drawing', tool !== 'pan');
    renderDrawings();
  }

  function resizeCanvas() {
    const dpr = window.devicePixelRatio || 1;
    const w = drawCanvas.clientWidth;
    const h = drawCanvas.clientHeight;
    if (drawCanvas.width !== Math.round(w * dpr) || drawCanvas.height !== Math.round(h * dpr)) {
      drawCanvas.width = Math.round(w * dpr);
      drawCanvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { w, h };
  }

  function yAxisForDraw() { return state.index ? 1 : 0; }

  function dataToPx(pt, yIdx) {
    try {
      const p = chart.convertToPixel({ xAxisIndex: 0, yAxisIndex: yIdx }, [pt.x, pt.y]);
      if (p && Number.isFinite(p[0]) && Number.isFinite(p[1])) return p;
    } catch {}
    return null;
  }

  function pxToData(px, py) {
    const yIdx = yAxisForDraw();
    try {
      const p = chart.convertFromPixel({ xAxisIndex: 0, yAxisIndex: yIdx }, [px, py]);
      if (p && Number.isFinite(p[0]) && Number.isFinite(p[1])) return { x: p[0], y: p[1], yIdx };
    } catch {}
    return null;
  }

  function drawPriceTag(y, val, bg, w, textColor = '#0b0e14') {
    const txt = Math.round(val).toLocaleString();
    ctx.font = '700 11px -apple-system, "Segoe UI", sans-serif';
    const tw = ctx.measureText(txt).width + 12;
    const tx = w - 80;
    const th = 20;
    ctx.fillStyle = bg;
    ctx.beginPath();
    ctx.roundRect(tx, y - th / 2, Math.max(tw, 62), th, 3);
    ctx.fill();
    ctx.fillStyle = textColor;
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'left';
    ctx.fillText(txt, tx + 6, y + 0.5);
  }

  function renderOne(item, w, h, isDraft, isSel) {
    const yIdx = item.yIdx ?? 1;
    if (yIdx === 1 && !state.index) return;
    const plotL = 70, plotR = w - 82, plotT = 40, plotB = h - 80;
    const p1 = dataToPx(item.p1, yIdx);
    const p2 = item.p2 ? dataToPx(item.p2, yIdx) : null;
    if (!p1) return;

    ctx.save();
    // 繪圖區裁剪（線條不溢出座標軸外）
    ctx.beginPath();
    ctx.rect(plotL, plotT, plotR - plotL, plotB - plotT);
    ctx.clip();

    ctx.strokeStyle = item.color;
    ctx.lineWidth = isSel ? 2.5 : 1.7;
    if (isDraft) ctx.setLineDash([5, 4]);

    if (item.type === 'hline') {
      ctx.beginPath();
      ctx.moveTo(plotL, p1[1]);
      ctx.lineTo(plotR, p1[1]);
      ctx.stroke();
    } else if ((item.type === 'trend' || item.type === 'ray') && p2) {
      let x2 = p2[0], y2 = p2[1];
      if (item.type === 'ray') {
        const dx = p2[0] - p1[0], dy = p2[1] - p1[1];
        if (Math.hypot(dx, dy) > 2) {
          const scale = 4000 / Math.hypot(dx, dy);
          x2 = p1[0] + dx * scale;
          y2 = p1[1] + dy * scale;
        }
      }
      ctx.beginPath();
      ctx.moveTo(p1[0], p1[1]);
      ctx.lineTo(x2, y2);
      ctx.stroke();
      for (const pt of [p1, p2]) {
        ctx.fillStyle = isSel ? '#f0b90b' : item.color;
        ctx.beginPath();
        ctx.arc(pt[0], pt[1], isSel ? 4.5 : 3, 0, Math.PI * 2);
        ctx.fill();
      }
    } else if (item.type === 'rect' && p2) {
      const rx = Math.min(p1[0], p2[0]), ry = Math.min(p1[1], p2[1]);
      const rw = Math.abs(p2[0] - p1[0]), rh = Math.abs(p2[1] - p1[1]);
      ctx.fillStyle = item.color + '22';
      ctx.fillRect(rx, ry, rw, rh);
      ctx.strokeRect(rx, ry, rw, rh);
    } else if (item.type === 'measure' && p2) {
      const rx = Math.min(p1[0], p2[0]), ry = Math.min(p1[1], p2[1]);
      const rw = Math.abs(p2[0] - p1[0]), rh = Math.abs(p2[1] - p1[1]);
      const up = item.p2.y >= item.p1.y;
      const col = up ? colors().buy : colors().sell;
      ctx.fillStyle = col + '24';
      ctx.strokeStyle = col;
      ctx.fillRect(rx, ry, rw, rh);
      ctx.strokeRect(rx, ry, rw, rh);

      const diff = item.p2.y - item.p1.y;
      const pct = item.p1.y ? (diff / Math.abs(item.p1.y)) * 100 : 0;
      const bars = Math.abs(Math.round(item.p2.x - item.p1.x));
      const unitTxt = yIdx === 1 ? '點' : '億';
      const label = `${diff >= 0 ? '+' : ''}${diff.toFixed(1)}${unitTxt} (${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%)  |  ${bars} ${PERIOD[state.period]}`;
      ctx.font = '600 12px -apple-system, "Segoe UI", sans-serif';
      const bw = ctx.measureText(label).width + 18;
      const bx = Math.max(plotL + 6, Math.min(plotR - bw - 6, (p1[0] + p2[0]) / 2 - bw / 2));
      const by = up ? Math.max(plotT + 6, ry - 30) : Math.min(plotB - 30, ry + rh + 6);
      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.roundRect(bx, by, bw, 24, 5);
      ctx.fill();
      ctx.fillStyle = '#0b0e14';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(label, bx + bw / 2, by + 12.5);
    }
    ctx.restore();

    // 水平線在右側價格軸畫上 TradingView 風格精準價格標籤
    if (item.type === 'hline' && yIdx === 1 && p1[1] >= plotT && p1[1] <= plotB) {
      drawPriceTag(p1[1], item.p1.y, item.color, w, item.color === '#f6465d' ? '#fff' : '#0b0e14');
    }
  }

  function renderDrawings() {
    const { w, h } = resizeCanvas();
    ctx.clearRect(0, 0, w, h);

    // 仿 TradingView 淡淡背景浮水印
    ctx.save();
    ctx.fillStyle = 'rgba(255,255,255,0.035)';
    ctx.font = '700 44px -apple-system, "Segoe UI", sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(`TAIEX · ${WHO[state.who]} · ${PERIOD[state.period]}`, (70 + w - 82) / 2, (40 + h - 80) / 2);
    ctx.restore();

    // 右側最新收盤價標籤（仿 TradingView 即時價位條）
    if (state.index && realSeries.length) {
      const last = realSeries.at(-1);
      if (last.ix != null) {
        const lp = dataToPx({ x: realSeries.length - 1, y: last.ix }, 1);
        if (lp && lp[1] >= 40 && lp[1] <= h - 80) {
          ctx.save();
          ctx.strokeStyle = 'rgba(240, 185, 11, 0.35)';
          ctx.setLineDash([3, 3]);
          ctx.beginPath();
          ctx.moveTo(70, lp[1]);
          ctx.lineTo(w - 82, lp[1]);
          ctx.stroke();
          ctx.restore();
          drawPriceTag(lp[1], last.ix, '#f0b90b', w, '#0b0e14');
        }
      }
    }

    for (const item of currentDrawings()) {
      renderOne(item, w, h, false, item.id === selectedId);
    }
    if (draft) renderOne(draft, w, h, true, false);
  }

  chart.on('dataZoom', renderDrawings);
  chart.on('finished', renderDrawings);
  window.addEventListener('resize', () => { chart.resize(); renderDrawings(); });

  // 畫布滑鼠操作（畫線模式）
  drawCanvas.addEventListener('pointerdown', (e) => {
    if (activeTool === 'pan' || e.button !== 0) return;
    const rect = drawCanvas.getBoundingClientRect();
    const px = e.clientX - rect.left, py = e.clientY - rect.top;
    if (px < 70 || px > rect.width - 82 || py < 40 || py > rect.height - 80) return;
    const pt = pxToData(px, py);
    if (!pt) return;

    if (activeTool === 'hline') {
      const item = { id: Date.now() + Math.random(), period: state.period, type: 'hline', color: drawColor, yIdx: pt.yIdx, p1: { x: pt.x, y: pt.y } };
      drawings.push(item);
      selectedId = item.id;
      saveDrawings();
      renderDrawings();
      return;
    }

    if (!draft) {
      draft = { id: Date.now() + Math.random(), period: state.period, type: activeTool, color: drawColor, yIdx: pt.yIdx, p1: { x: pt.x, y: pt.y }, p2: { x: pt.x, y: pt.y } };
    } else {
      draft.p2 = { x: pt.x, y: pt.y };
      drawings.push(draft);
      selectedId = draft.id;
      draft = null;
      saveDrawings();
    }
    renderDrawings();
  });

  drawCanvas.addEventListener('pointermove', (e) => {
    if (!draft) return;
    const rect = drawCanvas.getBoundingClientRect();
    const pt = pxToData(e.clientX - rect.left, e.clientY - rect.top);
    if (pt) {
      draft.p2 = { x: pt.x, y: pt.y };
      renderDrawings();
    }
  });

  // 移動模式下：點選線條可選取（方便按 Delete 刪除），按住上下拖曳時柱狀圖＋指數＋線條一起移動
  function hitTestDrawing(px, py) {
    const { w, h } = { w: drawCanvas.clientWidth, h: drawCanvas.clientHeight };
    const list = currentDrawings().slice().reverse();
    for (const item of list) {
      const yIdx = item.yIdx ?? 1;
      const p1 = dataToPx(item.p1, yIdx);
      const p2 = item.p2 ? dataToPx(item.p2, yIdx) : null;
      if (!p1) continue;
      if (item.type === 'hline' && Math.abs(py - p1[1]) < 8) return item.id;
      if ((item.type === 'trend' || item.type === 'ray') && p2) {
        const dx = p2[0] - p1[0], dy = p2[1] - p1[1], len2 = dx * dx + dy * dy;
        if (len2 > 0) {
          let t = ((px - p1[0]) * dx + (py - p1[1]) * dy) / len2;
          t = item.type === 'ray' ? Math.max(0, t) : Math.max(0, Math.min(1, t));
          if (Math.hypot(px - (p1[0] + t * dx), py - (p1[1] + t * dy)) < 9) return item.id;
        }
      }
      if ((item.type === 'rect' || item.type === 'measure') && p2) {
        const rx1 = Math.min(p1[0], p2[0]), rx2 = Math.max(p1[0], p2[0]);
        const ry1 = Math.min(p1[1], p2[1]), ry2 = Math.max(p1[1], p2[1]);
        if (px >= rx1 - 6 && px <= rx2 + 6 && py >= ry1 - 6 && py <= ry2 + 6) return item.id;
      }
    }
    return null;
  }

  let chartPan = null;
  chartEl.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || activeTool !== 'pan') return;
    const rect = chartEl.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    if (x < 70 || x > rect.width - 82 || y < 40 || y > rect.height - 80) return;
    selectedId = hitTestDrawing(x, y);
    renderDrawings();
    chartPan = {
      x0: e.clientX,
      y0: e.clientY,
      active: !!(yBounds[0] || yBounds[1] || yBounds[2]),
      ext0: getAxisExtent(0),
      ext1: state.index ? getAxisExtent(1) : null,
      ext2: state.cum ? getAxisExtent(2) : null,
      h: rect.height - 120,
    };
  });
  window.addEventListener('pointermove', (e) => {
    if (!chartPan) return;
    const dx = e.clientX - chartPan.x0;
    const dy = e.clientY - chartPan.y0;
    if (!chartPan.active) {
      if (Math.abs(dy) < 8) return;
      chartPan.active = true;
    }
    if (Math.abs(dy) < 2) return;
    yBounds[0] = panExtent(chartPan.ext0, dy, chartPan.h, false);
    if (chartPan.ext1) yBounds[1] = panExtent(chartPan.ext1, dy, chartPan.h, state.log);
    if (chartPan.ext2) yBounds[2] = panExtent(chartPan.ext2, dy, chartPan.h, false);
    applyYBounds();
  });
  window.addEventListener('pointerup', () => { chartPan = null; });
  window.addEventListener('pointercancel', () => { chartPan = null; });

  // 工具列事件
  document.querySelectorAll('#drawBar button[data-tool]').forEach((b) => (b.onclick = () => setTool(b.dataset.tool)));
  document.querySelectorAll('#drawColors button').forEach((b) => (b.onclick = () => {
    drawColor = b.dataset.c;
    document.querySelectorAll('#drawColors button').forEach((x) => x.classList.toggle('active', x === b));
  }));
  $('#btnUndo').onclick = () => {
    for (let i = drawings.length - 1; i >= 0; i--) {
      if (drawings[i].period === state.period) { drawings.splice(i, 1); break; }
    }
    saveDrawings(); renderDrawings();
  };
  $('#btnDelSel').onclick = () => {
    if (!selectedId) return;
    drawings = drawings.filter((d) => d.id !== selectedId);
    selectedId = null;
    saveDrawings(); renderDrawings();
  };
  $('#btnClearDraw').onclick = () => {
    drawings = drawings.filter((d) => d.period !== state.period);
    selectedId = null; draft = null;
    saveDrawings(); renderDrawings();
  };

  btnAuto.onclick = () => { yBounds[0] = null; yBounds[1] = null; yBounds[2] = null; applyYBounds(); };
  btnLog.onclick = () => {
    state.log = !state.log;
    yBounds[1] = null;
    persist();
    renderChart(true);
    syncAxisUi();
  };

  // ---- 其他控制項 ----
  function activate(groupSel, attr, val) {
    document.querySelectorAll(`${groupSel} button`).forEach((b) => b.classList.toggle('active', b.dataset[attr] == val));
  }
  function setWho(w) {
    state.who = w; persist();
    activate('#whoTabs', 'who', w);
    renderCards(); renderChart(true);
  }
  document.querySelectorAll('#whoTabs button').forEach((b) => (b.onclick = () => setWho(b.dataset.who)));
  document.querySelectorAll('#periodTabs button').forEach((b) => (b.onclick = () => {
    state.period = b.dataset.p; draft = null; selectedId = null;
    yBounds[0] = null; yBounds[1] = null; yBounds[2] = null;
    persist(); activate('#periodTabs', 'p', state.period); renderChart(false); syncAxisUi();
  }));
  document.querySelectorAll('#rangeTabs button').forEach((b) => (b.onclick = () => {
    state.range = +b.dataset.r; persist(); activate('#rangeTabs', 'r', state.range);
    chart.dispatchAction({ type: 'dataZoom', ...rangeZoom() });
    renderDrawings();
  }));
  $('#optIndex').onchange = (e) => { state.index = e.target.checked; persist(); renderChart(true); syncAxisUi(); };
  $('#optCum').onchange = (e) => { state.cum = e.target.checked; persist(); renderChart(true); };
  $('#optColor').onchange = (e) => { state.color = e.target.value; persist(); renderCards(); renderChart(true); };
  document.querySelectorAll('#tPeriodTabs button').forEach((b) => (b.onclick = () => {
    state.tPeriod = b.dataset.p; persist(); activate('#tPeriodTabs', 'p', state.tPeriod); renderTable();
  }));
  document.querySelectorAll('#unitTabs button').forEach((b) => (b.onclick = () => {
    state.unit = b.dataset.u; persist(); activate('#unitTabs', 'u', state.unit); renderTable();
  }));
  activate('#tPeriodTabs', 'p', state.tPeriod);
  activate('#unitTabs', 'u', state.unit);

  // ---- 全螢幕切換 ----
  const panel = $('#chartPanel');
  const fsBtn = $('#btnFullscreen');
  let isFs = false;
  function applyFs(on) {
    isFs = on;
    panel.classList.toggle('fullscreen', on);
    document.body.classList.toggle('no-scroll', on);
    fsBtn.textContent = on ? '✕ 退出全螢幕' : '⛶ 全螢幕';
    requestAnimationFrame(() => { chart.resize(); renderDrawings(); });
    setTimeout(() => { chart.resize(); renderDrawings(); }, 150);
  }
  fsBtn.onclick = async () => {
    if (!isFs) {
      applyFs(true);
      try { await panel.requestFullscreen?.(); } catch {}
    } else {
      if (document.fullscreenElement) {
        try { await document.exitFullscreen(); } catch {}
      }
      applyFs(false);
    }
  };
  document.addEventListener('fullscreenchange', () => {
    if (!document.fullscreenElement && isFs) applyFs(false);
    else if (document.fullscreenElement === panel) applyFs(true);
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (draft) { draft = null; renderDrawings(); }
      else if (activeTool !== 'pan') setTool('pan');
      else if (isFs) applyFs(false);
    } else if ((e.key === 'Delete' || e.key === 'Backspace') && selectedId) {
      drawings = drawings.filter((d) => d.id !== selectedId);
      selectedId = null; saveDrawings(); renderDrawings();
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
      $('#btnUndo').click();
    }
  });

  // 初始化
  $('#optIndex').checked = state.index;
  $('#optCum').checked = state.cum;
  $('#optColor').value = state.color;
  activate('#whoTabs', 'who', state.who);
  activate('#periodTabs', 'p', state.period);
  activate('#rangeTabs', 'r', state.range);
  renderCards();
  renderChart(false);
  syncAxisUi();
})();
