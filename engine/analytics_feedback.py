"""Winner-based feedback engine with anti-duplicate & exploration floor guardrails.

Reads data/analytics_cache.json (populated by scripts/live_status_checker.py).
If missing, stale, or blocked, falls back cleanly to neutral balanced weights.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from engine.config import DATA_DIR, LANGUAGE_ORDER

ANALYTICS_CACHE_PATH = DATA_DIR / "analytics_cache.json"
MAX_CACHE_AGE_DAYS = 14
MIN_EXPLORATION_WEIGHT = 0.25  # Every region retains exploration probability


def load_analytics_cache() -> Dict[str, Any]:
    if not ANALYTICS_CACHE_PATH.exists():
        return {}
    try:
        data = json.loads(ANALYTICS_CACHE_PATH.read_text(encoding="utf-8"))
        ts = data.get("updated_at", "")
        if ts:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if datetime.now(timezone.utc) - dt > timedelta(days=MAX_CACHE_AGE_DAYS):
                return {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_analytics_cache(payload: Dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    data = dict(payload)
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    ANALYTICS_CACHE_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def get_language_weights() -> Dict[str, float]:
    """Return normalized exploration-safe weights per language (neutral 1.0 fallback)."""
    cache = load_analytics_cache()
    if not cache:
        return {lang: 1.0 for lang in LANGUAGE_ORDER}

    yt_views = cache.get("yt_views_by_lang") or {}
    fb_views = cache.get("fb_views_by_lang") or {}
    combined = {
        lang: float(yt_views.get(lang, 0) or 0) * 2.0 + float(fb_views.get(lang, 0) or 0)
        for lang in LANGUAGE_ORDER
    }
    peak = max(combined.values()) if combined else 0.0
    if peak <= 0:
        return {lang: 1.0 for lang in LANGUAGE_ORDER}

    weights: Dict[str, float] = {}
    for lang in LANGUAGE_ORDER:
        ratio = combined[lang] / peak
        # Blend winner bias with guaranteed minimum exploration floor
        weights[lang] = round(MIN_EXPLORATION_WEIGHT + (1.0 - MIN_EXPLORATION_WEIGHT) * ratio, 3)
    return weights


def get_winner_guidance_prompt() -> str:
    """Return a concise non-duplicating creative hint inspired by top-performing themes."""
    cache = load_analytics_cache()
    if not cache:
        return ""
    top_langs = cache.get("top_langs") or []
    top_themes = cache.get("top_topic_themes") or []
    parts: List[str] = []
    if top_langs:
        parts.append(f"strongest audience regions: {', '.join(str(x).upper() for x in top_langs[:3])}")
    if top_themes:
        parts.append(f"winning pattern themes (use NEW original topic, NEVER repeat): {', '.join(str(t)[:60] for t in top_themes[:3])}")
    if not parts:
        return ""
    return "Analytics insight — " + "; ".join(parts) + "."
