"""
PostgreSQL 資料庫: 每次實驗的參數、結果、違規紀錄、人工標註都存在資料庫 helmet_lab
連線字串從 .env (或環境變數) 的 DATABASE_URL 讀取, 例如 postgresql://postgres:密碼@localhost:5432/helmet_lab
資料庫結構 (資料表、VIEW、FUNCTION) 在 core/schema.sql, 用 python -m core.db init 套用; 指標計算在 core/metrics.py
帳號 (最小授權, 見 core/roles.sql): 網站平常用 helmet_app (DATABASE_URL, 只能讀寫資料),
    建表 / 改結構用 helmet_owner (DATABASE_OWNER_URL, 只有 python -m core.db init 會用到)

資料表:
    batch    批次 (一次送出多個實驗)
    model    安全帽模型版本 (權重路徑)
    video    影片 (test_videos/ 底下的檔名 + fps)
    type     違規類型 (no_helmet / illegal_motorcycle_entry / speeding)
    run      每一次實驗 (一支影片 × 一組參數), 屬於 video / model / batch
    track    run 裡的每台車 (tid = ByteTrack 編號, 每個 run 從 1 開始, 所以 (run_id, tid) 才唯一)
    record   違規紀錄, 掛在 track 底下 + 人工標註 (gt_label: tp 正確 / fp 誤報 / dup 重複計數, gt_plate 正確車牌)
    vt       每支影片每種違規實際有幾台 (人工數的真值),用來算 recall
    calib    相機標定 (homography 矩陣、標定點、距離測試); run.calid 是有開測速的實驗用的標定
    img      從影片切出的單人裁切圖 + 人工真值 gt_ans
    ri       run 對 img 的預測; 多存 vid 用複合外鍵保證 run 和 img 是同一支影片

對外函式回傳的欄位名稱維持舊版 (experiments / violations / tracks) 的命名, web/ 的 API 和網頁不用改。
"""

import os
import threading
from datetime import datetime

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .config import BASE_DIR, env
from .pipeline import VIOLATION_TYPES

DATA_DIR = os.path.join(BASE_DIR, "data")
EXPERIMENTS_DIR = os.path.join(DATA_DIR, "experiments")
CALIB_DIR = os.path.join(DATA_DIR, "homography")   # 標定參考圖
SCHEMA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")

_RUN_COLS = {"name", "params", "status", "progress", "created_at", "started_at", "finished_at", "total_frames",
             "processed_frames", "elapsed_sec", "avg_ms_per_frame", "avg_track_ms", "avg_plate_ms", "avg_ocr_ms",
             "output_video", "log", "error", "notes"}

LABELS = {"tp": "正確", "fp": "誤報", "dup": "重複"}


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


_pool = None
_pool_lock = threading.Lock()


def connect(timeout=None):
    """從連線池取一條連線; 用法 `with connect() as conn:`, 區塊結束自動 commit 並還給連線池
    timeout: 最多等幾秒拿到連線 (None = 連線池預設的 30 秒)"""
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                url = env("DATABASE_URL")
                if not url:
                    raise RuntimeError("找不到 DATABASE_URL, 請在 .env 設定, 例如 "
                                       "postgresql://postgres:密碼@localhost:5432/helmet_lab")
                _pool = ConnectionPool(url, min_size=1, max_size=10, open=True,
                                       kwargs={"row_factory": dict_row})
    return _pool.connection(timeout=timeout)


def ping(timeout=3):
    """/health 用: 資料庫 timeout 秒內連得上、能執行 SELECT 1 就回傳 True"""
    try:
        with connect(timeout) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _add_violation_types(conn):
    conn.cursor().executemany("INSERT INTO type (name) VALUES (%s) ON CONFLICT (name) DO NOTHING",
                              [(vt,) for vt in VIOLATION_TYPES])


def init_db():
    """網站啟動時呼叫: 確認資料表已經建好 (不會建表, 網站的帳號 helmet_app 沒有建表權限)"""
    os.makedirs(EXPERIMENTS_DIR, exist_ok=True)
    with connect() as conn:
        found = conn.execute("SELECT to_regclass('public.run') AS t, to_regclass('public.gt_view') AS v").fetchone()
        if found["t"] is None or found["v"] is None:
            raise RuntimeError("資料表還沒建立或不完整, 請先執行: python -m core.db init")
        _add_violation_types(conn)


