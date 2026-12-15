"""
影片與真值 API: 上傳影片、填每種違規的實際數量 (vt), 暫停影片框出違規存成標註畫面 (img)
"""

import glob
import os
import re
import time

import cv2
from fastapi import APIRouter, File, Form, Response, UploadFile
from pydantic import BaseModel

from core import db
from core.pipeline import VIOLATION_TYPES

from .common import (VIDEO_DIR, VIDEO_EXTS, ApiError, list_videos, video_info, video_path, video_meta, read_frame,
                     remove_file, file_in)

router = APIRouter(tags=["videos"])

GT_IMG_DIR = os.path.join(db.DATA_DIR, "gt_imgs")   # 每張標註畫面的裁切圖 <iid>.jpg


@router.get("/videos")
def list_video_items():
    counts = db.img_counts()
    return [{"name": v, **video_info(v), "gt": db.get_video_gt(v), "imgs": counts.get(v, 0)} for v in list_videos()]


@router.get("/videos/file/{filename}")
def video_file(filename: str):
    """test_videos/ 裡的原始影片, 給網頁預覽用 (支援 Range, 可以拖拉進度條)"""
    return file_in(VIDEO_DIR, os.path.basename(filename))


class VideoGt(BaseModel):
    video: str
    counts: dict[str, int | None]   # {違規類型: 實際數量}, None = 不適用


@router.post("/videos/gt")
def save_video_gt(body: VideoGt):
    if not video_path(body.video):
        raise ApiError("找不到影片", 404)
    for vt in VIOLATION_TYPES:
        n = body.counts.get(vt)
        db.set_video_gt(body.video, vt, n if n is not None and n >= 0 else None)
    return {"message": f"已儲存 {body.video} 的真值"}


CHUNK_MAX = 16 * 1024 * 1024                  # 每段上限 (網頁每段送 8 MB; 反向代理 IIS 單次請求上限約 28.6 MB)
_UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")     # 網頁每次上傳隨機產生, 當暫存檔名
STALE_PART_SEC = 24 * 3600                      # 中途放棄的暫存檔, 放超過一天就刪


def _clean_stale_parts():
    now = time.time()
    for p in glob.glob(os.path.join(VIDEO_DIR, ".*.part")):
        if now - os.path.getmtime(p) > STALE_PART_SEC:
            remove_file(p)


@router.post("/videos/upload")
def upload_video(file: UploadFile = File(...), name: str = Form(...), upload_id: str = Form(...),
                 offset: int = Form(...), last: bool = Form(False)):
    """
    分段上傳: 網頁把影片切成每段 8 MB 依序送來, 每段接在暫存檔 test_videos/.<upload_id>.part 後面,
    最後一段 (last) 收到後才改名成 test_videos/<name> (同名會覆蓋), 上傳到一半斷掉不會留下壞掉的影片
    offset = 這段在整支影片裡的起點, 要等於暫存檔目前的大小; 網路斷掉重送同一段 (已經寫過) 會直接回成功
    """
    filename = os.path.basename(name.replace("\\", "/"))
    if not filename or not filename.lower().endswith(VIDEO_EXTS):
        raise ApiError("請選擇影片檔 (" + ", ".join(VIDEO_EXTS) + ")")
    if not _UPLOAD_ID.match(upload_id):
        raise ApiError("upload_id 格式錯誤")
    data = file.file.read(CHUNK_MAX + 1)
    if len(data) > CHUNK_MAX:
        raise ApiError("每段不能超過 16 MB", 413)
    os.makedirs(VIDEO_DIR, exist_ok=True)
    part = os.path.join(VIDEO_DIR, f".{upload_id}.part")
    if offset == 0:
        _clean_stale_parts()
        remove_file(part)
    size = os.path.getsize(part) if os.path.exists(part) else 0
    if offset + len(data) == size and offset < size:
        pass                                    # 重送的段落, 上次已經寫進去了
    elif offset != size:
        raise ApiError(f"分段順序不對 (伺服器收到 {size} bytes, 這段從 {offset} 開始), 請重新上傳", 409)
    else:
        with open(part, "ab") as out:
            out.write(data)
        size += len(data)
    if not last:
        return {"received": size}
    os.replace(part, os.path.join(VIDEO_DIR, filename))
    return {"name": filename, "received": size, "message": f"已上傳 {filename} ({size / 1024 / 1024:.1f} MB)"}


# ===== 標註畫面 (img 真值): 暫停影片框出違規, 存時間 + 座標 + 違規類型 =====
def _save_gt_crop(frame, bbox, path):
    """存裁切圖 (框外多留 1/3 範圍, 畫上標註框) 給列表顯示"""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = bbox
    ox, oy = max(0, x1 - (x2 - x1) // 3), max(0, y1 - (y2 - y1) // 3)
    crop = frame[oy:min(h, y2 + (y2 - y1) // 3), ox:min(w, x2 + (x2 - x1) // 3)].copy()
    cv2.rectangle(crop, (x1 - ox, y1 - oy), (x2 - ox, y2 - oy), (0, 0, 255), 2)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cv2.imwrite(path, crop)


class GtImg(BaseModel):
    video: str
    time: float
    bbox: list[float]
    gt_ans: str


@router.post("/gt-imgs")
def add_gt_img(body: GtImg):
    video = os.path.basename(body.video)
    path = video_path(video)
    if not path:
        raise ApiError("找不到影片", 404)
    if body.gt_ans not in VIOLATION_TYPES:
        raise ApiError("違規類型錯誤")
    if len(body.bbox) != 4:
        raise ApiError("時間或座標格式錯誤")
    x1, y1, x2, y2 = [int(round(v)) for v in body.bbox]

    meta = video_meta(path)
    fps, w, h = meta["fps"] or 30, meta["width"], meta["height"]
    x1, x2 = sorted((min(max(x1, 0), w), min(max(x2, 0), w)))
    y1, y2 = sorted((min(max(y1, 0), h), min(max(y2, 0), h)))
    if x2 - x1 < 4 or y2 - y1 < 4:
        raise ApiError("框太小, 請在畫面上拖曳框出違規的人/車")
    frame_idx = int(body.time * fps + 1e-6) + 1   # 跟 processor 的 raw_frame_idx 一樣從 1 開始
    frame = read_frame(path, frame_idx=frame_idx)
    if frame is None:
        raise ApiError("讀不到這一幀")

    bbox = [x1, y1, x2, y2]
    iid = db.add_img(video, frame_idx, bbox, body.gt_ans, fps=fps)
    _save_gt_crop(frame, bbox, os.path.join(GT_IMG_DIR, f"{iid}.jpg"))
    return db.get_img(iid)


@router.delete("/gt-imgs/{iid}", status_code=204)
def delete_gt_img(iid: int):
    """刪除一張標註畫面 (含裁切圖): 成功回 204, 找不到回 404"""
    if db.get_img(iid) is None:
        raise ApiError("找不到這張標註畫面", 404)
    db.delete_img(iid)
    remove_file(os.path.join(GT_IMG_DIR, f"{iid}.jpg"))
    return Response(status_code=204)


@router.get("/gt-imgs/{iid}/image")
def gt_img_file(iid: int):
    return file_in(GT_IMG_DIR, f"{iid}.jpg")
