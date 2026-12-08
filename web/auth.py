"""
登入: 一個 middleware + 一組密碼 (HTTP Basic, 瀏覽器自己跳出帳號密碼框)
    - 網頁、API 的每個請求都要帶對密碼 (.env 的 APP_PASSWORD), 帳號隨便填
    - 瀏覽器輸入一次就會記住, 之後每個請求自動帶上; 沒有登出, 關掉瀏覽器才會忘記
    - 密碼是明文傳送 (base64), 放到網路上一定要經過 https (demo.wke 的反向代理是 https)
"""

import base64
import binascii
import secrets

from core.config import env

# 對外網址的路徑前綴, 例如 /s113321017 (反向代理會拿掉這段再轉過來); 直接用 IP:port 連就留空
ROOT_PATH = (env("ROOT_PATH", "") or "").rstrip("/")


def app_password():
    value = (env("APP_PASSWORD", "") or "").strip()
    if len(value) < 12:
        raise RuntimeError(".env 的 APP_PASSWORD 沒有設定或少於 12 個字元")
    return value


class PasswordMiddleware:
    """每個 HTTP 請求都檢查 Authorization: Basic 的密碼, 不對就回 401 讓瀏覽器跳出帳號密碼框"""

    def __init__(self, app):
        self.app = app
        self.password = app_password().encode()

    def ok(self, scope):
        header = dict(scope.get("headers") or []).get(b"authorization", b"")
        scheme, _, value = header.partition(b" ")
        if scheme.lower() != b"basic":
            return False
        try:
            _user, _, password = base64.b64decode(value, validate=True).partition(b":")
        except (binascii.Error, ValueError):
            return False
        return secrets.compare_digest(password, self.password)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self.ok(scope):
            return await self.app(scope, receive, send)
        await send({"type": "http.response.start", "status": 401, "headers": [
            (b"www-authenticate", b'Basic realm="helmet", charset="UTF-8"'),
            (b"content-type", b"application/json; charset=utf-8")]})
        await send({"type": "http.response.body", "body": '{"error": "請先輸入密碼"}'.encode()})
