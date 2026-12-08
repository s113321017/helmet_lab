"""
相機標定的半自動精修: 人在畫面上拉大概的線, 這裡把它貼到路面標線上, 換人做結果也一樣
- 中心線: 沿著拉的線取很多橫切面, 每個橫切面用梯度找標線左右兩個邊緣 (次像素), 取中點;
  再用 RANSAC + 線寬檢查 (透視下線寬隨距離線性變化) 剔除車子、文字之類的干擾, 擬合成直線
- 虛線 (dashed): 沿中心線找每一段的頭尾端點 (短邊的中點), 給網頁把手拉的端點吸過去
  1. 粗找: 橫切面找得到左右邊緣 = 這裡有標線; 依線寬補磨損造成的小洞
  2. 精修: 有/無交界附近用縱向亮度梯度最大處當端點 (次像素)
  被畫面邊緣切到的那一頭不是真正的端點, 不回傳
白線看亮度 (Lab 的 L), 黃線看黃色程度 (Lab 的 b), 紅線看紅色程度 (Lab 的 a), 自動判斷
(紅漆常跟淺色柏油差不多亮, 只看亮度找不到)
"""

import cv2
import numpy as np

MIN_CONTRAST = {"white": 15, "yellow": 6, "red": 6}   # 標線要比兩側路面高多少 (a、b 通道變化幅度小, 門檻低)
COLOR_NAMES = {"white": "白", "yellow": "黃", "red": "紅"}


def _channels(img):
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    return {"white": lab[..., 0], "yellow": lab[..., 2], "red": lab[..., 1]}


def _sample(ch, xs, ys):
    """雙線性內插取樣, 畫面外 = NaN"""
    return cv2.remap(ch, xs.astype(np.float32), ys.astype(np.float32), cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_CONSTANT, borderValue=np.nan)


def _subpix(g, i):
    """g 在 i 附近的拋物線頂點 (次像素位置)"""
    if i <= 0 or i >= len(g) - 1:
        return float(i)
    d = g[i - 1] - 2 * g[i] + g[i + 1]
    return float(i) if d == 0 else i + 0.5 * (g[i - 1] - g[i + 1]) / d


def _cross_edges(prof, step, min_contrast, max_w):
    """一個橫切面 → (左邊緣, 右邊緣) 的樣本索引 (次像素); 找不到回傳 None"""
    if np.isnan(prof).any():
        return None
    p = cv2.GaussianBlur(prof.reshape(1, -1), (1, 5), 1.0).ravel()
    g = np.gradient(p)
    best = None
    for i1 in np.argsort(g)[::-1][:4]:              # 亮度上升最多的幾個位置 = 左邊緣候選
        hi = min(len(g), i1 + int(max_w / step) + 2)
        if g[i1] <= 0 or hi <= i1 + 1:
            continue
        i2 = i1 + 1 + int(np.argmin(g[i1 + 1:hi]))  # 之後下降最多 = 右邊緣
        outside = np.concatenate([p[max(0, i1 - 6):max(0, i1 - 1)], p[i2 + 2:i2 + 7]])
        if g[i2] >= 0 or outside.size == 0:
            continue
        score = g[i1] - g[i2]
        if p[i1:i2 + 1].mean() - np.median(outside) >= min_contrast and (best is None or score > best[2]):
            best = (_subpix(g, i1), _subpix(-g, i2), score)
    return best[:2] if best else None


def _scan(ch, kind, a, u, n, ts, half, step=0.5):
    """沿 a + t*u 的每個 t 取橫切面 (法向量 n, 兩側各 half px) → [(t, 中心偏移, 線寬)]"""
    offs = np.arange(-half, half + step, step)
    xs = a[0] + ts[:, None] * u[0] + offs[None, :] * n[0]
    ys = a[1] + ts[:, None] * u[1] + offs[None, :] * n[1]
    res = []
    for t, prof in zip(ts, _sample(ch, xs, ys)):
        e = _cross_edges(prof, step, MIN_CONTRAST[kind], max_w=half)
        if e:
            left, right = offs[0] + e[0] * step, offs[0] + e[1] * step
            res.append((t, (left + right) / 2, right - left))
    return np.array(res).reshape(-1, 3)


