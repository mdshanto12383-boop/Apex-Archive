import shutil
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

from engine.audio_mixer import build_mixed_audio
from engine.config import (
    FORMAT_SPECS,
    LANGUAGE_ORDER,
    OUTPUT_DIR,
    TEMP_DIR,
    compute_next_publish_time_utc,
    ensure_dirs,
    get_channel_cfg,
)
from engine.db import Database
from engine.media_fetcher import fetch_scene_visual
from engine.publisher import (
    send_batch_summary_telegram,
    send_telegram_error,
    upload_to_facebook,
    upload_to_youtube,
)
from engine.script_generator import (
    format_fb_caption,
    generate_english_master,
    localize_script,
    pick_unique_topic,
)
from engine.thumbnail_generator import generate_thumbnail
from engine.video_composer import compose_video
from engine.voice_synthesizer import synthesize_scenes_voice

LANG_NAMES = {
    "en": "English",
    "es": "Spanish",
    "de": "German",
    "fr": "French",
    "pt": "Portuguese",
    "ja": "Japanese",
    "ko": "Korean",
}


def _wipe_dir_contents(folder: Path) -> None:
    """Safely remove all temporary/output leftovers so nothing ever accumulates."""
    if not folder.exists():
        return
    for item in folder.iterdir():
        try:
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)
        except Exception:
            pass


