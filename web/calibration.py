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
from fastapi import APIRouter, Body, Query, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from core import db
from core.calib_snap import snap_line
from core.calib_candidates import find_second_lines

from .common import ApiError, list_videos, video_path, read_frame, remove_file, file_in
from .settings import default_calib_name, save_default_calib

router = APIRouter(tags=["calibration"])

_CALIB_NAME = re.compile(r"^[\w-]{1,80}$")   # 中英文、數字、_、- (參考圖用名稱當檔名, 擋掉 ../ 之類的路徑)


def load_calibration(name):
    calib = db.get_calibration(name)
    if calib is None:
        raise ApiError(f"找不到標定「{name}」", 404)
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


# ===== 標定工具: 截圖、貼齊標線 =====
@router.get("/calibration/frame")
def calibration_frame(video: str = Query(""), t: float = Query(0.0)):
    """從測試影片截一張畫面當標定參考圖"""
    path = video_path(video)
    frame = read_frame(path, time_sec=t) if path else None
    if frame is None:
        raise ApiError("截取失敗,秒數可能超過影片長度", 404)
    return Response(cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes(), media_type="image/jpeg")


def _decode_image(data_url):
    """網頁傳來的 data:image/...;base64 圖片 → OpenCV 畫面; 格式不對回傳 None"""
    m = re.match(r"^data:image/(?:jpeg|png);base64,(.+)$", data_url or "", re.S)
    if not m:
        return None
    return cv2.imdecode(np.frombuffer(base64.b64decode(m.group(1)), np.uint8), cv2.IMREAD_COLOR)


class SnapBody(BaseModel):
    image: str
    a: list[float]
    b: list[float]
    dashed: bool = False


@router.post("/calibration/snap")
def calibration_snap(body: SnapBody):
    """把手拉的線段貼到附近的路面標線中心 (dashed = 再找虛線每段的頭尾端點); 演算法在 core/calib_snap.py"""
    if len(body.a) != 2 or len(body.b) != 2:
        raise ApiError("線段格式錯誤")
    frame = _decode_image(body.image)
    if frame is None:
        raise ApiError("圖片格式錯誤")
    return snap_line(frame, body.a, body.b, dashed=body.dashed)


class CandidatesBody(BaseModel):
    image: str
    a: list[float]
    b: list[float]


@router.post("/calibration/candidates")
def calibration_candidates(body: CandidatesBody):
    """第一條線 a→b 拉好之後, 找出可以當第二條線的標線 (最多 3 條, 分數高的在前); 演算法在 core/calib_candidates.py"""
    if len(body.a) != 2 or len(body.b) != 2:
        raise ApiError("線段格式錯誤")
    frame = _decode_image(body.image)
    if frame is None:
        raise ApiError("圖片格式錯誤")
    return {"candidates": find_second_lines(frame, body.a, body.b)}


# ===== 標定紀錄 =====
@router.get("/calibrations")
def calibration_list():
    """標定紀錄 (新的在前) + 目前預設的那筆 + 可以截圖的影片"""
    return {"calibrations": db.list_calibrations(), "current": current_calib_name(), "videos": list_videos()}


@router.get("/calibrations/{name}/image")
def calibration_image(name: str):
    image = load_calibration(name).get("image")
    if not image:
        raise ApiError("這筆標定沒有參考圖", 404)
    return file_in(db.CALIB_DIR, image)


@router.post("/calibrations")
async def calibration_create(data: dict = Body(...)):
    """算 homography 矩陣並存成新的一筆 (不覆蓋); 參考圖用 base64 放在 data["image"]"""
    return await run_in_threadpool(_create_calibration, data)


