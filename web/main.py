"""
FastAPI 入口 (架構同 webui 專案的 app/main.py):
    - 網頁和 API 都要先輸入密碼 (web/auth.py: 一個 middleware + .env 的 APP_PASSWORD)
    - webui/ 資料夾 (純 HTML / CSS / JS) 掛成網站根目錄, 網頁用 fetch 呼叫 /api 拿 JSON
    - root_path 從 .env 的 ROOT_PATH 讀 (例如 /s113321017), 反向代理會先拿掉這段前綴再轉過來
    - 啟動時建資料表、開背景執行實驗的執行緒 (GPU 一次只跑一個, 所以 uvicorn 只能開一個 worker)
啟動: python app.py (或 run.bat), 等於 uvicorn web.main:app --host <HOST> --port <PORT>
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from core import db
from core.config import BASE_DIR

from . import auth, calibration, compare, experiments, jobs, settings, videos
from .common import ApiError

auth.app_password()   # 啟動時先檢查有沒有設定密碼


@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    jobs.start_worker()
    yield


app = FastAPI(
    title="違規偵測實驗平台 API",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    root_path=auth.ROOT_PATH,
    lifespan=lifespan,
)

# 每個請求 (網頁、API) 都要帶對密碼, 不對就讓瀏覽器跳出帳號密碼框
app.add_middleware(auth.PasswordMiddleware)


# ===== 錯誤一律回 {"error": 訊息}, 網頁直接顯示 =====
@app.exception_handler(ApiError)
async def api_error(_request: Request, exc: ApiError):
    return JSONResponse({"error": exc.message}, status_code=exc.status_code)


@app.exception_handler(StarletteHTTPException)
async def http_error(_request: Request, exc: StarletteHTTPException):
    return JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    errors = exc.errors()
    fields = ", ".join(".".join(str(p) for p in e["loc"] if p != "body") for e in errors)
    # 不回傳原始輸入 (input): 可能是 bytes 之類轉不成 JSON 的東西, 而且網頁也用不到
    detail = [{k: v for k, v in e.items() if k in ("loc", "msg", "type")} for e in errors]
    return JSONResponse({"error": f"資料格式錯誤: {fields or '整個 body'}", "detail": detail}, status_code=422)


# ===== API =====
for module in (settings, experiments, compare, videos, calibration):
    app.include_router(module.router, prefix="/api")


# 讀 view 共用一支 API: GET /api/{name}/{column}/{value} = SELECT * FROM <view> WHERE <column> = value
# 只能查下面白名單裡的 view 和欄位, 而且一定要帶篩選 (不提供整個 view 全部列出)
# 要放在各模組的路由後面: /api/videos/file/{filename} 這種三段的網址會先被原本的路由接走
VIEWS = {
    # 網址名稱: (view, {可以篩選的欄位: 型別}, 排序)
    "img": ("img_view", {"video": str, "iid": int}, ["frame_idx", "iid"]),               # 標註畫面
    "gt": ("gt_view", {"video": str}, ["violation_type"]),                               # 影片真值
}


@app.get("/api/{name}/{column}/{value}", tags=["view"])
def read_view(name: str, column: str, value: str):
    """例如 /api/img/video/test.mp4、/api/gt/video/test.mp4"""
    if name not in VIEWS:
        raise ApiError("沒有這種資料: " + name, 404)
    view, columns, order = VIEWS[name]
    if column not in columns:
        raise ApiError(f"{name} 只能用這些欄位篩選: {', '.join(columns)}")
    try:
        value = columns[column](value)
    except ValueError:
        raise ApiError(f"{column} 要填數字") from None
    return db.select_view(view, column, value, order)


# 刪除共用一支 API: POST /api/delete/{kind}, body {"ids": [...]}; 實際刪除由各模組的函式做
DELETERS = {
    "experiments": ("個實驗", experiments.delete_experiment),    # ids = 實驗編號, 執行中的會跳過
    "gt-imgs": ("張標註畫面", videos.delete_gt_img),            # ids = 標註畫面編號 (iid)
    "calibrations": ("筆標定", calibration.calibration_delete),  # ids = 標定名稱; 還有實驗在用會回 409
}


class DeleteBody(BaseModel):
    ids: list[int | str]


@app.post("/api/delete/{kind}", tags=["delete"])
def delete_items(kind: str, body: DeleteBody):
    if kind not in DELETERS:
        raise ApiError("沒有這種刪除: " + kind, 404)
    unit, delete_one = DELETERS[kind]
    deleted = sum(bool(delete_one(i)) for i in body.ids)
    skipped = len(body.ids) - deleted
    return {"deleted": deleted,
            "message": f"已刪除 {deleted} {unit}" + (f" ({skipped} {unit}執行中或不存在,沒有刪除)" if skipped else "")}


# ===== 網頁 (最後才 mount, 不然會攔截上面的 API 路由) =====
class PublicFiles(StaticFiles):
    """只提供前端用的檔案類型; 不快取, 改了網頁重新整理就看得到"""

    allowed_extensions = {".html", ".css", ".js", ".svg", ".ico", ".png"}

    async def get_response(self, path, scope):
        if path not in ("", ".", "/") and Path(path).suffix.lower() not in self.allowed_extensions:
            return PlainTextResponse("Not Found", status_code=404)
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        return response


app.mount("/", PublicFiles(directory=Path(BASE_DIR) / "webui", html=True), name="webui")
