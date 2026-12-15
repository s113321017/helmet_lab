// 實驗紀錄頁: 列出所有實驗, 勾選後比較 / 匯出 / 刪除; 有排隊或執行中的實驗時每 2 秒更新狀態
let TYPES = {};

function rowHtml(exp) {
  return html`
    <td><input type="checkbox" name="id" value="${exp.id}"></td>
    <td><a href="experiment.html?id=${exp.id}">${exp.id}</a></td>
    <td>
      <a href="experiment.html?id=${exp.id}">${exp.name}</a>
      ${exp.batch ? html`<div class="small"><a class="muted" href="compare.html?batch=${encodeURIComponent(exp.batch)}">批次 ${exp.batch}</a></div>` : ''}
    </td>
    <td>${exp.video}</td>
    <td class="status-cell">
      <span class="status ${exp.status}" title="${exp.error || ''}">${exp.status_text}</span>
      ${isActive(exp) ? html`<div class="progress"><div style="width:${(exp.progress * 100).toFixed(1)}%"></div></div>` : ''}
    </td>
    ${Object.keys(TYPES).map(vt => html`<td class="num">${exp.counts[vt] || 0}</td>`)}
    <td class="num">${exp.elapsed_sec ?? '–'}</td>
    <td class="small muted">${exp.created_at}</td>
    <td class="btn-row">
      ${isActive(exp) ? html`<button type="button" data-stop="${exp.id}">停止</button>` : ''}
      <a class="btn" href="index.html?from=${exp.id}" title="用這個實驗的參數當表單預設值">複製參數</a>
    </td>`;
}

function renderRow(tr, exp) {
  const checked = tr.querySelector('input[name=id]')?.checked;
  tr.dataset.id = exp.id;
  tr.dataset.status = exp.status;
  setHtml(tr, rowHtml(exp));
  if (checked) tr.querySelector('input[name=id]').checked = true;
}

async function loadExperiments() {
  const exps = await api('api/experiments');
  const body = $('exp-body');
  body.replaceChildren();
  if (!exps.length) {
    setHtml(body.insertRow(), html`<td colspan="${8 + Object.keys(TYPES).length}" class="muted">還沒有實驗,到「<a href="index.html">建立實驗</a>」建立第一個</td>`);
    return;
  }
  exps.forEach(exp => renderRow(body.insertRow(), exp));
}

function selectedIds() {
  return [...document.querySelectorAll('#exp-body input[name=id]:checked')].map(c => c.value);
}

async function poll() {
  const ids = [...document.querySelectorAll('tr[data-status=queued], tr[data-status=running]')].map(r => r.dataset.id);
  if (!ids.length) return;
  try {
    for (const exp of await api('api/experiments?ids=' + ids.join(','))) {
      const row = document.querySelector(`tr[data-id="${exp.id}"]`);
      if (row) renderRow(row, exp);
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
    const ids = selectedIds();
    if (!ids.length) return notify('先勾選要比較的實驗', 'error');
    location.href = 'compare.html?ids=' + ids.join(',');
  });
  document.querySelectorAll('[data-export]').forEach(b => b.addEventListener('click', () => {
    const ids = selectedIds();
    location.href = `api/export/${b.dataset.export}.csv` + (ids.length ? '?ids=' + ids.join(',') : '');
  }));
  $('btn-delete').addEventListener('click', async () => {
    const ids = selectedIds();
    if (!ids.length) return notify('先勾選要刪除的實驗', 'error');
    if (!confirm('確定刪除選取的實驗?截圖和紀錄會一起刪除')) return;
    // 一個一個送 DELETE; 執行中 (409) 或已經不在 (404) 的記下來最後一起顯示
    let deleted = 0;
    const failed = [];
    for (const id of ids) {
      try {
        await api(`api/experiments/${id}`, {method: 'DELETE'});
        deleted++;
      } catch (err) { failed.push(`#${id} ${err.message}`); }
    }
    if (deleted) notify(`已刪除 ${deleted} 個實驗`);
    if (failed.length) notify('沒有刪除:\n' + failed.join('\n'), 'error');
    loadExperiments();
  });
  $('exp-body').addEventListener('click', async e => {
    const id = e.target.dataset.stop;
    if (!id) return;
    e.target.disabled = true;
    try { await api(`api/experiments/${id}/stop`, {method: 'POST'}); } catch (err) { notify(err.message, 'error'); }
    poll();
  });

  await loadExperiments();
  setInterval(poll, 2000);
});
