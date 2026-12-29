import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Any, Optional
from zoneinfo import ZoneInfo

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config" / "channels.json"
DATA_DIR = ROOT_DIR / "data"
LOCAL_DB_PATH = DATA_DIR / "local_db.json"
RECENT_THUMBS_PATH = DATA_DIR / "recent_thumbnails.json"
ASSETS_DIR = ROOT_DIR / "assets"
WATERMARK_PATH = ASSETS_DIR / "watermark.png"
SFX_DIR = ROOT_DIR / "sfx"
FONTS_DIR = ROOT_DIR / "fonts"
TEMP_DIR = ROOT_DIR / "temp"
OUTPUT_DIR = ROOT_DIR / "output"

# Strict platform policy flags
ENABLE_YOUTUBE_AUTO_COMMENT = False
FACEBOOK_GRAPH_VERSION = "v21.0"
YOUTUBE_CATEGORY_ID = "28"  # Science & Technology

# Gemini model chain (tested live)
GEMINI_MODEL_CHAIN = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
]

# Auto-DST IANA timezone publish slots (local time 08:00 - 22:00)
NATIVE_PUBLISH_SLOTS: Dict[str, Dict[str, Any]] = {
    "ja": {"tz": "Asia/Tokyo", "short_1": "10:00", "short_2": "15:00", "long": "20:00"},
    "ko": {"tz": "Asia/Seoul", "short_1": "10:30", "short_2": "15:30", "long": "20:30"},
    "de": {"tz": "Europe/Berlin", "short_1": "09:00", "short_2": "14:00", "long": "19:30"},
    "fr": {"tz": "Europe/Paris", "short_1": "09:30", "short_2": "14:30", "long": "20:00"},
    "pt": {"tz": "America/Sao_Paulo", "short_1": "08:30", "short_2": "13:30", "long": "19:30"},
    "es": {"tz": "America/Mexico_City", "short_1": "08:30", "short_2": "13:30", "long": "19:00"},
    "en": {"tz": "America/New_York", "short_1": "09:00", "short_2": "14:00", "long": "19:30"},
}

LANGUAGE_ORDER = ["en", "es", "de", "fr", "pt", "ja", "ko"]

FORMAT_SPECS: Dict[str, Dict[str, Any]] = {
    "short": {
        "width": 1080,
        "height": 1920,
        "fps": 60,
        "min_duration": 40,
        "max_duration": 80,
        "target_duration": 55,
        "min_words": 95,
        "max_words": 115,
        "scene_count": 11,
        "is_vertical": True,
    },
    "medium": {
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "min_duration": 480,
        "max_duration": 720,
        "target_duration": 600,
        "min_words": 1200,
        "max_words": 1800,
        "scene_count": 24,
        "is_vertical": False,
    },
    "deep_dive": {
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "min_duration": 1800,
        "max_duration": 2400,
        "target_duration": 2100,
        "min_words": 4500,
        "max_words": 6000,
        "scene_count": 48,
        "is_vertical": False,
    },
}


def load_channels_config() -> Dict[str, Any]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def get_channel_cfg(lang: str) -> Dict[str, Any]:
    data = load_channels_config()
    return data["channels"][lang]


def compute_next_publish_time_utc(
    lang: str,
    slot_name: str,
    now_utc: Optional[datetime] = None,
    min_lead_minutes: int = 25,
) -> datetime:
    """Compute the next safe Auto-DST publish time in UTC for the given language & slot.
    If today's slot has already passed or has <25 minutes remaining, shifts to tomorrow.
    """
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    slot_info = NATIVE_PUBLISH_SLOTS[lang]
    tz = ZoneInfo(slot_info["tz"])
    hh_mm = slot_info.get(slot_name, slot_info["short_1"])
    hour, minute = [int(x) for x in hh_mm.split(":")]

    local_now = now_utc.astimezone(tz)
    candidate = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate - local_now < timedelta(minutes=min_lead_minutes):
        candidate = (local_now + timedelta(days=1)).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
    return candidate.astimezone(timezone.utc)


def format_bd_day_label(dt_utc: datetime) -> str:
    """Return Asia/Dhaka clean label matching reference dashboard: 'আজ 8:00 PM' or 'কাল 1:00 AM'."""
    bd_tz = ZoneInfo("Asia/Dhaka")
    now_bd = datetime.now(timezone.utc).astimezone(bd_tz)
    target_bd = dt_utc.astimezone(bd_tz)
    if target_bd.date() == now_bd.date():
        day_word = "আজ"
    elif target_bd.date() == (now_bd + timedelta(days=1)).date():
        day_word = "কাল"
    else:
        day_word = target_bd.strftime("%d %b")
    hour_12 = target_bd.strftime("%I").lstrip("0") or "12"
    minute = target_bd.strftime("%M")
    ampm = target_bd.strftime("%p")
    return f"{day_word} {hour_12}:{minute} {ampm}"


def ensure_dirs() -> None:
    for d in (DATA_DIR, TEMP_DIR, OUTPUT_DIR, ASSETS_DIR, FONTS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def get_env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()
