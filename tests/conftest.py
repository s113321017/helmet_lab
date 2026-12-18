"""
API 測試的共用設定: 假的資料庫 + 測試用密碼, 不會碰到真的 PostgreSQL、影片檔或 GPU

執行: python -m pytest
    - 密碼、資料庫連線在 import 網站程式「之前」就先設好 (core.config 只會補上還沒設定的值, 不會覆蓋)
    - DATABASE_URL 指到不存在的位置: 萬一有哪支 API 漏改成假資料庫, 會直接失敗, 不會動到真資料
    - TestClient 不用 with 開啟, 所以不會跑 lifespan (不建表、不啟動背景執行實驗的執行緒)
"""

import base64
import os

import pytest

PASSWORD = "test-password-123456"
os.environ["APP_PASSWORD"] = PASSWORD
os.environ["ROOT_PATH"] = ""
os.environ["DATABASE_URL"] = "postgresql://nobody@127.0.0.1:1/not_a_real_db"
os.environ["DATABASE_OWNER_URL"] = os.environ["DATABASE_URL"]

from fastapi.testclient import TestClient  # noqa: E402

from core import db  # noqa: E402
from web import auth, jobs  # noqa: E402
from web.main import app  # noqa: E402


def basic_auth(password=PASSWORD):
    token = base64.b64encode(f"user:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def make_exp(exp_id, status="done"):
    return {"id": exp_id, "name": f"實驗 {exp_id}", "batch": None, "video": "demo.mp4", "status": status,
            "progress": 1, "elapsed_sec": 1.0, "error": None, "created_at": "2026-12-18 12:00", "params": {},
            "log": None}


class FakeDB:
    """只記在記憶體裡的資料: 實驗 1 已完成、2 執行中; 標註畫面 7; 標定 free (沒人用)、used (實驗 1 在用)"""

    def __init__(self):
        self.experiments = {1: make_exp(1), 2: make_exp(2, "running")}
        self.imgs = {7: {"iid": 7, "video": "demo.mp4"}}
        self.calibs = {"free": {"name": "free", "image": None}, "used": {"name": "used", "image": None}}
        self.calib_users = {"used": [{"id": 1, "name": "實驗 1"}]}
        self.queued = []


@pytest.fixture
def fake_db(monkeypatch, tmp_path):
    auth.FAILS.clear()   # 每個測試都從「沒有輸錯過密碼」開始
    fake = FakeDB()
    patches = {
        "get_experiment": lambda exp_id: fake.experiments.get(exp_id),
        "list_experiments": lambda ids=None: [e for i, e in sorted(fake.experiments.items(), reverse=True)
                                              if not ids or i in ids],
        "violation_counts": lambda: {},
        "update_experiment": lambda exp_id, **fields: fake.experiments[exp_id].update(fields),
        "delete_experiment": lambda exp_id: fake.experiments.pop(exp_id),
        "create_experiment": lambda name, video, params, batch: _create(fake, name, video),
        "experiment_dir": lambda exp_id: str(tmp_path / f"exp_{exp_id}"),
        "get_img": lambda iid: fake.imgs.get(iid),
        "delete_img": lambda iid: fake.imgs.pop(iid),
        "get_calibration": lambda name=None, calid=None: fake.calibs.get(name),
        "calibration_users": lambda name: fake.calib_users.get(name, []),
        "delete_calibration": lambda name: fake.calibs.pop(name),
        "now": lambda: "2026-12-18 12:00",
    }
    for name, func in patches.items():
        monkeypatch.setattr(db, name, func)
    monkeypatch.setattr(jobs, "enqueue", fake.queued.append)
    monkeypatch.setattr(jobs, "request_stop", lambda exp_id: None)
    return fake


def _create(fake, name, video):
    new_id = max(fake.experiments) + 1
    fake.experiments[new_id] = {**make_exp(new_id, "queued"), "name": name, "video": video}
    return new_id


@pytest.fixture
def client(fake_db):
    """已經帶好密碼的 client (自己的網頁、curl 這類請求)"""
    return TestClient(app, headers=basic_auth())


@pytest.fixture
def anon(fake_db):
    """沒有帶密碼的 client"""
    return TestClient(app)
