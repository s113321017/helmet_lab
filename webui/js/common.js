// 每一頁共用: 版面 (頂列、側邊欄)、呼叫 API、提示訊息、格式化、安全地組 HTML
// 登入由後端的 middleware 檢查密碼, 瀏覽器自己跳出帳號密碼框 (web/auth.py), 這裡不用處理
// 放在 <head> 載入 (不加 defer): 畫面出來前先套用側邊欄收合狀態; 版面等 DOMContentLoaded 再建
// 所有網址都用相對路徑 (api/...、experiments.html), 架在 /s113321017/ 底下或直接用 IP:port 都能用

// 網址少了結尾的 / (例如 .../s113321017) 時相對路徑會算錯, 先補上
if (!location.pathname.endsWith('/') && !/\.[a-z0-9]+$/i.test(location.pathname)) {
  location.replace(location.pathname + '/' + location.search + location.hash);
}

(() => {
  let saved = null;
  try { saved = localStorage.getItem('sidebarCollapsed'); } catch (err) { /* 讀不到就用預設 */ }
  if (saved === '1' || (saved === null && window.innerWidth < 900)) document.documentElement.classList.add('sidebar-collapsed');
})();

const NAV = [
  ['index.html', '建立實驗'],
  ['experiments.html', '實驗紀錄'],
  ['videos.html', '影片與真值'],
  ['compare.html', '比較'],
  ['calibration.html', '相機標定'],
];

// ---------- 安全地組 HTML: html`...${值}...` 會自動跳脫值, 要放 HTML 的用 raw() 或巢狀 html`` ----------
class Raw { constructor(s) { this.s = s; } toString() { return this.s; } }
const raw = s => new Raw(String(s));
function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
}
function toHtml(v) {
  if (v instanceof Raw) return v.s;
  if (Array.isArray(v)) return v.map(toHtml).join('');
  if (v == null || v === false) return '';
  return esc(v);
}
function html(strings, ...values) {
  return raw(strings.reduce((out, s, i) => out + s + (i < values.length ? toHtml(values[i]) : ''), ''));
}
function setHtml(el, content) { el.innerHTML = toHtml(content); return el; }
function $(id) { return document.getElementById(id); }

// ---------- 格式化 (對應舊版模板的 fmt / pct) ----------
function fmt(v, digits = 3) {
  if (v == null || v === '') return '–';
  return typeof v === 'number' ? String(+v.toFixed(digits)) : String(v);
}
function pct(v) { return v == null ? '–' : (v * 100).toFixed(1) + '%'; }
function qs(name) { return new URLSearchParams(location.search).get(name); }
// 檔案路徑放進網址: 每一段各自編碼, 保留 /
function encPath(p) { return String(p).split('/').map(encodeURIComponent).join('/'); }
// test_videos/ 裡的原始影片 (預覽、標註用)
function videoUrl(name) { return 'api/videos/file/' + encodeURIComponent(name); }
// 參數值顯示成文字 (沒有值 = –, 布林值跟 Python 一樣寫 True / False)
function paramText(v) {
  if (v === undefined || v === null) return '–';
  if (typeof v === 'boolean') return v ? 'True' : 'False';
  return String(v);
}
// 實驗還在排隊或執行中 (要輪詢進度)
function isActive(exp) { return exp.status === 'queued' || exp.status === 'running'; }

// ---------- 呼叫 API ----------
// 回傳 JSON (204 回傳 null); 失敗丟 Error (message = 後端的 error 訊息)
async function api(path, {method = 'GET', json, form} = {}) {
  const opts = {method, credentials: 'same-origin', headers: {Accept: 'application/json'}};
  if (json !== undefined) {
    opts.body = JSON.stringify(json);
    opts.headers['Content-Type'] = 'application/json';
  } else if (form) {
    opts.body = form;
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch (err) {
    console.error(`${method} ${path} 連不到伺服器`, err);
    throw new Error('連不到伺服器');
  }
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) {
    const err = new Error((data && data.error) || `伺服器錯誤 (HTTP ${res.status})`);
    err.status = res.status;
    console.error(`${method} ${path} → HTTP ${res.status}`, data ?? err.message);
    throw err;
  }
  return data;
}

// ---------- 提示訊息 (取代舊版的 flash) ----------
function notify(message, kind = 'ok') {
  let box = $('toasts');
  if (!box) { box = document.createElement('div'); box.id = 'toasts'; document.body.appendChild(box); }
  const div = document.createElement('div');
  div.className = 'flash ' + (kind === 'error' ? 'error' : 'ok');
  div.textContent = message;
  box.appendChild(div);
  setTimeout(() => div.remove(), kind === 'error' ? 8000 : 4000);
}
// 換頁之後才顯示 (例如建立實驗後跳到實驗紀錄)
function notifyNext(message, kind = 'ok') {
  try { sessionStorage.setItem('notifyNext', JSON.stringify([message, kind])); } catch (err) { notify(message, kind); }
}

// ---------- 版面 ----------
function toggleSidebar() {
  const collapsed = document.documentElement.classList.toggle('sidebar-collapsed');
  try { localStorage.setItem('sidebarCollapsed', collapsed ? '1' : '0'); } catch (err) { /* 存不到就算了 */ }
}
function buildLayout() {
  const main = document.querySelector('main');
  const page = document.body.dataset.page;
  const header = document.createElement('header');
  header.className = 'topbar';
  setHtml(header, html`
    <button type="button" class="sidebar-toggle" title="顯示 / 隱藏側邊欄 (Esc)" aria-label="顯示 / 隱藏側邊欄">☰</button>
    <a class="brand" href="index.html">違規偵測實驗平台</a>`);
  const layout = document.createElement('div');
  layout.className = 'layout';
  const aside = document.createElement('aside');
  aside.className = 'sidebar';
  setHtml(aside, html`<nav>${NAV.map(([href, text]) =>
    html`<a href="${href}" class="${href === page ? 'active' : ''}">${text}</a>`)}</nav>`);
  main.replaceWith(layout);
  layout.append(aside, main);
  document.body.prepend(header);
  header.querySelector('.sidebar-toggle').addEventListener('click', toggleSidebar);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !e.defaultPrevented) toggleSidebar();
  });
}
// 影片預覽: 滑鼠停在影片上 1 秒自動播放 (靜音), 移開就停止並回到開頭
function bindHoverPreview(root = document) {
  root.querySelectorAll('video.hover-preview:not([data-hover])').forEach(v => {
    v.dataset.hover = '1';
    let timer;
    v.addEventListener('mouseenter', () => { timer = setTimeout(() => v.play().catch(() => {}), 1000); });
    v.addEventListener('mouseleave', () => { clearTimeout(timer); v.pause(); v.currentTime = 0.1; });
  });
}

// ---------- 啟動每一頁: 建版面 → 載入共用常數 → 執行 init({meta}) ----------
let metaCache = null;
function loadMeta() { return metaCache || (metaCache = api('api/meta')); }

function start(init) {
  document.addEventListener('DOMContentLoaded', async () => {
    buildLayout();
    try {
      const saved = sessionStorage.getItem('notifyNext');
      if (saved) { sessionStorage.removeItem('notifyNext'); notify(...JSON.parse(saved)); }
    } catch (err) { /* 沒差 */ }
    try {
      await init({meta: await loadMeta()});
    } catch (err) {
      console.error(err);
      notify('載入失敗: ' + err.message, 'error');
    }
  });
}
