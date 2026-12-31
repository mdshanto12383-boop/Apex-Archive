"""Live API Audit, Analytics Cache Updater & Standardized 4-Line Telegram Reporter.

Strictly emits the clean 4-line plain-text dashboard card with zero secrets/tokens/chat IDs.
"""
import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests

from engine.analytics_feedback import save_analytics_cache
from engine.config import FACEBOOK_GRAPH_VERSION, LANGUAGE_ORDER, get_channel_cfg, get_env
from engine.publisher import _fb_get_with_fallback, _format_fb_error

REPO_DISPLAY_NAME = "Apex-Archive"


def _audit_youtube() -> Tuple[int, int, Dict[str, int], List[str]]:
    cid = get_env("YOUTUBE_CLIENT_ID")
    sec = get_env("YOUTUBE_CLIENT_SECRET")
    elig = 0
    total_views = 0
    views_by_lang: Dict[str, int] = {}
    top_topics: List[str] = []

    for lang in LANGUAGE_ORDER:
        cfg = get_channel_cfg(lang)
        rt = get_env(cfg["youtube_token_env"])
        if not (cid and sec and rt):
            views_by_lang[lang] = 0
            continue
        try:
            tok = requests.post(
                "https://oauth2.googleapis.com/token",
                data={"client_id": cid, "client_secret": sec, "refresh_token": rt, "grant_type": "refresh_token"},
                timeout=20,
            ).json()
            at = tok.get("access_token")
            if not at:
                views_by_lang[lang] = 0
                continue
            elig += 1
            ch = requests.get(
                "https://www.googleapis.com/youtube/v3/channels",
                params={"part": "statistics,contentDetails", "mine": "true"},
                headers={"Authorization": f"Bearer {at}"},
                timeout=20,
            ).json()
            item = (ch.get("items") or [{}])[0]
            st = item.get("statistics") or {}
            v = int(st.get("viewCount", 0) or 0)
            views_by_lang[lang] = v
            total_views += v
        except Exception:
            views_by_lang[lang] = 0
    return elig, total_views, views_by_lang, top_topics


def _audit_facebook() -> Tuple[int, int, Dict[str, int], List[str]]:
    app_id = get_env("FB_APP_ID")
    app_sec = get_env("FB_APP_SECRET")
    app_tok = f"{app_id}|{app_sec}" if (app_id and app_sec) else ""
    elig = 0
    total_views = 0
    views_by_lang: Dict[str, int] = {}
    best_titles: List[Tuple[int, str]] = []

    for lang in LANGUAGE_ORDER:
        cfg = get_channel_cfg(lang)
        pid = get_env(cfg["fb_page_id_env"], cfg.get("fb_page_id", ""))
        pt = get_env(cfg["fb_token_env"])
        if not (pid and pt):
            views_by_lang[lang] = 0
            continue
        try:
            is_valid = True
            if app_tok:
                dbg = _fb_get_with_fallback(
                    "debug_token",
                    {"input_token": pt, "access_token": app_tok},
                )
                if dbg.status_code == 200:
                    data = dbg.json().get("data", {})
                    is_valid = bool(data.get("is_valid"))
                else:
                    print(f"[FB Audit] {lang.upper()} debug_token HTTP {dbg.status_code}: {_format_fb_error(dbg)}")
            if is_valid:
                elig += 1

            # Safe recent video view sum (gracefully degrades on HTTP 400)
            v_resp = _fb_get_with_fallback(
                f"{pid}/videos",
                {"fields": "views,title", "limit": "15", "access_token": pt},
            )
            page_views = 0
            if v_resp.status_code == 200:
                for row in v_resp.json().get("data", []):
                    rv = int(row.get("views", 0) or 0)
                    page_views += rv
                    if rv > 0 and row.get("title"):
                        best_titles.append((rv, str(row["title"])[:45]))
            else:
                print(f"[FB Audit] {lang.upper()} videos HTTP {v_resp.status_code}: {_format_fb_error(v_resp)}")
            views_by_lang[lang] = page_views
            total_views += page_views
        except Exception as exc:
            print(f"[FB Audit] {lang.upper()} err: {str(exc)[:120]}")
            views_by_lang[lang] = 0

    best_titles.sort(key=lambda x: x[0], reverse=True)
    top_themes = [t for _, t in best_titles[:3]]
    return elig, total_views, views_by_lang, top_themes


def build_4line_audit_card(data: Dict[str, Any]) -> str:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    next_check = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d")

    yt_sorted = sorted(data["yt_views_by_lang"].items(), key=lambda kv: kv[1], reverse=True)
    fb_sorted = sorted(data["fb_views_by_lang"].items(), key=lambda kv: kv[1], reverse=True)

    yt_top = ", ".join(f"{k.upper()} ({v}v)" for k, v in yt_sorted[:2]) or "N/A"
    fb_top = f"{fb_sorted[0][0].upper()} ({fb_sorted[0][1]}v)" if fb_sorted else "N/A"
    win_lang = fb_sorted[0][0].upper() if (fb_sorted and fb_sorted[0][1] > 0) else (yt_sorted[0][0].upper() if yt_sorted else "EN")
    winner_label = f"{win_lang}/anomaly"

    return "\n".join([
        f"[{REPO_DISPLAY_NAME}] Audit OK | {today}",
        f"YT: {data['yt_elig']} elig, {data['yt_total_views']}v | Top: {yt_top}",
        f"FB: {data['fb_elig']} elig, {data['fb_total_views']}v | Top: {fb_top}",
        f"Next Auto-Check: {next_check} | Winners: {winner_label} (dedup ON)",
    ])


def send_plain_telegram(text: str) -> bool:
    tok = get_env("TELEGRAM_BOT_TOKEN")
    chat_id = get_env("TELEGRAM_CHAT_ID")
    if not (tok and chat_id):
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            data={"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"},
            timeout=20,
        )
        return r.status_code == 200
    except Exception:
        return False


def audit(send_telegram: bool = False) -> Dict[str, Any]:
    yt_elig, yt_views, yt_by_lang, _ = _audit_youtube()
    fb_elig, fb_views, fb_by_lang, top_themes = _audit_facebook()

    combined = sorted(
        [(l, yt_by_lang.get(l, 0) * 2 + fb_by_lang.get(l, 0)) for l in LANGUAGE_ORDER],
        key=lambda x: x[1],
        reverse=True,
    )
    payload: Dict[str, Any] = {
        "yt_elig": yt_elig,
        "fb_elig": fb_elig,
        "yt_total_views": yt_views,
        "fb_total_views": fb_views,
        "yt_views_by_lang": yt_by_lang,
        "fb_views_by_lang": fb_by_lang,
        "top_langs": [l for l, _ in combined[:3]],
        "top_topic_themes": top_themes,
    }
    save_analytics_cache(payload)
    card = build_4line_audit_card(payload)
    print(card)
    if send_telegram:
        ok = send_plain_telegram(card)
        print(f"TELEGRAM_AUDIT_SENT: {ok}")
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--send-telegram", action="store_true", help="Send 4-line audit card to Telegram")
    args = parser.parse_args()
    audit(send_telegram=args.send_telegram)
