import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from engine.config import (
    ENABLE_YOUTUBE_AUTO_COMMENT,
    FACEBOOK_GRAPH_VERSION,
    YOUTUBE_CATEGORY_ID,
    format_bd_day_label,
    get_channel_cfg,
    get_env,
)
from engine.script_generator import sanitize_youtube_text


FB_GRAPH_VERSION_FALLBACKS = [FACEBOOK_GRAPH_VERSION, "v20.0"]


def _format_fb_error(resp: requests.Response) -> str:
    """Extract non-secret Graph API error code/subcode/message for clean HTTP 400 logging."""
    try:
        err = (resp.json() or {}).get("error") or {}
        code = err.get("code")
        sub = err.get("error_subcode")
        msg = str(err.get("message", ""))[:180]
        return f"code={code} subcode={sub} msg={msg}"
    except Exception:
        return resp.text[:180].replace("\n", " ")


def _fb_get_with_fallback(path: str, params: Dict[str, Any], timeout: int = 20) -> requests.Response:
    """Safe Facebook Graph GET with API version fallback & clean HTTP 400 tolerance."""
    last_resp = None
    for ver in FB_GRAPH_VERSION_FALLBACKS:
        url = f"https://graph.facebook.com/{ver}/{path.lstrip('/')}"
        r = requests.get(url, params=params, timeout=timeout)
        last_resp = r
        if r.status_code == 200:
            return r
        # Retry older version only on deprecated-version / unknown-field style 400 errors
        if r.status_code == 400:
            err_msg = _format_fb_error(r).lower()
            if "deprecated" in err_msg or "version" in err_msg or "nonexisting field" in err_msg:
                continue
        break
    return last_resp


def _trim_tags(tags: List[str], max_tags: int = 20, max_total_chars: int = 500) -> List[str]:
    clean: List[str] = []
    total = 0
    for t in tags:
        s = sanitize_youtube_text(str(t), 60)
        if not s or s.lower() in {x.lower() for x in clean}:
            continue
        add_len = len(s) + (1 if clean else 0)
        if total + add_len > max_total_chars or len(clean) >= max_tags:
            break
        clean.append(s)
        total += add_len
    return clean


