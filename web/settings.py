"""
檔案路徑設定 (模型) 和預設相機標定: 改了就存檔, 重新整理頁面或刪除實驗後不會跳回預設
GET /api/meta: 網頁共用的常數 (違規類型、狀態文字、參數說明)
(舊版的「瀏覽…」會在伺服器上跳出檔案總管, 改成架在網路上之後拿掉了: 模型路徑直接輸入或從下拉選)
"""

import os
import glob

from fastapi import APIRouter
from pydantic import BaseModel

from core import db
from core.pipeline import BASE_DIR, DEFAULT_PARAMS, PARAM_SPECS, VIOLATION_TYPES

from .common import STATUS_TEXT, read_json, write_json

router = APIRouter(tags=["settings"])

SETTINGS_PATH = os.path.join(db.DATA_DIR, "model_settings.json")
FILE_KEYS = {"helmet_model_path": ".pt", "plate_model_path": ".pt"}
MULTI_KEYS = {"helmet_model_path"}   # 可以選多個, 每個各建一個實驗 (同一批次比較)


def valid_file(key, path):
    """欄位 key 可以用這個檔案嗎 (副檔名正確而且存在)"""
    return key in FILE_KEYS and isinstance(path, str) and path.lower().endswith(FILE_KEYS[key]) and os.path.isfile(path)


def load_file_settings():
    return {k: v for k, v in read_json(SETTINGS_PATH, {}).items() if valid_file(k, v)}


def save_file_setting(key, path):
    """只存副檔名正確、而且存在的檔案"""
    if not valid_file(key, path):
        return False
    write_json(SETTINGS_PATH, {**read_json(SETTINGS_PATH, {}), key: path})
    return True


def default_calib_name():
    """建立實驗時預設的相機標定名稱 (不一定還存在, 呼叫的地方要檢查);
    舊版存的是標定檔路徑 homography_path, 檔名就是搬進資料庫後的標定名稱"""
    settings = read_json(SETTINGS_PATH, {})
    if "default_calib" in settings:
        return settings["default_calib"]
    legacy = settings.get("homography_path")
    return os.path.splitext(os.path.basename(legacy))[0] if legacy else ""


def save_default_calib(name):
    write_json(SETTINGS_PATH, {**read_json(SETTINGS_PATH, {}), "default_calib": name})


def model_choices():
    found = glob.glob(os.path.join(BASE_DIR, "runs", "detect", "*", "weights", "*.pt"))
    return sorted(set(found + [DEFAULT_PARAMS["helmet_model_path"], DEFAULT_PARAMS["plate_model_path"]]))


@router.get("/meta")
def meta():
    return {
        "violation_types": VIOLATION_TYPES, "status_text": STATUS_TEXT, "labels": db.LABELS,
        "param_specs": [{"key": k, "label": label, "type": typ, "group": group, "help": help_text}
                        for k, label, typ, group, help_text in PARAM_SPECS],
        "defaults": DEFAULT_PARAMS,
    }


class FileSetting(BaseModel):
    key: str
    value: str = ""


@router.post("/file-setting")
def file_setting(body: FileSetting):
    return {"saved": save_file_setting(body.key, body.value.strip())}
