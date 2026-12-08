"""
各 API 共用的路徑和工具函式: 影片讀取、JSON 檔、CSV 匯出、從網址取得選取的實驗、錯誤回應、安全地回傳檔案
"""

import os
import io
import csv
import json

import cv2
from fastapi import Request, Response
from fastapi.responses import FileResponse

from core import db
from core.pipeline import BASE_DIR

VIDEO_DIR = os.path.join(BASE_DIR, "test_videos")
VIDEO_EXTS = (".mp4", ".avi", ".mov", ".mkv")
STATUS_TEXT = {"queued": "排隊中", "running": "執行中", "done": "完成", "stopped": "已停止", "failed": "失敗"}


class ApiError(Exception):
    """API 的錯誤: 回傳 {"error": message} 和 HTTP 狀態碼 (處理方式在 web/main.py), 網頁直接顯示 message"""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# ===== 影片 =====
def list_videos():
    if not os.path.isdir(VIDEO_DIR):
        return []
    return sorted(f for f in os.listdir(VIDEO_DIR) if f.lower().endswith(VIDEO_EXTS))


def video_path(name):
    """test_videos/ 裡影片的完整路徑; 只取檔名 (擋掉 ../ 之類的路徑), 找不到回傳 None"""
    name = os.path.basename(name or "")
    path = os.path.join(VIDEO_DIR, name)
    return path if name and os.path.isfile(path) else None


def video_meta(path):
    """{"fps", "width", "height", "frames"}; 讀不到 fps 時是 0"""
    cap = cv2.VideoCapture(path)
    meta = {"fps": cap.get(cv2.CAP_PROP_FPS) or 0,
            "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            "frames": int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)}
    cap.release()
    return meta


def read_frame(path, frame_idx=None, time_sec=None):
    """讀一幀畫面: frame_idx 從 1 開始 (跟 processor 的 raw_frame_idx 一樣), 或用秒數; 讀不到回傳 None"""
    cap = cv2.VideoCapture(path)
    if frame_idx is not None:
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx - 1)
    else:
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, time_sec or 0.0) * 1000)
    ok, frame = cap.read()
    cap.release()
    return frame if ok else None


def video_info(filename):
    m = video_meta(os.path.join(VIDEO_DIR, filename))
    fps = m["fps"]
    return {"fps": round(fps, 1), "frames": m["frames"], "duration": round(m["frames"] / fps, 1) if fps else None,
            "size": f"{m['width']}×{m['height']}"}


# ===== 檔案 =====
def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data, exclusive=False):
    """exclusive=True: 檔案已存在就報錯, 絕不覆蓋; 否則先寫暫存檔再換掉, 寫到一半當掉也不會留下壞檔"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if exclusive:
        with open(path, "x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(path + ".tmp", path)


def remove_file(path):
    try:
        os.remove(path)
    except OSError:
        pass


def file_in(base_dir, relative_path, **kwargs):
    """回傳 base_dir 底下的檔案; 路徑跑出 base_dir (../ 之類) 或檔案不存在就回 404
    FileResponse 支援 Range, 影片可以拖拉進度條"""
    base = os.path.realpath(base_dir)
    path = os.path.realpath(os.path.join(base, relative_path or ""))
    if not path.startswith(base + os.sep) or not os.path.isfile(path):
        raise ApiError("找不到檔案", 404)
    return FileResponse(path, **kwargs)


# ===== 實驗 =====
def get_experiment_or_404(exp_id):
    exp = db.get_experiment(exp_id)
    if exp is None:
        raise ApiError("找不到這個實驗", 404)
    return exp


def selected_ids(request: Request):
    """網址上 ?id=1&id=2 或 ?ids=1,2 選取的實驗編號"""
    q = request.query_params
    ids = q.getlist("id") or [s for s in q.get("ids", "").split(",") if s]
    return [int(i) for i in ids if str(i).isdigit()]


def selected_experiments(request: Request, default_all=False):
    """網址上 ?id= / ?ids= / ?batch= 選取的實驗 (新的在前); 什麼都沒選時 default_all 決定回傳全部還是空的"""
    ids, batch = selected_ids(request), request.query_params.get("batch")
    if ids or batch:
        return db.list_experiments(ids=ids, batch=batch)
    return db.list_experiments() if default_all else []


def csv_response(filename, headers, rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    writer.writerows(rows)
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",   # 加 BOM 讓 Excel 正確顯示中文
                    headers={"Content-Disposition": f"attachment; filename={filename}"})
