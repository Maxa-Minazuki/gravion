"""Запуск Гравиона: python run.py — поднимает сервер и открывает HUD в браузере."""
import os
import sys
import threading
import time
import webbrowser

import uvicorn

from server.config import HOST, PORT, has_api_key

if __name__ == "__main__":
    if "--app" in sys.argv:
        os.environ["GRAVION_APP"] = "1"  # режим программы: сервер выключится вместе с окном
    url = f"http://{HOST}:{PORT}"
    print("\n  G R A V I O N")
    print(f"  Интерфейс: {url}")
    print("  Режим:", "Claude" if has_api_key() else "демо (ключ Anthropic не найден в .env)")
    print("  Остановить: Ctrl+C\n")
    if "--no-browser" not in sys.argv:
        threading.Thread(target=lambda: (time.sleep(1.5), webbrowser.open(url)), daemon=True).start()
    uvicorn.run("server.main:app", host=HOST, port=PORT, log_level="warning")
