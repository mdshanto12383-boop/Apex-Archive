"""Interactive helper to verify/refresh YouTube OAuth tokens for all 7 Apex Archive channels."""
import os
import urllib.parse
import requests

from engine.config import LANGUAGE_ORDER, get_channel_cfg

SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]


def build_auth_url(client_id: str, redirect_uri: str = "http://localhost:8080") -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "access_type": "offline",
        "prompt": "consent",
        "scope": " ".join(SCOPES),
    }
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)


def verify_all_channels() -> None:
    cid = os.getenv("YOUTUBE_CLIENT_ID", "")
    sec = os.getenv("YOUTUBE_CLIENT_SECRET", "")
    for lang in LANGUAGE_ORDER:
        cfg = get_channel_cfg(lang)
        rt = os.getenv(cfg["youtube_token_env"], "")
        if not (cid and sec and rt):
            print(f"[{lang}] MISSING env vars")
            continue
        tok = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": cid,
                "client_secret": sec,
                "refresh_token": rt,
                "grant_type": "refresh_token",
            },
            timeout=20,
        ).json()
        if "access_token" not in tok:
            print(f"[{lang}] FAIL: {tok}")
            continue
        ch = requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {tok['access_token']}"},
            timeout=20,
        ).json()
        item = (ch.get("items") or [{}])[0]
        print(f"[{lang}] OK | id={item.get('id')} | title={item.get('snippet', {}).get('title')}")


if __name__ == "__main__":
    verify_all_channels()
