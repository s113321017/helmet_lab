-- 最小授權: 建兩個資料庫帳號, 取代直接用 postgres 超級使用者連線
--   helmet_owner = 擁有資料表 / VIEW / FUNCTION, 只在改資料庫結構時用 (python -m core.db init)
--   helmet_app   = 網站平常連線用, 只能讀寫資料、呼叫函式, 不能建表、刪表、改結構
-- 執行方式 (只需要一次, 要用 postgres 執行, 而且要連到 helmet_lab 這個資料庫):
--   "%PGBIN%\psql.exe" -h localhost -p 5433 -U postgres -d helmet_lab -f core/roles.sql
-- 這個檔案不放密碼; 執行完在 psql 裡用 \password helmet_owner、\password helmet_app 設定 (輸入時不會顯示, 也不會留在檔案裡)

-- ===== 1. 建帳號 (還沒設密碼前不能登入) =====
CREATE ROLE helmet_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE ROLE helmet_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;

-- ===== 2. 誰可以連 helmet_lab: 只開放這兩個帳號 (預設 PUBLIC = 所有帳號都能連) =====
REVOKE CONNECT, TEMPORARY ON DATABASE helmet_lab FROM PUBLIC;
GRANT CONNECT ON DATABASE helmet_lab TO helmet_owner, helmet_app;

-- ===== 3. public schema: owner 可以在裡面建東西, app 只能使用 =====
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO helmet_owner;
GRANT USAGE ON SCHEMA public TO helmet_app;

-- ===== 4. 現有的資料表 / VIEW / FUNCTION 改成 helmet_owner 擁有 =====
-- 不能用 REASSIGN OWNED BY postgres (postgres 也擁有系統物件, PostgreSQL 會拒絕), 所以只改 public 裡 helmet 自己的東西
-- 資料表改擁有者時, 它的 SERIAL 序號 (sequence) 會一起改
DO $$
DECLARE obj record;
BEGIN
    FOR obj IN SELECT c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = 'public' AND c.relkind IN ('r', 'v')        -- r = 資料表, v = VIEW
    LOOP
        IF obj.relkind = 'r' THEN
            EXECUTE format('ALTER TABLE public.%I OWNER TO helmet_owner', obj.relname);
        ELSE
            EXECUTE format('ALTER VIEW public.%I OWNER TO helmet_owner', obj.relname);
        END IF;
    END LOOP;
    FOR obj IN SELECT p.oid::regprocedure AS fn FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
               WHERE n.nspname = 'public'
    LOOP
        EXECUTE format('ALTER FUNCTION %s OWNER TO helmet_owner', obj.fn);
    END LOOP;
END $$;

-- ===== 5. helmet_app 只拿到網站需要的權限 =====
-- 讀寫資料 (core/db.py 會 SELECT / INSERT / UPDATE / DELETE), 不給 TRUNCATE、不給改結構
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO helmet_app;
-- 新增資料時 SERIAL 自動編號要用到序號
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO helmet_app;
-- create_run、add_record、add_img、set_video_gt、video_id
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO helmet_app;

-- ===== 6. 以後 helmet_owner 新建的資料表 / 序號 / 函式, 自動給 helmet_app 同樣的權限 =====
-- (schema.sql 每次會先刪掉 VIEW 再重建, 重建的 VIEW 也會自動拿到 SELECT)
ALTER DEFAULT PRIVILEGES FOR ROLE helmet_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO helmet_app;
ALTER DEFAULT PRIVILEGES FOR ROLE helmet_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO helmet_app;
ALTER DEFAULT PRIVILEGES FOR ROLE helmet_owner IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO helmet_app;

-- ===== 7. 檢查 (執行完看結果) =====
-- 擁有者應該都是 helmet_owner
SELECT c.relname AS 名稱, CASE c.relkind WHEN 'r' THEN '資料表' WHEN 'v' THEN 'VIEW' WHEN 'S' THEN '序號' END AS 種類,
       pg_get_userbyid(c.relowner) AS 擁有者
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'v', 'S') ORDER BY 2, 1;
