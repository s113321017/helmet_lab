// 建立實驗頁: 依 /api/meta 的參數說明產生表單, 預設值從 /api/form 拿 (?from=<實驗編號> = 複製那個實驗的參數)
// 表單用 FormData 原樣送到 POST /api/experiments, 欄位名稱就是參數名稱

function fieldInput(spec, form) {
  const {key, type} = spec, value = form.prefill[key];
  if (type === 'bool') {
    return html`<input type="checkbox" id="p-${key}" name="${key}" ${value ? raw('checked') : ''} style="justify-self:start">`;
  }
  if (type === 'calib') {
    const options = form.calibrations.length
      ? form.calibrations.map(c => html`<option value="${c.name}" ${value === c.name ? raw('selected') : ''}>${c.name}${c.note ? ` (${c.note})` : ''}</option>`)
      : html`<option value="">還沒有相機標定</option>`;
    return html`<select id="p-${key}" name="${key}">${options}</select>`;
  }
  if (type.startsWith('choice:')) {
    return html`<select id="p-${key}" name="${key}">${type.slice(7).split(',').map(opt =>
      html`<option ${value === opt ? raw('selected') : ''}>${opt}</option>`)}</select>`;
  }
  if (key in form.file_keys) {
    const multi = form.multi_keys.includes(key);
    return html`
      <div class="file-rows">
        <div class="file-row" style="display:flex;gap:6px">
          <input type="text" id="p-${key}" name="${key}" value="${value ?? ''}" data-ext="${form.file_keys[key]}" list="models" style="flex:1">
          ${multi ? html`<button type="button" class="remove-file" title="移除這個模型">✕</button>` : ''}
        </div>
      </div>
      ${form.multi_keys.includes(key) ? html`<button type="button" class="small add-file">＋ 加入另一個安全帽模型</button>` : ''}`;
  }
  return html`<input type="text" id="p-${key}" name="${key}" value="${value ?? ''}">`;
}

function renderForm(meta, form) {
  setHtml($('video-picks'), form.videos.length ? form.videos.map(v => html`
    <label class="video-pick">
      <video class="hover-preview" muted playsinline preload="metadata" src="${videoUrl(v)}#t=0.1"></video>
      <span><input type="checkbox" name="videos" value="${v}" ${form.prefill_videos.includes(v) ? raw('checked') : ''}> ${v}</span>
    </label>`) : html`<span class="muted">test_videos/ 裡沒有影片</span>`);
  bindHoverPreview($('video-picks'));

  setHtml($('models'), form.model_choices.map(m => html`<option value="${m}">`));

  // 依分組名稱排序 (跟舊版模板的 groupby 一樣), 同一組裡維持原本的順序
  const groups = new Map();
  meta.param_specs.forEach(s => { if (!groups.has(s.group)) groups.set(s.group, []); groups.get(s.group).push(s); });
  const sorted = [...groups].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  setHtml($('param-groups'), sorted.map(([group, specs]) => html`
    <fieldset>
      <legend>${group}</legend>
      ${specs.map(s => html`
        <div class="field">
          <label for="p-${s.key}">${s.label}</label>
          ${fieldInput(s, form)}
          ${s.help ? html`<div class="help">${s.help}</div>` : ''}
        </div>`)}
    </fieldset>`));

  document.querySelectorAll('.add-file').forEach(btn => btn.addEventListener('click', () => addFileRow(btn)));
  document.querySelectorAll('.file-rows').forEach(rows => rows.addEventListener('click', e => {
    const btn = e.target.closest('.remove-file');
    if (btn) removeFileRow(rows, btn.closest('.file-row'));
  }));
}

// 多加一列模型路徑 (同一個欄位名稱送出多個值 → 每個模型各建一個實驗)
function addFileRow(btn) {
  const rows = btn.parentElement.querySelector('.file-rows');
  const row = rows.firstElementChild.cloneNode(true);
  const input = row.querySelector('input');
  input.removeAttribute('id');
  input.value = '';
  rows.appendChild(row);
  input.focus();
}

// 每一列 (包含預設那列) 都能移除; 只剩一列時改成清空, 欄位不會整個不見
function removeFileRow(rows, row) {
  if (rows.children.length === 1) {
    row.querySelector('input').value = '';
    return;
  }
  const id = row.querySelector('input').id;
  row.remove();
  if (id) rows.querySelector('input').id = id;   // 欄位標題 (label for) 改指到新的第一列
}

start(async ({meta}) => {
  const from = qs('from');
  const form = await api('api/form' + (from ? '?from=' + encodeURIComponent(from) : ''));
  renderForm(meta, form);

  $('exp-form').addEventListener('submit', async e => {
    e.preventDefault();
    const button = $('submit');
    button.disabled = true;
    try {
      const data = await api('api/experiments', {method: 'POST', form: new FormData(e.target)});
      notifyNext(data.message);
      location.href = 'experiments.html';
    } catch (err) {
      notify(err.message, 'error');
      button.disabled = false;
    }
  });
});
