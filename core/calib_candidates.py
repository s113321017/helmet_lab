"""
相機標定: 拉好第一條線之後, 自動找出可以當第二條線的路面標線候選, 讓使用者點選
1. 找直線段: 亮度、紅色程度、黃色程度三張圖各用 LSD (line segment detector) 找直線段
2. 過濾: 跟第一條線延長後要在「遠處 (畫面上方)」交會 (同一條路上的平行線在畫面上會收攏到消失點),
   而且不能跟第一條線重疊 (第一條線自己、它的其他虛線段)
3. 合併: 在同一條直線上的線段 (虛線的每一段、標線的左右兩個邊緣) 合成一條
4. 驗證: 每條用 calib_snap.snap_line 貼齊標線中心, 貼不上的 (不是油漆標線) 丟掉;
   分數 = 貼齊時落在同一條直線上的橫切面數 × 2 px (= 實際找到標線的長度)
5. 貼齊後指到同一條標線的去掉重複, 依分數排序取前幾條
座標慣例同 snap_line: 以像素左上角為整數
"""

import cv2
import numpy as np

from .calib_snap import snap_line, _channels

MAX_VERIFY = 12        # 最多驗證幾條 (每條貼齊約幾十 ms)
CONVERGE_MARGIN = 20   # 交點要比兩條線的最上端再高多少 px 才算「在遠處交會」
MIN_SCORE = 40         # 至少要有 40 px 確定是標線 (太短的多半是文字筆畫、雜物)


def _intersect(a1, b1, a2, b2):
    """直線 a1b1 和 a2b2 的交點; 平行回傳 None"""
    r, q = b1 - a1, b2 - a2
    den = r[0] * q[1] - r[1] * q[0]
    if abs(den) < 1e-9:
        return None
    t = ((a2[0] - a1[0]) * q[1] - (a2[1] - a1[1]) * q[0]) / den
    return a1 + r * t


def _converges(a1, b1, a2, b2):
    """兩條沿著道路的線, 延長後要在畫面上方 (遠處) 交會; 畫面上平行 (交點在無限遠) 也算"""
    v = _intersect(a1, b1, a2, b2)
    return v is None or v[1] < min(a1[1], b1[1], a2[1], b2[1]) - CONVERGE_MARGIN


def _segments(img):
    """三張圖 (亮度、紅色程度、黃色程度) 的 LSD 線段 [[x1, y1, x2, y2], ...]"""
    chs = _channels(img)
    lsd = cv2.createLineSegmentDetector()
    out = []
    for k, ch in chs.items():
        g = ch if k == "white" else np.clip((ch - 128) * 4 + 128, 0, 255)   # a、b 變化幅度小, 放大才找得到邊緣
        lines = lsd.detect(cv2.GaussianBlur(g.astype(np.uint8), (5, 5), 1.2))[0]
        if lines is not None:
            out.append(lines.reshape(-1, 4))
    return np.concatenate(out) if out else np.zeros((0, 4))


def _clusters(segs, min_len, tol):
    """
    同一條標線的線段合成一條: 角度差 < 3°、到彼此直線的距離 < tol px
    (LSD 找到的是標線的左右邊緣, 近處的標線很粗, 兩個邊緣要合在一起取中間, 中心才會落在標線上)
    回傳 [(a, b, 總長度)], a = 畫面下方 (近端)
    """
    segs = [s for s in segs if np.hypot(s[2] - s[0], s[3] - s[1]) >= min_len]
    segs.sort(key=lambda s: -np.hypot(s[2] - s[0], s[3] - s[1]))
    groups = []   # [{"a", "u", "n", "segs"}]: a、u、n = 最長那段的直線 (基準)
    for s in segs:
        p, q = np.array(s[:2]), np.array(s[2:])
        u = (q - p) / np.linalg.norm(q - p)
        for g in groups:
            if abs(u @ g["u"]) > np.cos(np.radians(3)) and max(abs((p - g["a"]) @ g["n"]), abs((q - g["a"]) @ g["n"])) < tol:
                g["segs"].append((p, q))
                break
        else:
            groups.append({"a": p, "u": u, "n": np.array([-u[1], u[0]]), "segs": [(p, q)]})
    out = []
    for g in groups:
        lens = np.array([np.linalg.norm(q - p) for p, q in g["segs"]])
        offs = np.array([((p + q) / 2 - g["a"]) @ g["n"] for p, q in g["segs"]])
        base = g["a"] + g["n"] * (offs @ lens / lens.sum())   # 各線段依長度加權的中間位置
        ts = [(p - base) @ g["u"] for pq in g["segs"] for p in pq]
        a, b = base + min(ts) * g["u"], base + max(ts) * g["u"]
        if a[1] < b[1]:
            a, b = b, a
        out.append((a, b, lens.sum()))
    return out


