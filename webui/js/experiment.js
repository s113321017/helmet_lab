// 實驗詳細頁 (experiment.html?id=3): 指標、違規紀錄的人工標註、標註畫面比對、參數、筆記、追蹤統計、log
// 執行中每 2 秒輪詢進度, 有新違規或狀態改變時在背景重抓資料把區塊換新
const EXP_ID = parseInt(qs('id'), 10);
let META, TYPES, LABELS;

const isActive = exp => exp.status === 'running' || exp.status === 'queued';
const fileUrl = name => `api/experiments/${EXP_ID}/files/${encPath(name)}`;
const norm = s => (s || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
function truncate(s, n) { return s.length > n + 5 ? s.slice(0, n - 3) + '...' : s; }

// 換掉區塊內容, 保留裡面 <details> 的展開狀態
function renderLive(el, content) {
  const opened = [...el.querySelectorAll('details')].map(d => d.open);
  setHtml(el, content);
  el.querySelectorAll('details').forEach((d, i) => { if (i < opened.length) d.open = opened[i]; });
  el.hidden = false;
}

// ---------- 各區塊 ----------
function renderHead(exp) {
  document.title = `#${exp.id} ${exp.name} · 違規偵測實驗平台`;
  renderLive($('live-head'), html`
    <div class="btn-row" style="justify-content:space-between">
      <div>
        <h1>#${exp.id} ${exp.name}</h1>
        <div class="muted">
          ${exp.video} ·
          <span class="status ${exp.status}">${exp.status_text}</span>
          ${isActive(exp) ? html`<span id="exp-progress">${((exp.progress || 0) * 100).toFixed(1)}%</span>` : ''}
          · 建立 ${exp.created_at}${exp.finished_at ? html` · 結束 ${exp.finished_at}` : ''}
          ${exp.batch ? html` · <a href="compare.html?batch=${encodeURIComponent(exp.batch)}">批次 ${exp.batch}</a>` : ''}
        </div>
        ${exp.error ? html`<div class="flash error" style="margin-top:8px">錯誤: ${exp.error}</div>` : ''}
      </div>
      <div class="btn-row">
        ${isActive(exp) ? html`<button type="button" data-act="stop">停止</button>` : ''}
        <a class="btn" href="index.html?from=${exp.id}">複製參數建新實驗</a>
        <button type="button" data-act="rerun">用相同參數重跑</button>
        <a class="btn" href="api/export/violations.csv?id=${exp.id}">違規 CSV</a>
        <a class="btn" href="api/export/tracks.csv?id=${exp.id}">追蹤 CSV</a>
        ${exp.status !== 'running' ? html`<button type="button" class="danger" data-act="delete">刪除</button>` : ''}
      </div>
    </div>`);
}

function renderMetrics(exp, metrics) {
  const p = metrics.plate;
  renderLive($('live-metrics'), html`
    <h2>指標 <span class="muted small">(依下方人工標註即時計算;recall 需要在「影片與真值」填實際違規數)</span></h2>
    <div class="table-wrap">
    <table>
      <thead><tr><th>違規類型</th><th class="num">偵測數</th><th class="num">正確</th><th class="num">誤報</th><th class="num">重複</th>
        <th class="num">未標註</th><th class="num">真值</th><th class="num">Precision</th><th class="num">Recall</th><th class="num">F1</th></tr></thead>
      <tbody>${Object.entries(TYPES).map(([vt, name]) => {
        const m = metrics.per_type[vt];
        return html`<tr><td>${name}</td><td class="num">${m.detected}</td><td class="num">${m.tp}</td><td class="num">${m.fp}</td>
          <td class="num">${m.dup}</td><td class="num">${m.unlabeled}</td><td class="num">${fmt(m.gt)}</td>
          <td class="num">${pct(m.precision)}</td><td class="num">${pct(m.recall)}</td><td class="num">${fmt(m.f1)}</td></tr>`;
      })}</tbody>
    </table>
    </div>
    <div class="metric-grid" style="margin-top:14px">
      <div class="metric"><div class="v">${pct(p.fixed_acc)}</div><div class="k">車牌完全正確 (修正後,${p.labeled} 筆有填真值)</div></div>
      <div class="metric"><div class="v">${pct(p.raw_acc)}</div><div class="k">車牌完全正確 (OCR 原始)</div></div>
      <div class="metric"><div class="v">${pct(p.char_acc)}</div><div class="k">車牌字元正確率</div></div>
      <div class="metric"><div class="v">${pct(p.clean_rate)}</div><div class="k">車牌格式正常率</div></div>
      <div class="metric"><div class="v">${fmt(p.avg_conf)}</div><div class="k">OCR 平均信心值</div></div>
      <div class="metric"><div class="v">${fmt(exp.avg_ms_per_frame)}</div><div class="k">每幀總耗時 ms (追蹤 ${fmt(exp.avg_track_ms)})</div></div>
      <div class="metric"><div class="v">${fmt(exp.avg_plate_ms)} / ${fmt(exp.avg_ocr_ms)}</div><div class="k">車牌偵測 / OCR 每次 ms</div></div>
      <div class="metric"><div class="v">${fmt(exp.processed_frames)}</div><div class="k">處理幀數 (共 ${fmt(exp.elapsed_sec)} 秒)</div></div>
    </div>`);
}

function violationRow(v) {
  return html`
    <tr data-vid="${v.id}" data-type="${v.violation_type}" data-label="${v.label || 'none'}"
        data-fixed="${v.plate_fixed || ''}" class="${v.label ? 'lab-' + v.label : ''}">
      <td>
        ${v.vehicle_img ? html`<a href="${fileUrl(v.vehicle_img)}" target="_blank"><img class="thumb" loading="lazy" src="${fileUrl(v.vehicle_img)}"></a>` : ''}
        ${v.plate_img ? html`<a href="${fileUrl(v.plate_img)}" target="_blank"><img class="thumb plate" loading="lazy" src="${fileUrl(v.plate_img)}"></a>` : ''}
        ${v.clip_path ? html`<video class="clip" controls muted preload="metadata" src="${fileUrl(v.clip_path)}"></video>` : ''}
      </td>
      <td>${TYPES[v.violation_type] || v.violation_type}</td>
      <td class="num">${v.time_sec}</td>
      <td class="num">${v.track_id}</td>
      <td class="num">${fmt(v.det_conf)}</td>
      <td><span class="muted">${v.plate_raw || '(讀取失敗)'}</span> → <b>${v.plate_fixed || '–'}</b>
        ${v.warnings ? html`<div class="small muted" title="${v.warnings}">${truncate(v.warnings, 40)}</div>` : ''}</td>
      <td class="num">${fmt(v.plate_conf)}</td>
      <td class="small">${v.status_text}</td>
      <td class="num">${fmt(v.speed_kmh)}</td>
      <td><div class="label-btns">${Object.entries(LABELS).map(([k, n]) =>
        html`<button type="button" data-label="${k}" class="${v.label === k ? 'on' : ''}">${n}</button>`)}</div></td>
      <td><div class="plate-gt">
        <input type="text" class="gt-input" value="${v.plate_gt || ''}" placeholder="ABC-1234">
        <button type="button" class="gt-same" title="OCR 修正後的車牌是對的">✓</button>
      </div></td>
      <td><input type="text" class="note-input" value="${v.note || ''}"></td>
    </tr>`;
}

function renderViolations(exp, violations) {
  $('vio-title').textContent = `違規紀錄 (${violations.length})`;
  setHtml($('vio-body'), violations.length ? violations.map(violationRow)
    : html`<tr><td colspan="12" class="muted">${isActive(exp) ? '執行中,偵測到違規會出現在這裡' : '沒有偵測到違規'}</td></tr>`);
  document.querySelectorAll('#vio-body tr[data-vid]').forEach(bindRow);
  applyFilter();
  $('live-violations').hidden = false;
}

const GT_STATUS = {hit: '✅ 抓到', detected: '🟡 有偵測沒判違規', missed: '❌ 沒偵測到', skipped: '– 沒跑到這段'};

function renderGt(metrics, predictions) {
  const im = metrics.img;
  renderLive($('live-gt'), html`
    <h2>標註畫面比對 <span class="muted small">(在「影片與真值」框出的違規,這次實驗在那個時間、位置偵測到什麼)</span></h2>
    ${predictions.length ? html`
      <div class="metric-grid" style="margin-bottom:12px">
        <div class="metric"><div class="v">${pct(im.hit_rate)}</div><div class="k">抓到率 (${im.hit} / ${im.judged})</div></div>
        <div class="metric"><div class="v">${im.detected}</div><div class="k">有偵測但沒判違規 (漏報)</div></div>
        <div class="metric"><div class="v">${im.missed}</div><div class="k">沒偵測到 (漏報)</div></div>
        ${im.skipped || im.pending ? html`<div class="metric"><div class="v">${im.skipped + im.pending}</div>
          <div class="k">不計 (沒跑到 ${im.skipped} / 實驗後才標註 ${im.pending})</div></div>` : ''}
      </div>
      <div class="table-wrap">
      <table>
        <thead><tr><th>標註畫面</th><th>違規類型</th><th class="num">時間(秒)</th><th>結果</th><th>偵測到的類別</th>
          <th class="num">信心</th><th class="num">Track</th><th class="num">IoU</th></tr></thead>
        <tbody>${predictions.map(p => {
          const r = p.pred || {}, img = `api/gt-imgs/${p.iid}/image`;
          return html`<tr>
            <td><a href="${img}" target="_blank"><img class="thumb" loading="lazy" src="${img}"></a></td>
            <td>${TYPES[p.gt_ans] || p.gt_ans}</td>
            <td class="num">${p.time_sec}</td>
            <td class="gt-status ${r.status || ''}">${GT_STATUS[r.status] || '– 實驗後才標註'}</td>
            <td>${r.class ?? ''}</td><td class="num">${fmt(r.conf)}</td>
            <td class="num">${r.tid ?? ''}</td><td class="num">${fmt(r.iou)}</td>
          </tr>`;
        })}</tbody>
      </table>
      </div>`
    : html`<div class="muted">這支影片還沒有標註畫面,到「影片與真值」點影片框出違規畫面。</div>`}`);
}

function paramText(v) {
  if (v === undefined || v === null) return '–';
  if (typeof v === 'boolean') return v ? 'True' : 'False';
  return String(v);
}

function renderInfo(exp, first) {
  setHtml($('params'), META.param_specs.map(s => html`
    <tr class="${exp.params[s.key] !== META.defaults[s.key] ? 'changed' : ''}">
      <td>${s.label}</td><td style="word-break:break-all">${paramText(exp.params[s.key])}</td></tr>`));
  if (first) {   // 筆記只在第一次載入時填, 背景更新不要蓋掉正在打的字
    $('notes-name').value = exp.name || '';
    $('notes-text').value = exp.notes || '';
  }
  const video = exp.output_video ? fileUrl(exp.output_video) : null;
  setHtml($('output-video'), video ? html`
    <h2 style="margin-top:18px">標註影片</h2>
    <video controls preload="metadata" src="${video}"></video>
    <div class="small"><a href="${video}" download>下載影片</a>
      <span class="muted">(瀏覽器播不出來的話下載後用播放器開)</span></div>` : '');
  $('info').hidden = false;
}

function renderTracks(tracks) {
  renderLive($('live-tracks'), html`
    <details>
      <summary>車輛追蹤統計 (${tracks.length} 個 track)</summary>
      <div class="table-wrap" style="margin-top:10px">
      <table>
        <thead><tr><th class="num">Track</th><th>類別</th><th class="num">出現(秒)</th><th class="num">消失(秒)</th>
          <th class="num">幀數</th><th class="num">平均車速</th><th class="num">最高車速</th></tr></thead>
        <tbody>${tracks.map(t => html`
          <tr><td class="num">${t.track_id}</td><td>${t.class_name}</td><td class="num">${t.first_sec}</td>
            <td class="num">${t.last_sec}</td><td class="num">${t.frames}</td>
            <td class="num">${fmt(t.avg_speed_kmh)}</td><td class="num">${fmt(t.max_speed_kmh)}</td></tr>`)}</tbody>
      </table>
      </div>
    </details>`);
}

function renderLog(exp, logText, first) {
  renderLive($('live-log'), html`
    <details ${first && exp.status === 'failed' ? raw('open') : ''}>
      <summary>執行紀錄 (log)</summary>
      <pre class="log">${logText || '(沒有紀錄)'}</pre>
    </details>`);
}

function renderAll(d, first = false) {
  renderHead(d.exp);
  renderMetrics(d.exp, d.metrics);
  renderViolations(d.exp, d.violations);
  renderGt(d.metrics, d.predictions);
  renderInfo(d.exp, first);
  renderTracks(d.tracks);
  renderLog(d.exp, d.log_text, first);
}

const loadDetail = () => api(`api/experiments/${EXP_ID}`);

// ---------- 違規標註 ----------
// 回傳有沒有存成功; 失敗時呼叫的地方不要更新畫面, 不然看起來像存好了
async function save(vid, data) {
  try {
    await api(`api/violations/${vid}`, {method: 'POST', json: data});
  } catch (err) {
    notify('儲存失敗: ' + err.message, 'error');
    return false;
  }
  try {   // 標註一改, 上面的 Precision / Recall / 車牌準確率馬上重算
    const d = await loadDetail();
    renderMetrics(d.exp, d.metrics);
  } catch (err) { /* 抓不到就算了, 重新整理也看得到 */ }
  return true;
}

function markPlate(row) {
  const box = row.querySelector('.plate-gt');
  const gt = norm(box.querySelector('input').value);
  box.classList.toggle('match', !!gt && gt === norm(row.dataset.fixed));
  box.classList.toggle('mismatch', !!gt && gt !== norm(row.dataset.fixed));
}

function bindRow(row) {
  const vid = row.dataset.vid;
  markPlate(row);

  row.querySelectorAll('.label-btns button').forEach(btn => btn.addEventListener('click', async () => {
    const label = btn.classList.contains('on') ? '' : btn.dataset.label;   // 再按一次取消
    if (!await save(vid, {label})) return;
    row.querySelectorAll('.label-btns button').forEach(b => b.classList.toggle('on', b.dataset.label === label));
    row.className = label ? `lab-${label}` : '';
    row.dataset.label = label || 'none';
  }));

  const gtInput = row.querySelector('.gt-input');
  gtInput.addEventListener('change', async () => {
    gtInput.value = gtInput.value.trim().toUpperCase();
    if (await save(vid, {plate_gt: gtInput.value})) markPlate(row);
  });
  row.querySelector('.gt-same').addEventListener('click', async () => {
    if (!row.dataset.fixed) return;
    gtInput.value = row.dataset.fixed;
    if (await save(vid, {plate_gt: gtInput.value})) markPlate(row);
  });

  const noteInput = row.querySelector('.note-input');
  noteInput.addEventListener('change', () => save(vid, {note: noteInput.value}));
}

function applyFilter() {
  const t = $('f-type').value, l = $('f-label').value;
  document.querySelectorAll('#vio-body tr[data-vid]').forEach(row => {
    row.style.display = (!t || row.dataset.type === t) && (!l || row.dataset.label === l) ? '' : 'none';
  });
}

// ---------- 按鈕 ----------
async function headAction(act) {
  try {
    if (act === 'stop') {
      await api(`api/experiments/${EXP_ID}/stop`, {method: 'POST'});
      renderAll(await loadDetail());
    } else if (act === 'rerun') {
      notifyNext((await api(`api/experiments/${EXP_ID}/rerun`, {method: 'POST'})).message);
      location.href = 'experiments.html';
    } else if (act === 'delete') {
      if (!confirm('確定刪除這個實驗?')) return;
      notifyNext((await api('api/experiments/delete', {method: 'POST', json: {ids: [EXP_ID]}})).message);
      location.href = 'experiments.html';
    }
  } catch (err) { notify(err.message, 'error'); }
}

// ---------- 執行中: 每 2 秒更新進度; 有新違規或狀態改變時把全部區塊換新 (正在輸入時先不換, 等輸入完) ----------
function watch(d) {
  let lastKey = `${d.exp.status}|${d.violations.length}`, pending = false;
  const typing = () => {
    const a = document.activeElement;
    return a && ['INPUT', 'TEXTAREA', 'SELECT'].includes(a.tagName) && a.closest('#live-violations');
  };
  const timer = setInterval(async () => {
    try {
      const [e] = await api(`api/experiments?ids=${EXP_ID}`);
      if (!e) { clearInterval(timer); return; }   // 被刪掉了
      const progress = $('exp-progress');
      if (progress) progress.textContent = ((e.progress || 0) * 100).toFixed(1) + '%';
      const total = Object.values(e.counts).reduce((a, b) => a + b, 0);
      const key = `${e.status}|${total}`;
      if (key !== lastKey) { lastKey = key; pending = true; }
      if (pending && !typing()) {
        renderAll(await loadDetail());
        pending = false;
        if (e.status !== 'queued' && e.status !== 'running') clearInterval(timer);   // 跑完了, 停止更新
      }
    } catch (err) { /* 伺服器暫時沒回應, 下次再試 */ }
  }, 2000);
}

start(async ({meta}) => {
  META = meta;
  TYPES = meta.violation_types;
  LABELS = meta.labels;
  if (!EXP_ID) throw new Error('網址少了實驗編號 (?id=)');
  Object.entries(TYPES).forEach(([vt, name]) => $('f-type').add(new Option(name, vt)));
  Object.entries(LABELS).forEach(([k, name]) => $('f-label').add(new Option(name, k)));
  $('f-type').addEventListener('change', applyFilter);
  $('f-label').addEventListener('change', applyFilter);
  $('live-head').addEventListener('click', e => {
    const act = e.target.closest('[data-act]')?.dataset.act;
    if (act) headAction(act);
  });
  $('notes-form').addEventListener('submit', async e => {
    e.preventDefault();
    try {
      await api(`api/experiments/${EXP_ID}/notes`, {method: 'POST', json: {name: $('notes-name').value, notes: $('notes-text').value}});
      notify('已儲存名稱與筆記');
      renderHead((await loadDetail()).exp);
    } catch (err) { notify('儲存失敗: ' + err.message, 'error'); }
  });

  let d;
  try {
    d = await loadDetail();
  } catch (err) {
    setHtml($('live-head'), html`<div class="flash error">${err.message}</div><a href="experiments.html">回實驗紀錄</a>`);
    return;
  }
  renderAll(d, true);
  if (isActive(d.exp)) watch(d);
});
