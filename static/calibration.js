// 相機標定頁 (templates/calibration.html) 的互動: 拉線標定、拖曳調整、格線預覽、測試距離、標定紀錄
// OPEN_NAME 由樣板帶入 (要用到伺服器的值, 留在 calibration.html)
const CORNER_NAMES = ['近左', '近右', '遠左', '遠右'];
const LINES = [[0, 2], [1, 3]];   // 左線、右線 (角的索引: 近端→遠端); 拖線中間的方塊 = 整條線平移
const cv = document.getElementById('cv'), ctx = cv.getContext('2d');
const img = new Image();
let source = '', mode = 'empty';          // empty -> calib -> test
let rows = [];                            // [{label, x, y, px, py}]
let rectMode = true;                      // 拉線模式: rows 固定 4 個角 (順序同 CORNER_NAMES), 真實座標由間距和長度產生
let drawing = null;                       // 按住拖拉畫線中: {a, b} = 起點、目前位置
let drag = null, selected = null, suppressClick = false;
let hover = null;                         // 滑鼠在畫布上的位置, 標定和測距時在這裡畫十字參考線
let calib = null;                         // 存好的標定紀錄 (含 matrix)
let testPts = [];
let dashEnds = [];                        // 第一條線貼齊時找到的虛線端點 (畫在圖上): {p: [x, y], used: 有沒有被吸住}
let imageUrl = null, snapSeq = 0;         // 貼齊用的參考圖 (第一次貼齊時才產生); snapSeq 擋掉過期的回應
const SNAP_RADIUS = 40;                   // 端點吸附範圍 (螢幕上的 px)

function $(id) { return document.getElementById(id); }
function clamp(v, lo, hi) { return Math.min(hi, Math.max(lo, v)); }
function setMode(m) {
  mode = m;
  $('calib-panel').hidden = m === 'test';
  $('test-panel').hidden = m !== 'test';
  $('mode-badge').textContent = {empty: '1. 選參考圖', calib: '2. 貼齊標線', test: '3. 測試距離'}[m];
  cv.style.cursor = '';
  updateHint(); draw();
}
function updateHint() {
  $('cv-hint').textContent = mode === 'test' ? '點兩個點測距離,再點會重新開始'
    : mode !== 'calib' ? ''
    : !rectMode ? '自由點選:依序點選標定點,已經點的點可以直接拖動;點錯可按「復原上一點」'
    : placed() ? '拖端點或線中間的方塊微調 (不會再自動吸附);點選端點會出現放大鏡,點畫面空白處取消選取'
    : rows[0] && rows[0].px != null ? '第二條線:沿著另一條平行的標線 (例如白線) 按住拖拉,長短不拘'
    : '第一條線:沿著有長度依據的標線 (例如黃色虛線) 按住拖拉,起點和終點拉到虛線段的頭或尾附近';
}

