// 比較頁 (compare.html?ids=1,2 或 ?batch=批次名稱): 圖表 (違規數、車牌、車速) + 指標總表
// 圖表資料由 GET /api/compare 算好 (chart), 這裡只負責畫
let EXPS = [];    // 每個實驗的圖表資料
let TYPES = [];   // [{key, name}] 違規類型
const SVGNS = 'http://www.w3.org/2000/svg';
const VIEWS = {
  violations: {title: '各違規類型偵測數 (台)',
    series: () => TYPES.map(t => ({name: t.name, get: e => e.violations[t.key]}))},
  plate: {title: '車牌辨識結果 (筆)',
    series: () => [{name: '格式正常', get: e => e.plate.clean}, {name: '格式異常', get: e => e.plate.unclean}]},
  maxspeed: {title: '最快車速 (km/h)', series: () => [{name: '最快車速', get: e => e.speed.max}]},
  avgspeed: {title: '平均車速 (km/h)', series: () => [{name: '平均車速', get: e => e.speed.avg}]},
};
let current = 'violations';
const tip = document.getElementById('viz-tip');

function svg(tag, attrs, parent, text) {
  const n = document.createElementNS(SVGNS, tag);
  for (const k in attrs) n.setAttribute(k, attrs[k]);
  if (text != null) n.textContent = text;
  if (parent) parent.appendChild(n);
  return n;
}
function fmtNum(v) { return v == null ? '–' : (Number.isInteger(v) ? String(v) : v.toFixed(1)); }
function niceMax(v) {
  if (!(v > 0)) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v))), f = v / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p;
}
function expLabel(e) {
  const diff = Object.entries(e.diff).map(([k, v]) => k + '=' + v).join(', ');
  return diff ? '#' + e.id + ' ' + diff : e.label;
}
// 圓角只做在資料端 (右側), 靠基線的一側保持直角
function barPath(x, y, w, h) {
  const r = Math.min(4, w, h / 2);
  return `M${x},${y}h${w - r}a${r},${r} 0 0 1 ${r},${r}v${h - 2 * r}a${r},${r} 0 0 1 ${-r},${r}h${-(w - r)}z`;
}
function showTip(e, series, ev) {
  tip.replaceChildren();
  const t = document.createElement('div'); t.className = 't'; t.textContent = expLabel(e); tip.appendChild(t);
  const sub = document.createElement('div'); sub.className = 'sub'; sub.textContent = e.video; tip.appendChild(sub);
  series.forEach((s, i) => {
    const row = document.createElement('div'); row.className = 'row';
    const key = document.createElement('i'); key.className = 'key s' + i; key.style.background = 'var(--s' + i + ')';
    row.appendChild(key);
    const b = document.createElement('b'); b.textContent = fmtNum(s.get(e)); row.appendChild(b);
    const n = document.createElement('span'); n.textContent = s.name; row.appendChild(n);
    tip.appendChild(row);
  });
  tip.hidden = false;
  const r = ev.currentTarget.getBoundingClientRect();
  const x = ev.clientX || r.left + 40, y = ev.clientY || r.top + r.height / 2;
  tip.style.left = Math.max(8, Math.min(x + 14, window.innerWidth - tip.offsetWidth - 8)) + 'px';
  tip.style.top = Math.max(8, Math.min(y + 14, window.innerHeight - tip.offsetHeight - 8)) + 'px';
}
function renderChart(view) {
  const cfg = VIEWS[view], series = cfg.series();
  const host = document.getElementById('viz-chart');
  host.replaceChildren(); host.classList.remove('has-hover'); tip.hidden = true;
  document.getElementById('viz-title').textContent = cfg.title;
  const legend = document.getElementById('viz-legend');
  legend.replaceChildren();
  if (series.length > 1) series.forEach((s, i) => {
    const sp = document.createElement('span'), sw = document.createElement('i');
    sw.className = 's' + i; sp.appendChild(sw); sp.appendChild(document.createTextNode(s.name)); legend.appendChild(sp);
  });
  const values = EXPS.flatMap(e => series.map(s => s.get(e))).filter(v => v != null);
  const empty = document.getElementById('viz-empty');
  empty.hidden = values.length > 0;
  if (!values.length) empty.textContent = '這些實驗沒有可畫的資料' + (view.endsWith('speed') ? ' (需要啟用測速的實驗)' : '');
  renderTable(series);
  renderPlates(view);
  if (!values.length) return;

  const W = Math.max(host.clientWidth, 320), labelW = Math.min(190, Math.round(W * 0.34)), padR = 56;
  const barH = 14, gap = 2, groupGap = 16, top = 22;
  const rowH = series.length * (barH + gap) - gap + groupGap, H = top + EXPS.length * rowH;
  const max = niceMax(Math.max(...values)), plotW = W - labelW - padR;
  const sx = v => (v / max) * plotW;
  const root = svg('svg', {viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': cfg.title}, host);
  for (let i = 0; i <= 4; i++) {
    const x = labelW + plotW * i / 4;
    svg('line', {class: 'grid', x1: x, x2: x, y1: top - 6, y2: H - groupGap / 2}, root);
    svg('text', {x, y: 12, 'text-anchor': 'middle'}, root, fmtNum(max * i / 4));
  }
  EXPS.forEach((e, gi) => {
    const y0 = top + gi * rowH;
    const label = expLabel(e), short = label.length > 22 ? label.slice(0, 21) + '…' : label;
    const lt = svg('text', {x: labelW - 8, y: y0 + (series.length * (barH + gap) - gap) / 2 + 4, 'text-anchor': 'end'}, root, short);
    svg('title', {}, lt, label);
    const bars = [];
    series.forEach((s, si) => {
      const v = s.get(e), y = y0 + si * (barH + gap);
      if (v == null) { svg('text', {x: labelW + 6, y: y + 11}, root, '–'); return; }
      const w = sx(v);
      if (w > 0) bars.push(svg('path', {class: 'bar s' + si, d: barPath(labelW, y, Math.max(w, 1), barH)}, root));
      svg('text', {class: 'val', x: labelW + w + 5, y: y + 11}, root, fmtNum(v));
    });
    const hit = svg('rect', {class: 'hit', x: 0, y: y0 - groupGap / 2, width: W, height: rowH, tabindex: 0,
                             'aria-label': label + ': ' + series.map(s => s.name + ' ' + fmtNum(s.get(e))).join(', ')}, root);
    const on = ev => { host.classList.add('has-hover'); bars.forEach(b => b.classList.add('on')); showTip(e, series, ev); };
    const off = () => { host.classList.remove('has-hover'); bars.forEach(b => b.classList.remove('on')); tip.hidden = true; };
    hit.addEventListener('pointerenter', on); hit.addEventListener('pointermove', on);
    hit.addEventListener('pointerleave', off); hit.addEventListener('focus', on); hit.addEventListener('blur', off);
  });
}
function renderTable(series) {
  const host = document.getElementById('viz-table');
  host.replaceChildren();
  const table = document.createElement('table'), head = table.createTHead().insertRow();
  ['實驗', '影片', ...series.map(s => s.name)].forEach(h => { const th = document.createElement('th'); th.textContent = h; head.appendChild(th); });
  const body = table.createTBody();
  EXPS.forEach(e => {
    const r = body.insertRow();
    [expLabel(e), e.video].forEach(v => r.insertCell().textContent = v);
    series.forEach(s => { const c = r.insertCell(); c.className = 'num'; c.textContent = fmtNum(s.get(e)); });
  });
  host.appendChild(table);
}
// 車牌分頁: 圖表下方列出實際辨識到的車牌號碼
function renderPlates(view) {
  const host = document.getElementById('viz-plates');
  host.replaceChildren();
  host.hidden = view !== 'plate';
  if (view !== 'plate') return;
  const table = document.createElement('table'), head = table.createTHead().insertRow();
  ['實驗', '違規', '車牌 (修正後)', 'OCR 原始', '信心', '格式'].forEach(h => { const th = document.createElement('th'); th.textContent = h; head.appendChild(th); });
  const body = table.createTBody();
  EXPS.forEach(e => e.plate.list.forEach(p => {
    const r = body.insertRow();
    [expLabel(e), p.type, p.fixed || '–', p.raw || '–', p.conf == null ? '–' : p.conf.toFixed(2), p.clean ? '正常' : '異常']
      .forEach(v => r.insertCell().textContent = v);
  }));
  if (!body.rows.length) { host.textContent = '沒有辨識到車牌'; return; }
  host.appendChild(table);
}
document.querySelectorAll('#viz-tabs button').forEach(b => b.addEventListener('click', () => {
  current = b.dataset.view;
  document.querySelectorAll('#viz-tabs button').forEach(x => x.setAttribute('aria-selected', x === b));
  renderChart(current);
}));
let resizeTimer;
window.addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => renderChart(current), 150); });