def apply_schema():
    """
    執行 core/schema.sql 建立 / 更新資料表、VIEW、FUNCTION (python -m core.db init)
    用 .env 的 DATABASE_OWNER_URL (helmet_owner, 資料表的擁有者) 連線; 改了 schema.sql 之後要跑一次
    """
    url = env("DATABASE_OWNER_URL")
    if not url:
        raise RuntimeError("找不到 DATABASE_OWNER_URL, 請在 .env 設定 (helmet_owner 的連線字串)")
    with open(SCHEMA_FILE, encoding="utf-8") as f:
        schema = f.read()
    with psycopg.connect(url) as conn:   # 區塊結束自動 commit; 中途出錯整個 rollback
        conn.execute(schema)
        _add_violation_types(conn)


_CALIB_POINT_KEYS = ("image_points", "world_points", "point_labels", "reprojected", "errors_m", "image_size",
                     "rect")   # rect = 用兩條線標定時的 {w: 兩線間距, l: 第一條線長度}; 自由點選沒有


def _insert_calib(conn, name, d):
    points = {k: d[k] for k in _CALIB_POINT_KEYS if d.get(k) is not None}
    return conn.execute(
        "INSERT INTO calib (name, created_at, matrix, points, tests, rms, image, source, note) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING calid",
        (name, d.get("created_at"), Jsonb(d["matrix"]), Jsonb(points) if points else None,
         Jsonb(d.get("tests") or []), d.get("rms_m"), d.get("image"), d.get("source"), d.get("note"))
    ).fetchone()["calid"]


def experiment_dir(exp_id):
    return os.path.join(EXPERIMENTS_DIR, str(exp_id))


def _log_path(exp_id):
    return os.path.join(experiment_dir(exp_id), "log.txt")


def _exp_dict(row):
    if row is None:
        return None
    return dict(row)


# ===== experiments (run) =====
def create_experiment(name, video, params, batch=None):
    """params["calib"] 是標定名稱, 存成 run.calid (沒開測速就不存); 跨表新增由資料庫 function create_run 做"""
    params = dict(params)
    calib = params.pop("calib", None) if params.get("speed_enabled") else None
    params.pop("calib", None)
    try:
        with connect() as conn:
            return conn.execute(
                "SELECT create_run(%s::text, %s::text, %s, %s::text, %s::text, %s::text, %s::text) AS id",
                (name, video, Jsonb(params), batch or None, calib or None, now(), _log_path("{id}"))
            ).fetchone()["id"]
    except psycopg.errors.RaiseException as e:   # function 裡的 RAISE EXCEPTION (找不到標定)
        raise ValueError(e.diag.message_primary) from None


def get_experiment(exp_id):
    with connect() as conn:
        return _exp_dict(conn.execute("SELECT * FROM run_view WHERE id=%s", (exp_id,)).fetchone())


def list_experiments(ids=None, batch=None):
    sql, args = "SELECT * FROM run_view", []
    if ids:
        sql += " WHERE id = ANY(%s)"
        args = [list(ids)]
    elif batch:
        sql += " WHERE batch=%s"
        args = [batch]
    with connect() as conn:
        rows = conn.execute(sql + " ORDER BY id DESC", args).fetchall()
    return [_exp_dict(r) for r in rows]


def update_experiment(exp_id, **fields):
    fps = fields.pop("fps", None)   # fps 是影片的屬性, 存在 video 表
    unknown = set(fields) - _RUN_COLS
    if unknown:
        raise ValueError(f"run 沒有這些欄位: {', '.join(sorted(unknown))}")
    with connect() as conn:
        if fields:
            cols = ", ".join(f"{k}=%s" for k in fields)
            values = [Jsonb(v) if k == "params" else v for k, v in fields.items()]
            conn.execute(f"UPDATE run SET {cols} WHERE run_id=%s", (*values, exp_id))
        if fps is not None:
            conn.execute("UPDATE video SET fps=%s WHERE vid=(SELECT vid FROM run WHERE run_id=%s)", (fps, exp_id))


def delete_experiment(exp_id):
    with connect() as conn:
        conn.execute("DELETE FROM run WHERE run_id=%s", (exp_id,))


