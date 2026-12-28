import hashlib
import json
import re
import time
import unicodedata
from typing import Any, Dict, List, Optional

import requests

from engine.config import FORMAT_SPECS, GEMINI_MODEL_CHAIN, get_env


def _normalize_topic_key(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]
    digest = hashlib.sha1(title.encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}" if slug else f"topic-{digest}"


def _strip_accent(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower()


def _call_gemini(prompt: str, max_tokens: int = 8192, temperature: float = 0.85, json_mode: bool = False) -> str:
    api_key = get_env("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing")

    payload: Dict[str, Any] = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        },
    }
    if json_mode:
        payload["generationConfig"]["responseMimeType"] = "application/json"

    last_err = None
    for model in GEMINI_MODEL_CHAIN:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        for attempt in range(2):
            try:
                r = requests.post(url, json=payload, timeout=90)
                if r.status_code == 200:
                    data = r.json()
                    cands = data.get("candidates") or []
                    if cands:
                        parts = cands[0].get("content", {}).get("parts", [])
                        text = "".join(p.get("text", "") for p in parts).strip()
                        if text:
                            return text
                last_err = f"{model} HTTP {r.status_code}: {r.text[:200]}"
            except Exception as exc:
                last_err = f"{model} ERR: {exc}"
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"All Gemini models failed. Last error: {last_err}")


def _extract_json(raw: str) -> Any:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except Exception:
        m = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", cleaned)
        if m:
            return json.loads(m.group(1))
        raise


def sanitize_youtube_text(text: str, max_len: int) -> str:
    cleaned = text.replace("<", "").replace(">", "").strip()
    return cleaned[:max_len]


def dedupe_hashtags(tags: List[str], limit: int = 5) -> List[str]:
    seen = set()
    out: List[str] = []
    for t in tags:
        clean = re.sub(r"\s+", "", t.strip())
        if not clean:
            continue
        if not clean.startswith("#"):
            clean = "#" + clean
        if clean.lower() == "#shorts":
            continue
        key = _strip_accent(clean)
        if key not in seen:
            seen.add(key)
            out.append(clean)
        if len(out) >= limit:
            break
    return out


def format_fb_caption(title: str, summary_para: str, hashtags: List[str]) -> str:
    """Strictly 3 parts: 1-line title (no #) + 2-3 line short paragraph + 4-5 unique hashtags."""
    clean_title = re.sub(r"#\S+", "", title).replace("\n", " ").strip()
    clean_para = " ".join(summary_para.strip().split())
    tags = dedupe_hashtags(hashtags, limit=5)
    while len(tags) < 4:
        for fallback in ["#ApexArchive", "#CosmicAnomaly", "#ForbiddenScience", "#AncientMystery", "#Unexplained"]:
            if _strip_accent(fallback) not in {_strip_accent(x) for x in tags}:
                tags.append(fallback)
            if len(tags) >= 4:
                break
    return f"{clean_title}\n\n{clean_para}\n\n{' '.join(tags)}"


def pick_unique_topic(used_keys: List[str], fmt: str, forced_topic: Optional[str] = None) -> Dict[str, str]:
    if forced_topic:
        return {"topic_key": _normalize_topic_key(forced_topic), "topic_title": forced_topic}

    avoid = ", ".join(used_keys[-40:]) if used_keys else "none"
    fmt_desc = {
        "short": "a razor-sharp 55-second vertical mystery mystery/anomaly hook",
        "medium": "an 8–12 minute high-retention documentary investigation",
        "deep_dive": "a comprehensive 30–40 minute flagship documentary deep-dive",
    }[fmt]
    prompt = f"""You are the lead showrunner for "Apex Archive".
Niche: Forbidden Science, Cosmic Anomalies, Unexplained Phenomena & Lost Ancient Engineering.
Tone: High-retention, cinematic, evidence-grounded (use framing like "documented anomaly", "unresolved evidence", "proposed theory"), ZERO fluff, ZERO fake claims.

Pick 1 compelling, globally fascinating topic ideal for {fmt_desc}.
Do NOT repeat or closely resemble these used topic keys: {avoid}

Return STRICT JSON:
{{
  "topic_title": "Short dramatic English topic title (6-12 words)",
  "era_badge": "Short year/era badge e.g. '1977 • DEEP SPACE' or '9600 BCE • ANATOLIA'",
  "sfx_mood": "one of: space, wind, ocean, rain"
}}"""
    data = _extract_json(_call_gemini(prompt, max_tokens=512, json_mode=True))
    title = str(data.get("topic_title", "The Wow! Signal Anomaly")).strip()
    return {
        "topic_key": _normalize_topic_key(title),
        "topic_title": title,
        "era_badge": str(data.get("era_badge", "CLASSIFIED • ARCHIVE")).strip()[:32],
        "sfx_mood": data.get("sfx_mood", "space") if data.get("sfx_mood") in ("space", "wind", "ocean", "rain") else "space",
    }


