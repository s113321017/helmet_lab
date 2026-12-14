// 影片與真值頁: 上傳影片、填每種違規的實際數量 (算 recall), 暫停影片框出違規存成標註畫面
let TYPES = {};

// ---------- 影片列表 + 真值 ----------
async function loadVideos() {
  const videos = await api('api/videos');
  const body = $('video-body');
  if (!videos.length) {
    setHtml(body, html`<tr><td colspan="${8 + Object.keys(TYPES).length}" class="muted">test_videos/ 裡沒有影片</td></tr>`);
    return;
  }
  setHtml(body, videos.map(v => html`
    <tr data-video="${v.name}">
      <td><video class="hover-preview gt-open" muted playsinline preload="metadata" data-video="${v.name}" data-fps="${v.fps}"
                 src="${videoUrl(v.name)}#t=0.1" style="cursor:pointer"></video></td>
      <td>${v.name}</td><td>${v.size}</td><td class="num">${v.fps}</td>
      <td class="num">${fmt(v.duration)}</td><td class="num">${v.frames}</td>
      ${Object.keys(TYPES).map(vt => html`<td><input type="number" min="0" data-vt="${vt}" value="${v.gt[vt] ?? ''}" style="width:80px"></td>`)}
      <td><button type="button" class="gt-save">儲存</button></td>
      <td><button type="button" class="gt-open" data-video="${v.name}" data-fps="${v.fps}">
        標註畫面 (<span class="gt-n">${v.imgs}</span>)</button></td>
    </tr>`));
  bindHoverPreview(body);
}

async function saveGt(row) {
  const counts = {};
  row.querySelectorAll('input[data-vt]').forEach(i => {
    const n = i.value.trim();
    counts[i.dataset.vt] = /^\d+$/.test(n) ? parseInt(n, 10) : null;
  });
  try {
    notify((await api('api/videos/gt', {method: 'POST', json: {video: row.dataset.video, counts}})).message);
  } catch (err) { notify('儲存失敗: ' + err.message, 'error'); }
}

// ---------- 上傳: 切成每段 8 MB 依序送 (反向代理 IIS 單次請求上限約 28.6 MB), 進度條顯示已送出的量 ----------
const CHUNK = 8 * 1024 * 1024;
const RETRY = 3;   // 每段遇到網路錯誤最多試幾次
// 送一段; 用 XMLHttpRequest 才拿得到「這一段送出多少」來更新進度條
function sendChunk(form, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', 'api/videos/upload');
    xhr.responseType = 'json';
    xhr.upload.onprogress = e => onProgress(e.loaded);
    xhr.onload = () => {
      const data = xhr.response || {};
      if (xhr.status >= 200 && xhr.status < 300) return resolve(data);
      reject(Object.assign(new Error(data.error || `伺服器錯誤 (HTTP ${xhr.status})`), {status: xhr.status}));
    };
    xhr.onerror = () => reject(Object.assign(new Error('連不到伺服器'), {network: true}));
    xhr.send(form);
  });
}
function uploadId() {   // 32 個 16 進位字 (crypto.randomUUID 在 http 的區網 IP 不能用, 改用 getRandomValues)
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
}
function showProgress(done, total) {
  const p = total ? Math.min(1, done / total) : 1, mb = n => (n / 1024 / 1024).toFixed(1);
  $('upload-bar').style.width = (p * 100).toFixed(1) + '%';
  $('upload-text').textContent = `${Math.floor(p * 100)}%  (${mb(done)} / ${mb(total)} MB)`;
}
// 送影片的一段 (從 offset 開始的 blob); 網路中斷時等一下再重送, 最多試 RETRY 次; 伺服器回錯誤就直接丟出
async function sendChunkWithRetry(name, id, blob, offset, last, total) {
  for (let attempt = 1; ; attempt++) {
    const form = new FormData();
    form.append('file', blob, name);
    form.append('name', name);
    form.append('upload_id', id);
    form.append('offset', offset);
    form.append('last', last);
    try {
      return await sendChunk(form, sent => showProgress(offset + Math.min(sent, blob.size), total));
    } catch (err) {
      if (!err.network || attempt >= RETRY) throw err;
      $('upload-text').textContent += `  網路中斷,重試第 ${attempt} 次…`;
      await new Promise(r => setTimeout(r, 2000 * attempt));
    }
  }
}
async function upload(e) {
  e.preventDefault();
  const file = e.target.elements.file.files[0];
  if (!file) return;
  const btn = $('upload-btn'), id = uploadId(), total = file.size;
  btn.disabled = true;
  $('upload-progress').hidden = false;
  showProgress(0, total);
  try {
    let offset = 0, res;
    do {
      const blob = file.slice(offset, offset + CHUNK), last = offset + blob.size >= total;
      res = await sendChunkWithRetry(file.name, id, blob, offset, last, total);
      offset += blob.size;
      showProgress(offset, total);
    } while (offset < total);
    notify(res.message);
    e.target.reset();
    await loadVideos();
  } catch (err) {
    console.error('上傳失敗', file.name, err);
    notify(err.status === 413 ? '檔案太大,伺服器 (或反向代理) 拒絕上傳' : '上傳失敗: ' + err.message, 'error');
  } finally {
    btn.disabled = false;
    setTimeout(() => { $('upload-progress').hidden = true; }, 1500);
  }
}

