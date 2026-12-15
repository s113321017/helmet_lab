"""
實驗 API: 建立 (含參數掃描)、列表、檢視、停止、重跑、刪除, 違規紀錄的人工標註, 實驗輸出的檔案
"""

import os
import shutil
import itertools
from datetime import datetime

from fastapi import APIRouter, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from core import db, metrics
from core.pipeline import DEFAULT_PARAMS, PARAM_SPECS, normalize_params, plate_status

from . import jobs
from .common import ApiError, list_videos, get_experiment_or_404, selected_ids, file_in, status_text
from .settings import FILE_KEYS, MULTI_KEYS, load_file_settings, save_file_setting, model_choices
from .calibration import current_calib_name

router = APIRouter(tags=["experiments"])

MAX_EXPERIMENTS_PER_SUBMIT = 100
MAX_NAME_LEN = 100


def check_name(name):
    """實驗名稱太長就回錯誤"""
    if len(name) > MAX_NAME_LEN:
        raise ApiError(f"實驗名稱最多 {MAX_NAME_LEN} 個字")


def _parse_values(key, label, typ, raws):
    """
    一個欄位填的值 (raws: 去掉空白和重複後的字串) 轉成參數值的 list, 有多個值就是要掃描
    int / float: 第一個值用逗號拆開再轉型; 檔案欄位: 每個都要是存在的檔案而且副檔名正確; 其他: 原樣
    """
    if typ in ("int", "float"):
        conv = (lambda s: int(float(s))) if typ == "int" else float
        try:
            values = [conv(s.strip()) for s in raws[0].split(",") if s.strip()]
        except ValueError:
            raise ApiError(f"「{label}」的值無法解析: {raws[0]}")
        if not values:   # 只填逗號 (例如 ",")
            raise ApiError(f"「{label}」沒有填數字: {raws[0]}")
        return values
    ext = FILE_KEYS.get(key)
    if ext:
        for r in raws:
            if not r.lower().endswith(ext):
                raise ApiError(f"「{label}」只能選 {ext} 檔: {r}")
            if not os.path.isfile(r):
                raise ApiError(f"「{label}」找不到檔案: {r}")
    return raws


def parse_param_form(form):
    """
    讀網頁表單的參數 (FormData, 跟 HTML 表單送出的格式一樣)。回傳 (固定參數, 掃描參數 {key: [值...]})
    int / float 欄位輸入逗號分隔的多個值就會變成掃描參數; 安全帽模型可以選多個檔案。
    """
    fixed, sweep = {}, {}
    for key, label, typ, _group, _help in PARAM_SPECS:
        if typ == "bool":
            fixed[key] = key in form
            continue
        if typ == "calib":
            # 測速沒開就用不到相機標定, 不檢查也不存
            fixed[key] = form.get(key, "").strip() if "speed_enabled" in form else ""
            if "speed_enabled" in form and not db.calibration_exists(fixed[key]):
                raise ApiError("啟用測速需要選一個相機標定 (到「相機標定」頁建立)")
            continue
        raws = [s.strip() for s in (form.getlist(key) if key in MULTI_KEYS else [form.get(key, "")])]
        raws = list(dict.fromkeys(r for r in raws if r))   # 去掉空白和重複的
        if not raws:
            fixed[key] = DEFAULT_PARAMS[key]
            continue
        values = _parse_values(key, label, typ, raws)
        if len(values) > 1:
            sweep[key] = values
        else:
            fixed[key] = values[0]
    return fixed, sweep


def sweep_label(key, value):
    """實驗名稱裡顯示的掃描值; 模型路徑太長, 只顯示名稱 (runs/detect/train_v2/weights/best.pt → train_v2)"""
    if key in FILE_KEYS:
        parent, filename = os.path.split(os.path.normpath(value))
        if os.path.basename(parent) == "weights":
            return os.path.basename(os.path.dirname(parent))
        return filename
    return value


def exp_summary(e, counts):
    """列表和輪詢用的實驗摘要"""
    return {"id": e["id"], "name": e["name"], "batch": e["batch"], "video": e["video"], "status": e["status"],
            "status_text": status_text(e["status"]), "progress": e["progress"] or 0,
            "counts": counts.get(e["id"], {}), "elapsed_sec": e["elapsed_sec"], "error": e["error"],
            "created_at": e["created_at"]}


# ===== 建立實驗 =====
@router.get("/form")
def form_data(from_id: int | None = Query(None, alias="from")):
    """建立實驗頁的表單資料; ?from=<實驗編號> 用那個實驗的參數當預設值"""
    prefill = {**DEFAULT_PARAMS, **load_file_settings(), "calib": current_calib_name()}
    prefill_videos = []
    if from_id and (src := db.get_experiment(from_id)):
        prefill.update({k: v for k, v in src["params"].items() if not (k == "calib" and not v)})
        prefill_videos = [src["video"]]
    return {"videos": list_videos(), "prefill": prefill, "prefill_videos": prefill_videos,
            "model_choices": model_choices(), "file_keys": FILE_KEYS, "multi_keys": sorted(MULTI_KEYS),
            "calibrations": [{"name": c["name"], "note": c["note"]} for c in db.list_calibrations()]}