// ---------- 參考圖 ----------
function loadImage(src, label) {
  return new Promise((resolve, reject) => {
    img.onload = () => {
      cv.width = img.naturalWidth; cv.height = img.naturalHeight;
      cv.hidden = false; $('cv-empty').hidden = true;
      source = label; imageUrl = null; resolve();
    };
    img.onerror = () => reject(new Error('圖片載入失敗'));
    img.src = src;
  });
}
$('btn-frame').onclick = async () => {// 從測試影片截圖
  const v = $('src-video').value, t = parseFloat($('src-t').value) || 0;
  if (!v) return alert('test_videos/ 裡沒有影片');
  try {
    await loadImage(`/calibration/frame?video=${encodeURIComponent(v)}&t=${t}&_=${Date.now()}`, `${v} @ ${t}s`);
    startCalib();
  } catch (e) { alert('截取失敗,秒數可能超過影片長度'); }
};
$('src-file').onchange = e => {//從電腦上傳圖片
  const f = e.target.files[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = async () => { await loadImage(reader.result, f.name); startCalib(); };
  reader.readAsDataURL(f);
};

// ---------- 標定線 ----------
function rectSize() { return [parseFloat($('rect-w').value), parseFloat($('rect-l').value)]; }
// 角 i 的真實座標: 左線 X = 0、右線 X = 間距; 近端 Y = 0、遠端 Y = 長度
function worldOf(i, w, l) { return [(i % 2) * w, (i >> 1) * l]; }
function syncWorld() {// 依照間距、長度，重算4個角的真實座標
  if (!rectMode) return;
  const [w, l] = rectSize(), ok = w > 0 && l > 0;
  rows.forEach((r, i) => { const [x, y] = worldOf(i, w, l); r.x = ok ? x : null; r.y = ok ? y : null; r.label = CORNER_NAMES[i]; });
  renderRows(); draw();
}
function placed() { return rows.length > 0 && rows.every(r => r.px != null); }
function setCorner(i, p) { rows[i].px = clamp(p[0], 0, cv.width); rows[i].py = clamp(p[1], 0, cv.height); }
// 直線 AB 上 y 座標 = y 的點 (AB 幾乎水平時回傳 null)
function atHeight(A, B, y) {
  const dy = B[1] - A[1];
  if (Math.abs(dy) < 1e-6) return null;
  const t = (y - A[1]) / dy;
  return [A[0] + (B[0] - A[0]) * t, y];
}
// 拉完一條線: 第一條線的兩端 = 角 0 (近)、2 (遠); 第二條線只取方向, 兩端放在跟第一條線兩端同高度的位置,
// 再依左右決定誰是左線 (X = 0)
function finishLine(a, b) {
  const [near, far] = a[1] >= b[1] ? [a, b] : [b, a];   // 畫面下方 = 近端
  if (rows[0].px == null) { setCorner(0, near); setCorner(2, far); return true; }
  const p0 = [rows[0].px, rows[0].py], p2 = [rows[2].px, rows[2].py];
  const q0 = atHeight(near, far, p0[1]), q2 = atHeight(near, far, p2[1]);
  if (!q0 || !q2) return false;
  if (q0[0] < p0[0]) {   // 第二條線在左邊
    setCorner(1, p0); setCorner(3, p2); setCorner(0, q0); setCorner(2, q2);
  } else {
    setCorner(1, q0); setCorner(3, q2);
  }
  return true;
}

// ---------- 貼齊標線 (演算法在後端 core/calib_snap.py) ----------
// 回傳後端結果 ({ok, a, b, ends, message}); 沒開貼齊、連不到伺服器或這段時間又拉了別的線回傳 null
async function requestSnap(a, b, dashed) {
  if (!$('snap-on').checked) { $('snap-msg').textContent = ''; return null; }
  const seq = ++snapSeq;
  $('snap-msg').textContent = '貼齊中…';
  imageUrl = imageUrl || imageDataUrl();
  let data;
  try {
    const res = await fetch('/api/calibration/snap', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                     body: JSON.stringify({image: imageUrl, a, b, dashed})});
    data = await res.json();
    if (!res.ok) data = {ok: false, message: data.error || '貼齊失敗'};
  } catch (e) { data = {ok: false, message: '貼齊失敗,連不到伺服器'}; }
  if (seq !== snapSeq) return null;
  $('snap-msg').textContent = data.message || '';
  return data;
}
// 第一條線貼齊: 線對準標線中心, 兩端各自吸到附近 (螢幕上 SNAP_RADIUS px 內) 最近的虛線端點,
// 附近沒有端點的那一頭留在手拉的位置 (投影到中心線上); 回傳 [a, b]
async function snapFirstLine(a, b) {
  const r = await requestSnap(a, b, true);
  dashEnds = [];
  if (!r || !r.ok) return [a, b];
  const ends = r.ends || [], radius = SNAP_RADIUS * screenPx();
  dashEnds = ends.map(p => ({p, used: false}));
  const nearest = q => {
    let best = null, bd = radius;
    dashEnds.forEach(d => { const dd = Math.hypot(d.p[0] - q[0], d.p[1] - q[1]); if (dd < bd) { best = d; bd = dd; } });
    return best;
  };
  const out = [r.a, r.b].map(q => { const d = nearest(q); if (d) d.used = true; return d ? d.p : q; });
  const missed = [r.a, r.b].filter((q, i) => out[i] === q).length;
  if (missed) $('snap-msg').textContent += missed === 2 ? ';兩端附近都沒有虛線端點,保留手拉的位置'
                                                         : ';有一端附近沒有虛線端點,保留手拉的位置';
  else $('snap-msg').textContent += ';兩端都吸到虛線端點';
  return out;
}
function enterRect() {
  // 從自由點選回來: 前 4 個點都點過就沿用當矩形的角, 否則重新畫
  const done = rows.filter(r => r.px != null);
  rows = Array.from({length: 4}, (_, i) => ({label: '', x: null, y: null,
    px: done.length >= 4 ? done[i].px : null, py: done.length >= 4 ? done[i].py : null}));
  rectMode = true; selected = null;
  $('rect-fields').hidden = false; $('free-note').hidden = true;
  syncWorld(); updateHint();
}
function enterFree(render) {
  rectMode = false; selected = null;
  $('rect-fields').hidden = true; $('free-note').hidden = false; $('adv').open = true;
  if (render) renderRows();
  updateHint(); draw();
}
$('rect-w').oninput = $('rect-l').oninput = syncWorld;
$('btn-redraw').onclick = () => clearPoints();
$('btn-rect-mode').onclick = enterRect;