def _parse_points(data):
    """讀標定點 (畫面座標 + 真實座標, 至少 4 點) 算出矩陣, 回傳 (img_pts, world_pts, matrix)"""
    try:
        img_pts = np.array(data["image_points"], dtype=np.float64)
        world_pts = np.array(data["world_points"], dtype=np.float64)
    except (KeyError, TypeError, ValueError):
        raise ApiError("標定點格式錯誤")
    if img_pts.ndim != 2 or img_pts.shape[1] != 2 or len(img_pts) < 4 or img_pts.shape != world_pts.shape:
        raise ApiError("至少要 4 個點, 而且每個點都要有畫面座標和真實座標")
    matrix, _ = cv2.findHomography(img_pts, world_pts)
    if matrix is None:
        raise ApiError("算不出矩陣, 請確認 4 個點不在同一條直線上")
    return img_pts, world_pts, matrix


def _check_calib_name(data):
    """標定名稱: 沒填就自動取 H_<時間>; 有填要符合格式而且還沒有人用"""
    name = str(data.get("name") or "").strip()
    if not name:
        return _unique_calib_name()
    if not _CALIB_NAME.match(name):
        raise ApiError("名稱只能用中英文、數字、_、-,最多 80 字")
    if db.calibration_exists(name):
        raise ApiError(f"「{name}」已經存在,請換一個名稱")
    return name


def _parse_rect(data):
    """拉線標定的矩形大小 {"w": 寬, "l": 長} (公尺); 自由點選的標定沒有, 回傳 None"""
    rect = data.get("rect")
    if rect is None:
        return None
    try:
        return {"w": float(rect["w"]), "l": float(rect["l"])}
    except (KeyError, TypeError, ValueError):
        raise ApiError("矩形資料格式錯誤")


def _create_calibration(data):
    img_pts, world_pts, matrix = _parse_points(data)
    name = _check_calib_name(data)
    rect = _parse_rect(data)

    back =cv2.perspectiveTransform(img_pts.reshape(-1, 1, 2), matrix).reshape(-1, 2)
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
        raise ApiError(f"「{name}」已經存在,請換一個名稱")
    return load_calibration(name)


@router.post("/calibrations/{name}/tests")
def calibration_add_test(name: str, data: dict = Body(...)):
    """把一筆兩點距離測試附加到標定紀錄 (只新增, 不改原本的矩陣和舊測試)"""
    try:
        p1, p2 = [[float(v) for v in p] for p in (data["p1"], data["p2"])]
        dist = float(data["distance_m"])
        actual = float(data["actual_m"]) if data.get("actual_m") not in (None, "") else None
    except (KeyError, TypeError, ValueError):
        raise ApiError("測試資料格式錯誤")
    test = {"p1": p1, "p2": p2, "distance_m": round(dist, 3), "actual_m": actual,
            "error_m": round(dist - actual, 3) if actual is not None else None,
            "error_pct": round((dist - actual) / actual * 100, 2) if actual else None,
            "note": str(data.get("note") or ""), "created_at": db.now()}
    tests = db.add_calibration_test(name, test)
    if tests is None:
        raise ApiError(f"找不到標定「{name}」", 404)
    return {"tests": tests}


@router.delete("/calibrations/{name}", status_code=204)
def calibration_delete(name: str):
    """刪除標定紀錄 (含參考圖): 成功回 204, 找不到回 404; 還有實驗用它測速就不給刪, 回 409 (run.calid 外鍵也會擋)
    刪掉的是預設標定時, 建立實驗會改用最新的一筆"""
    calib = load_calibration(name)
    users = db.calibration_users(name)
    if users:
        listed = "、".join(f"#{e['id']} {e['name']}" for e in users[:10]) + (" …" if len(users) > 10 else "")
        raise ApiError(f"還有 {len(users)} 個實驗用這個標定測速:\n{listed}\n請先刪除這些實驗。", 409)
    db.delete_calibration(name)
    if calib.get("image"):
        remove_file(os.path.join(db.CALIB_DIR, calib["image"]))
    return Response(status_code=204)


class DefaultBody(BaseModel):
    name: str


@router.post("/calibrations/default")
def calibration_set_default(body: DefaultBody):
    """設成建立實驗時預設的相機標定"""
    if not db.calibration_exists(body.name):
        raise ApiError(f"找不到標定「{body.name}」", 404)
    save_default_calib(body.name)
    return {"saved": True}
