"""Helper to exchange short-lived FB User token into Never-Expiring Permanent Page Tokens (expires_at=0)."""
import os
import requests

from engine.config import FACEBOOK_GRAPH_VERSION, LANGUAGE_ORDER, get_channel_cfg


def verify_all_pages() -> None:
    app_id = os.getenv("FB_APP_ID", "")
    app_sec = os.getenv("FB_APP_SECRET", "")
    app_tok = f"{app_id}|{app_sec}"
    for lang in LANGUAGE_ORDER:
        cfg = get_channel_cfg(lang)
        pid = os.getenv(cfg["fb_page_id_env"], cfg.get("fb_page_id", ""))
        ptok = os.getenv(cfg["fb_token_env"], "")
        if not (pid and ptok):
            print(f"[{lang}] MISSING env vars")
            continue
        dbg = requests.get(
            f"https://graph.facebook.com/{FACEBOOK_GRAPH_VERSION}/debug_token",
            params={"input_token": ptok, "access_token": app_tok},
            timeout=20,
        ).json().get("data", {})
        print(
            f"[{lang}] id={pid} | valid={dbg.get('is_valid')} | expires_at={dbg.get('expires_at')} "
            f"| scopes={','.join(dbg.get('scopes', []))}"
        )


if __name__ == "__main__":
    verify_all_pages()