def _create_experiments(form):
    videos = form.getlist("videos")
    if not videos:
        raise ApiError("請至少選一支影片")
    fixed, sweep = parse_param_form(form)

    for k in FILE_KEYS:
        if isinstance(fixed.get(k), str):
            save_file_setting(k, fixed[k])

    sweep_keys = list(sweep)
    combos = list(itertools.product(*sweep.values())) if sweep else [()]
    total = len(combos) * len(videos)
    if total > MAX_EXPERIMENTS_PER_SUBMIT:
        raise ApiError(f"一次會建立 {total} 個實驗,超過上限 {MAX_EXPERIMENTS_PER_SUBMIT},請減少掃描值")

    base_name = form.get("name", "").strip()
    check_name(base_name)
    base_name = base_name or datetime.now().strftime("實驗 %m/%d %H:%M")
    # 有填批次名稱就用 (只建一個實驗也歸進去, 可以補跑到舊批次); 沒填而且建多個實驗才自動用日期時間
    batch = form.get("batch", "").strip() or (datetime.now().strftime("%Y-%m-%d %H:%M") if total > 1 else None)
    for video in videos:
        for combo in combos:
            params = normalize_params({**fixed, **dict(zip(sweep_keys, combo))})
            name = base_name
            if sweep_keys:
                name += " [" + ", ".join(f"{k}={sweep_label(k, v)}" for k, v in zip(sweep_keys, combo)) + "]"
            jobs.enqueue(db.create_experiment(name, video, params, batch))
    return {"created": total, "message": f"已建立 {total} 個實驗,排入背景執行"}


@router.post("/experiments")
async def create_experiments(request: Request):
    """表單直接用 FormData 送 (欄位名稱 = 參數名稱, 影片 / 安全帽模型可以有多個同名欄位)"""
    form = await request.form()
    return await run_in_threadpool(_create_experiments, form)


# ===== 列表 / 檢視 =====
@router.get("/experiments")
def list_experiments(request: Request):
    """全部實驗 (新的在前); ?ids=1,2 只回傳這幾個 (輪詢進度用)"""
    counts = db.violation_counts()
    return [exp_summary(e, counts) for e in db.list_experiments(ids=selected_ids(request))]


@router.get("/experiments/{exp_id}")
def experiment_detail(exp_id: int):
    exp = get_experiment_or_404(exp_id)
    violations = db.list_violations(exp_id)
    for v in violations:
        v["status_text"] = plate_status(v["is_clean"], v["plate_conf"])
        # 片段在整支影片跑完才剪, 執行中或失敗的實驗可能還沒有檔案
        if v["clip_path"] and not os.path.isfile(os.path.join(db.experiment_dir(exp_id), v["clip_path"])):
            v["clip_path"] = None
    log_text = ""
    if exp["log"] and os.path.exists(exp["log"]):
        with open(exp["log"], encoding="utf-8") as f:
            log_text = "".join(f.readlines()[-300:])
    exp = {k: v for k, v in exp.items() if k != "log"}   # log 是伺服器上的路徑, 不用給網頁
    return {"exp": {**exp, "status_text": status_text(exp["status"])},
            "violations": violations, "tracks": db.list_tracks(exp_id),
            "metrics": metrics.compute_metrics(exp, violations), "predictions": db.list_predictions(exp_id),
            "log_text": log_text}


@router.get("/experiments/{exp_id}/files/{filename:path}")
def experiment_file(exp_id: int, filename: str):
    """實驗輸出的截圖、片段、標註影片 (data/experiments/<id>/ 底下)"""
    return file_in(db.experiment_dir(exp_id), filename)


# ===== 操作 =====
@router.post("/experiments/{exp_id}/stop")
def stop_experiment(exp_id: int):
    exp = get_experiment_or_404(exp_id)
    if exp["status"] == "queued":
        db.update_experiment(exp_id, status="stopped", finished_at=db.now())
    elif exp["status"] == "running":
        jobs.request_stop(exp_id)
    return {"ok": True}


@router.post("/experiments/{exp_id}/rerun")
def rerun_experiment(exp_id: int):
    exp = get_experiment_or_404(exp_id)
    new_id = db.create_experiment(exp["name"] + " (重跑)", exp["video"], exp["params"], exp["batch"])
    jobs.enqueue(new_id)
    return {"id": new_id, "message": f"已重新排入實驗 #{new_id}"}


@router.delete("/experiments/{exp_id}", status_code=204)
def delete_experiment(exp_id: int):
    """刪除一個實驗 (含輸出檔案): 成功回 204, 找不到回 404, 執行中回 409 (要先停止)"""
    exp = get_experiment_or_404(exp_id)
    if exp["status"] == "running":
        raise ApiError("實驗執行中,請先停止再刪除", 409)
    db.delete_experiment(exp_id)
    shutil.rmtree(db.experiment_dir(exp_id), ignore_errors=True)
    return Response(status_code=204)


class ExperimentUpdate(BaseModel):
    """可以修改的欄位: 名稱和筆記 (PUT 是整筆取代, 兩個都要送)"""
    name: str
    notes: str


@router.put("/experiments/{exp_id}")
def update_experiment(exp_id: int, body: ExperimentUpdate):
    get_experiment_or_404(exp_id)
    check_name(body.name)
    db.update_experiment(exp_id, notes=body.notes, name=body.name)
    return {"ok": True}


class ViolationUpdate(BaseModel):
    """只會更新有送的欄位"""
    label: str | None = None
    plate_gt: str | None = None
    note: str | None = None


@router.post("/violations/{vid}")
def update_violation(vid: int, body: ViolationUpdate):
    fields = body.model_dump(exclude_unset=True)
    if fields.get("label") not in (None, "", *db.LABELS):
        raise ApiError("標註只能是 " + " / ".join(db.LABELS))
    db.update_violation(vid, fields)
    return {"ok": True}