def _generate_english_short(topic: Dict[str, str]) -> Dict[str, Any]:
    spec = FORMAT_SPECS["short"]
    prompt = f"""Write a high-retention vertical documentary script for Apex Archive.
Topic: "{topic['topic_title']}"
Era badge: "{topic['era_badge']}"
Target length: {spec['min_words']}–{spec['max_words']} words (~55 seconds at natural pace).
Exact scenes: {spec['scene_count']} visual scenes.
Rules:
- Open with an irresistible 1-sentence hook (first 3 seconds).
- Zero fluff, tight sentences, rising tension, thought-provoking ending.
- Evidence-aware framing ("documented", "researchers debate", "unexplained").
- Each scene needs a vivid cinematic dark-documentary image prompt (NO text, NO logos, NO watermarks, NO borders).

Return STRICT JSON:
{{
  "title": "Curiosity-driven YouTube title (max 70 chars)",
  "hook_text": "Top banner hook text (4-7 bold words)",
  "description": "Engaging 2-paragraph YouTube description",
  "fb_summary": "2-3 sentence intriguing summary paragraph for Facebook",
  "tags": ["tag1", "tag2", "tag3", "tag4", "tag5", "tag6", "tag7", "tag8"],
  "hashtags": ["#Tag1", "#Tag2", "#Tag3", "#Tag4", "#Tag5"],
  "thumbnail_headline": "2-4 BOLD WORDS",
  "thumbnail_prompt": "Cinematic dark obsidian cosmic documentary thumbnail art, no text, no logos",
  "first_comment": "Intriguing discussion question with ZERO URLs",
  "scenes": [
    {{
      "narration": "Spoken line for this scene",
      "visual_prompt": "Detailed Flux image prompt, dark moody cinematic documentary, no text, no watermark",
      "stock_query": "short 2-3 word Pixabay fallback query"
    }}
  ]
}}"""
    return _extract_json(_call_gemini(prompt, max_tokens=4096, json_mode=True))


def _expand_chapter(topic_title: str, chapter_title: str, chapter_num: int, total_chapters: int, target_words: int, scene_count: int) -> List[Dict[str, str]]:
    prompt = f"""Write Chapter {chapter_num} of {total_chapters} for the Apex Archive documentary "{topic_title}".
Chapter title: "{chapter_title}"
Target spoken narration words for this chapter: {target_words} words (be rich, specific, atmospheric, evidence-grounded, zero filler).
Split into EXACTLY {scene_count} scenes.
Each scene has:
- "narration": engaging spoken narration
- "visual_prompt": cinematic Flux documentary visual (obsidian cosmic / ancient engineering lighting, NO text, NO logos, NO watermarks, NO borders)
- "stock_query": 2-3 word Pixabay query

Return STRICT JSON array of {scene_count} scene objects."""
    data = _extract_json(_call_gemini(prompt, max_tokens=8192, json_mode=True))
    if isinstance(data, dict) and "scenes" in data:
        return data["scenes"]
    return data if isinstance(data, list) else []


