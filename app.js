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
      if (r.ix != null) a.ix = r.ix; // 期末收盤
    }
    return [...map.values()];
  }

  // ---- 狀態 ----
  const state = Object.assign(
    { who: 'fi', period: 'day', tPeriod: 'day', unit: 'yi', range: 6, index: true, cum: false, color: 'intl', log: false },
    JSON.parse(localStorage.getItem('twse-inst-state') || '{}')
  );
  // 手動縱軸範圍 (0 = 左側億元軸, 1 = 右側加權指數軸, 2 = 累計買賣超軸；null = Auto 自動)
  const yBounds = { 0: null, 1: null, 2: null };
  const persist = () => localStorage.setItem('twse-inst-state', JSON.stringify(state));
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
      const d1 = last - ixAt(1);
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
  const chart = echarts.init($('#chart'), null, { renderer: 'canvas' });
  window.addEventListener('resize', () => chart.resize());
  let series = [];

  function labelFor(r) {
    if (state.period === 'week') return r.label.slice(5).replace('-', '/') + ' 週';
    return r.label;
  }

  function renderChart(keepZoom) {
    series = aggregate(state.period);
    const k = state.who;
    const c = colors();
    let acc = 0;
    const cum = series.map((r) => +(acc += r[k]).toFixed(2));
    const x = series.map(labelFor);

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
        grid: { left: 70, right: 80, top: 40, bottom: 80 },
        tooltip: {
          trigger: 'axis',
          axisPointer: { type: 'cross', crossStyle: { color: '#555' } },
          backgroundColor: '#1c2030', borderColor: '#2a2f3b', textStyle: { color: '#d1d4dc' },
          formatter: (ps) => {
            const i = ps[0].dataIndex;
            const r = series[i];
            const title = state.period === 'day' ? r.d : `${r.from} ~ ${r.d}（${r.n} 日）`;
            let h = `<div style="min-width:210px"><b>${title}</b>`;
            const tipRow = (label, valHtml, bold) =>
              `<div style="display:flex;justify-content:space-between;gap:16px;margin-top:2px"><span style="${bold ? 'color:#fff;font-weight:700' : ''}">${label}</span><span>${valHtml}</span></div>`;
            for (const [kk, nm] of Object.entries(WHO)) {
              const v = r[kk];
              h += tipRow(nm, `<span style="color:${colorOf(v)}">${f2(v)} 億</span>`, kk === k);
            }
            if (state.cum) h += tipRow(`累計(${WHO[k]})`, `<span style="color:${colorOf(cum[i])}">${f2(cum[i])} 億</span>`);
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
          { type: 'inside', ...zoom },
          { type: 'slider', height: 24, bottom: 20, borderColor: '#2a2f3b', textStyle: { color: '#7d8394' },
            fillerColor: 'rgba(240,185,11,0.12)', dataBackground: { lineStyle: { color: '#3a4152' }, areaStyle: { color: '#1f2431' } }, ...zoom },
        ],
        series: [
          { name: '買超', type: 'bar', stack: 'v', large: true, barMaxWidth: 14, itemStyle: { color: c.buy },
            data: series.map((r) => (r[k] > 0 ? +r[k].toFixed(2) : '-')) },
          { name: '賣超', type: 'bar', stack: 'v', large: true, barMaxWidth: 14, itemStyle: { color: c.sell },
            data: series.map((r) => (r[k] < 0 ? +r[k].toFixed(2) : '-')) },
          ...(state.index ? [{ name: '加權指數', type: 'line', yAxisIndex: 1, showSymbol: false, smooth: false,
            lineStyle: { color: '#f0b90b', width: 1.6 }, itemStyle: { color: '#f0b90b' }, connectNulls: true,
            data: series.map((r) => r.ix) }] : []),
          ...(state.cum ? [{ name: '累計買賣超', type: 'line', yAxisIndex: 2, showSymbol: false,
            lineStyle: { color: '#5b9cff', width: 1.6, type: 'dashed' }, itemStyle: { color: '#5b9cff' },
            data: cum }] : []),
        ],
      },
      { notMerge: true }
    );
    renderTable();
  }

  function rangeZoom() {
    if (!state.range || !series.length) return { start: 0, end: 100 };
    const lastD = new Date(days.at(-1).d + 'T00:00:00Z');
    lastD.setUTCMonth(lastD.getUTCMonth() - state.range);
    const from = lastD.toISOString().slice(0, 10);
    let idx = series.findIndex((r) => r.d >= from);
    if (idx < 0) idx = 0;
    return { startValue: idx, endValue: series.length - 1 };
  }

  // ---- 表格 (Coinglass 風格) ----
  const TABLE_ROWS = 30;
  function renderTable() {
    const rows = aggregate(state.tPeriod);
    const div = state.unit === 'bn' ? 10 : 1;
    const suffix = state.unit === 'bn' ? '' : '';
    $('#tableUpdated').textContent = `更新時間：${new Date(DATA.updated).toLocaleString('zh-TW', { hour12: false })}　單位：${state.unit === 'bn' ? '十億元' : '億元'}`;
    const fmtV = (v) => {
      v = v / div;
      if (Math.abs(v) < 0.005) return '0';
      return (v > 0 ? '+' : '') + v.toLocaleString('zh-TW', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + suffix;
    };
    const cell = (v) => `<td style="color:${colorOf(v)}">${fmtV(v)}</td>`;
    const keys = ['fi', 'it', 'ds', 'dh', 'dl', 'tot'];
    const sumOf = (arr) => {
      const s = Object.fromEntries(keys.map((k) => [k, 0]));
      for (const r of arr) for (const k of keys) s[k] += r[k];
      return s;
    };
    const label = (r) => (state.tPeriod === 'day' ? r.d : state.tPeriod === 'month' ? r.label : `${r.from}<br/>${r.d}`);

    // 漲跌：與前一期收盤比較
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

  // ---- 控制項 ----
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
    state.period = b.dataset.p; persist(); activate('#periodTabs', 'p', state.period); renderChart(false);
  }));
  document.querySelectorAll('#rangeTabs button').forEach((b) => (b.onclick = () => {
    state.range = +b.dataset.r; persist(); activate('#rangeTabs', 'r', state.range);
    chart.dispatchAction({ type: 'dataZoom', ...rangeZoom() });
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

  // ---- TradingView 風格縱軸縮放／平移 ----
  const btnLog = $('#btnLog');
  const btnAuto = $('#btnAuto');
  const yAxisRightEl = $('#yAxisRight');
  const yAxisLeftEl = $('#yAxisLeft');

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
      const syncAll = idx === 1; // 拖曳右側價格軸時，連同柱狀圖與累計線一起聯動縮放／移動；左側軸可單獨微調柱狀圖
      drag = {
        y0: e.clientY,
        ext0: getAxisExtent(0),
        ext1: state.index ? getAxisExtent(1) : null,
        ext2: state.cum ? getAxisExtent(2) : null,
        syncAll,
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

  // 在主圖區按住上下拖曳時，柱狀圖（左軸）＋加權指數（右軸）＋累計線一起同步上下移動（仿 TradingView）
  const chartEl = $('#chart');
  let chartPan = null;
  chartEl.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    const rect = chartEl.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    if (x < 70 || x > rect.width - 80 || y < 40 || y > rect.height - 80) return;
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
      // Auto 模式下，有明顯縱向拖曳意圖即自動切換並一起移動
      if (Math.abs(dy) < 10 || Math.abs(dy) < Math.abs(dx) * 0.8) return;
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

  btnAuto.onclick = () => { yBounds[0] = null; yBounds[1] = null; yBounds[2] = null; applyYBounds(); };
  btnLog.onclick = () => {
    state.log = !state.log;
    yBounds[1] = null;
    persist();
    renderChart(true);
    syncAxisUi();
  };

  // ---- 全螢幕切換 ----
  const panel = $('#chartPanel');
  const fsBtn = $('#btnFullscreen');
  let isFs = false;
  function applyFs(on) {
    isFs = on;
    panel.classList.toggle('fullscreen', on);
    document.body.classList.toggle('no-scroll', on);
    fsBtn.textContent = on ? '✕ 退出全螢幕' : '⛶ 全螢幕';
    requestAnimationFrame(() => chart.resize());
    setTimeout(() => chart.resize(), 120);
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
    if (e.key === 'Escape' && isFs) applyFs(false);
  });

  // 初始化
  $('#optIndex').checked = state.index;
  $('#optCum').checked = state.cum;
  $('#optColor').value = state.color;
  activate('#whoTabs', 'who', state.who);
  activate('#periodTabs', 'p', state.period);
  activate('#rangeTabs', 'r', state.range);
  renderCards();
  series = aggregate(state.period);
  renderChart(false);
  syncAxisUi();
})();
