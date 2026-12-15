-- helmet_lab 資料庫結構: 資料表、索引、VIEW、FUNCTION
-- 用 python -m core.db init 執行 (helmet_owner 帳號, 改了這個檔案之後要跑一次); 全部都是 IF NOT EXISTS / CREATE OR REPLACE / 先刪再建,
-- 重複執行不會出錯, 也不會動到已經存在的資料

CREATE TABLE IF NOT EXISTS batch (
    bid SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT,
    res JSONB                       -- 批次彙總結果
);
CREATE TABLE IF NOT EXISTS model (
    mid SERIAL PRIMARY KEY,
    weights TEXT NOT NULL UNIQUE,   -- 安全帽模型權重路徑
    note TEXT
);
CREATE TABLE IF NOT EXISTS video (
    vid SERIAL PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,      -- test_videos/ 底下的檔名
    fps DOUBLE PRECISION
);
CREATE TABLE IF NOT EXISTS type (
    cid SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS calib (
    calid SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT,
    matrix JSONB NOT NULL,           -- 3x3 homography (畫面像素 → 路面公尺)
    points JSONB,                    -- 標定點: image_points / world_points / point_labels / reprojected / errors_m / image_size
    tests JSONB NOT NULL DEFAULT '[]',   -- 兩點距離測試紀錄
    rms DOUBLE PRECISION,            -- 標定點回推誤差 RMS (公尺)
    image TEXT,                      -- 參考圖檔名 (data/homography/ 底下)
    source TEXT, note TEXT
);
CREATE TABLE IF NOT EXISTS run (
    run_id SERIAL PRIMARY KEY,
    vid INTEGER NOT NULL REFERENCES video(vid),
    mid INTEGER REFERENCES model(mid),
    bid INTEGER REFERENCES batch(bid) ON DELETE SET NULL,
    name TEXT,
    params JSONB NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',   -- queued / running / done / stopped / failed
    progress DOUBLE PRECISION DEFAULT 0,
    created_at TEXT, started_at TEXT, finished_at TEXT,
    total_frames INTEGER, processed_frames INTEGER,
    elapsed_sec DOUBLE PRECISION, avg_ms_per_frame DOUBLE PRECISION, avg_track_ms DOUBLE PRECISION,
    avg_plate_ms DOUBLE PRECISION, avg_ocr_ms DOUBLE PRECISION,
    output_video TEXT,
    log TEXT,                        -- 執行紀錄檔路徑
    error TEXT,
    notes TEXT,
    UNIQUE (run_id, vid)             -- 給 ri 的複合外鍵參照
);
CREATE TABLE IF NOT EXISTS track (
    track_id SERIAL PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES run(run_id) ON DELETE CASCADE,
    tid INTEGER NOT NULL,            -- ByteTrack 編號, 每個 run 從 1 開始
    class_name TEXT, first_sec DOUBLE PRECISION, last_sec DOUBLE PRECISION, frames INTEGER,
    avg_speed_kmh DOUBLE PRECISION, max_speed_kmh DOUBLE PRECISION,
    UNIQUE (run_id, tid)
);
CREATE TABLE IF NOT EXISTS record (
    rid SERIAL PRIMARY KEY,
    track_id INTEGER NOT NULL REFERENCES track(track_id) ON DELETE CASCADE,
    cid INTEGER NOT NULL REFERENCES type(cid),
    time_sec DOUBLE PRECISION, frame_idx INTEGER,
    confidence DOUBLE PRECISION,     -- 偵測信心值
    crop_path TEXT, plate_img TEXT,  -- 違規車輛截圖、車牌放大截圖
    clip_path TEXT,                  -- 超速影片片段 (經過測速區的時段前後)
    plate_raw TEXT, plate_fixed TEXT, plate_conf DOUBLE PRECISION, is_clean BOOLEAN, warnings TEXT,
    speed_kmh DOUBLE PRECISION,
    gt_label TEXT,     -- NULL 未標註 / tp 正確 / fp 誤報 / dup 同一台車重複計數
    gt_plate TEXT,     -- 人工確認的正確車牌
    note TEXT
);
CREATE TABLE IF NOT EXISTS vt (
    vid INTEGER NOT NULL REFERENCES video(vid) ON DELETE CASCADE,
    cid INTEGER NOT NULL REFERENCES type(cid),
    gt_count INTEGER NOT NULL,
    PRIMARY KEY (vid, cid)
);
CREATE TABLE IF NOT EXISTS img (
    iid SERIAL PRIMARY KEY,
    vid INTEGER NOT NULL REFERENCES video(vid) ON DELETE CASCADE,
    frame_idx INTEGER NOT NULL,
    bbox JSONB,
    gt_ans TEXT,
    UNIQUE (iid, vid)                -- 給 ri 的複合外鍵參照
);
CREATE TABLE IF NOT EXISTS ri (
    run_id INTEGER NOT NULL,
    iid INTEGER NOT NULL,
    vid INTEGER NOT NULL,
    pred JSONB,
    PRIMARY KEY (run_id, iid),
    FOREIGN KEY (run_id, vid) REFERENCES run(run_id, vid) ON DELETE CASCADE,
    FOREIGN KEY (iid, vid) REFERENCES img(iid, vid) ON DELETE CASCADE
);
ALTER TABLE record ADD COLUMN IF NOT EXISTS clip_path TEXT;
ALTER TABLE run ADD COLUMN IF NOT EXISTS calid INTEGER REFERENCES calib(calid);   -- 沒開測速 = NULL
CREATE INDEX IF NOT EXISTS idx_run_bid ON run(bid);
CREATE INDEX IF NOT EXISTS idx_record_track ON record(track_id);
CREATE INDEX IF NOT EXISTS idx_img_vid ON img(vid);

-- ===== VIEW: 跨表 JOIN 寫在資料庫, Python 只要 SELECT * FROM xxx_view WHERE ... =====
-- 欄位用舊版名稱 (id、video、batch...), web/ 的 API 和網頁不用改; 每次啟動先刪再建, 改欄位也不會卡住
DROP VIEW IF EXISTS run_view, record_view, img_view, pred_view, gt_view;
-- 實驗: run + 影片、模型、批次、標定名稱 (params 裡多一個 calib = 標定名稱, 沒開測速是空字串)
CREATE VIEW run_view AS
SELECT r.run_id AS id, r.name, b.name AS batch, v.path AS video, v.fps, m.weights AS model,
       r.params || jsonb_build_object('calib', COALESCE(cal.name, '')) AS params, r.calid, r.status, r.progress,
       r.created_at, r.started_at, r.finished_at, r.total_frames, r.processed_frames, r.elapsed_sec,
       r.avg_ms_per_frame, r.avg_track_ms, r.avg_plate_ms, r.avg_ocr_ms, r.output_video, r.log, r.error, r.notes
FROM run r
JOIN video v ON v.vid = r.vid
LEFT JOIN model m ON m.mid = r.mid
LEFT JOIN batch b ON b.bid = r.bid
LEFT JOIN calib cal ON cal.calid = r.calid;
-- 違規紀錄: record + 所屬實驗與追蹤編號 (track)、違規類型名稱 (type)
CREATE VIEW record_view AS
SELECT rec.rid AS id, t.run_id AS experiment_id, rec.time_sec, rec.frame_idx, c.name AS violation_type,
       t.tid AS track_id, rec.confidence AS det_conf, rec.plate_raw, rec.plate_fixed, rec.plate_conf,
       rec.is_clean, rec.warnings, rec.speed_kmh, rec.crop_path AS vehicle_img, rec.plate_img, rec.clip_path,
       rec.gt_label AS label, rec.gt_plate AS plate_gt, rec.note
FROM record rec
JOIN track t ON t.track_id = rec.track_id
JOIN type c ON c.cid = rec.cid;
-- 標註畫面: img + 影片檔名, 時間 = frame_idx / fps (frame_idx 跟 processor 一樣從 1 開始)
CREATE VIEW img_view AS
SELECT i.iid, v.path AS video, i.frame_idx, i.bbox, i.gt_ans,
       ROUND((i.frame_idx / v.fps)::numeric, 2)::float AS time_sec
FROM img i JOIN video v ON v.vid = i.vid;
-- 每個實驗 × 它那支影片的每張標註畫面 + 比對結果 (pred 是 NULL = 實驗跑完之後才標註的)
CREATE VIEW pred_view AS
SELECT r.run_id, i.iid, i.frame_idx, i.bbox, i.gt_ans, ri.pred,
       ROUND((i.frame_idx / v.fps)::numeric, 2)::float AS time_sec
FROM run r
JOIN video v ON v.vid = r.vid
JOIN img i ON i.vid = r.vid
LEFT JOIN ri ON ri.iid = i.iid AND ri.run_id = r.run_id;
-- 影片真值: 每支影片每種違規實際有幾台
CREATE VIEW gt_view AS
SELECT v.path AS video, c.name AS violation_type, vt.gt_count
FROM vt JOIN video v ON v.vid = vt.vid JOIN type c ON c.cid = vt.cid;

-- ===== FUNCTION: 跨表新增在資料庫裡一次做完 (一個 function 呼叫 = 一個交易, 中途出錯全部取消) =====
-- 影片檔名 → vid, 還沒有就新增 (其他 function 共用)
CREATE OR REPLACE FUNCTION video_id(p_path TEXT) RETURNS INTEGER LANGUAGE sql AS $$
    INSERT INTO video (path) VALUES (p_path)
    ON CONFLICT (path) DO UPDATE SET path = EXCLUDED.path RETURNING vid;
$$;

-- 建立實驗: video、model、batch 沒有就新增, 再新增 run; p_calib = 標定名稱 (沒開測速傳 NULL)
-- p_log_path 裡的 {id} 換成新的實驗編號; 回傳實驗編號
CREATE OR REPLACE FUNCTION create_run(p_name TEXT, p_video TEXT, p_params JSONB, p_batch TEXT, p_calib TEXT,
                                      p_created_at TEXT, p_log_path TEXT) RETURNS INTEGER LANGUAGE plpgsql AS $$
DECLARE
    v_calid INTEGER; v_mid INTEGER; v_bid INTEGER; v_run INTEGER;
BEGIN
    IF p_calib IS NOT NULL THEN
        SELECT calid INTO v_calid FROM calib WHERE name = p_calib;
        IF v_calid IS NULL THEN
            RAISE EXCEPTION '找不到相機標定: %', p_calib;
        END IF;
    END IF;
    IF NULLIF(p_params->>'helmet_model_path', '') IS NOT NULL THEN
        INSERT INTO model (weights) VALUES (p_params->>'helmet_model_path')
        ON CONFLICT (weights) DO UPDATE SET weights = EXCLUDED.weights RETURNING mid INTO v_mid;
    END IF;
    IF p_batch IS NOT NULL THEN
        INSERT INTO batch (name, created_at) VALUES (p_batch, p_created_at)
        ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING bid INTO v_bid;
    END IF;
    INSERT INTO run (vid, mid, bid, calid, name, params, status, created_at)
    VALUES (video_id(p_video), v_mid, v_bid, v_calid, p_name, p_params, 'queued', p_created_at)
    RETURNING run_id INTO v_run;
    UPDATE run SET log = replace(p_log_path, '{id}', v_run::TEXT) WHERE run_id = v_run;
    RETURN v_run;
END $$;

-- 寫入一筆違規: track 沒有就先建一列空的 (違規在實驗跑完、寫入完整 track 之前就會出現), 再新增 record; 回傳 rid
CREATE OR REPLACE FUNCTION add_record(p_run INTEGER, p_tid INTEGER, p_type TEXT, p_time_sec DOUBLE PRECISION,
        p_frame_idx INTEGER, p_conf DOUBLE PRECISION, p_crop TEXT, p_plate_img TEXT, p_clip TEXT,
        p_plate_raw TEXT, p_plate_fixed TEXT, p_plate_conf DOUBLE PRECISION, p_is_clean BOOLEAN,
        p_warnings TEXT, p_speed DOUBLE PRECISION) RETURNS INTEGER LANGUAGE plpgsql AS $$
DECLARE
    v_track INTEGER; v_rid INTEGER;
BEGIN
    INSERT INTO track (run_id, tid) VALUES (p_run, p_tid)
    ON CONFLICT (run_id, tid) DO UPDATE SET tid = EXCLUDED.tid RETURNING track_id INTO v_track;
    INSERT INTO record (track_id, cid, time_sec, frame_idx, confidence, crop_path, plate_img, clip_path,
                        plate_raw, plate_fixed, plate_conf, is_clean, warnings, speed_kmh)
    VALUES (v_track, (SELECT cid FROM type WHERE name = p_type), p_time_sec, p_frame_idx, p_conf, p_crop,
            p_plate_img, p_clip, p_plate_raw, p_plate_fixed, p_plate_conf, p_is_clean, p_warnings, p_speed)
    RETURNING rid INTO v_rid;
    RETURN v_rid;
END $$;

-- 影片真值: 填數字 = 新增或更新, NULL = 刪除 (不適用); 影片沒有就新增
CREATE OR REPLACE FUNCTION set_video_gt(p_video TEXT, p_type TEXT, p_count INTEGER) RETURNS VOID
LANGUAGE plpgsql AS $$
BEGIN
    IF p_count IS NULL THEN
        DELETE FROM vt USING video v, type c
        WHERE vt.vid = v.vid AND vt.cid = c.cid AND v.path = p_video AND c.name = p_type;
    ELSE
        INSERT INTO vt (vid, cid, gt_count)
        VALUES (video_id(p_video), (SELECT cid FROM type WHERE name = p_type), p_count)
        ON CONFLICT (vid, cid) DO UPDATE SET gt_count = EXCLUDED.gt_count;
    END IF;
END $$;

-- 新增標註畫面: 影片沒有就新增, 有給 fps 就更新影片的 fps, 再新增 img; 回傳 iid
CREATE OR REPLACE FUNCTION add_img(p_video TEXT, p_frame_idx INTEGER, p_bbox JSONB, p_gt_ans TEXT,
                                   p_fps DOUBLE PRECISION) RETURNS INTEGER LANGUAGE plpgsql AS $$
DECLARE
    v_vid INTEGER := video_id(p_video); v_iid INTEGER;
BEGIN
    IF p_fps > 0 THEN
        UPDATE video SET fps = p_fps WHERE vid = v_vid;
    END IF;
    INSERT INTO img (vid, frame_idx, bbox, gt_ans) VALUES (v_vid, p_frame_idx, p_bbox, p_gt_ans)
    RETURNING iid INTO v_iid;
    RETURN v_iid;
END $$;