// ---------- 標註違規畫面 ----------
const panel = $('gt-panel');
const video = $('gt-video');
const canvas = $('gt-canvas');
const ctx = canvas.getContext('2d');
const seek = $('gt-seek');
const msgEl = $('gt-msg');
let current = null, fps = 30, box = null, drag = null, gtImgs = [];   // box: 原始影片像素座標 [x1, y1, x2, y2]

function showGtMsg(text, ok) { msgEl.textContent = text; msgEl.style.color = ok ? 'var(--ok)' : 'var(--bad)'; }
const scale = () => video.videoWidth / canvas.width;              // 畫面座標 → 原始影片座標
const frameTime = frameIdx => (frameIdx - 0.5) / fps;             // frame_idx 從 1 開始, 取那一幀的中間時間

function openGt(name, videoFps) {
  current = name;
  fps = videoFps || 30;
  box = null;
  video.src = videoUrl(name);
  $('gt-video-name').textContent = name;
  panel.hidden = false;
  showGtMsg('');
  loadList();
  panel.scrollIntoView({behavior: 'smooth'});
}

function resizeCanvas() {
  canvas.width = video.clientWidth;
  canvas.height = video.clientHeight;
  draw();
}
video.addEventListener('loadedmetadata', () => { seek.max = video.duration; resizeCanvas(); });
window.addEventListener('resize', resizeCanvas);

function strokeBox(b, color, dashed) {
  const s = scale();
  ctx.setLineDash(dashed ? [6, 4] : []);
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.strokeRect(b[0] / s, b[1] / s, (b[2] - b[0]) / s, (b[3] - b[1]) / s);
}
function draw() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!video.videoWidth) return;
  // 這一幀已經標註過的框 (綠色虛線)
  gtImgs.filter(i => Math.abs(frameTime(i.frame_idx) - video.currentTime) < 0.6 / fps)
       .forEach(i => strokeBox(i.bbox, '#22c55e', true));
  if (box) strokeBox(box, '#ef4444', false);
}
video.addEventListener('timeupdate', () => {
  $('gt-time').textContent = video.currentTime.toFixed(2) + ' 秒';
  seek.value = video.currentTime;
  draw();
});
video.addEventListener('seeked', draw);
video.addEventListener('play', () => { box = null; draw(); });
seek.addEventListener('input', () => { video.pause(); video.currentTime = parseFloat(seek.value); });

function togglePlay() { video.paused ? video.play() : video.pause(); }

