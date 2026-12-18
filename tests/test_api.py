"""
核心 API 的基本測試: 每支 API 該回的狀態碼 (200 / 204 / 400 / 401 / 403 / 404 / 409 / 422 / 429 / 503)
資料庫是 conftest.py 的假資料庫, 實驗 1 已完成、2 執行中
"""

import time

from fastapi.testclient import TestClient

from conftest import basic_auth
from core import db
from web import auth
from web.main import app


# ===== 200 正常查詢 =====
def test_list_experiments(client):
    r = client.get("/api/experiments")
    assert r.status_code == 200
    assert [e["id"] for e in r.json()] == [2, 1]
    assert r.json()[0]["status_text"] == "執行中"


def test_list_selected_experiments(client):
    r = client.get("/api/experiments?ids=1")
    assert r.status_code == 200
    assert [e["id"] for e in r.json()] == [1]


# ===== 401 沒有密碼 / 密碼錯誤 =====
def test_no_password_401(anon):
    r = anon.get("/api/experiments")
    assert r.status_code == 401
    assert r.headers["www-authenticate"].startswith("Basic")


def test_wrong_password_401(anon):
    r = anon.get("/api/experiments", headers=basic_auth("wrong-password-000"))
    assert r.status_code == 401


def test_web_page_also_needs_password(anon):
    assert anon.get("/").status_code == 401