def _color_contrast(ch, pts, n, widths):
    """中心點的通道值比兩側路面高多少 (中位數); 取不到回傳 0"""
    inside, outside = [], []
    for p, wd in zip(pts, widths):
        d = wd / 2 + 4
        for q, lst in ((p, inside), (p + n * d, outside), (p - n * d, outside)):
            x, y = int(round(q[0])), int(round(q[1]))
            if 0 <= y < ch.shape[0] and 0 <= x < ch.shape[1]:
                lst.append(ch[y, x])
    return float(np.median(inside) - np.median(outside)) if inside and outside else 0.0


def _rough_centers(chs, a, b, half):
    """
    判斷顏色用的粗略中心點: 三個通道各掃一次, 取找到最多邊緣的那個;
    紅漆跟淺色柏油差不多亮, 只用亮度掃會找不到, 所以紅、黃通道也要掃
    """
    length = np.linalg.norm(b - a)
    u = (b - a) / length
    n = np.array([-u[1], u[0]])
    ts = np.arange(0, length, 2.0)
    res = max((_scan(chs[k], k, a, u, n, ts, half) for k in chs), key=len)
    return a + res[:, :1] * u + res[:, 1:2] * n, n, res[:, 2]


def _ransac(pts, thr, iters=300):
    """RANSAC 找直線, 回傳 inlier 遮罩"""
    rng = np.random.default_rng(0)
    best = np.zeros(len(pts), bool) 
    for _ in range(iters):
        i, j = rng.choice(len(pts), 2, replace=False)
        d = pts[j] - pts[i]
        if np.hypot(*d) < 1e-6:
            continue
        nv = np.array([-d[1], d[0]]) / np.hypot(*d)
        m = np.abs((pts - pts[i]) @ nv) < thr
        if m.sum() > best.sum():
            best = m
    return best


def _runs(mask):
    """布林陣列 → 連續相同值的索引區段"""
    idx = np.flatnonzero(np.diff(mask.astype(np.int8)))
    return [r for r in np.split(np.arange(len(mask)), idx + 1) if len(r)]


def snap_line(img, a, b, dashed=False, debug=None):
    """
    把手拉的線段 a→b (畫面像素) 貼到附近的標線中心線上。
    回傳 {"ok", "kind": white/yellow/red, "a", "b", "ends": [虛線端點 [x, y], ...], "message"};
    a、b 是手拉端點投影到中心線上的位置; ends 只有 dashed 才有, 依 a→b 排序, 不含被畫面或搜尋範圍切到的那一頭
    找不到標線時 ok = False
    debug: 傳一個 dict 進來會填入每一步的中間結果 (畫檢測過程圖用, 座標以像素中心為整數)
    """
    h, w = img.shape[:2]
    # 傳進來和回傳的座標以像素左上角為整數 (網頁畫布、YOLO 框的慣例); OpenCV 取樣以像素中心為整數, 差 0.5 px
    a, b = np.float64(a) - 0.5, np.float64(b) - 0.5
    out = _snap(img, a, b, dashed, w, h, debug)
    for k in ("a", "b"):
        if k in out:
            out[k] = [v + 0.5 for v in out[k]]
    if "ends" in out:
        out["ends"] = [[v + 0.5 for v in p] for p in out["ends"]]
    return out


def _snap(img, a, b, dashed, w, h, dbg):
    if np.linalg.norm(b - a) < 10:
        return {"ok": False, "message": "線太短"}
    chs = _channels(img)
    half = max(12.0, 0.012 * w)                 # 手拉的誤差容許範圍 (線的兩側各多少像素)

    # 判斷顏色: 標線比兩側路面明顯偏黃 / 偏紅就改用那個通道, 否則看亮度 (白線)
    # (遠處的白色橫線在黃、紅通道看不到, 不會干擾)
    kind = "white"
    pts, n, widths = _rough_centers(chs, a, b, half)
    if len(pts) >= 8:
        contrast = {k: _color_contrast(chs[k], pts, n, widths) for k in ("yellow", "red")}
        best = max(contrast, key=contrast.get)
        if contrast[best] > 5:
            kind = best
    if dbg is not None:
        dbg.update(img=img, chs=chs, kind=kind, hand=(a, b), half=half)
    fit = _fit(chs, kind, a, b, half, dbg.setdefault("fit", {}) if dbg is not None else None)
    if isinstance(fit, str):
        return {"ok": False, "message": fit}
    na, nb, v = fit["a"], fit["b"], fit["v"]

    out = {"ok": True, "kind": kind, "a": na.tolist(), "b": nb.tolist(),
           "message": f"已貼齊{COLOR_NAMES[kind]}線中心"}
    if dashed:
        ends = _dash_ends(chs, kind, na, nb, v, fit["wcoef"], w, h,
                          dbg.setdefault("dash", {}) if dbg is not None else None)
        # 畫面上的標線不一定是完美直線 (鏡頭變形、道路微彎), 整條線擬合出的中心線在兩端可能偏幾 px,
        # 端點就找不到或不準; 所以在兩個端點附近各自再擬合一次局部的中心線找端點, 取代附近的結果
        win = max(60.0, 0.2 * np.linalg.norm(nb - na))
        for i, q in enumerate((na, nb)):
            loc = _fit(chs, kind, q - v * win, q + v * win, half)
            if isinstance(loc, str):
                continue
            local = _dash_ends(chs, kind, loc["a"], loc["b"], loc["v"], loc["wcoef"], w, h,
                               dbg.setdefault(f"local{i}", {}) if dbg is not None else None)
            ends = [e for e in ends if min((np.linalg.norm(e - p) for p in local), default=1e9) > 20] + local
        ends.sort(key=lambda p: (p - na) @ v)
        out["ends"] = [p.tolist() for p in ends]
    return out


