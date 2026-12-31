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
        for attempt in range(4):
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
                if r.status_code == 429 or "RESOURCE_EXHAUSTED" in r.text:
                    retry_after = int(r.headers.get("Retry-After", "0") or 0)
                    wait_s = max(retry_after, min(28, 4 * (2 ** attempt)))
                    last_err = f"{model} HTTP 429 RESOURCE_EXHAUSTED (backoff {wait_s}s)"
                    time.sleep(wait_s)
                    continue
                last_err = f"{model} HTTP {r.status_code}: {r.text[:200]}"
            except Exception as exc:
                last_err = f"{model} ERR: {exc}"
            time.sleep(min(20, 3 * (2 ** attempt)))
    raise RuntimeError(f"All Gemini models failed. Last error: {last_err}")


def _call_gemini_json(prompt: str, max_tokens: int = 8192, temperature: float = 0.8) -> Any:
    """Retry Gemini JSON generation up to 3 times if output truncates or fails to parse."""
    last_err = None
    for attempt in range(3):
        try:
            temp = max(0.35, temperature - (0.15 * attempt))
            raw = _call_gemini(prompt, max_tokens=max_tokens, temperature=temp, json_mode=True)
            return _extract_json(raw)
        except Exception as exc:
            last_err = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Gemini JSON parse failed after 3 attempts: {last_err}")


def _extract_json(raw: str) -> Any:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    candidates = [cleaned]
    m = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", cleaned)
    if m and m.group(1) != cleaned:
        candidates.append(m.group(1))
    last_err: Optional[Exception] = None
    for cand in candidates:
        # Try direct parse with strict=False (tolerates raw control chars in long prose)
        try:
            return json.loads(cand, strict=False)
        except Exception as exc:
            last_err = exc
        # Lightweight repair: trailing commas & missing commas between adjacent objects
        repaired = re.sub(r",\s*([\]}])", r"\1", cand)
        repaired = re.sub(r"\}\s*\{", "},{", repaired)
        try:
            return json.loads(repaired, strict=False)
        except Exception as exc:
            last_err = exc
    raise last_err if last_err else ValueError("Failed to parse Gemini JSON")


def sanitize_youtube_text(text: str, max_len: int) -> str:
    cleaned = text.replace("<", "").replace(">", "").strip()
    return cleaned[:max_len]


SPAM_HASHTAGS = {
    "#shorts", "#short", "#reels", "#reel", "#viral", "#viralvideo", "#fyp",
    "#foryou", "#foryoupage", "#trending", "#explore", "#explorepage",
    "#subscribe", "#follow", "#like", "#share", "#mustwatch", "#watchnow",
}

REGION_GUIDANCE: Dict[str, str] = {
    "en": "US/Global documentary English — sharp, concrete, National Geographic/Netflix tone.",
    "es": "Neutral Latin American/Mexican Spanish (MX) — natural phrasing, zero literal anglicisms.",
    "de": "Standard German (DE) — crisp, authoritative ZDF/ARTE-style documentary phrasing.",
    "fr": "Standard French (FR) — refined, cinematic Arte/science-documentary phrasing.",
    "pt": "Brazilian Portuguese (BR) — natural, engaging documentary phrasing.",
    "ja": "Natural Japanese (JP) — polite yet gripping NHK/documentary mystery tone, concise Kanji/Kana.",
    "ko": "Natural South Korean (KR) — punchy, high-retention documentary tone (자연스러운 존댓말/다큐 어조).",
}

