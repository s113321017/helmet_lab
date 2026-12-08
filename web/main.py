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
    fields = ", ".join(".".join(str(p) for p in e["loc"] if p != "body") for e in exc.errors())
    return JSONResponse({"error": f"資料格式錯誤: {fields}", "detail": exc.errors()}, status_code=422)


# ===== API =====
for module in (settings, experiments, compare, videos, calibration):
    app.include_router(module.router, prefix="/api")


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
