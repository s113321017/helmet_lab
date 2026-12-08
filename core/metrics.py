"""
實驗指標: 依人工標註算 precision / recall / F1、車牌準確率、標註畫面抓到率
資料從 core/db.py 讀, 這裡只負責計算
"""

from . import db
from .pipeline import VIOLATION_TYPES


def _norm_plate(s):
    return "".join(ch for ch in (s or "").upper() if ch.isalnum())


def _edit_distance(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _ratio(a, b):
    return round(a / b, 3) if b else None


def img_metrics(predictions):
    """標註畫面比對: 抓到 / 有偵測沒判違規 / 沒偵測到; 抓到率 = 抓到 / (三者合計), 沒跑到和實驗後才標註的不算"""
    counts = {"hit": 0, "detected": 0, "missed": 0, "skipped": 0, "pending": 0}
    for p in predictions:
        counts[p["pred"]["status"] if p["pred"] else "pending"] += 1
    judged = counts["hit"] + counts["detected"] + counts["missed"]
    return {**counts, "judged": judged, "hit_rate": _ratio(counts["hit"], judged)}


def compute_metrics(exp, violations=None):
    """
    依人工標註算出實驗指標:
        每種違規: 偵測數、tp/fp/dup/未標註、precision、recall(需要影片真值)、F1
        車牌: 有填正確車牌的筆數、修正後完全正確率、原始OCR完全正確率、字元正確率、格式正常率、平均信心值
        標註畫面: 影片上框出的違規有幾個被抓到
    """
    if violations is None:
        violations = db.list_violations(exp["id"])
    gt = db.get_video_gt(exp["video"])

    per_type = {}
    for vt in VIOLATION_TYPES:
        vs = [v for v in violations if v["violation_type"] == vt]
        tp = sum(v["label"] == "tp" for v in vs)
        fp = sum(v["label"] == "fp" for v in vs)
        dup = sum(v["label"] == "dup" for v in vs)
        precision = _ratio(tp, tp + fp + dup)
        recall = _ratio(tp, gt[vt]) if gt.get(vt) else None
        f1 = round(2 * precision * recall / (precision + recall), 3) if precision and recall else None
        per_type[vt] = {"detected": len(vs), "tp": tp, "fp": fp, "dup": dup,
                        "unlabeled": len(vs) - tp - fp - dup, "gt": gt.get(vt),
                        "precision": precision, "recall": recall, "f1": f1}

    with_gt = [v for v in violations if v["plate_gt"]]
    fixed_ok = sum(_norm_plate(v["plate_fixed"]) == _norm_plate(v["plate_gt"]) for v in with_gt)
    raw_ok = sum(_norm_plate(v["plate_raw"]) == _norm_plate(v["plate_gt"]) for v in with_gt)
    char_total = sum(len(_norm_plate(v["plate_gt"])) for v in with_gt)
    char_err = sum(_edit_distance(_norm_plate(v["plate_fixed"]), _norm_plate(v["plate_gt"])) for v in with_gt)
    confs = [v["plate_conf"] for v in violations if v["plate_conf"] is not None]
    plate = {
        "labeled": len(with_gt),
        "fixed_acc": _ratio(fixed_ok, len(with_gt)),
        "raw_acc": _ratio(raw_ok, len(with_gt)),
        "char_acc": round(max(0.0, 1 - char_err / char_total), 3) if char_total else None,
        "clean_rate": _ratio(sum(bool(v["is_clean"]) for v in violations), len(violations)),
        "avg_conf": round(sum(confs) / len(confs), 3) if confs else None,
    }
    return {"per_type": per_type, "plate": plate, "img": img_metrics(db.list_predictions(exp["id"])),
            "total": len(violations)}