REGIONAL_FALLBACK_HASHTAGS: Dict[str, List[str]] = {
    "en": ["#ApexArchive", "#CosmicAnomalies", "#ForbiddenScience", "#LostEngineering", "#Unexplained"],
    "es": ["#ApexArchive", "#CienciaProhibida", "#AnomaliasCosmicas", "#IngenieriaPerdida", "#Misterios"],
    "de": ["#ApexArchive", "#VerboteneWissenschaft", "#KosmischeAnomalien", "#VergesseneTechnik", "#Geheimnisse"],
    "fr": ["#ApexArchive", "#ScienceInterdite", "#AnomaliesCosmiques", "#IngenieriePerdue", "#Mysteres"],
    "pt": ["#ApexArchive", "#CienciaProibida", "#AnomaliasCosmicas", "#EngenhariaPerdida", "#Misterios"],
    "ja": ["#ApexArchive", "#禁断の科学", "#宇宙ミステリー", "#失われた古代技術", "#未解明現象"],
    "ko": ["#ApexArchive", "#금지된과학", "#우주미스터리", "#사라진고대공학", "#미해결사건"],
}


def dedupe_hashtags(tags: List[str], limit: int = 5, lang: str = "en") -> List[str]:
    seen = set()
    out: List[str] = []
    for t in tags:
        clean = re.sub(r"[^\w\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af#]", "", t.strip())
        if not clean:
            continue
        if not clean.startswith("#"):
            clean = "#" + clean
        key = _strip_accent(clean)
        if len(clean) < 3 or key in SPAM_HASHTAGS or key in seen:
            continue
        seen.add(key)
        out.append(clean)
        if len(out) >= limit:
            break
    fallbacks = REGIONAL_FALLBACK_HASHTAGS.get(lang, REGIONAL_FALLBACK_HASHTAGS["en"])
    for fb in fallbacks:
        if len(out) >= 3:
            break
        key = _strip_accent(fb)
        if key not in seen:
            seen.add(key)
            out.append(fb)
    return out[:limit]


def format_fb_caption(title: str, summary_para: str, hashtags: List[str], lang: str = "en") -> str:
    """Strictly 3 parts: 1-line title (no #) + 2-3 line short paragraph + 3-5 unique native hashtags."""
    clean_title = re.sub(r"#\S+", "", title).replace("\n", " ").strip()
    clean_para = " ".join(summary_para.strip().split())
    tags = dedupe_hashtags(hashtags, limit=5, lang=lang)
    fallbacks = REGIONAL_FALLBACK_HASHTAGS.get(lang, REGIONAL_FALLBACK_HASHTAGS["en"])
    for fb in fallbacks:
        if len(tags) >= 4:
            break
        if _strip_accent(fb) not in {_strip_accent(x) for x in tags}:
            tags.append(fb)
    return f"{clean_title}\n\n{clean_para}\n\n{' '.join(tags[:5])}"