def _fit(chs, kind, a, b, half, dbg=None):
    """
    沿 a→b 擬合標線中心線 → {"a", "b" (a、b 投影到中心線上), "v" (方向), "wcoef" (線寬隨距離的一次式),
    "pts", "n", "widths" (各橫切面的中心、法向量、線寬)}; 找不到標線回傳原因 (字串)
    """
    length = np.linalg.norm(b - a)
    u = (b - a) / length
    n = np.array([-u[1], u[0]])
    ts = np.arange(0, length, 2.0)
    res = _scan(chs[kind], kind, a, u, n, ts, half)
    if dbg is not None:
        dbg.update(a0=a, u=u, n=n, ts=ts, res=res)
    if len(res) < 8:
        return "附近找不到標線,保留手拉的位置"
    pts = a + res[:, :1] * u + res[:, 1:2] * n

    inl = _ransac(pts, thr=1.5)
    if dbg is not None:
        dbg.update(pts=pts, ransac=inl.copy())
    # 樹葉、草地到處都有亮暗邊緣, 但排不成直線 (落在同一條線上的不到 1/4);
    # 實線: 1/4 以上的橫切面落在同一條線上; 虛線大部分是空白, 但找到的邊緣幾乎都在同一條線上
    k = inl.sum()
    if not (k >= max(8, 0.25 * len(ts)) or (k >= 15 and k >= 0.6 * len(res))):
        return "附近找不到連成直線的標線,保留手拉的位置"
    wcoef = np.polyfit(res[inl, 0], res[inl, 2], 1)
    wfit = np.polyval(wcoef, res[:, 0])
    inl &= np.abs(res[:, 2] - wfit) < np.maximum(1.5, 0.35 * wfit)
    if inl.sum() < 8:
        return "標線不夠清楚,保留手拉的位置"
    c = pts[inl].mean(axis=0)
    v = np.linalg.svd(pts[inl] - c)[2][0]
    if v @ u < 0:
        v = -v
    if dbg is not None:
        dbg.update(inliers=inl, wcoef=wcoef, a=c + ((a - c) @ v) * v, b=c + ((b - c) @ v) * v)
    if v @ u < np.cos(np.radians(12)):
        return "附近的標線方向跟拉的線差太多,保留手拉的位置"
    return {"a": c + ((a - c) @ v) * v, "b": c + ((b - c) @ v) * v, "v": v, "wcoef": wcoef,
            "pts": pts, "n": n, "widths": res[:, 2]}


