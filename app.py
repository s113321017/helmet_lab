"""
實驗平台網頁介面 (FastAPI + Uvicorn)
------------------------------------------------
啟動:
    conda activate helmet
    python app.py          (或直接雙擊 run.bat)
等於 uvicorn web.main:app --host <HOST> --port <PORT>, HOST / PORT 從 .env 讀 (預設 0.0.0.0:7777)
然後打開瀏覽器 http://127.0.0.1:7777 (架在反向代理後面就是 https://<網域>/<ROOT_PATH>/)

功能:
    - 選影片、調參數建立實驗 (數值欄位輸入 "0.2,0.3,0.4" 會自動展開成多個實驗做參數掃描)
    - 實驗在背景依序執行 (GPU 一次只跑一個),結果存進 PostgreSQL (DATABASE_URL)
    - 在實驗頁面標註每筆違規 正確/誤報/重複、填正確車牌 → 自動算 precision / recall / 車牌準確率
    - 影片頁面填每支影片的實際違規數 (真值) → 算 recall; 暫停影片框出違規畫面 → 檢查實驗有沒有抓到
    - 比較多個實驗的參數差異與指標,匯出 CSV 做圖表
    - 要先輸入密碼才能使用 (.env 的 APP_PASSWORD, 瀏覽器會跳出帳號密碼框)

後端 API 在 web/ (說明見 web/__init__.py), 畫面在 webui/
"""

import sys

from core.config import env

if __name__ == "__main__":
    try:
        import torch, ultralytics  # noqa: F401
        import uvicorn
    except ImportError as e:
        raise SystemExit(f"缺少套件 ({e})。目前的 Python: {sys.executable}\n"
                         "請先執行 conda activate helmet,或直接雙擊 run.bat")
    host, port = env("HOST", "0.0.0.0"), int(env("PORT", "7777"))
    print(f"實驗平台已啟動: http://{'127.0.0.1' if host == '0.0.0.0' else host}:{port}/")
    # 不能開 reload / 多個 workers: 每個程序都會啟動一個背景執行緒, 同時搶 GPU
    # loop: Windows 改用 Selector 事件迴圈, 瀏覽器中途切斷連線時不會一直印 WinError 10054 (見 web/event_loop.py)
    uvicorn.run("web.main:app", host=host, port=port, workers=1, proxy_headers=True,
                loop="web.event_loop:selector_loop_factory",
                forwarded_allow_ips=env("FORWARDED_ALLOW_IPS", "127.0.0.1"))