def pick_unique_topic(used_keys: List[str], fmt: str, forced_topic: Optional[str] = None) -> Dict[str, str]:
    if forced_topic:
        return {"topic_key": _normalize_topic_key(forced_topic), "topic_title": forced_topic}

    from engine.analytics_feedback import get_winner_guidance_prompt

    winner_hint = get_winner_guidance_prompt()
    hint_line = f"\n{winner_hint}" if winner_hint else ""
    avoid = ", ".join(used_keys[-40:]) if used_keys else "none"
    fmt_desc = {
        "short": "a razor-sharp 55-second vertical mystery mystery/anomaly hook",
        "medium": "an 8–12 minute high-retention documentary investigation",
        "deep_dive": "a comprehensive 30–40 minute flagship documentary deep-dive",
    }[fmt]
    prompt = f"""You are the lead showrunner for "Apex Archive".
Niche: Forbidden Science, Cosmic Anomalies, Unexplained Phenomena & Lost Ancient Engineering.
Tone: High-retention, cinematic, evidence-grounded (use framing like "documented anomaly", "unresolved evidence", "proposed theory"), ZERO fluff, ZERO fake claims.{hint_line}

Pick 1 compelling, globally fascinating topic ideal for {fmt_desc}.
Do NOT repeat or closely resemble these used topic keys: {avoid}

Return STRICT JSON:
{{
  "topic_title": "Short dramatic English topic title (6-12 words)",
  "era_badge": "Short year/era badge e.g. '1977 • DEEP SPACE' or '9600 BCE • ANATOLIA'",
  "sfx_mood": "one of: space, wind, ocean, rain"
}}"""
    data = _call_gemini_json(prompt, max_tokens=1024, temperature=0.85)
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
CRITICAL HOOK & RETENTION RULES:
- Scene 0 (FIRST 2–3 SECONDS): Open IMMEDIATELY with a sharp curiosity gap, startling contrast, or concrete documented claim. Max 12–16 crisp words.
- STRICTLY BANNED openings: NO greetings ("Hey", "Welcome"), NO meta intros ("In this video", "Today we'll explore"), NO slow throat-clearing.
- Zero fluff, tight sentences, rising tension, thought-provoking closing line.
- Evidence-aware framing ("documented anomaly", "researchers debate", "unresolved").
- On-screen text caps: "hook_text" max 4–5 words (<=28 chars), "thumbnail_headline" STRICT max 2–4 bold words (<=24 chars).
- Hashtags: 3–5 specific topic/niche hashtags only (NO #viral, #fyp, #shorts, #reels, #trending).
- "thumbnail_prompt": ONE bold focal subject in the center/foreground, strong figure-ground separation, dramatic rim lighting, uncluttered dark obsidian background, NO text, NO logos, NO watermarks, NO borders.
- Each scene needs a vivid cinematic dark-documentary image prompt (NO text, NO logos, NO watermarks, NO borders).

Return STRICT JSON:
{{
  "title": "Curiosity-driven YouTube title (max 70 chars)",
  "hook_text": "Concise hook (max 5 bold words, <=28 chars)",
  "description": "Engaging 2-paragraph YouTube description",
  "fb_summary": "2-3 sentence intriguing summary paragraph for Facebook",
  "tags": ["tag1", "tag2", "tag3", "tag4", "tag5", "tag6", "tag7", "tag8"],
  "hashtags": ["#SpecificTag1", "#SpecificTag2", "#SpecificTag3", "#SpecificTag4"],
  "thumbnail_headline": "2-4 BOLD WORDS",
  "thumbnail_prompt": "Single bold focal subject, strong figure-ground contrast, dark obsidian cosmic rim lighting, no text, no logos",
  "first_comment": "Intriguing discussion question with ZERO URLs",
  "scenes": [
    {{
      "narration": "Spoken line for this scene (scene 0 = instant 2-3s hook!)",
      "visual_prompt": "Detailed Flux image prompt, dark moody cinematic documentary, no text, no watermark",
      "stock_query": "short 2-3 word Pixabay fallback query"
    }}
  ]
}}"""
    return _call_gemini_json(prompt, max_tokens=8192, temperature=0.8)


def _expand_chapter(topic_title: str, chapter_title: str, chapter_num: int, total_chapters: int, target_words: int, scene_count: int) -> List[Dict[str, str]]:
    hook_rule = (
        "\n- CRITICAL FIRST 2–3s HOOK: Scene 0 MUST open instantly with a sharp curiosity gap, visual contrast, or concrete documented claim. "
        "NO greetings, NO 'welcome back', NO 'in this documentary we will explore'."
        if chapter_num == 1
        else ""
    )
    prompt = f"""Write Chapter {chapter_num} of {total_chapters} for the Apex Archive documentary "{topic_title}".
Chapter title: "{chapter_title}"
Target spoken narration words for this chapter: {target_words} words (be rich, specific, atmospheric, evidence-grounded, zero filler).{hook_rule}
Split into EXACTLY {scene_count} scenes.
Each scene has:
- "narration": engaging spoken narration
- "visual_prompt": cinematic Flux documentary visual (obsidian cosmic / ancient engineering lighting, NO text, NO logos, NO watermarks, NO borders)
- "stock_query": 2-3 word Pixabay query

Return STRICT JSON array of {scene_count} scene objects."""
    try:
        data = _call_gemini_json(prompt, max_tokens=12288, temperature=0.75)
    except Exception:
        # Automatic half-chapter fallback so a long deep_dive never crashes on a single large JSON array
        if scene_count >= 2:
            half_s = max(1, scene_count // 2)
            half_w = max(80, target_words // 2)
            p1 = _expand_chapter(topic_title, f"{chapter_title} (Part A)", chapter_num, total_chapters, half_w, half_s)
            p2 = _expand_chapter(topic_title, f"{chapter_title} (Part B)", chapter_num, total_chapters, target_words - half_w, scene_count - half_s)
            return p1 + p2
        raise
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
Rules:
- "hook_text": concise <=5 words (<=28 chars), strong curiosity gap.
- "thumbnail_headline": STRICT max 2–4 bold words (<=24 chars).
- "thumbnail_prompt": ONE bold focal subject, strong figure-ground separation, uncluttered dark obsidian background, dramatic gold/cyan rim light, NO text, NO logos.
- "hashtags": 3–5 specific niche/topic hashtags (NO #viral, #fyp, #shorts, #reels, #trending).

Return STRICT JSON:
{{
  "title": "Compelling YouTube documentary title (max 85 chars)",
  "hook_text": "Short dramatic hook (<=5 words)",
  "description": "Rich 2-3 paragraph YouTube description",
  "fb_summary": "Short 2-3 sentence summary paragraph for Facebook",
  "tags": ["10-15 relevant tags"],
  "hashtags": ["#SpecificTag1", "#SpecificTag2", "#SpecificTag3", "#SpecificTag4"],
  "thumbnail_headline": "2-4 BOLD WORDS",
  "thumbnail_prompt": "Single bold focal subject, strong figure-ground contrast, dark obsidian cosmic rim lighting, no text, no logos",
  "first_comment": "Thought-provoking question for viewers, ZERO URLs",
  "chapters": ["Chapter 1 Title", "Chapter 2 Title", ...]
}}"""
    meta = _call_gemini_json(outline_prompt, max_tokens=4096, temperature=0.8)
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
    """Localize metadata + scenes (in batches of 12 scenes) natively for target country/region."""
    if lang == "en":
        out = dict(master)
        out["language"] = "en"
        out["hashtags"] = dedupe_hashtags(out.get("hashtags", []), limit=5, lang="en")
        return out

    region_note = REGION_GUIDANCE.get(lang, f"Natural native {lang_name}.")
    meta_prompt = f"""Adapt this Apex Archive documentary metadata NATIVELY for {lang_name} ({lang}).
Regional style: {region_note}
Rules:
- Use natural, high-retention native phrasing (do NOT translate word-for-word).
- "hashtags": 3–5 relevant native-language hashtags in {lang_name} ONLY (NO generic spam tags like #viral #fyp #shorts #reels #trending, NO mismatched foreign-language hashtags).
- "hook_text": concise <=5 words (<=28 chars Latin / <=12 chars CJK).
- "era_badge": concise <=24 chars.
- "thumbnail_headline": STRICT max 2–4 punchy words in {lang_name} (<=24 chars Latin / <=10 chars CJK).
- Keep URLs completely out of "first_comment".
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
    loc_meta = _call_gemini_json(meta_prompt, max_tokens=4096)
    loc_meta["hashtags"] = dedupe_hashtags(loc_meta.get("hashtags", []), limit=5, lang=lang)

    # Batched 12-scene localization with JSON parse retries & higher token ceiling for CJK
    src_scenes = master.get("scenes", [])
    loc_scenes: List[Dict[str, str]] = []
    batch_size = 10 if lang in ("ja", "ko") else 12
    for i in range(0, len(src_scenes), batch_size):
        chunk = src_scenes[i : i + batch_size]
        narrations = [s.get("narration", "") for s in chunk]
        sc_prompt = f"""Translate these {len(narrations)} documentary narration lines into natural, dramatic native {lang_name} ({lang}).
Keep the pacing tight and preserve the exact array length ({len(narrations)} items).
Source JSON array:
{json.dumps(narrations, ensure_ascii=False)}

Return STRICT JSON array of {len(narrations)} translated strings."""
        try:
            translated = _call_gemini_json(sc_prompt, max_tokens=8192)
        except Exception:
            translated = narrations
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
