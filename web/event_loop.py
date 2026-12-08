"""
uvicorn 的事件迴圈: Windows 上改用 SelectorEventLoop (app.py 用 loop="web.event_loop:selector_loop_factory")
uvicorn 在 Windows 預設用 ProactorEventLoop, 瀏覽器中途切斷連線時 (影片預覽讀到一半就停、換頁)
會印出一大串 ConnectionResetError [WinError 10054]; 沒有影響, 但 log 很吵。Selector 不會有這個問題。
(這個程式沒有用 asyncio 開子程序, 所以不需要 Proactor)
"""

import asyncio


def selector_loop_factory():
    """uvicorn 會直接呼叫這個函式建立事件迴圈 (自訂的 loop 不像內建的 "asyncio" 會多包一層)"""
    return asyncio.SelectorEventLoop()