// ---------- 標定 ----------
function startCalib() {
  calib = null; testPts = []; selected = null; $('calib-name').value = '';   // 檔名不能重複, 每次標定重填
  rows = Array.from({length: 4}, () => ({label: '', x: null, y: null, px: null, py: null}));
  if (rectMode) syncWorld(); else renderRows();
  setMode('calib');
}
function renderRows() {
  const body = $('pts-body');
  body.replaceChildren();
  rows.forEach((r, i) => {
    const tr = body.insertRow();
    tr.insertCell().textContent = i + 1;
    const name = document.createElement('input'); name.type = 'text'; name.value = r.label;
    name.oninput = () => r.label = name.value; tr.insertCell().appendChild(name);
    tr.insertCell().textContent = r.px == null ? '–' : `${Math.round(r.px)}, ${Math.round(r.py)}`;
    ['x', 'y'].forEach(k => {
      const inp = document.createElement('input'); inp.type = 'number'; inp.step = '0.01';
      inp.value = r[k] ?? '';
      inp.oninput = () => { r[k] = inp.value === '' ? null : parseFloat(inp.value); if (rectMode) enterFree(false); };
      tr.insertCell().appendChild(inp);
    });
  });
}
function clearPoints() {
  rows.forEach(r => r.px = r.py = null); selected = null; dashEnds = []; $('snap-msg').textContent = '';
  renderRows(); updateHint(); draw();
}
$('btn-add-row').onclick = () => {
  if (rectMode) enterFree(false);
  rows.push({label: '', x: null, y: null, px: null, py: null}); renderRows();
};
$('btn-undo').onclick = () => {
  if (rectMode) return clearPoints();   // 矩形的 4 個角是一組, 復原 = 拿掉整個矩形
  const last = rows.map(r => r.px != null).lastIndexOf(true);
  if (last >= 0) { rows[last].px = rows[last].py = null; if (selected === last) selected = null; renderRows(); draw(); }
};
$('btn-clear').onclick = clearPoints;