def violation_counts():
    """每個實驗各違規類型的數量 {exp_id: {violation_type: n}}"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT experiment_id, violation_type, COUNT(*) n FROM record_view GROUP BY 1, 2").fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["experiment_id"], {})[r["violation_type"]] = r["n"]
    return out


# ===== violations (record) / tracks =====
def add_violation(exp_id, rec):
    """track + record 由資料庫 function add_record 一次寫入"""
    with connect() as conn:
        conn.execute(
            "SELECT add_record(%s::int, %s::int, %s::text, %s::float8, %s::int, %s::float8, %s::text, %s::text, "
            "%s::text, %s::text, %s::text, %s::float8, %s::boolean, %s::text, %s::float8)",
            (exp_id, rec["track_id"], rec["violation_type"], rec.get("time_sec"),
             rec.get("frame_idx"), rec.get("det_conf"), rec.get("vehicle_img"), rec.get("plate_img"),
             rec.get("clip_path"),
             rec.get("plate_raw"), rec.get("plate_fixed"), rec.get("plate_conf"), rec.get("is_clean"),
             rec.get("warnings"), rec.get("speed_kmh")))


def list_violations(exp_id):
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM record_view WHERE experiment_id=%s ORDER BY time_sec, id", (exp_id,)).fetchall()]


_LABEL_COLS = {"label": "gt_label", "plate_gt": "gt_plate", "note": "note"}


def update_violation(vid, fields):
    allowed = {k: (v if v != "" else None) for k, v in fields.items() if k in _LABEL_COLS}
    if "plate_gt" in allowed and allowed["plate_gt"]:
        allowed["plate_gt"] = allowed["plate_gt"].strip().upper()
    if not allowed:
        return
    cols = ", ".join(f"{_LABEL_COLS[k]}=%s" for k in allowed)
    with connect() as conn:
        conn.execute(f"UPDATE record SET {cols} WHERE rid=%s", (*allowed.values(), vid))


def add_tracks(exp_id, track_rows):
    with connect() as conn:
        conn.cursor().executemany(
            "INSERT INTO track (run_id, tid, class_name, first_sec, last_sec, frames, avg_speed_kmh, max_speed_kmh) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (run_id, tid) DO UPDATE SET "
            "class_name=EXCLUDED.class_name, first_sec=EXCLUDED.first_sec, last_sec=EXCLUDED.last_sec, "
            "frames=EXCLUDED.frames, avg_speed_kmh=EXCLUDED.avg_speed_kmh, max_speed_kmh=EXCLUDED.max_speed_kmh",
            [(exp_id, t["track_id"], t["class_name"], t["first_sec"], t["last_sec"], t["frames"],
              t["avg_speed_kmh"], t["max_speed_kmh"]) for t in track_rows])


def list_tracks(exp_id):
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT track_id AS id, run_id AS experiment_id, tid AS track_id, class_name, first_sec, last_sec, "
            "frames, avg_speed_kmh, max_speed_kmh FROM track WHERE run_id=%s ORDER BY tid", (exp_id,)).fetchall()]


# ===== 相機標定 (calib) =====
def _calib_dict(row):
    """攤平成跟舊版標定 json 檔一樣的欄位, 網頁和 pipeline 不用管 points 包在哪"""
    if row is None:
        return None
    d = dict(row)
    d.update(d.pop("points") or {})
    d["rms_m"] = d.pop("rms")
    return d


def list_calibrations():
    """所有標定, 新的在前; 多一個 runs = 用這個標定測速的實驗數"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT c.*, (SELECT COUNT(*) FROM run r WHERE r.calid = c.calid) runs FROM calib c "
            "ORDER BY c.created_at DESC NULLS LAST, c.calid DESC").fetchall()
    return [_calib_dict(r) for r in rows]


def get_calibration(name=None, calid=None):
    with connect() as conn:
        row = conn.execute("SELECT * FROM calib WHERE " + ("calid=%s" if calid is not None else "name=%s"),
                           (calid if calid is not None else name,)).fetchone()
    return _calib_dict(row)


def calibration_exists(name):
    with connect() as conn:
        return conn.execute("SELECT EXISTS (SELECT 1 FROM calib WHERE name=%s) ok", (name,)).fetchone()["ok"]


def add_calibration(name, record):
    """record 欄位同 _calib_dict; 名稱重複會丟 psycopg.errors.UniqueViolation"""
    with connect() as conn:
        return _insert_calib(conn, name, record)


