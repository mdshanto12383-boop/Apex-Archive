"""Optional local polling Telegram status bot for Apex Archive (/check and /chack)."""
import os
import time
import requests

from scripts.live_status_checker import audit


def format_report(data: dict) -> str:
    yt_ok = sum(1 for v in data["youtube"].values() if v.get("ok"))
    fb_ok = sum(1 for v in data["facebook"].values() if v.get("valid") and v.get("expires_at") == 0)
    lines = [
        "<b>Apex Archive — Live System Status</b>",
        f"• YouTube: <b>{yt_ok}/7 OK</b>",
        f"• Facebook: <b>{fb_ok}/7 Permanent OK</b>",
        f"• Supabase: <b>{'OK' if data['supabase'] else 'FAIL'}</b>",
        f"• Telegram: <b>{'OK' if data['telegram'] else 'FAIL'}</b>",
    ]
    return "\n".join(lines)


def poll() -> None:
    tok = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_allowed = os.getenv("TELEGRAM_CHAT_ID", "")
    if not tok:
        raise RuntimeError("TELEGRAM_BOT_TOKEN missing")
    offset = 0
    while True:
        try:
            r = requests.get(
                f"https://api.telegram.org/bot{tok}/getUpdates",
                params={"offset": offset, "timeout": 25},
                timeout=35,
            ).json()
            for u in r.get("result", []):
                offset = u["update_id"] + 1
                msg = u.get("message") or {}
                cid = str((msg.get("chat") or {}).get("id", ""))
                text = (msg.get("text") or "").strip().lower()
                if chat_allowed and cid != chat_allowed:
                    continue
                if text in ("/check", "/chack", "/status"):
                    requests.post(
                        f"https://api.telegram.org/bot{tok}/sendMessage",
                        data={"chat_id": cid, "text": format_report(audit()), "parse_mode": "HTML"},
                        timeout=20,
                    )
        except Exception:
            time.sleep(5)


if __name__ == "__main__":
    poll()
