"""Загрузка настроек Гравиона из папки config/ и файла .env."""
import json
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
WEB_DIR = ROOT / "web"

load_dotenv(ROOT / ".env")

MODEL = os.getenv("GRAVION_MODEL", "claude-sonnet-5-5")
EFFORT = os.getenv("GRAVION_EFFORT", "low")
HOST = "127.0.0.1"  # только локально: сервер управляет ПК, в сеть его не открываем
PORT = int(os.getenv("GRAVION_PORT", "8765"))


def load_settings() -> dict:
    return json.loads((CONFIG_DIR / "settings.json").read_text(encoding="utf-8"))


def load_system_prompt() -> str:
    personality = (CONFIG_DIR / "personality.md").read_text(encoding="utf-8")
    creator = (CONFIG_DIR / "creator.md").read_text(encoding="utf-8")
    return f"{personality}\n\n{creator}"


def has_api_key() -> bool:
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    return bool(key) and not key.startswith("sk-ant-ВСТАВЬ")