def _far_from(a1, b1, a2, b2, dist):
    """線段 a2b2 的兩端和中點, 至少有一個離直線 a1b1 超過 dist px (= 不是同一條線)"""
    u = (b1 - a1) / np.linalg.norm(b1 - a1)
    n = np.array([-u[1], u[0]])
    return max(abs((p - a1) @ n) for p in (a2, b2, (a2 + b2) / 2)) > dist


def _seg_dist(a1, b1, a2, b2):
    """兩個線段之間最近的距離 (不相交時)"""
    def pt(p, a, b):
        t = np.clip((p - a) @ (b - a) / ((b - a) @ (b - a)), 0, 1)
        return np.linalg.norm(p - (a + t * (b - a)))
    return min(pt(a2, a1, b1), pt(b2, a1, b1), pt(a1, a2, b2), pt(b1, a2, b2))


def _same_line(a1, b1, a2, b2, dist):
    """
    兩條貼齊後的線是不是同一條標線:
    - 直的標線: 方向差 < 5°, 而且短的那條離長的那條直線都在 dist px 內
    - 彎的標線 (例如紅色路緣) 會被切成好幾段方向不同的直線: 方向差 < 20°, 而且兩段之間相距不到 dist px
    """
    if np.linalg.norm(b1 - a1) < np.linalg.norm(b2 - a2):
        a1, b1, a2, b2 = a2, b2, a1, b1
    cos = abs((b1 - a1) @ (b2 - a2)) / np.linalg.norm(b1 - a1) / np.linalg.norm(b2 - a2)
    if cos > np.cos(np.radians(5)) and not _far_from(a1, b1, a2, b2, dist):
        return True
    return cos > np.cos(np.radians(20)) and _seg_dist(a1, b1, a2, b2) < dist


def find_second_lines(img, a, b, max_n=3):
    """
    第一條線 a→b (已貼齊的標線中心) → 第二條線候選 [{"a", "b", "kind", "score"}], 分數高的在前, 最多 max_n 條
    a、b 是候選線上的兩點 (近端、遠端), 網頁只用它的方向
    """
    h, w = img.shape[:2]
    a1, b1 = np.float64(a), np.float64(b)
    half = max(12.0, 0.012 * w)

    cands = []
    for p, q, total in _clusters(_segments(img), min_len=0.03 * w, tol=1.5 * half): # p,q是候選線段的兩端點
        if not _converges(a1, b1, p, q) or not _far_from(a1, b1, p, q, 2 * half):
            continue
        cands.append((total, p, q))
    cands.sort(key=lambda c: -c[0])

    found = []
    for _total, p, q in cands[:MAX_VERIFY]:
        dbg = {}
        r = snap_line(img, p, q, debug=dbg)
        if not r["ok"]:
            continue
        na, nb = np.array(r["a"]), np.array(r["b"])
        if not _converges(a1, b1, na, nb) or not _far_from(a1, b1, na, nb, 2 * half):
            continue
        score = int(dbg["fit"]["inliers"].sum()) * 2
        if score < MIN_SCORE:
            continue
        dup = next((f for f in found if _same_line(f["_a"], f["_b"], na, nb, 1.5 * half)), None)
        if dup:
            if score > dup["score"]:
                found.remove(dup)
            else:
                continue
        found.append({"a": r["a"], "b": r["b"], "kind": r["kind"], "score": score, "_a": na, "_b": nb})
    found.sort(key=lambda f: -f["score"])
    return [{k: v for k, v in f.items() if not k.startswith("_")} for f in found[:max_n]]
