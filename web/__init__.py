"""
實驗平台的後端 API (FastAPI)。入口是 web/main.py, 啟動用專案根目錄的 app.py 或 run.bat。
畫面在 webui/ (純 HTML / CSS / JS), 用 fetch 呼叫這裡的 /api 拿 JSON。
    main.py          建立 FastAPI app、掛 router、錯誤處理、提供 webui/ 靜態網頁
    auth.py          登入: 一個 middleware 檢查密碼 (HTTP Basic, .env 的 APP_PASSWORD)
    common.py        共用的路徑、工具函式 (影片讀取、JSON 檔、CSV 匯出、選取實驗、錯誤回應)
    jobs.py          背景執行實驗 (GPU 一次只跑一個)
    settings.py      網頁共用常數 (/api/meta)、模型路徑設定、預設標定
    experiments.py   建立 / 檢視 / 停止 / 重跑 / 刪除實驗、違規標註
    compare.py       比較多個實驗、CSV 匯出
    videos.py        影片與真值、標註違規畫面 (img)
    calibration.py   相機標定
"""