// 點一下 = 播放 / 暫停; 暫停時拖曳 = 框出違規
canvas.addEventListener('pointerdown', e => {
  drag = {x: e.offsetX, y: e.offsetY, moved: false};
  canvas.setPointerCapture(e.pointerId);
});
canvas.addEventListener('pointermove', e => {
  if (!drag || !video.paused) return;
  if (Math.abs(e.offsetX - drag.x) + Math.abs(e.offsetY - drag.y) > 5) drag.moved = true;
  if (drag.moved) {
    const s = scale();
    box = [Math.min(drag.x, e.offsetX) * s, Math.min(drag.y, e.offsetY) * s,
           Math.max(drag.x, e.offsetX) * s, Math.max(drag.y, e.offsetY) * s];
    draw();
  }
});
canvas.addEventListener('pointerup', () => {
  if (drag && !drag.moved) togglePlay();
  drag = null;
});

document.addEventListener('keydown', e => {
  if (panel.hidden || ['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
  if (e.code === 'Space') { e.preventDefault(); togglePlay(); }
  else if (e.code === 'ArrowLeft' || e.code === 'ArrowRight') {
    e.preventDefault();
    video.pause();
    video.currentTime = Math.max(0, video.currentTime + (e.code === 'ArrowRight' ? 1 : -1) / fps);
  }
});

$('gt-clear').addEventListener('click', () => { box = null; draw(); });
$('gt-capture').addEventListener('click', async () => {
  video.pause();
  if (!box) { showGtMsg('先在畫面上拖曳框出違規的人或車'); return; }
  const type = $('gt-type').value;
  try {
    const data = await api('api/gt-imgs', {method: 'POST',
      json: {video: current, time: video.currentTime, bbox: box, gt_ans: type}});
    box = null;
    showGtMsg(`已儲存: ${TYPES[type]} @ ${data.time_sec} 秒`, true);
    loadList();
  } catch (err) { showGtMsg('儲存失敗: ' + err.message); }
});

async function loadList() {
  const name = current;
  try {
    const data = await api('api/img/video/' + encodeURIComponent(name));
    if (name !== current) return;   // 載入期間換了影片
    gtImgs = data;
  } catch (err) {
    if (name === current) showGtMsg('載入已標註畫面失敗, 請重新整理');
    return;
  }
  $('gt-count').textContent = gtImgs.length;
  document.querySelectorAll('button.gt-open').forEach(b => {
    if (b.dataset.video === name) b.querySelector('.gt-n').textContent = gtImgs.length;
  });
  const list = $('gt-list');
  list.replaceChildren();
  for (const i of gtImgs) {
    const div = document.createElement('div');
    div.className = 'gt-item';
    setHtml(div, html`<img loading="lazy" src="api/gt-imgs/${i.iid}/image">
      <div><b>${TYPES[i.gt_ans] || i.gt_ans}</b><div class="small muted">${i.time_sec} 秒 · 第 ${i.frame_idx} 幀</div>
        <div class="btn-row" style="margin-top:6px"><button type="button" class="small">跳到</button>
          <button type="button" class="small danger">刪除</button></div></div>`);
    const [goBtn, delBtn] = div.querySelectorAll('button');
    goBtn.onclick = () => { video.pause(); box = null; video.currentTime = frameTime(i.frame_idx); };
    delBtn.onclick = async () => {
      if (!confirm('刪除這張標註畫面? (實驗的比對結果也會一起刪除)')) return;
      try {
        await api('api/delete/gt-imgs', {method: 'POST', json: {ids: [i.iid]}});
      } catch (err) { showGtMsg('刪除失敗: ' + err.message); return; }
      loadList();
    };
    list.appendChild(div);
  }
  draw();
}

start(async ({meta}) => {
  TYPES = meta.violation_types;
  Object.entries(TYPES).forEach(([vt, name]) => $('gt-type').add(new Option(name, vt)));
  setHtml($('video-head'), html`<th>預覽</th><th>影片</th><th>解析度</th><th class="num">FPS</th><th class="num">長度(秒)</th><th class="num">總幀數</th>
    ${Object.values(TYPES).map(name => html`<th>實際${name}</th>`)}<th></th><th>標註畫面</th>`);
  $('upload-form').addEventListener('submit', upload);
  $('video-body').addEventListener('click', e => {
    const open = e.target.closest('.gt-open');
    if (open) return openGt(open.dataset.video, parseFloat(open.dataset.fps));
    if (e.target.classList.contains('gt-save')) saveGt(e.target.closest('tr'));
  });
  await loadVideos();
});