def build_youtube_client(lang: str):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    cfg = get_channel_cfg(lang)
    client_id = get_env("YOUTUBE_CLIENT_ID")
    client_secret = get_env("YOUTUBE_CLIENT_SECRET")
    refresh_token = get_env(cfg["youtube_token_env"])
    if not (client_id and client_secret and refresh_token):
        raise RuntimeError(f"Missing YouTube OAuth env vars for {lang}")
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def upload_to_youtube(
    lang: str,
    video_path: Path,
    thumb_path: Optional[Path],
    title: str,
    description: str,
    tags: List[str],
    publish_at_utc: datetime,
    is_short: bool = False,
) -> Dict[str, Any]:
    from googleapiclient.http import MediaFileUpload

    cfg = get_channel_cfg(lang)
    yt = build_youtube_client(lang)

    clean_title = sanitize_youtube_text(title, 100)
    clean_desc = sanitize_youtube_text(description, 4900)
    clean_tags = _trim_tags(tags, max_tags=20, max_total_chars=500)

    body = {
        "snippet": {
            "title": clean_title,
            "description": clean_desc,
            "tags": clean_tags,
            "categoryId": YOUTUBE_CATEGORY_ID,
            "defaultLanguage": cfg["default_language"],
            "defaultAudioLanguage": cfg["default_audio_language"],
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_at_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(str(video_path), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        _, resp = req.next_chunk()

    vid_id = resp["id"]
    if thumb_path and thumb_path.exists() and not is_short:
        try:
            yt.thumbnails().set(videoId=vid_id, media_body=MediaFileUpload(str(thumb_path))).execute()
        except Exception:
            pass

    # Strictly disabled per policy
    if ENABLE_YOUTUBE_AUTO_COMMENT:
        pass

    yt_url = f"https://youtube.com/shorts/{vid_id}" if is_short else f"https://youtu.be/{vid_id}"
    return {"video_id": vid_id, "url": yt_url}


def _fb_upload_reel(page_id: str, page_token: str, video_path: Path, caption: str) -> Dict[str, Any]:
    base = f"https://graph.facebook.com/{FACEBOOK_GRAPH_VERSION}/{page_id}/video_reels"
    # Phase 1: Start upload session
    start = requests.post(
        base,
        data={"upload_phase": "start", "access_token": page_token},
        timeout=30,
    ).json()
    video_id = start.get("video_id")
    upload_url = start.get("upload_url")
    if not video_id or not upload_url:
        raise RuntimeError(f"FB Reel start failed: {start}")

    # Phase 2: Binary upload
    file_size = video_path.stat().st_size
    with open(video_path, "rb") as f:
        up = requests.post(
            upload_url,
            headers={
                "Authorization": f"OAuth {page_token}",
                "offset": "0",
                "file_size": str(file_size),
            },
            data=f,
            timeout=300,
        )
    if up.status_code >= 400:
        raise RuntimeError(f"FB Reel binary upload failed ({up.status_code}): {up.text[:300]}")

    # Phase 3: Finish & publish
    fin = requests.post(
        base,
        data={
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": caption,
            "access_token": page_token,
        },
        timeout=60,
    ).json()
    if not fin.get("success") and "id" not in fin:
        raise RuntimeError(f"FB Reel finish failed: {fin}")
    return {
        "video_id": video_id,
        "post_id": str(fin.get("post_id") or video_id),
        "url": f"https://www.facebook.com/reel/{video_id}",
    }


def _fb_upload_long_video(
    page_id: str,
    page_token: str,
    video_path: Path,
    thumb_path: Optional[Path],
    title: str,
    caption: str,
) -> Dict[str, Any]:
    url = f"https://graph-video.facebook.com/{FACEBOOK_GRAPH_VERSION}/{page_id}/videos"
    file_size = video_path.stat().st_size
    # Resumable start
    start = requests.post(
        url,
        data={"upload_phase": "start", "file_size": str(file_size), "access_token": page_token},
        timeout=30,
    ).json()
    session_id = start.get("upload_session_id")
    video_id = start.get("video_id")
    if not session_id or not video_id:
        raise RuntimeError(f"FB Video start failed: {start}")

    start_offset = int(start.get("start_offset", 0))
    end_offset = int(start.get("end_offset", file_size))
    with open(video_path, "rb") as f:
        while start_offset < end_offset:
            f.seek(start_offset)
            chunk = f.read(end_offset - start_offset)
            tr = requests.post(
                url,
                data={
                    "upload_phase": "transfer",
                    "upload_session_id": session_id,
                    "start_offset": str(start_offset),
                    "access_token": page_token,
                },
                files={"video_file_chunk": ("chunk.mp4", chunk, "application/octet-stream")},
                timeout=300,
            ).json()
            if "error" in tr:
                raise RuntimeError(f"FB Video transfer failed: {tr}")
            start_offset = int(tr.get("start_offset", end_offset))
            end_offset = int(tr.get("end_offset", file_size))

    fin = requests.post(
        url,
        data={
            "upload_phase": "finish",
            "upload_session_id": session_id,
            "title": title[:120],
            "description": caption,
            "access_token": page_token,
        },
        timeout=60,
    ).json()
    if not fin.get("success") and "error" in fin:
        raise RuntimeError(f"FB Video finish failed: {fin}")

    if thumb_path and thumb_path.exists():
        try:
            with open(thumb_path, "rb") as tf:
                requests.post(
                    f"https://graph.facebook.com/{FACEBOOK_GRAPH_VERSION}/{video_id}/thumbnails",
                    data={"is_preferred": "true", "access_token": page_token},
                    files={"source": tf},
                    timeout=60,
                )
        except Exception:
            pass

    return {
        "video_id": video_id,
        "post_id": f"{page_id}_{video_id}",
        "url": f"https://www.facebook.com/{page_id}/videos/{video_id}",
    }


def upload_to_facebook(
    lang: str,
    video_path: Path,
    thumb_path: Optional[Path],
    title: str,
    caption: str,
    is_short: bool = False,
) -> Dict[str, Any]:
    cfg = get_channel_cfg(lang)
    page_id = get_env(cfg["fb_page_id_env"], cfg.get("fb_page_id", ""))
    page_token = get_env(cfg["fb_token_env"])
    if not page_id or not page_token:
        raise RuntimeError(f"Missing Facebook env vars for {lang}")
    if is_short:
        return _fb_upload_reel(page_id, page_token, video_path, caption)
    return _fb_upload_long_video(page_id, page_token, video_path, thumb_path, title, caption)


def send_telegram_html(message: str) -> bool:
    tok = get_env("TELEGRAM_BOT_TOKEN")
    chat_id = get_env("TELEGRAM_CHAT_ID")
    if not tok or not chat_id:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            data={
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            },
            timeout=20,
        )
        return r.status_code == 200
    except Exception:
        return False


def send_telegram_error(context: str, error_text: str) -> None:
    safe_err = error_text.replace("<", "&lt;").replace(">", "&gt;")[:600]
    msg = (
        f"🚨 <b>Apex Archive Alert</b>\n"
        f"<b>Stage:</b> {context}\n"
        f"<code>{safe_err}</code>"
    )
    send_telegram_html(msg)


def send_batch_summary_telegram(
    topic_title: str,
    video_format: str,
    slot_name: str,
    results: List[Dict[str, Any]],
) -> None:
    total = len(results)
    both_ok = sum(1 for r in results if r.get("yt_ok") and r.get("fb_ok"))
    status_badge = f"{both_ok}/{total} OK" if both_ok == total else f"{both_ok}/{total}"

    if video_format == "short":
        fmt_label = "Short #2" if slot_name == "short_2" else "Short #1"
    elif video_format == "deep_dive":
        fmt_label = "Deep-Dive 30-40m"
    else:
        fmt_label = "Long 8-12m"

    durs = [float(r["duration_s"]) for r in results if r.get("duration_s")]
    avg_dur = (sum(durs) / len(durs)) if durs else 0.0
    if video_format == "short":
        dur_str = f"{avg_dur:.1f}s"
    else:
        dur_str = f"{avg_dur / 60.0:.1f}m"

    safe_topic = topic_title.replace("<", "&lt;").replace(">", "&gt;")
    lines = [
        f"<b>Apex Archive — {fmt_label} ({dur_str}) • {status_badge}</b>",
        f"📌 {safe_topic}",
        "",
    ]
    for r in results:
        lang = r["lang"].upper()
        pub_label = format_bd_day_label(r["publish_at_utc"])
        yt_part = f'<a href="{r["yt_url"]}">YT</a>' if r.get("yt_ok") else "YT ❌"
        fb_part = f'<a href="{r["fb_url"]}">FB</a>' if r.get("fb_ok") else "FB ❌"
        lines.append(f"🌐 {lang} — {pub_label} | {yt_part} • {fb_part}")
    send_telegram_html("\n".join(lines))