$('btn-compute').onclick = async () => {
  const done = rows.filter(r => r.px != null);
  const err = $('calib-error'); err.hidden = true;
  const fail = msg => { err.textContent = msg; err.hidden = false; };
  const [w, l] = rectSize();
  if (rectMode && !(w > 0 && l > 0)) return fail('請輸入兩線間距和第一條線長度 (公尺)');
  if (rectMode && !placed()) return fail('先沿著兩條平行的標線各拉一條線');
  if (done.length < 4) return fail('至少要在圖上點 4 個點');
  if (done.some(r => r.x == null || r.y == null || isNaN(r.x) || isNaN(r.y))) return fail('有點過的列沒有填真實座標 X / Y');
  const body = {
    image_points: done.map(r => [r.px, r.py]), world_points: done.map(r => [r.x, r.y]),
    labels: done.map(r => r.label), source, name: $('calib-name').value, note: $('calib-note').value,
    image: imageDataUrl(), image_size: [cv.width, cv.height],
    rect: rectMode ? {w, l} : null,
  };
  try {
    const res = await fetch('/api/calibration', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    const data = await res.json();
    if (!res.ok) return fail(data.error || '計算失敗');
    calib = data; startTest();
    refreshRecords();
  } catch (e) { fail('連不到伺服器'); }
};
// 存原圖 (不含畫上去的點)
function imageDataUrl() {
  const c = document.createElement('canvas'); c.width = img.naturalWidth; c.height = img.naturalHeight;
  c.getContext('2d').drawImage(img, 0, 0);
  return c.toDataURL('image/jpeg', 0.92);
}

// ---------- Homography ----------
function applyH(H, x, y) {
  const w = H[2][0] * x + H[2][1] * y + H[2][2];
  return [(H[0][0] * x + H[0][1] * y + H[0][2]) / w, (H[1][0] * x + H[1][1] * y + H[1][2]) / w];
}
// 4 組對應點解 homography (src → dst), 解不出來 (點共線之類) 回傳 null; 只用來畫格線預覽, 存檔時由後端 cv2 算
function solveH(src, dst) {
  const A = [], b = [];
  src.forEach(([x, y], i) => {
    const [u, v] = dst[i];
    A.push([x, y, 1, 0, 0, 0, -u * x, -u * y]); b.push(u);
    A.push([0, 0, 0, x, y, 1, -v * x, -v * y]); b.push(v);
  });
  for (let c = 0; c < 8; c++) {   // 高斯消去 (部分主元)
    let p = c;
    for (let r = c + 1; r < 8; r++) if (Math.abs(A[r][c]) > Math.abs(A[p][c])) p = r;
    if (Math.abs(A[p][c]) < 1e-12) return null;
    [A[c], A[p]] = [A[p], A[c]]; [b[c], b[p]] = [b[p], b[c]];
    for (let r = 0; r < 8; r++) {
      if (r === c) continue;
      const f = A[r][c] / A[c][c];
      for (let k = c; k < 8; k++) A[r][k] -= f * A[c][k];
      b[r] -= f * b[c];
    }
  }
  const h = b.map((v, i) => v / A[i][i]);
  return [[h[0], h[1], h[2]], [h[3], h[4], h[5]], [h[6], h[7], 1]];
}

// ---------- 測試 ----------
function startTest() {
  testPts = []; selected = null;
  const s = $('calib-summary');
  s.replaceChildren();
  const lines = [`已儲存: ${calib.name}`, `標定點 ${calib.image_points.length} 個,回推誤差 RMS ${calib.rms_m.toFixed(3)} m`];
  if (calib.rect) lines.push(`矩形: ${calib.rect.w} × ${calib.rect.l} m`);
  if (calib.source) lines.push(`來源: ${calib.source}`);
  lines.forEach(t => { const d = document.createElement('div'); d.textContent = t; s.appendChild(d); });
  renderTests(); updateTest(); setMode('test');
}
function updateTest() {
  const fmtP = p => { if (!p) return '–'; const w = applyH(calib.matrix, p[0], p[1]);
    return `(${Math.round(p[0])}, ${Math.round(p[1])}) → (${w[0].toFixed(2)}, ${w[1].toFixed(2)}) m`; };
  $('t-p1').textContent = fmtP(testPts[0]); $('t-p2').textContent = fmtP(testPts[1]);
  $('t-dist').textContent = testPts.length === 2 ? testDistance().toFixed(2) + ' m' : '–';
  $('btn-save-test').disabled = testPts.length !== 2;
}
function testDistance() {
  const a = applyH(calib.matrix, ...testPts[0]), b = applyH(calib.matrix, ...testPts[1]);
  return Math.hypot(a[0] - b[0], a[1] - b[1]);
}
function renderTests() {
  const body = $('tests-body');
  body.replaceChildren();
  (calib.tests || []).slice().reverse().forEach(t => {
    const tr = body.insertRow();
    [t.created_at, t.distance_m.toFixed(2), t.actual_m == null ? '–' : t.actual_m.toFixed(2),
     t.error_m == null ? '–' : `${t.error_m >= 0 ? '+' : ''}${t.error_m.toFixed(2)} m (${t.error_pct.toFixed(1)}%)`, t.note]
      .forEach((v, i) => { const c = tr.insertCell(); c.textContent = v; if (i && i < 4) c.className = 'num'; });
  });
  if (!body.rows.length) { const c = body.insertRow().insertCell(); c.colSpan = 5; c.className = 'muted'; c.textContent = '還沒有測試'; }
}
$('btn-save-test').onclick = async () => {
  const body = {p1: testPts[0], p2: testPts[1], distance_m: testDistance(), actual_m: $('t-actual').value, note: $('t-note').value};
  let data;
  try {
    const res = await fetch(`/api/calibration/${encodeURIComponent(calib.name)}/tests`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    data = await res.json().catch(() => ({}));
    if (!res.ok) return alert(data.error || '儲存失敗');
  } catch (e) { return alert('儲存失敗, 連不到伺服器'); }
  calib.tests = data.tests; renderTests();
  testPts = []; $('t-actual').value = ''; $('t-note').value = ''; updateTest(); draw();
  refreshRecords();
};
$('btn-reset-test').onclick = () => { testPts = []; updateTest(); draw(); };
$('btn-new-calib').onclick = () => {
  const keep = calib;
  // 重新標定時沿用上一次的點位當起點, 存檔會是新檔
  if (keep && keep.rect && keep.image_points && keep.image_points.length === 4) {
    $('rect-w').value = keep.rect.w; $('rect-l').value = keep.rect.l;
    if (!rectMode) enterRect();
    startCalib();
    dashEnds = [];
    keep.image_points.forEach((p, i) => { rows[i].px = p[0]; rows[i].py = p[1]; });
    renderRows(); updateHint(); draw();
    return;
  }
  if (keep && keep.image_points) enterFree(false);
  startCalib();
  if (keep && keep.image_points) {
    rows = keep.image_points.map((p, i) => ({label: (keep.point_labels || [])[i] || '', x: keep.world_points[i][0],
                                             y: keep.world_points[i][1], px: p[0], py: p[1]}));
    renderRows(); draw();
  }
};

// ---------- 畫布操作 ----------
function canvasPoint(e) {
  const r = cv.getBoundingClientRect();
  return [clamp((e.clientX - r.left) * cv.width / r.width, 0, cv.width), clamp((e.clientY - r.top) * cv.height / r.height, 0, cv.height)];
}
function screenPx() { return cv.width / cv.getBoundingClientRect().width; }   // 螢幕上 1 px = 畫布幾 px
function handles() {   // 可以拖的點: 每個角 + (拉線模式) 每條線的中點
  const hs = [];
  rows.forEach((r, i) => { if (r.px != null) hs.push({x: r.px, y: r.py, idx: [i]}); });
  if (rectMode && placed()) LINES.forEach(([a, b]) =>
    hs.push({x: (rows[a].px + rows[b].px) / 2, y: (rows[a].py + rows[b].py) / 2, idx: [a, b]}));
  return hs;
}
function hitHandle(x, y) {
  let best = null, bd = 14 * screenPx();   // 螢幕上 14 px 內算點到
  handles().forEach(h => { const d = Math.hypot(h.x - x, h.y - y); if (d < bd) { best = h; bd = d; } });
  return best;
}
cv.addEventListener('pointerdown', e => {
  suppressClick = false;
  if (mode !== 'calib') return;
  const [x, y] = canvasPoint(e), h = hitHandle(x, y);
  if (h) {
    drag = {idx: h.idx, last: [x, y]};
    selected = h.idx.length === 1 ? h.idx[0] : null;
  } else if (rectMode && !placed()) {
    drawing = {a: [x, y], b: [x, y]};
  } else {
    return;
  }
  e.preventDefault();
  suppressClick = true;   // 拖完放開時的 click 不要再新增點
  cv.setPointerCapture(e.pointerId); draw();
});
cv.addEventListener('pointermove', e => {
  const [x, y] = canvasPoint(e);
  hover = [x, y];
  if (drawing) {
    drawing.b = [x, y]; draw();
  } else if (drag) {
    const dx = x - drag.last[0], dy = y - drag.last[1];
    drag.last = [x, y];
    drag.idx.forEach(i => { rows[i].px = clamp(rows[i].px + dx, 0, cv.width); rows[i].py = clamp(rows[i].py + dy, 0, cv.height); });
    draw();
  } else if (mode === 'calib') {
    cv.style.cursor = hitHandle(x, y) ? 'move' : 'crosshair';
    draw();
  } else if (mode === 'test') {
    draw();
  }
});
cv.addEventListener('pointerleave', () => { hover = null; if (!drag) draw(); });
async function endPointer() {
  if (drawing) {
    let {a, b} = drawing;
    drawing = null;
    // 拖太短 (或只是點一下) 不算
    if (Math.hypot(a[0] - b[0], a[1] - b[1]) < 10 * screenPx()) { draw(); return; }
    if (rows[0].px == null) {
      [a, b] = await snapFirstLine(a, b);
    } else {
      const r = await requestSnap(a, b, false);   // 第二條線只用方向, 貼齊後再放到同高度
      if (r && r.ok) [a, b] = [r.a, r.b];
    }
    if (!finishLine(a, b)) alert('第二條線要沿著道路方向拉 (不能是水平線)');   // 幾乎水平對不到第一條線的高度
    renderRows(); updateHint(); draw();
  } else if (drag) {
    drag = null; renderRows(); draw();   // 拖曳微調照放的位置, 不再自動吸附
  }
}
cv.addEventListener('pointerup', endPointer);
cv.addEventListener('pointercancel', endPointer);
cv.addEventListener('click', e => {
  if (suppressClick) { suppressClick = false; return; }
  const [x, y] = canvasPoint(e);
  if (mode === 'calib') {
    if (rectMode) { selected = null; draw(); return; }
    let row = rows.find(r => r.px == null);
    if (!row) { row = {label: '', x: null, y: null}; rows.push(row); }
    row.px = x; row.py = y; selected = null; renderRows();
  } else if (mode === 'test') {
    if (testPts.length === 2) testPts = [];
    testPts.push([x, y]); updateTest();
  }
  draw();
});

// ---------- 畫布 ----------
function marker(x, y, color, text) {
  const s = Math.max(1, cv.width / 900);
  ctx.beginPath(); ctx.arc(x, y, 6 * s, 0, Math.PI * 2);
  ctx.fillStyle = color; ctx.fill(); ctx.lineWidth = 2 * s; ctx.strokeStyle = '#fff'; ctx.stroke();
  ctx.font = `bold ${16 * s}px sans-serif`; ctx.lineWidth = 4 * s; ctx.strokeStyle = '#000';
  ctx.strokeText(text, x + 10 * s, y - 8 * s); ctx.fillStyle = '#fff'; ctx.fillText(text, x + 10 * s, y - 8 * s);
}
function line(a, b, color, width, dash) {
  ctx.beginPath(); ctx.moveTo(...a); ctx.lineTo(...b);
  ctx.strokeStyle = color; ctx.lineWidth = width; ctx.setLineDash(dash || []); ctx.stroke(); ctx.setLineDash([]);
}
function intersect(A, B, C, D) {   // 直線 AB 和 CD 的交點, 平行回傳 null
  const r = [B[0] - A[0], B[1] - A[1]], q = [D[0] - C[0], D[1] - C[1]], den = r[0] * q[1] - r[1] * q[0];
  if (Math.abs(den) < 1e-9) return null;
  const t = ((C[0] - A[0]) * q[1] - (C[1] - A[1]) * q[0]) / den;
  return [A[0] + r[0] * t, A[1] + r[1] * t];
}
function ticks(n) { const a = []; for (let v = 0; v < n - 1e-6; v++) a.push(v); a.push(n); return a; }
// 矩形模式: 每 1 m 的格線 + 沿路方向的兩條邊延伸到消失點, 貼得對的話格線會跟標線間距對上
function drawRect(s) {
  const P = rows.map(r => [r.px, r.py]);
  const [w, l] = rectSize();
  const H = w > 0 && l > 0 ? solveH(rows.map(r => [r.x, r.y]), P) : null;   // 路面公尺 → 畫面
  if (H) {
    ticks(w).forEach(x => line(applyH(H, x, 0), applyH(H, x, l), 'rgba(0,229,255,.5)', 1 * s));
    ticks(l).forEach(y => line(applyH(H, 0, y), applyH(H, w, y), 'rgba(0,229,255,.5)', 1 * s));
    // 沿路方向 (X 相同) 的兩條邊: 直線延長, 遇到兩線交點 (消失點) 就停
    const along = [0, w].map(x => rows.map((r, i) => i).filter(i => rows[i].x === x));
    if (along.every(p => p.length === 2)) {
      const [[a1, b1], [a2, b2]] = along.map(p => p.map(i => P[i]));
      const V = intersect(a1, b1, a2, b2);
      [[a1, b1], [a2, b2]].forEach(([A, B]) => {
        const dx = B[0] - A[0], dy = B[1] - A[1];
        let t0 = -50, t1 = 50;
        if (V) { const tv = Math.abs(dx) > Math.abs(dy) ? (V[0] - A[0]) / dx : (V[1] - A[1]) / dy; if (tv > 1) t1 = tv; else if (tv < 0) t0 = tv; }
        line([A[0] + dx * t0, A[1] + dy * t0], [A[0] + dx * t1, A[1] + dy * t1], 'rgba(255,212,0,.7)', 1.5 * s, [8 * s, 6 * s]);
      });
      if (V && V[0] > -cv.width && V[0] < 2 * cv.width && V[1] > -cv.height && V[1] < 2 * cv.height) {
        ctx.beginPath(); ctx.arc(V[0], V[1], 5 * s, 0, Math.PI * 2); ctx.strokeStyle = '#ffd400'; ctx.lineWidth = 2 * s; ctx.stroke();
      }
    }
  }
  line(P[0], P[1], 'rgba(255,255,255,.8)', 1.5 * s, [6 * s, 4 * s]);   // 近端、遠端的橫線
  line(P[2], P[3], 'rgba(255,255,255,.8)', 1.5 * s, [6 * s, 4 * s]);
  LINES.forEach(([a, b]) => line(P[a], P[b], '#e33', 3 * s));
  LINES.forEach(([a, b]) => {
    const m = [(P[a][0] + P[b][0]) / 2, (P[a][1] + P[b][1]) / 2], r = 5 * s;
    ctx.fillStyle = '#fff'; ctx.fillRect(m[0] - r, m[1] - r, 2 * r, 2 * r);
    ctx.strokeStyle = '#e33'; ctx.lineWidth = 2 * s; ctx.strokeRect(m[0] - r, m[1] - r, 2 * r, 2 * r);
  });
  const fmt = v => v == null ? '?' : +v.toFixed(2);
  rows.forEach((r, i) => marker(r.px, r.py, i === selected ? '#ffb000' : '#e33', `${i + 1} (${fmt(r.x)}, ${fmt(r.y)})`));
}
// 找到的虛線端點: 空心小圓 = 可以吸的位置, 實心黃點 = 第一條線吸住的端點
function drawDashes(s) {
  dashEnds.forEach(d => {
    ctx.beginPath(); ctx.arc(d.p[0], d.p[1], (d.used ? 5 : 4) * s, 0, Math.PI * 2);
    if (d.used) { ctx.fillStyle = '#ffd400'; ctx.fill(); }
    ctx.lineWidth = 2 * s; ctx.strokeStyle = d.used ? '#000' : '#ffd400'; ctx.stroke();
  });
}
// 放大鏡: 拖動或選中角點時, 在旁邊放大顯示原圖 (不含畫上去的線)
function drawLoupe(p, s) {
  const R = 70 * s, src = R / 4, gap = 30 * s;
  let cx = p.px - R - gap, cy = p.py - R - gap;
  if (cx - R < 0) cx = p.px + R + gap;
  if (cy - R < 0) cy = p.py + R + gap;
  ctx.save();
  ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.clip();
  ctx.fillStyle = '#000'; ctx.fillRect(cx - R, cy - R, 2 * R, 2 * R);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(img, p.px - src, p.py - src, 2 * src, 2 * src, cx - R, cy - R, 2 * R, 2 * R);
  line([cx - R, cy], [cx + R, cy], '#ffd400', 1 * s);
  line([cx, cy - R], [cx, cy + R], '#ffd400', 1 * s);
  ctx.restore();
  ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.lineWidth = 2 * s; ctx.strokeStyle = '#fff'; ctx.stroke();
}
function draw() {
  if (cv.hidden) return;
  ctx.drawImage(img, 0, 0);
  const s = Math.max(1, cv.width / 900);
  // 十字參考線 (貫穿整張圖, 標定和測距時常駐): 拖單一個端點時跟著那個點, 其他時候跟著滑鼠
  const g = drag && drag.idx.length === 1 ? [rows[drag.idx[0]].px, rows[drag.idx[0]].py] : hover;
  if (g && (mode === 'calib' || mode === 'test')) {
    line([g[0], 0], [g[0], cv.height], 'rgba(255,255,255,.85)', 1 * s);
    line([0, g[1]], [cv.width, g[1]], 'rgba(255,255,255,.85)', 1 * s);
  }
  if (mode === 'calib' && rectMode) drawDashes(s);
  if (mode === 'calib' && rectMode && placed()) {
    drawRect(s);
  } else if (mode === 'calib' && rectMode) {
    // 拉線中: 已經拉好的第一條線 + 正在拉的這條
    if (rows[0].px != null) {
      line([rows[0].px, rows[0].py], [rows[2].px, rows[2].py], '#e33', 3 * s);
      [0, 2].forEach(i => marker(rows[i].px, rows[i].py, i === selected ? '#ffb000' : '#e33', String(i + 1)));
    }
    if (drawing) line(drawing.a, drawing.b, '#ffd400', 3 * s);
  } else {
    const pts = mode === 'test' && calib ? calib.image_points.map((p, i) => ({px: p[0], py: p[1], n: i + 1}))
                                         : rows.map((r, i) => ({px: r.px, py: r.py, n: i + 1})).filter(p => p.px != null);
    pts.forEach(p => marker(p.px, p.py, mode === 'test' ? 'rgba(220,40,40,.55)' : p.n - 1 === selected ? '#ffb000' : '#e33', String(p.n)));
  }
  if (mode === 'test') {
    if (testPts.length === 2) {
      line(testPts[0], testPts[1], '#ffd400', 3 * s);
      const mx = (testPts[0][0] + testPts[1][0]) / 2, my = (testPts[0][1] + testPts[1][1]) / 2;
      marker(mx, my, 'transparent', testDistance().toFixed(2) + ' m');
    }
    testPts.forEach((p, i) => marker(p[0], p[1], '#1e90ff', 'T' + (i + 1)));
  }
  if (mode === 'calib' && selected != null && rows[selected] && rows[selected].px != null) drawLoupe(rows[selected], s);
}

// ---------- 標定紀錄 ----------
function bindRecordButtons() {
  document.querySelectorAll('[data-default]').forEach(b => b.onclick = async () => {
    try {
      const res = await fetch('/api/calibration/default', {method: 'POST', body: new URLSearchParams({name: b.dataset.default})});
      const data = res.ok ? await res.json() : {};
      if (data.saved) refreshRecords(); else alert('設定失敗');
    } catch (e) { alert('設定失敗, 連不到伺服器'); }
  });
  document.querySelectorAll('[data-delete]').forEach(b => b.onclick = async () => {
    const name = b.dataset.delete;
    if (!confirm(`確定刪除標定「${name}」和參考圖?刪除後無法復原。\n如果它是目前的預設標定,建立實驗會改用最新的一筆。`)) return;
    try {
      const res = await fetch(`/api/calibration/${encodeURIComponent(name)}`, {method: 'DELETE'});
      if (!res.ok) return alert((await res.json().catch(() => ({}))).error || '刪除失敗');
    } catch (e) { return alert('刪除失敗, 連不到伺服器'); }
    if (calib && calib.name === name) { location.href = '/calibration'; return; }   // 正在測試的那筆被刪了
    refreshRecords();
  });
}
bindRecordButtons();
// 存好矩陣 / 測試後, 在背景重抓下方的標定紀錄換上去 (不整頁重新整理, 測試中的狀態不會不見)
async function refreshRecords() {
  if (calib) history.replaceState(null, '', '/calibration?open=' + encodeURIComponent(calib.name));
  try {
    const html = await (await fetch('/calibration')).text();
    const fresh = new DOMParser().parseFromString(html, 'text/html').getElementById('calib-records');
    if (fresh) { $('calib-records').replaceWith(fresh); bindRecordButtons(); }
  } catch (e) { /* 抓不到就算了, 手動重新整理也看得到 */ }
}
if (OPEN_NAME) {
  fetch(`/api/calibration/${encodeURIComponent(OPEN_NAME)}`).then(r => r.json()).then(async data => {
    await loadImage(`/calibration/image/${encodeURIComponent(data.name)}`, data.source);
    calib = data; startTest();
  }).catch(() => alert('開啟標定紀錄失敗'));
}
