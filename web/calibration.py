"""
相機標定 (Homography): 在參考圖上沿兩條平行的路面標線各拉一條線 (或自由點選標定點) 算矩陣, 再點兩點測距離檢查準確度
每次標定存成資料庫 calib 表的新一筆 (名稱沒填用 H_<時間>), 參考圖存在 data/homography/<名稱>.jpg, 不會覆蓋舊的結果
"""

import os
import re
import base64
from datetime import datetime

import cv2
import numpy as np
import psycopg
from flask import render_template, request, jsonify, abort, send_from_directory, Response

from core import db
from core.calib_snap import snap_line

from . import app
from .common import list_videos, video_path, read_frame, remove_file
from .settings import default_calib_name, save_default_calib

_CALIB_NAME = re.compile(r"^[\w-]{1,80}$")   # 中英文、數字、_、- (參考圖用名稱當檔名, 擋掉 ../ 之類的路徑)


def load_calibration(name):
    calib = db.get_calibration(name)
    if calib is None:
        abort(404)
    return calib


def current_calib_name():
    """建立實驗預設的標定; 設定的那筆被刪掉 (或從沒設過) 就用最新的一筆"""
    name = default_calib_name()
    if name and db.calibration_exists(name):
        return name
    calibs = db.list_calibrations()
    return calibs[0]["name"] if calibs else ""


def _unique_calib_name():
    base = "H_" + datetime.now().strftime("%Y%m%d-%H%M%S")
    name, n = base, 2
    while db.calibration_exists(name):
        name, n = f"{base}_{n}", n + 1
    return name


@app.route("/calibration")
def calibration_page():
    return render_template("calibration.html", videos=list_videos(), calibrations=db.list_calibrations(),
                           current=current_calib_name(), open_name=request.args.get("open", ""))


@app.route("/calibration/frame")
def calibration_frame():
    """從測試影片截一張畫面當標定參考圖"""
    path = video_path(request.args.get("video", ""))
    frame = read_frame(path, time_sec=request.args.get("t", 0.0, type=float)) if path else None
    if frame is None:
        abort(404)
    return Response(cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes(), mimetype="image/jpeg")


@app.route("/calibration/image/<name>")
def calibration_image(name):
    image = load_calibration(name).get("image")
    if not image:
        abort(404)
    return send_from_directory(db.CALIB_DIR, image)


@app.route("/api/calibration/<name>")
def calibration_get(name):
    return jsonify(load_calibration(name))


def _decode_image(data_url):
    """網頁傳來的 data:image/...;base64 圖片 → OpenCV 畫面; 格式不對回傳 None"""
    m = re.match(r"^data:image/(?:jpeg|png);base64,(.+)$", data_url or "", re.S)
    if not m:
        return None
    return cv2.imdecode(np.frombuffer(base64.b64decode(m.group(1)), np.uint8), cv2.IMREAD_COLOR)


@app.route("/api/calibration/snap", methods=["POST"])
def calibration_snap():
    """把手拉的線段貼到附近的路面標線中心 (dashed = 再找虛線每段的頭尾端點); 演算法在 core/calib_snap.py"""
    data = request.get_json(force=True)
    frame = _decode_image(data.get("image"))
    try:
        a, b = [[float(v) for v in data[k]] for k in ("a", "b")]
        if len(a) != 2 or len(b) != 2:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "線段格式錯誤"}), 400
    if frame is None:
        return jsonify({"error": "圖片格式錯誤"}), 400
    return jsonify(snap_line(frame, a, b, dashed=bool(data.get("dashed"))))