def _dash_ends(chs, kind, na, nb, v, wcoef, w, h, dbg=None):
    L = np.linalg.norm(nb - na)
    ext = 0.15 * L                              # 沿線往外多看一點, 拉線端點附近的那段才看得完整
    tt = np.arange(-ext, L + ext, 1.0)
    nv = np.array([-v[1], v[0]])
    wd = lambda t: max(2.0, np.polyval(wcoef, t))
    narrow = max(4.0, 1.5 * wd(0))

    widths = np.zeros(len(tt))                  # 每 1 px 量到的線寬 (中心在線上的才算), 判斷端點是不是磨損收尖用

    def presence(k):
        """每 1 px: 橫切面找得到邊緣、中心在線上、線寬合理 = 這裡有標線"""
        on = np.zeros(len(tt), bool)
        for t, off, wid in _scan(chs[k], k, na, v, nv, tt, narrow):
            i = int(round(t - tt[0]))
            if abs(off) <= 1.5 + 0.15 * wd(t):
                widths[i] = max(widths[i], wid)
                if abs(wid - wd(t)) <= max(1.5, 0.5 * wd(t)):
                    on[i] = True
        return on

    on = presence(kind)
    raw_on = on.copy()
    if kind == "yellow":
        # 黃線尾端常褪色偏白: 用亮度把每一段延伸到油漆真正的盡頭, 只延伸跟黃色相連的部分 (不相連的白色 = 別的標線)
        bright = presence("white") | on
        for r in _runs(bright):
            if bright[r[0]] and on[max(0, r[0] - 2):r[-1] + 3].any():
                on[r] = True
    # 補洞 / 去雜訊的長度跟著線寬: 近處線粗、磨損斑塊大; 遠處線細
    for r in _runs(on):
        if not on[r[0]] and 0 < r[0] and r[-1] < len(on) - 1 and len(r) <= max(4, 2.5 * wd(tt[r[0]])):
            on[r] = True
    for r in _runs(on):
        if on[r[0]] and len(r) < max(3, 1.5 * wd(tt[r[0]])):
            on[r] = False

    # 精修用的縱向剖面: 沿中心線、取線寬中間 1/2 平均; 白、黃漆都比柏油亮 (黃線褪白的尾端也抓得到) 看亮度,
    # 紅漆跟柏油差不多亮, 看紅色程度
    fine = np.arange(tt[0], tt[-1], 0.25)
    band = np.linspace(-0.25, 0.25, 3)[None, :] * np.array([wd(t) for t in fine])[:, None]
    ch = chs["red" if kind == "red" else "white"]
    vals = _sample(ch, na[0] + fine[:, None] * v[0] + band * nv[0], na[1] + fine[:, None] * v[1] + band * nv[1])
    cnt = (~np.isnan(vals)).sum(axis=1)
    prof = np.nansum(vals, axis=1) / np.maximum(cnt, 1)          # 超出畫面的位置先空著, 下一行補
    prof = np.where(cnt > 0, prof, np.median(prof[cnt > 0]) if (cnt > 0).any() else 0)
    g = np.gradient(cv2.GaussianBlur(prof.reshape(1, -1), (1, 9), 2.0).ravel())

    def refine(t0, sign):
        lo, hi = np.searchsorted(fine, [t0 - 6, t0 + 6])
        i = lo + int(np.argmax(sign * g[lo:hi]))
        return fine[0] + _subpix(sign * g, i) * 0.25

    def full_width(t0, inward):
        """
        磨損收尖的端點: 從端點往內 (inward = +1 起點 / -1 終點) 找線寬到達正常寬度 80% 的位置 (連續 3 px);
        收尖長度超過一個線寬才移過去, 整齊的端點 (透視下也會有一點點斜) 不動;
        線寬不到 6 px (遠處) 量寬度的雜訊太大, 判斷不出來, 也不動
        """
        if wd(t0) < 6:
            return t0
        i0 = int(round(t0 - tt[0]))
        for step in range(int(max(6, 4 * wd(t0))) + 1):
            idx = [i0 + inward * (step + d) for d in range(3)]
            if not all(0 <= i < len(tt) for i in idx):
                break
            if all(widths[i] >= 0.8 * wd(tt[i]) for i in idx):
                return tt[idx[0]] if step > max(2.0, wd(t0)) else t0
        return t0

    margin = narrow + 3                         # 橫切面會超出畫面的範圍, 看不到真正的端點
    inside = lambda p: margin <= p[0] < w - margin and margin <= p[1] < h - margin
    ends, steps = [], []                        # steps: (粗找位置, 梯度精修, 收尖修正) 給檢測圖用
    for r in _runs(on):
        if not on[r[0]]:
            continue
        for i, sign, ok in ((r[0], +1, r[0] > 0), (r[-1], -1, r[-1] < len(on) - 1)):
            if not ok:                          # 碰到搜尋範圍邊界的那一頭不算
                continue
            t1 = refine(tt[i], sign)
            t2 = full_width(t1, sign)
            steps.append((tt[i], t1, t2, sign))
            ends.append(na + t2 * v)
    if dbg is not None:
        dbg.update(na=na, v=v, tt=tt, raw_on=raw_on, on=on, widths=widths, wd=wd, fine=fine, prof=prof, g=g,
                   steps=steps, ends=[p for p in ends if inside(p)], channel="red" if kind == "red" else "white")
    return [p for p in ends if inside(p)]