def _generate_english_long(topic: Dict[str, str], fmt: str) -> Dict[str, Any]:
    spec = FORMAT_SPECS[fmt]
    num_chapters = 4 if fmt == "medium" else 8
    words_per_chapter = int((spec["min_words"] + spec["max_words"]) / 2 / num_chapters)
    scenes_per_chapter = max(4, spec["scene_count"] // num_chapters)

    outline_prompt = f"""Plan a {num_chapters}-chapter Apex Archive documentary outline for:
Topic: "{topic['topic_title']}"
Format: {fmt} ({spec['min_words']}-{spec['max_words']} words total).

Return STRICT JSON:
{{
  "title": "Compelling YouTube documentary title (max 85 chars)",
  "hook_text": "Short dramatic hook (4-7 words)",
  "description": "Rich 2-3 paragraph YouTube description",
  "fb_summary": "Short 2-3 sentence summary paragraph for Facebook",
  "tags": ["10-15 relevant tags"],
  "hashtags": ["#Tag1", "#Tag2", "#Tag3", "#Tag4", "#Tag5"],
  "thumbnail_headline": "2-4 BOLD WORDS",
  "thumbnail_prompt": "Ultra-cinematic dark cosmic/ancient mystery widescreen thumbnail art, no text, no logos",
  "first_comment": "Thought-provoking question for viewers, ZERO URLs",
  "chapters": ["Chapter 1 Title", "Chapter 2 Title", ...]
}}"""
    meta = _extract_json(_call_gemini(outline_prompt, max_tokens=2048, json_mode=True))
    chapters = (meta.get("chapters") or [])[:num_chapters]
    while len(chapters) < num_chapters:
        chapters.append(f"Part {len(chapters) + 1}: Deeper Evidence")

    all_scenes: List[Dict[str, str]] = []
    for idx, ch_title in enumerate(chapters, start=1):
        ch_scenes = _expand_chapter(
            topic["topic_title"], ch_title, idx, num_chapters, words_per_chapter, scenes_per_chapter
        )
        all_scenes.extend(ch_scenes)

    # Auto-expansion check if word count is below minimum
    total_words = sum(len(s.get("narration", "").split()) for s in all_scenes)
    if total_words < spec["min_words"]:
        deficit = spec["min_words"] - total_words + 150
        extra = _expand_chapter(
            topic["topic_title"],
            "Final Synthesis & Unresolved Questions",
            num_chapters + 1,
            num_chapters + 1,
            min(deficit, 900),
            6,
        )
        all_scenes.extend(extra)

    meta["scenes"] = all_scenes
    return meta


def generate_english_master(topic: Dict[str, str], fmt: str) -> Dict[str, Any]:
    if fmt == "short":
        master = _generate_english_short(topic)
    else:
        master = _generate_english_long(topic, fmt)
    master["topic_key"] = topic["topic_key"]
    master["topic_title"] = topic["topic_title"]
    master["era_badge"] = topic["era_badge"]
    master["sfx_mood"] = topic["sfx_mood"]
    master["format"] = fmt
    return master


def localize_script(master: Dict[str, Any], lang: str, lang_name: str) -> Dict[str, Any]:
    """Localize metadata + scenes (in batches of 12 scenes) into target language."""
    if lang == "en":
        out = dict(master)
        out["language"] = "en"
        return out

    meta_prompt = f"""Translate and culturally adapt this Apex Archive video metadata into natural, native documentary {lang_name} ({lang}).
Keep URLs out of first_comment. Keep thumbnail_headline 2-4 punchy uppercase/bold words.
Source JSON:
{json.dumps({
    "title": master.get("title", ""),
    "hook_text": master.get("hook_text", ""),
    "era_badge": master.get("era_badge", ""),
    "description": master.get("description", ""),
    "fb_summary": master.get("fb_summary", ""),
    "tags": master.get("tags", []),
    "hashtags": master.get("hashtags", []),
    "thumbnail_headline": master.get("thumbnail_headline", ""),
    "first_comment": master.get("first_comment", ""),
}, ensure_ascii=False)}

Return STRICT JSON with the exact same keys."""
    loc_meta = _extract_json(_call_gemini(meta_prompt, max_tokens=2048, json_mode=True))

    # Batched 12-scene localization
    src_scenes = master.get("scenes", [])
    loc_scenes: List[Dict[str, str]] = []
    batch_size = 12
    for i in range(0, len(src_scenes), batch_size):
        chunk = src_scenes[i : i + batch_size]
        narrations = [s.get("narration", "") for s in chunk]
        sc_prompt = f"""Translate these {len(narrations)} documentary narration lines into natural, dramatic native {lang_name} ({lang}).
Keep the pacing tight and preserve the exact array length ({len(narrations)} items).
Source JSON array:
{json.dumps(narrations, ensure_ascii=False)}

Return STRICT JSON array of {len(narrations)} translated strings."""
        translated = _extract_json(_call_gemini(sc_prompt, max_tokens=4096, json_mode=True))
        if not isinstance(translated, list) or len(translated) != len(chunk):
            translated = narrations
        for orig, trans in zip(chunk, translated):
            loc_scenes.append(
                {
                    "narration": str(trans).strip(),
                    "visual_prompt": orig.get("visual_prompt", ""),
                    "stock_query": orig.get("stock_query", "cosmic mystery"),
                }
            )

    return {
        **master,
        **loc_meta,
        "language": lang,
        "scenes": loc_scenes,
    }
