// 實驗紀錄頁: 列出所有實驗, 勾選後比較 / 匯出 / 刪除; 有排隊或執行中的實驗時每 2 秒更新狀態
let TYPES = {};

const isActive = e => e.status === 'queued' || e.status === 'running';

function rowHtml(e) {
  return html`
    <td><input type="checkbox" name="id" value="${e.id}"></td>
    <td><a href="experiment.html?id=${e.id}">${e.id}</a></td>
    <td>
      <a href="experiment.html?id=${e.id}">${e.name}</a>
      ${e.batch ? html`<div class="small"><a class="muted" href="compare.html?batch=${encodeURIComponent(e.batch)}">批次 ${e.batch}</a></div>` : ''}
    </td>
    <td>${e.video}</td>
    <td class="status-cell">
      <span class="status ${e.status}" title="${e.error || ''}">${e.status_text}</span>
      ${isActive(e) ? html`<div class="progress"><div style="width:${(e.progress * 100).toFixed(1)}%"></div></div>` : ''}
    </td>
    ${Object.keys(TYPES).map(vt => html`<td class="num">${e.counts[vt] || 0}</td>`)}
    <td class="num">${e.elapsed_sec ?? '–'}</td>
    <td class="small muted">${e.created_at}</td>
    <td class="btn-row">
      ${isActive(e) ? html`<button type="button" data-stop="${e.id}">停止</button>` : ''}
      <a class="btn" href="index.html?from=${e.id}" title="用這個實驗的參數當表單預設值">複製參數</a>
    </td>`;
}

function renderRow(tr, e) {
  const checked = tr.querySelector('input[name=id]')?.checked;
  tr.dataset.id = e.id;
  tr.dataset.status = e.status;
  setHtml(tr, rowHtml(e));
  if (checked) tr.querySelector('input[name=id]').checked = true;
}

async function load() {
  const exps = await api('api/experiments');
  const body = $('exp-body');
  body.replaceChildren();
  if (!exps.length) {
    setHtml(body.insertRow(), html`<td colspan="${8 + Object.keys(TYPES).length}" class="muted">還沒有實驗,到「<a href="index.html">建立實驗</a>」建立第一個</td>`);
    return;
  }
  exps.forEach(e => renderRow(body.insertRow(), e));
}

function selected() {
  return [...document.querySelectorAll('#exp-body input[name=id]:checked')].map(c => c.value);
}

async function poll() {
  const ids = [...document.querySelectorAll('tr[data-status=queued], tr[data-status=running]')].map(r => r.dataset.id);
  if (!ids.length) return;
  try {
    for (const e of await api('api/experiments?ids=' + ids.join(','))) {
      const row = document.querySelector(`tr[data-id="${e.id}"]`);
      if (row) renderRow(row, e);
    }
  } catch (err) { /* 伺服器暫時沒回應,下次再試 */ }
}

start(async ({meta}) => {
  TYPES = meta.violation_types;
  setHtml($('exp-head'), html`
    <th><input type="checkbox" id="check-all"></th>
    <th>#</th><th>名稱</th><th>影片</th><th>狀態</th>
    ${Object.values(TYPES).map(name => html`<th class="num">${name}</th>`)}
    <th class="num">耗時(秒)</th><th>建立時間</th><th></th>`);
  $('check-all').addEventListener('click', e =>
    document.querySelectorAll('#exp-body input[name=id]').forEach(c => { c.checked = e.target.checked; }));

  $('btn-compare').addEventListener('click', () => {
    const ids = selected();
    if (!ids.length) return notify('先勾選要比較的實驗', 'error');
    location.href = 'compare.html?ids=' + ids.join(',');
  });
  document.querySelectorAll('[data-export]').forEach(b => b.addEventListener('click', () => {
    const ids = selected();
    location.href = `api/export/${b.dataset.export}.csv` + (ids.length ? '?ids=' + ids.join(',') : '');
  }));
  $('btn-delete').addEventListener('click', async () => {
    const ids = selected();
    if (!ids.length) return notify('先勾選要刪除的實驗', 'error');
    if (!confirm('確定刪除選取的實驗?截圖和紀錄會一起刪除')) return;
    try {
      notify((await api('api/experiments/delete', {method: 'POST', json: {ids: ids.map(Number)}})).message);
    } catch (err) { notify(err.message, 'error'); }
    load();
  });
  $('exp-body').addEventListener('click', async e => {
    const id = e.target.dataset.stop;
    if (!id) return;
    e.target.disabled = true;
    try { await api(`api/experiments/${id}/stop`, {method: 'POST'}); } catch (err) { notify(err.message, 'error'); }
    poll();
  });

  await load();
  setInterval(poll, 2000);
});