def add_calibration_test(name, test):
    """附加一筆距離測試, 回傳全部測試 (找不到標定回傳 None)"""
    with connect() as conn:
        row = conn.execute("UPDATE calib SET tests = tests || %s WHERE name=%s RETURNING tests",
                           (Jsonb([test]), name)).fetchone()
    return row["tests"] if row else None


def calibration_users(name):
    """用這個標定測速的實驗 [{"id", "name"}]"""
    with connect() as conn:
        return conn.execute("SELECT id, name FROM run_view WHERE params->>'calib'=%s ORDER BY id", (name,)).fetchall()


def delete_calibration(name):
    with connect() as conn:
        conn.execute("DELETE FROM calib WHERE name=%s", (name,))


# ===== 影片真值 (vt) =====
def get_video_gt(video):
    with connect() as conn:
        rows = conn.execute(
            "SELECT violation_type, gt_count FROM gt_view WHERE video=%s", (video,)).fetchall()
    return {r["violation_type"]: r["gt_count"] for r in rows}


def set_video_gt(video, vtype, count):
    """count = None 代表不適用 (刪除); 由資料庫 function set_video_gt 做"""
    with connect() as conn:
        conn.execute("SELECT set_video_gt(%s::text, %s::text, %s::int)", (video, vtype, count))


# ===== 裁切圖 (img) / 預測 (ri) =====

def add_img(video, frame_idx, bbox=None, gt_ans=None, fps=None):
    """video + img 由資料庫 function add_img 一次寫入"""
    with connect() as conn:
        return conn.execute(
            "SELECT add_img(%s::text, %s::int, %s, %s::text, %s::float8) AS iid",
            (video, frame_idx, Jsonb(bbox) if bbox is not None else None, gt_ans, fps or None)
        ).fetchone()["iid"]


def get_img(iid):
    with connect() as conn:
        row = conn.execute("SELECT * FROM img_view WHERE iid=%s", (iid,)).fetchone()
    return dict(row) if row else None


def select_view(view, column, value, order):
    """SELECT * FROM <view> WHERE <column> = 值 ORDER BY <order>; 給通用的讀 view API 用
    view、欄位名稱一定要來自呼叫端的白名單 (web/main.py 的 VIEWS), 不能直接放使用者輸入的字"""
    query = sql.SQL("SELECT * FROM {} WHERE {} = %s ORDER BY {}").format(
        sql.Identifier(view), sql.Identifier(column), sql.SQL(", ").join(map(sql.Identifier, order)))
    with connect() as conn:
        return [dict(r) for r in conn.execute(query, (value,)).fetchall()]


def list_imgs(video):
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM img_view WHERE video=%s ORDER BY frame_idx, iid", (video,)).fetchall()]


def img_counts():
    """每支影片有幾張標註畫面 {video: n}"""
    with connect() as conn:
        rows = conn.execute("SELECT video, COUNT(*) n FROM img_view GROUP BY 1").fetchall()
    return {r["video"]: r["n"] for r in rows}


def delete_img(iid):
    with connect() as conn:
        conn.execute("DELETE FROM img WHERE iid=%s", (iid,))


def list_predictions(exp_id):
    """這個實驗的影片的所有標註畫面 + 比對結果 (pred 是 None = 實驗跑完之後才標註的)"""
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT iid, frame_idx, bbox, gt_ans, pred, time_sec FROM pred_view "
            "WHERE run_id=%s ORDER BY frame_idx, iid", (exp_id,)).fetchall()]


def add_prediction(exp_id, iid, pred):
    """vid 取 run 的影片; img 不是同一支影片的話複合外鍵會擋下來 (psycopg.errors.ForeignKeyViolation)"""
    with connect() as conn:
        conn.execute(
            "INSERT INTO ri (run_id, iid, vid, pred) SELECT run_id, %s, vid, %s FROM run WHERE run_id=%s "
            "ON CONFLICT (run_id, iid) DO UPDATE SET pred = EXCLUDED.pred",
            (iid, Jsonb(pred), exp_id))


if __name__ == "__main__":
    import sys
    if sys.argv[1:] != ["init"]:
        raise SystemExit("用法: python -m core.db init   (用 helmet_owner 執行 core/schema.sql)")
    apply_schema()
    print("已套用 core/schema.sql")
