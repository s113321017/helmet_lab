"""
登入: 一個 middleware + 一組密碼 (HTTP Basic, 瀏覽器自己跳出帳號密碼框)
    - 網頁、API 的每個請求都要帶對密碼 (.env 的 APP_PASSWORD), 帳號隨便填
    - 瀏覽器輸入一次就會記住, 之後每個請求自動帶上; 沒有登出, 關掉瀏覽器才會忘記
    - 密碼是明文傳送 (base64), 放到網路上一定要經過 https (demo.wke 的反向代理是 https)
擋跨站請求 (CSRF): 瀏覽器記住密碼後, 別的網站叫瀏覽器送來的請求也會自動帶上密碼;
    所以會改資料的請求 (GET / HEAD / OPTIONS 以外) 只要瀏覽器標明來自別的網站 (Sec-Fetch-Site) 就回 403
    (讀資料的請求不用擋: 沒有設定 CORS, 別的網站讀不到回應)
擋猜密碼 (Rate Limiting): 同一個 IP 連續輸錯 MAX_FAILS 次, 冷卻 LOCK_SECONDS 秒, 這段時間密碼對了也回 429
    - 只算「有送密碼但密碼錯」的請求; 沒送密碼 (瀏覽器第一次打開, 還沒跳出密碼框) 不算
    - 輸對一次就歸零; 紀錄只放在記憶體, 重開伺服器就清掉
    - IP 是 uvicorn 給的 scope["client"]: 經過反向代理時, 要把代理的 IP 加進 .env 的 FORWARDED_ALLOW_IPS
      才會換成 X-Forwarded-For 裡使用者的 IP, 不然所有經過代理的人會算成同一個 IP
不用密碼的網址: PUBLIC_PATHS (健康檢查 /health, 只能 GET / HEAD, 不會透露資料)
"""

import base64
import binascii
import json
import secrets
import time

from core.config import env

# 對外網址的路徑前綴, 例如 /s113321017 (反向代理會拿掉這段再轉過來); 直接用 IP:port 連就留空
ROOT_PATH = (env("ROOT_PATH", "") or "").rstrip("/")


def app_password():
    value = (env("APP_PASSWORD", "") or "").strip()
    if len(value) < 12:
        raise RuntimeError(".env 的 APP_PASSWORD 沒有設定或少於 12 個字元")
    return value


MAX_FAILS = 5        # 同一個 IP 連續輸錯幾次就冷卻
LOCK_SECONDS = 300   # 冷卻幾秒 (5 分鐘)
PUBLIC_PATHS = {"/health"}
FAILS = {}           # IP -> [連續輸錯次數, 冷卻到什麼時候 (time.monotonic())]; 測試會直接清空


class PasswordMiddleware:
    """每個 HTTP 請求都檢查 Authorization: Basic 的密碼, 不對就回 401 讓瀏覽器跳出帳號密碼框"""

    def __init__(self, app):
        self.app = app
        self.password = app_password().encode()

    def check(self, scope):
        """True: 密碼對; False: 有送密碼但不對; None: 沒有送密碼"""
        header = dict(scope.get("headers") or []).get(b"authorization", b"")
        scheme, _, value = header.partition(b" ")
        if scheme.lower() != b"basic":
            return None
        try:
            _user, _, password = base64.b64decode(value, validate=True).partition(b":")
        except (binascii.Error, ValueError):
            return False
        return secrets.compare_digest(password, self.password)

    def locked_seconds(self, ip, now):
        """這個 IP 還要冷卻幾秒 (0 = 沒有在冷卻)"""
        record = FAILS.get(ip)
        return max(0, int(record[1] - now + 0.999)) if record else 0

    def record_fail(self, ip, now):
        count, _until = FAILS.get(ip, (0, 0))
        count += 1
        if count >= MAX_FAILS:
            FAILS[ip] = [0, now + LOCK_SECONDS]   # 冷卻結束後重新算 5 次
        else:
            FAILS[ip] = [count, 0]
        if len(FAILS) > 10000:   # 很多不同 IP 亂猜時, 清掉沒在冷卻的紀錄, 避免記憶體一直變大
            for k in [k for k, v in FAILS.items() if v[1] <= now]:
                del FAILS[k]

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or is_public(scope):
            return await self.app(scope, receive, send)
        ip = (scope.get("client") or ("?",))[0]
        now = time.monotonic()
        if wait := self.locked_seconds(ip, now):
            minutes = (wait + 59) // 60
            return await send_error(send, 429, f"密碼錯誤太多次,請 {minutes} 分鐘後再試",
                                    [(b"retry-after", str(wait).encode())])
        result = self.check(scope)
        if result is not True:
            if result is False:
                self.record_fail(ip, now)
            return await send_error(send, 401, "請先輸入密碼",
                                    [(b"www-authenticate", b'Basic realm="helmet", charset="UTF-8"')])
        FAILS.pop(ip, None)   # 輸對就歸零
        if is_cross_site_write(scope):
            return await send_error(send, 403, "不接受從別的網站送來的請求")
        return await self.app(scope, receive, send)


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def is_public(scope):
    """不用密碼的網址 (網址可能還帶著反向代理的前綴, 例如 /s113321017/health)"""
    if scope["method"] not in ("GET", "HEAD"):
        return False
    path = scope["path"]
    root = scope.get("root_path") or ROOT_PATH
    if root and path.startswith(root + "/"):
        path = path[len(root):]
    return path in PUBLIC_PATHS


def is_cross_site_write(scope):
    """會改資料的請求, 而且瀏覽器標明是從別的網站發出的 (Sec-Fetch-Site: cross-site / same-site)
    自己的網頁是 same-origin、直接在網址列打開是 none; curl、Python 這類程式不會帶這個標頭, 都放行"""
    if scope["method"] in SAFE_METHODS:
        return False
    site = dict(scope.get("headers") or []).get(b"sec-fetch-site", b"").lower()
    return site in (b"cross-site", b"same-site")


async def send_error(send, status, message, headers=()):
    """直接回 {"error": message} (middleware 裡還沒進到 FastAPI, 不能用 ApiError)"""
    await send({"type": "http.response.start", "status": status, "headers": [
        *headers, (b"content-type", b"application/json; charset=utf-8")]})
    await send({"type": "http.response.body", "body": json.dumps({"error": message}, ensure_ascii=False).encode()})
