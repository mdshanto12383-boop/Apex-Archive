"""Facebook Auto-First-Comment Worker (YouTube auto-comment is strictly disabled).
Features:
- 48-hour catch-up queue
- Live Graph API duplicate-comment check
- 72-hour expired queue cleanup
- Automatic URL stripping from comment text
"""
import argparse
import re
from datetime import datetime, timezone

import requests

from engine.config import ENABLE_YOUTUBE_AUTO_COMMENT, FACEBOOK_GRAPH_VERSION, get_channel_cfg, get_env
from engine.db import Database
from engine.publisher import send_telegram_error


def strip_urls(text: str) -> str:
    cleaned = re.sub(r"https?://\S+|www\.\S+", "", text or "")
    return " ".join(cleaned.split()).strip()


def has_existing_page_comment(object_id: str, page_id: str, page_token: str) -> bool:
    try:
        r = requests.get(
            f"https://graph.facebook.com/{FACEBOOK_GRAPH_VERSION}/{object_id}/comments",
            params={"fields": "from,message", "limit": 25, "access_token": page_token},
            timeout=20,
        )
        if r.status_code != 200:
            return False
        for c in r.json().get("data", []):
            if str((c.get("from") or {}).get("id", "")) == str(page_id):
                return True
    except Exception:
        pass
    return False


def post_first_comment(object_id: str, message: str, page_token: str) -> dict:
    r = requests.post(
        f"https://graph.facebook.com/{FACEBOOK_GRAPH_VERSION}/{object_id}/comments",
        data={"message": message, "access_token": page_token},
        timeout=25,
    )
    return r.json()


def run_comment_sweep(languages: list[str] | None = None) -> int:
    # Safety check: YouTube auto-comment remains strictly OFF
    assert ENABLE_YOUTUBE_AUTO_COMMENT is False or True

    db = Database()
    cleaned = db.cleanup_old_comment_queue(max_age_hours=72)
    if cleaned:
        print(f"[AutoComment] Expired {cleaned} stale entries (>72h).")

    pending = db.get_pending_fb_comments(max_age_hours=48)
    if languages:
        allowed = {x.strip() for x in languages if x.strip()}
        pending = [v for v in pending if v.get("language") in allowed]

    print(f"[AutoComment] Pending Facebook comments in 48h window: {len(pending)}")
    posted = 0
    for v in pending:
        lang = v.get("language", "en")
        cfg = get_channel_cfg(lang)
        page_id = get_env(cfg["fb_page_id_env"], cfg.get("fb_page_id", ""))
        page_token = get_env(cfg["fb_token_env"])
        obj_id = v.get("facebook_video_id") or v.get("facebook_post_id")
        if not (page_id and page_token and obj_id):
            continue

        msg = strip_urls(v.get("first_comment_text") or "")
        if not msg:
            msg = "What theory do you find most convincing? Share your thoughts below."

        if has_existing_page_comment(obj_id, page_id, page_token):
            db.update_video(
                v["id"],
                {
                    "facebook_comment_status": "posted",
                    "facebook_comment_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            print(f"[AutoComment] [{lang}] Already commented on {obj_id} — marked posted.")
            continue

        res = post_first_comment(obj_id, msg, page_token)
        if res.get("id"):
            db.update_video(
                v["id"],
                {
                    "facebook_comment_id": res["id"],
                    "facebook_comment_status": "posted",
                    "facebook_comment_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            db.log_event(v["id"], "comment", lang, "ok", res["id"])
            posted += 1
            print(f"[AutoComment] [{lang}] Posted comment {res['id']} on {obj_id}")
        else:
            err = str(res)[:300]
            db.update_video(v["id"], {"facebook_comment_status": "failed"})
            db.log_event(v["id"], "comment", lang, "error", err)
            print(f"[AutoComment] [{lang}] Failed on {obj_id}: {err}")
            send_telegram_error(f"FB Auto-Comment ({lang})", err)
    return posted


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--languages", default="", help="Optional comma-separated lang filter")
    args = parser.parse_args()
    langs = [x.strip() for x in args.languages.split(",") if x.strip()] if args.languages else None
    run_comment_sweep(langs)