@app.route("/api/calibration", methods=["POST"])
def calibration_create():
    """算 homography 矩陣並存成新的一筆 (不覆蓋)"""
    data = request.get_json(force=True)
    try:
        img_pts = np.array(data["image_points"], dtype=np.float64)
        world_pts = np.array(data["world_points"], dtype=np.float64)
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "標定點格式錯誤"}), 400
    if img_pts.ndim != 2 or img_pts.shape[1] != 2 or len(img_pts) < 4 or img_pts.shape != world_pts.shape:
        return jsonify({"error": "至少要 4 個點, 而且每個點都要有畫面座標和真實座標"}), 400
    matrix, _ = cv2.findHomography(img_pts, world_pts)
    if matrix is None:
        return jsonify({"error": "算不出矩陣, 請確認 4 個點不在同一條直線上"}), 400

    name = str(data.get("name") or "").strip()
    if not name:
        name = _unique_calib_name()
    elif not _CALIB_NAME.match(name):
        return jsonify({"error": "名稱只能用中英文、數字、_、-,最多 80 字"}), 400
    elif db.calibration_exists(name):
        return jsonify({"error": f"「{name}」已經存在,請換一個名稱"}), 400

    rect = data.get("rect")
    if rect is not None:
        try:
            rect = {"w": float(rect["w"]), "l": float(rect["l"])}
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "矩形資料格式錯誤"}), 400

    back = cv2.perspectiveTransform(img_pts.reshape(-1, 1, 2), matrix).reshape(-1, 2)
    errors = np.linalg.norm(back - world_pts, axis=1)

    image_file = None
    frame = _decode_image(data.get("image"))
    if frame is not None:
        os.makedirs(db.CALIB_DIR, exist_ok=True)
        image_file = name + ".jpg"
        cv2.imwrite(os.path.join(db.CALIB_DIR, image_file), frame)

    record = {
        "matrix": matrix.tolist(),
        "image_points": img_pts.tolist(), "world_points": world_pts.tolist(),
        "point_labels": [str(s) for s in data.get("labels", [])][:len(img_pts)],
        "reprojected": back.round(4).tolist(), "errors_m": errors.round(4).tolist(),
        "rms_m": round(float(np.sqrt(np.mean(errors ** 2))), 4),
        "image": image_file, "image_size": data.get("image_size"), "rect": rect,
        "source": str(data.get("source") or ""), "note": str(data.get("note") or ""),
        "created_at": db.now(), "tests": [],
    }
    try:
        db.add_calibration(name, record)
    except psycopg.errors.UniqueViolation:   # 同時有兩個請求用同一個名稱存
        return jsonify({"error": f"「{name}」已經存在,請換一個名稱"}), 400
    return jsonify(load_calibration(name))


@app.route("/api/calibration/<name>/tests", methods=["POST"])
def calibration_add_test(name):
    """把一筆兩點距離測試附加到標定紀錄 (只新增, 不改原本的矩陣和舊測試)"""
    data = request.get_json(force=True)
    try:
        p1, p2 = [[float(v) for v in p] for p in (data["p1"], data["p2"])]
        dist = float(data["distance_m"])
        actual = float(data["actual_m"]) if data.get("actual_m") not in (None, "") else None
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "測試資料格式錯誤"}), 400
    test = {"p1": p1, "p2": p2, "distance_m": round(dist, 3), "actual_m": actual,
            "error_m": round(dist - actual, 3) if actual is not None else None,
            "error_pct": round((dist - actual) / actual * 100, 2) if actual else None,
            "note": str(data.get("note") or ""), "created_at": db.now()}
    tests = db.add_calibration_test(name, test)
    if tests is None:
        abort(404)
    return jsonify({"tests": tests})


@app.route("/api/calibration/<name>", methods=["DELETE"])
def calibration_delete(name):
    """刪除標定紀錄 (含參考圖); 還有實驗用它測速就不給刪 (run.calid 外鍵也會擋)
    刪掉的是預設標定時, 建立實驗會改用最新的一筆"""
    calib = load_calibration(name)
    users = db.calibration_users(name)
    if users:
        listed = "、".join(f"#{e['id']} {e['name']}" for e in users[:10]) + (" …" if len(users) > 10 else "")
        return jsonify({"error": f"還有 {len(users)} 個實驗用這個標定測速:\n{listed}\n請先刪除這些實驗。"}), 409
    db.delete_calibration(name)
    if calib.get("image"):
        remove_file(os.path.join(db.CALIB_DIR, calib["image"]))
    return jsonify({"deleted": name})


@app.route("/api/calibration/default", methods=["POST"])
def calibration_set_default():
    """設成建立實驗時預設的相機標定"""
    name = request.form.get("name", "")
    if not db.calibration_exists(name):
        abort(400)
    save_default_calib(name)
    return jsonify({"saved": True})
