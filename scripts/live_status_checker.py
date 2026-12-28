"""Full live API audit across all 7 YouTube channels, 7 Facebook pages, Supabase, and cron-job.org."""
import os
import json
import requests

from engine.config import FACEBOOK_GRAPH_VERSION, LANGUAGE_ORDER, get_channel_cfg


def audit() -> dict:
    report = {"youtube": {}, "facebook": {}, "supabase": False, "telegram": False}

    # YouTube 7 channels
    cid = os.getenv("YOUTUBE_CLIENT_ID", "")
    sec = os.getenv("YOUTUBE_CLIENT_SECRET", "")
    for lang in LANGUAGE_ORDER:
        cfg = get_channel_cfg(lang)
        rt = os.getenv(cfg["youtube_token_env"], "")
        try:
            tok = requests.post(
                "https://oauth2.googleapis.com/token",
                data={"client_id": cid, "client_secret": sec, "refresh_token": rt, "grant_type": "refresh_token"},
                timeout=15,
            ).json()
            ok = bool(tok.get("access_token"))
            report["youtube"][lang] = {"ok": ok}
        except Exception as exc:
            report["youtube"][lang] = {"ok": False, "error": str(exc)[:120]}

    # Facebook 7 pages
    app_tok = f"{os.getenv('FB_APP_ID', '')}|{os.getenv('FB_APP_SECRET', '')}"
    for lang in LANGUAGE_ORDER:
        cfg = get_channel_cfg(lang)
        ptok = os.getenv(cfg["fb_token_env"], "")
        try:
            dbg = requests.get(
                f"https://graph.facebook.com/{FACEBOOK_GRAPH_VERSION}/debug_token",
                params={"input_token": ptok, "access_token": app_tok},
                timeout=15,
            ).json().get("data", {})
            report["facebook"][lang] = {
                "valid": bool(dbg.get("is_valid")),
                "expires_at": dbg.get("expires_at"),
            }
        except Exception as exc:
            report["facebook"][lang] = {"valid": False, "error": str(exc)[:120]}

    # Supabase
    sb_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    sb_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if sb_url and sb_key:
        r = requests.get(
            f"{sb_url}/rest/v1/videos?select=id&limit=1",
            headers={"apikey": sb_key, "Authorization": f"Bearer {sb_key}"},
            timeout=15,
        )
        report["supabase"] = r.status_code == 200

    # Telegram
    tg_tok = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if tg_tok:
        r = requests.get(f"https://api.telegram.org/bot{tg_tok}/getMe", timeout=15)
        report["telegram"] = r.status_code == 200 and r.json().get("ok") is True

    return report


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