// ---------- 指標總表 ----------
function renderSummary(data, violationTypes) {
  const keys = Object.keys(violationTypes);
  setHtml($('cmp-note'), html`只列出這些實驗之間有差異的參數${data.diff_keys.length ? '' : ' (這些實驗參數完全相同)'}。P = Precision、R = Recall,都需要先在實驗頁標註。`);
  setHtml($('cmp-table'), html`
    <thead>
      <tr>
        <th rowspan="2">#</th><th rowspan="2">名稱</th><th rowspan="2">影片</th><th rowspan="2">狀態</th>
        ${data.diff_keys.map(k => html`<th rowspan="2" class="changed">${k}</th>`)}
        ${Object.values(violationTypes).map(name => html`<th colspan="4" style="text-align:center">${name}</th>`)}
        <th colspan="2" style="text-align:center">車牌</th>
        <th rowspan="2" class="num">標註畫面<br>抓到率</th>
        <th rowspan="2" class="num">ms/幀</th>
      </tr>
      <tr>
        ${keys.map(() => html`<th class="num">偵測</th><th class="num">未標</th><th class="num">P</th><th class="num">R</th>`)}
        <th class="num">完全正確</th><th class="num">字元</th>
      </tr>
    </thead>
    <tbody>${data.rows.map(({exp: e, metrics: m}) => html`
      <tr>
        <td><a href="experiment.html?id=${e.id}">${e.id}</a></td>
        <td>${e.name}</td><td>${e.video}</td>
        <td><span class="status ${e.status}">${e.status_text}</span></td>
        ${data.diff_keys.map(k => html`<td>${paramText(e.params[k])}</td>`)}
        ${keys.map(vt => { const t = m.per_type[vt]; return html`
          <td class="num">${t.detected}</td><td class="num muted">${t.unlabeled}</td>
          <td class="num">${pct(t.precision)}</td><td class="num">${pct(t.recall)}</td>`; })}
        <td class="num">${pct(m.plate.fixed_acc)}</td><td class="num">${pct(m.plate.char_acc)}</td>
        <td class="num" title="${m.img.hit} / ${m.img.judged}">${pct(m.img.hit_rate)}</td>
        <td class="num">${fmt(e.avg_ms_per_frame)}</td>
      </tr>`)}</tbody>`);
}
function paramText(v) {
  if (v === undefined || v === null) return '–';
  if (typeof v === 'boolean') return v ? 'True' : 'False';
  return String(v);
}

start(async ({meta}) => {
  const data = await api('api/compare' + location.search);
  $('cmp-title').textContent = `比較實驗 (${data.rows.length})`;
  if (!data.rows.length) { $('cmp-empty').hidden = false; return; }
  $('cmp-export').href = 'api/export/compare.csv?ids=' + data.ids;
  $('cmp-export').hidden = false;
  EXPS = data.chart;
  TYPES = Object.entries(meta.violation_types).map(([key, name]) => ({key, name}));
  $('cmp-content').hidden = false;
  renderSummary(data, meta.violation_types);
  renderChart(current);
});
