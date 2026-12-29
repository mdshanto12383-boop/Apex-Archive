import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import requests

from engine.config import (
    LOCAL_DB_PATH,
    RECENT_THUMBS_PATH,
    ensure_dirs,
    get_env,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Hybrid Supabase REST + local JSON mirror database."""

    def __init__(self) -> None:
        ensure_dirs()
        self.supabase_url = get_env("SUPABASE_URL").rstrip("/")
        self.service_key = get_env("SUPABASE_SERVICE_ROLE_KEY")
        self.use_supabase = bool(self.supabase_url and self.service_key)
        if not LOCAL_DB_PATH.exists():
            self._write_local({"videos": [], "used_topics": [], "publish_logs": []})
        if not RECENT_THUMBS_PATH.exists():
            self._write_json(RECENT_THUMBS_PATH, {"history": []})

    def _headers(self, prefer: str = "return=representation") -> Dict[str, str]:
        return {
            "apikey": self.service_key,
            "Authorization": f"Bearer {self.service_key}",
            "Content-Type": "application/json",
            "Prefer": prefer,
        }

    def _read_json(self, path, default):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

    def _write_json(self, path, data) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _read_local(self) -> Dict[str, Any]:
        return self._read_json(
            LOCAL_DB_PATH, {"videos": [], "used_topics": [], "publish_logs": []}
        )

    def _write_local(self, data: Dict[str, Any]) -> None:
        self._write_json(LOCAL_DB_PATH, data)

    def _sb_get(self, table: str, params: Dict[str, str]) -> Optional[List[Dict[str, Any]]]:
        if not self.use_supabase:
            return None
        try:
            r = requests.get(
                f"{self.supabase_url}/rest/v1/{table}",
                headers=self._headers(),
                params=params,
                timeout=20,
            )
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return None

    def _sb_post(self, table: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not self.use_supabase:
            return None
        try:
            r = requests.post(
                f"{self.supabase_url}/rest/v1/{table}",
                headers=self._headers(),
                json=payload,
                timeout=20,
            )
            if r.status_code in (200, 201):
                rows = r.json()
                return rows[0] if isinstance(rows, list) and rows else payload
        except Exception:
            pass
        return None

    def _sb_patch(self, table: str, match_params: Dict[str, str], payload: Dict[str, Any]) -> bool:
        if not self.use_supabase:
            return False
        try:
            r = requests.patch(
                f"{self.supabase_url}/rest/v1/{table}",
                headers=self._headers("return=minimal"),
                params=match_params,
                json=payload,
                timeout=20,
            )
            return r.status_code in (200, 204)
        except Exception:
            return False

    def get_used_topic_keys(self, limit: int = 200) -> List[str]:
        rows = self._sb_get(
            "used_topics",
            {"select": "topic_key", "order": "used_at.desc", "limit": str(limit)},
        )
        if rows is not None:
            return [r["topic_key"] for r in rows if r.get("topic_key")]
        local = self._read_local()
        return [r["topic_key"] for r in local.get("used_topics", [])][-limit:]

    def is_already_published(self, topic_key: str, language: str, fmt: str) -> bool:
        """Strict zero-duplicate check before rendering/uploading a language."""
        rows = self._sb_get(
            "videos",
            {
                "select": "id,youtube_status,facebook_status",
                "topic_key": f"eq.{topic_key}",
                "language": f"eq.{language}",
                "format": f"eq.{fmt}",
                "limit": "5",
            },
        )
        if rows is not None:
            return any(
                r.get("youtube_status") in ("scheduled", "published")
                or r.get("facebook_status") == "published"
                for r in rows
            )
        local = self._read_local()
        return any(
            v.get("topic_key") == topic_key
            and v.get("language") == language
            and v.get("format") == fmt
            and (
                v.get("youtube_status") in ("scheduled", "published")
                or v.get("facebook_status") == "published"
            )
            for v in local.get("videos", [])
        )

    def mark_topic_used(self, topic_key: str, topic_title: str, fmt: str) -> None:
        now = _utc_now_iso()
        self._sb_post(
            "used_topics",
            {"topic_key": topic_key, "topic_title": topic_title, "format": fmt, "used_at": now},
        )
        local = self._read_local()
        if not any(x.get("topic_key") == topic_key for x in local["used_topics"]):
            local["used_topics"].append(
                {"topic_key": topic_key, "topic_title": topic_title, "format": fmt, "used_at": now}
            )
            if len(local["used_topics"]) > 300:
                local["used_topics"] = local["used_topics"][-300:]
            self._write_local(local)

    def insert_video(self, record: Dict[str, Any]) -> Dict[str, Any]:
        rec = dict(record)
        rec.setdefault("id", str(uuid.uuid4()))
        rec.setdefault("created_at", _utc_now_iso())
        rec["updated_at"] = _utc_now_iso()

        sb_row = self._sb_post("videos", rec)
        if sb_row and sb_row.get("id"):
            rec["id"] = sb_row["id"]

        local = self._read_local()
        local["videos"].append(rec)
        # Keep local DB compact (last 250 records) so repo stays lightweight
        if len(local["videos"]) > 250:
            local["videos"] = local["videos"][-250:]
        self._write_local(local)
        return rec

    def update_video(self, video_id: str, fields: Dict[str, Any]) -> None:
        fields = dict(fields)
        fields["updated_at"] = _utc_now_iso()
        self._sb_patch("videos", {"id": f"eq.{video_id}"}, fields)

        local = self._read_local()
        for item in local["videos"]:
            if item.get("id") == video_id:
                item.update(fields)
                break
        self._write_local(local)

    def log_event(self, video_id: str, platform: str, language: str, status: str, message: str) -> None:
        entry = {
            "video_id": video_id,
            "platform": platform,
            "language": language,
            "status": status,
            "message": message[:1000],
            "created_at": _utc_now_iso(),
        }
        self._sb_post("publish_logs", entry)
        local = self._read_local()
        local["publish_logs"].append(entry)
        if len(local["publish_logs"]) > 500:
            local["publish_logs"] = local["publish_logs"][-500:]
        self._write_local(local)

    def get_pending_fb_comments(self, max_age_hours: int = 48) -> List[Dict[str, Any]]:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
        rows = self._sb_get(
            "videos",
            {
                "select": "*",
                "facebook_status": "eq.published",
                "facebook_comment_status": "in.(pending,failed)",
                "created_at": f"gte.{cutoff}",
                "order": "created_at.asc",
                "limit": "50",
            },
        )
        if rows is not None:
            return rows
        local = self._read_local()
        return [
            v
            for v in local.get("videos", [])
            if v.get("facebook_status") == "published"
            and v.get("facebook_comment_status") in ("pending", "failed")
            and v.get("created_at", "") >= cutoff
        ]

    def cleanup_old_comment_queue(self, max_age_hours: int = 72) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
        local = self._read_local()
        cleaned = 0
        for v in local.get("videos", []):
            if (
                v.get("facebook_comment_status") in ("pending", "failed")
                and v.get("created_at", "") < cutoff
            ):
                v["facebook_comment_status"] = "expired"
                cleaned += 1
        if cleaned:
            self._write_local(local)
        self._sb_patch(
            "videos",
            {
                "facebook_comment_status": "in.(pending,failed)",
                "created_at": f"lt.{cutoff}",
            },
            {"facebook_comment_status": "expired", "updated_at": _utc_now_iso()},
        )
        return cleaned

    def get_recent_thumbnails(self, days: int = 10, limit: int = 10) -> List[Dict[str, Any]]:
        data = self._read_json(RECENT_THUMBS_PATH, {"history": []})
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        items = [x for x in data.get("history", []) if x.get("created_at", "") >= cutoff]
        return items[-limit:]

    def record_thumbnail(
        self, video_id: Optional[str], language: str, bg_hash: str, prompt: str, headline: str
    ) -> None:
        entry = {
            "video_id": video_id,
            "language": language,
            "bg_hash": bg_hash,
            "prompt": prompt[:300],
            "headline": headline[:80],
            "created_at": _utc_now_iso(),
        }
        data = self._read_json(RECENT_THUMBS_PATH, {"history": []})
        history = data.get("history", [])
        history.append(entry)
        data["history"] = history[-100:]
        self._write_json(RECENT_THUMBS_PATH, data)
        if self.use_supabase:
            self._sb_post("thumbnail_history", entry)