def run_batch(
    video_format: str = "short",
    slot_name: str = "short_1",
    languages: Optional[List[str]] = None,
    dry_run: bool = False,
    forced_topic: Optional[str] = None,
) -> Dict[str, Any]:
    ensure_dirs()
    _wipe_dir_contents(TEMP_DIR)
    _wipe_dir_contents(OUTPUT_DIR)
    db = Database()
    langs = languages or LANGUAGE_ORDER
    spec = FORMAT_SPECS[video_format]
    is_short = video_format == "short"

    try:
        used_keys = db.get_used_topic_keys()
        topic = pick_unique_topic(used_keys, video_format, forced_topic=forced_topic)
        print(f"[Pipeline] Selected topic: {topic['topic_title']} ({video_format}/{slot_name})")
        master = generate_english_master(topic, video_format)

        # Shared scene visuals per topic for cost-efficiency & visual cohesion
        shared_img_dir = TEMP_DIR / "shared_visuals" / topic["topic_key"][:24]
        shared_img_dir.mkdir(parents=True, exist_ok=True)
        shared_visuals: List[str] = []
        for idx, sc in enumerate(master["scenes"]):
            img_path = shared_img_dir / f"scene_{idx:03d}.jpg"
            if not img_path.exists():
                fetch_scene_visual(
                    sc.get("visual_prompt", topic["topic_title"]),
                    sc.get("stock_query", "cosmic space mystery"),
                    img_path,
                    spec["width"],
                    spec["height"],
                    prefer_flux=True,
                )
            shared_visuals.append(str(img_path))

        results: List[Dict[str, Any]] = []
        for idx_lang, lang in enumerate(langs):
            if lang not in LANG_NAMES:
                continue
            if idx_lang > 0 and not dry_run:
                # Polite inter-language pacing to prevent Gemini 429 burst throttling
                time.sleep(1.5)
            print(f"\n[Pipeline] === Processing {lang.upper()} ({video_format}) ===")
            work_dir = TEMP_DIR / f"{topic['topic_key'][:16]}_{lang}"
            work_dir.mkdir(parents=True, exist_ok=True)
            out_mp4 = OUTPUT_DIR / f"{topic['topic_key'][:16]}_{lang}_{video_format}.mp4"
            thumb_path = OUTPUT_DIR / f"{topic['topic_key'][:16]}_{lang}_thumb.jpg"

            pub_at_utc = compute_next_publish_time_utc(lang, slot_name if is_short else "long")
            res_entry: Dict[str, Any] = {
                "lang": lang,
                "publish_at_utc": pub_at_utc,
                "yt_ok": False,
                "fb_ok": False,
                "yt_url": "",
                "fb_url": "",
            }

            try:
                if not dry_run and db.is_already_published(topic["topic_key"], lang, video_format):
                    print(f"[Pipeline] SKIP duplicate: {lang} already scheduled/published for {topic['topic_key']}")
                    continue

                loc = localize_script(master, lang, LANG_NAMES[lang])
                for idx, sc in enumerate(loc["scenes"]):
                    sc["image_path"] = shared_visuals[idx % len(shared_visuals)]

                enriched_scenes, total_dur = synthesize_scenes_voice(loc["scenes"], lang, work_dir)
                mixed_wav = work_dir / "mixed.wav"
                build_mixed_audio(
                    [Path(s["audio_path"]) for s in enriched_scenes],
                    [s["duration"] for s in enriched_scenes],
                    loc.get("sfx_mood", "space"),
                    mixed_wav,
                    total_dur,
                    work_dir,
                )

                final_dur = compose_video(
                    enriched_scenes,
                    mixed_wav,
                    loc.get("hook_text", ""),
                    loc.get("era_badge", ""),
                    lang,
                    video_format,
                    work_dir,
                    out_mp4,
                )
                res_entry["duration_s"] = round(final_dur, 2)

                fb_caption = format_fb_caption(
                    loc.get("title", topic["topic_title"]),
                    loc.get("fb_summary", loc.get("description", "")[:220]),
                    loc.get("hashtags", []),
                    lang=lang,
                )

                thumb_meta = generate_thumbnail(
                    db=db,
                    video_id=None,
                    lang=lang,
                    prompt=loc.get("thumbnail_prompt", topic["topic_title"]),
                    stock_query=loc["scenes"][0].get("stock_query", "cosmic mystery"),
                    headline=loc.get("thumbnail_headline", topic["topic_title"][:24]),
                    out_path=thumb_path,
                )

                vid_record = db.insert_video(
                    {
                        "topic_key": topic["topic_key"],
                        "topic_title": topic["topic_title"],
                        "format": video_format,
                        "slot_name": slot_name,
                        "language": lang,
                        "title": loc.get("title", topic["topic_title"]),
                        "description": loc.get("description", ""),
                        "caption": fb_caption,
                        "tags": loc.get("tags", []),
                        "era_badge": loc.get("era_badge", ""),
                        "hook_text": loc.get("hook_text", ""),
                        "first_comment_text": loc.get("first_comment", ""),
                        "duration_seconds": round(final_dur, 2),
                        "scheduled_publish_at": pub_at_utc.isoformat(),
                        "thumbnail_prompt": thumb_meta["prompt"],
                        "thumbnail_bg_hash": thumb_meta["bg_hash"],
                        "thumbnail_headline": thumb_meta["headline"],
                    }
                )
                vid_id = vid_record["id"]

                if not dry_run:
                    # YouTube upload
                    try:
                        yt = upload_to_youtube(
                            lang=lang,
                            video_path=out_mp4,
                            thumb_path=thumb_path if not is_short else None,
                            title=loc.get("title", topic["topic_title"]),
                            description=loc.get("description", ""),
                            tags=loc.get("tags", []),
                            publish_at_utc=pub_at_utc,
                            is_short=is_short,
                        )
                        db.update_video(
                            vid_id,
                            {
                                "youtube_video_id": yt["video_id"],
                                "youtube_url": yt["url"],
                                "youtube_status": "scheduled",
                            },
                        )
                        db.log_event(vid_id, "youtube", lang, "ok", yt["url"])
                        res_entry["yt_ok"] = True
                        res_entry["yt_url"] = yt["url"]
                    except Exception as exc:
                        db.update_video(vid_id, {"youtube_status": "failed", "youtube_error": str(exc)[:500]})
                        db.log_event(vid_id, "youtube", lang, "error", str(exc))
                        send_telegram_error(f"YouTube Upload ({lang})", str(exc))

                    # Facebook upload
                    try:
                        fb = upload_to_facebook(
                            lang=lang,
                            video_path=out_mp4,
                            thumb_path=thumb_path if not is_short else None,
                            title=loc.get("title", topic["topic_title"]),
                            caption=fb_caption,
                            is_short=is_short,
                        )
                        db.update_video(
                            vid_id,
                            {
                                "facebook_video_id": fb["video_id"],
                                "facebook_post_id": fb["post_id"],
                                "facebook_url": fb["url"],
                                "facebook_status": "published",
                            },
                        )
                        db.log_event(vid_id, "facebook", lang, "ok", fb["url"])
                        res_entry["fb_ok"] = True
                        res_entry["fb_url"] = fb["url"]
                    except Exception as exc:
                        db.update_video(vid_id, {"facebook_status": "failed", "facebook_error": str(exc)[:500]})
                        db.log_event(vid_id, "facebook", lang, "error", str(exc))
                        send_telegram_error(f"Facebook Upload ({lang})", str(exc))
                else:
                    res_entry["yt_ok"] = True
                    res_entry["fb_ok"] = True
                    res_entry["yt_url"] = "dry-run"
                    res_entry["fb_url"] = "dry-run"

            except Exception as exc:
                tb = traceback.format_exc()[-400:]
                print(f"[Pipeline] ERROR ({lang}): {exc}")
                send_telegram_error(f"Render Pipeline ({lang}/{video_format})", f"{exc}\n{tb}")
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)
                if not dry_run:
                    for p in (out_mp4, thumb_path, OUTPUT_DIR / f"thumb_bg_{lang}.jpg"):
                        if p.exists():
                            p.unlink(missing_ok=True)
            results.append(res_entry)

        db.mark_topic_used(topic["topic_key"], topic["topic_title"], video_format)
        shutil.rmtree(shared_img_dir, ignore_errors=True)
        if not dry_run:
            _wipe_dir_contents(TEMP_DIR)
            _wipe_dir_contents(OUTPUT_DIR)

        if not dry_run:
            send_batch_summary_telegram(topic["topic_title"], video_format, slot_name, results)

        any_ok = any(r["yt_ok"] or r["fb_ok"] for r in results)
        return {"ok": any_ok, "topic": topic["topic_title"], "results": results}

    except Exception as exc:
        send_telegram_error(f"Batch Fatal ({video_format}/{slot_name})", str(exc))
        raise