# ===== 403 別的網站送來的修改請求 (CSRF) =====
def test_cross_site_write_403(client, fake_db):
    r = client.post("/api/experiments/1/rerun", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert fake_db.queued == []   # 沒有真的排入實驗


def test_cross_site_delete_403(client, fake_db):
    r = client.delete("/api/experiments/1", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert 1 in fake_db.experiments


def test_same_origin_write_allowed(client, fake_db):
    """自己的網頁送的請求是 same-origin, 不會被擋"""
    r = client.post("/api/experiments/1/rerun", headers={"Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 200
    assert fake_db.queued == [r.json()["id"]]


def test_cross_site_read_allowed(client):
    """讀資料不用擋 (沒有 CORS, 別的網站本來就讀不到回應)"""
    r = client.get("/api/experiments", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 200


# ===== 404 找不到 =====
def test_get_missing_experiment_404(client):
    r = client.get("/api/experiments/999")
    assert r.status_code == 404
    assert r.json() == {"error": "找不到這個實驗"}


def test_update_missing_experiment_404(client):
    assert client.put("/api/experiments/999", json={"name": "a", "notes": ""}).status_code == 404


def test_delete_missing_experiment_404(client):
    assert client.delete("/api/experiments/999").status_code == 404


def test_delete_missing_gt_img_404(client):
    assert client.delete("/api/gt-imgs/999").status_code == 404


def test_delete_missing_calibration_404(client):
    assert client.delete("/api/calibrations/none").status_code == 404


# ===== 修改 (PUT) =====
def test_update_experiment(client, fake_db):
    r = client.put("/api/experiments/1", json={"name": "新名稱", "notes": "筆記"})
    assert r.status_code == 200
    assert fake_db.experiments[1]["name"] == "新名稱"
    assert fake_db.experiments[1]["notes"] == "筆記"


def test_update_name_too_long_400(client):
    r = client.put("/api/experiments/1", json={"name": "x" * 101, "notes": ""})
    assert r.status_code == 400


def test_update_missing_field_422(client):
    """PUT 是整筆取代, 少送 notes 要回 422"""
    r = client.put("/api/experiments/1", json={"name": "a"})
    assert r.status_code == 422
    assert "notes" in r.json()["error"]


def test_form_body_to_json_api_422_not_500(client):
    """用表單格式送到 JSON API: 要回 422, 不能讓錯誤處理本身當掉回 500 (以前會把 bytes 放進回應而出錯)"""
    r = client.put("/api/experiments/1", content=b"name=a&notes=b",
                   headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 422
    assert r.json()["error"].startswith("資料格式錯誤")


def test_broken_json_400_not_500(client):
    """解析不了的 JSON 回 400, 一樣不能是 500"""
    r = client.put("/api/experiments/1", content=b"\xff\xfe not json",
                   headers={"Content-Type": "application/json"})
    assert r.status_code == 400


# ===== 刪除 (DELETE) =====
def test_delete_experiment_204(client, fake_db):
    r = client.delete("/api/experiments/1")
    assert r.status_code == 204
    assert r.content == b""
    assert 1 not in fake_db.experiments


def test_delete_running_experiment_409(client, fake_db):
    r = client.delete("/api/experiments/2")
    assert r.status_code == 409
    assert 2 in fake_db.experiments


def test_delete_gt_img_204(client, fake_db):
    assert client.delete("/api/gt-imgs/7").status_code == 204
    assert 7 not in fake_db.imgs


def test_delete_calibration_204(client, fake_db):
    assert client.delete("/api/calibrations/free").status_code == 204
    assert "free" not in fake_db.calibs


def test_delete_calibration_in_use_409(client, fake_db):
    r = client.delete("/api/calibrations/used")
    assert r.status_code == 409
    assert "used" in fake_db.calibs


# ===== 其他操作 =====
def test_stop_queued_experiment(client, fake_db):
    fake_db.experiments[1]["status"] = "queued"
    assert client.post("/api/experiments/1/stop").status_code == 200
    assert fake_db.experiments[1]["status"] == "stopped"


def test_old_delete_api_removed(client):
    """改成 REST 之後, 舊的 POST /api/delete/{kind} 已經拿掉"""
    assert client.post("/api/delete/experiments", json={"ids": [1]}).status_code in (404, 405)


# ===== 429 連續輸錯密碼 (Rate Limiting) =====
def _wrong(c):
    return c.get("/api/experiments", headers=basic_auth("wrong-password-000"))


def test_five_wrong_passwords_then_429(anon):
    for _ in range(auth.MAX_FAILS):
        assert _wrong(anon).status_code == 401
    r = anon.get("/api/experiments", headers=basic_auth())   # 冷卻中, 密碼對了也不行
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0
    assert "分鐘後再試" in r.json()["error"]


def test_four_wrong_then_correct_resets(anon):
    for _ in range(auth.MAX_FAILS - 1):
        _wrong(anon)
    assert anon.get("/api/experiments", headers=basic_auth()).status_code == 200   # 輸對就歸零
    for _ in range(auth.MAX_FAILS - 1):
        assert _wrong(anon).status_code == 401
    assert anon.get("/api/experiments", headers=basic_auth()).status_code == 200


def test_no_password_does_not_count(anon):
    """沒送密碼 (瀏覽器還沒跳出密碼框) 不算輸錯"""
    for _ in range(auth.MAX_FAILS * 2):
        assert anon.get("/api/experiments").status_code == 401
    assert anon.get("/api/experiments", headers=basic_auth()).status_code == 200


def test_lock_is_per_ip(fake_db):
    attacker = TestClient(app, client=("10.0.0.66", 50000))
    for _ in range(auth.MAX_FAILS):
        _wrong(attacker)
    assert attacker.get("/api/experiments", headers=basic_auth()).status_code == 429
    me = TestClient(app, client=("10.0.0.1", 50000))
    assert me.get("/api/experiments", headers=basic_auth()).status_code == 200


def test_lock_expires(anon, monkeypatch):
    for _ in range(auth.MAX_FAILS):
        _wrong(anon)
    assert anon.get("/api/experiments", headers=basic_auth()).status_code == 429
    later = time.monotonic() + auth.LOCK_SECONDS + 1
    monkeypatch.setattr(auth.time, "monotonic", lambda: later)
    assert anon.get("/api/experiments", headers=basic_auth()).status_code == 200


# ===== /health 健康檢查 (不用密碼) =====
def test_health_ok_without_password(anon, monkeypatch):
    monkeypatch.setattr(db, "ping", lambda: True)
    r = anon.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": "ok"}


def test_health_db_down_503(anon):
    """測試用的 DATABASE_URL 指到不存在的位置, 真的去連會失敗 → 503 (幾秒內就回應, 不會卡住)"""
    started = time.monotonic()
    r = anon.get("/health")
    assert r.status_code == 503
    assert r.json()["database"] == "down"
    assert time.monotonic() - started < 10


def test_health_with_proxy_prefix(monkeypatch):
    """經過反向代理時網址可能還帶著前綴 (/s113321017/health), 一樣不用密碼"""
    monkeypatch.setattr(auth, "ROOT_PATH", "/s113321017")
    assert auth.is_public({"method": "GET", "path": "/s113321017/health"})
    assert auth.is_public({"method": "GET", "path": "/health"})
    assert not auth.is_public({"method": "GET", "path": "/s113321017/api/experiments"})
    assert not auth.is_public({"method": "GET", "path": "/other/health"})


def test_health_only_get(anon):
    """只有 GET / HEAD 不用密碼, 其他方法一樣要密碼"""
    assert anon.post("/health").status_code == 401


def test_health_not_blocked_by_lock(anon, monkeypatch):
    monkeypatch.setattr(db, "ping", lambda: True)
    for _ in range(auth.MAX_FAILS):
        _wrong(anon)
    assert anon.get("/api/experiments", headers=basic_auth()).status_code == 429
    assert anon.get("/health").status_code == 200


def test_other_pages_still_need_password(anon):
    """/health 開放不影響其他網址"""
    assert anon.get("/healthz").status_code == 401
    assert anon.get("/api/health").status_code == 401
