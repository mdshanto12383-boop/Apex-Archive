from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from engine.db import Database
from engine.media_fetcher import (
    fetch_pixabay_image,
    generate_flux_image,
    image_hash,
    make_fallback_plate,
)

THUMB_W, THUMB_H = 1920, 1080
SAFE_ZONE_W = 1140  # ~60% central safe zone
CENTER_X = 960


def _pick_font(lang: str, size: int) -> ImageFont.FreeTypeFont:
    candidates: List[str] = []
    if lang == "ja":
        candidates += [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Bold.otf",
        ]
    elif lang == "ko":
        candidates += [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJKkr-Bold.otf",
        ]
    candidates += [
        "/usr/share/fonts/truetype/montserrat/Montserrat-ExtraBold.ttf",
        "/usr/share/fonts/truetype/montserrat/Montserrat-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_headline(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: int) -> List[str]:
    words = text.strip().split()
    if len(words) <= 1:
        # CJK fallback split
        if len(text) > 8:
            mid = len(text) // 2
            return [text[:mid], text[mid:]]
        return [text]
    lines: List[str] = []
    cur = ""
    for w in words:
        test = (cur + " " + w).strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines[:2]


def _cover_resize(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    src_ratio = img.width / img.height
    dst_ratio = target_w / target_h
    if src_ratio > dst_ratio:
        new_h = target_h
        new_w = int(target_h * src_ratio)
    else:
        new_w = target_w
        new_h = int(target_w / src_ratio)
    img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = (new_w - target_w) // 2
    top = (new_h - target_h) // 2
    return img.crop((left, top, left + target_w, top + target_h))


def _ensure_unique_headline(headline: str, recent_headlines: set) -> str:
    clean = " ".join(headline.strip().split()[:4])
    if clean.lower() not in recent_headlines:
        return clean
    return f"{clean}?" if not clean.endswith("?") else clean


def generate_thumbnail(
    db: Database,
    video_id: Optional[str],
    lang: str,
    prompt: str,
    stock_query: str,
    headline: str,
    out_path: Path,
) -> Dict[str, str]:
    """Generate 1920x1080 thumbnail with 10-day/10-video Anti-Repetition Guard
    and bold 2-4 word typography centered inside the 1140px safe zone (x=960).
    """
    recent = db.get_recent_thumbnails(days=10, limit=10)
    recent_hashes = {r.get("bg_hash", "") for r in recent}
    recent_prompts = {r.get("prompt", "").lower() for r in recent}
    recent_headlines = {r.get("headline", "").lower() for r in recent}

    bg_prompt = prompt
    if bg_prompt.lower() in recent_prompts:
        bg_prompt = f"{bg_prompt}, dramatic alternate camera angle, deep cosmic gold rim light"

    bg_path = out_path.parent / f"thumb_bg_{lang}.jpg"
    chosen_hash = ""
    for attempt in range(2):
        mod_prompt = bg_prompt if attempt == 0 else f"{bg_prompt}, unique volumetric lighting variation {attempt}"
        if generate_flux_image(mod_prompt, bg_path, steps=4):
            h = image_hash(bg_path)
            if h not in recent_hashes:
                chosen_hash = h
                break

    if not chosen_hash:
        if fetch_pixabay_image(stock_query, bg_path, orientation="horizontal"):
            h = image_hash(bg_path)
            if h not in recent_hashes:
                chosen_hash = h

    if not chosen_hash:
        make_fallback_plate(bg_path, THUMB_W, THUMB_H, seed_text=f"{bg_prompt}-{lang}-{video_id}")
        chosen_hash = image_hash(bg_path)

    img = Image.open(bg_path).convert("RGB")
    img = _cover_resize(img, THUMB_W, THUMB_H)
    img = ImageEnhance.Contrast(img).enhance(1.18)
    img = ImageEnhance.Color(img).enhance(1.12)

    # Dark cinematic center vignette so text pops effortlessly
    overlay = Image.new("RGBA", (THUMB_W, THUMB_H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rectangle((0, 0, THUMB_W, THUMB_H), fill=(5, 7, 13, 95))
    od.rectangle((0, 320, THUMB_W, 780), fill=(5, 7, 13, 135))
    # Subtle gold accent bar above/below safe zone
    od.rectangle((CENTER_X - 180, 305, CENTER_X + 180, 313), fill=(230, 193, 116, 230))
    od.rectangle((CENTER_X - 180, 790, CENTER_X + 180, 798), fill=(34, 211, 238, 210))
    img = Image.alpha_composite(img.convert("RGBA"), overlay)

    draw = ImageDraw.Draw(img)
    final_headline = _ensure_unique_headline(headline, recent_headlines)
    if lang not in ("ja", "ko"):
        final_headline = final_headline.upper()

    font_size = 132
    while font_size >= 64:
        font = _pick_font(lang, font_size)
        lines = _wrap_headline(draw, final_headline, font, SAFE_ZONE_W)
        max_line_w = max((draw.textbbox((0, 0), ln, font=font)[2] - draw.textbbox((0, 0), ln, font=font)[0]) for ln in lines)
        if max_line_w <= SAFE_ZONE_W:
            break
        font_size -= 8

    line_h = int(font_size * 1.16)
    total_h = line_h * len(lines)
    y = (THUMB_H - total_h) // 2 - 6

    for i, ln in enumerate(lines):
        bbox = draw.textbbox((0, 0), ln, font=font)
        tw = bbox[2] - bbox[0]
        x = CENTER_X - tw // 2
        # Drop shadow
        draw.text((x + 5, y + 6), ln, font=font, fill=(0, 0, 0, 220))
        # Alternate white & brushed gold for crisp focal hierarchy
        color = (245, 185, 66, 255) if i == len(lines) - 1 else (248, 250, 252, 255)
        draw.text((x, y), ln, font=font, fill=color, stroke_width=4, stroke_fill=(5, 7, 13, 255))
        y += line_h

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, quality=94)

    db.record_thumbnail(video_id, lang, chosen_hash, bg_prompt, final_headline)
    return {
        "path": str(out_path),
        "bg_hash": chosen_hash,
        "prompt": bg_prompt,
        "headline": final_headline,
    }
