import base64
import hashlib
from pathlib import Path
from typing import Optional, Tuple

import requests
from PIL import Image, ImageDraw, ImageFilter

from engine.config import get_env

BAD_PIXABAY_WORDS = {
    # Watermarks / branding / templates
    "logo", "watermark", "shutterstock", "getty", "istock", "vecteezy",
    "template", "mockup", "frame", "border", "banner", "poster", "icon",
    "sticker", "brand", "ad", "sale", "promo", "flyer",
    # Synthetic UI / meme / cartoon artifacts (intentionally exclude broad
    # caption/subtitle/diagram words so valid science/space B-roll passes)
    "typography", "infographic", "screenshot", "ui", "interface", "widget",
    "meme", "quote", "font", "cartoon", "comic", "clipart", "emoji",
    # Off-domain lifestyle artifacts
    "selfie", "influencer", "fashion", "makeup", "beauty", "fitness", "gym",
    "workout", "cooking", "kitchen", "food", "party", "wedding", "baby",
    "family", "shopping", "coffee", "cafe", "restaurant", "smartphone", "laptop",
}

SCIENCE_SPACE_ALLOWLIST = {
    "space", "nebula", "galaxy", "telescope", "observatory", "cosmos",
    "astronomy", "starfield", "planet", "orbit", "waveform", "spectrum",
    "radar", "satellite", "science", "physics", "universe", "astrophysics",
}


def _is_pixabay_tag_allowed(tags: str) -> bool:
    """Block bad artifacts while ensuring valid science/space B-roll is never dropped
    by overly broad words like 'caption', 'subtitle', or 'diagram'.
    """
    tag_words = {w.strip() for w in tags.lower().replace(",", " ").split() if w.strip()}
    if not tag_words:
        return True
    has_science = bool(tag_words & SCIENCE_SPACE_ALLOWLIST)
    # Hard-block watermarks/branding/lifestyle regardless of domain
    hard_block = BAD_PIXABAY_WORDS - {"infographic"}
    if tag_words & hard_block:
        return False
    # Allow diagram/infographic-tagged hits only when clearly astronomy/science
    if "infographic" in tag_words and not has_science:
        return False
    return True


def generate_flux_image(prompt: str, out_path: Path, steps: int = 4) -> Optional[Path]:
    """Generate image via Cloudflare Workers AI Flux-1-Schnell (steps: 4)."""
    acct = get_env("CLOUDFLARE_ACCOUNT_ID")
    token = get_env("CLOUDFLARE_API_TOKEN")
    if not acct or not token:
        return None
    url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    clean_prompt = (
        f"{prompt}, ultra-cinematic dark documentary photography, obsidian navy and antique gold lighting, "
        "subtle cyan rim glow, atmospheric depth, photorealistic, "
        "NO text, NO letters, NO gibberish HUD labels, NO captions, NO infographic overlays, "
        "NO modern lifestyle selfies, NO cartoon or clipart, NO watermark, NO logo, NO border"
    )
    try:
        r = requests.post(
            url,
            headers={"Authorization": f"Bearer {token}"},
            json={"prompt": clean_prompt, "steps": steps},
            timeout=60,
        )
        if r.status_code == 200:
            data = r.json()
            b64 = (data.get("result") or {}).get("image")
            if b64:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(base64.b64decode(b64))
                return out_path
    except Exception:
        pass
    return None


def fetch_pixabay_image(query: str, out_path: Path, orientation: str = "horizontal") -> Optional[Path]:
    """Pixabay fallback with strict third-party logo/watermark/border filtering."""
    key = get_env("PIXABAY_API_KEY")
    if not key:
        return None
    try:
        r = requests.get(
            "https://pixabay.com/api/",
            params={
                "key": key,
                "q": query,
                "image_type": "photo",
                "orientation": orientation,
                "safesearch": "true",
                "per_page": 12,
                "min_width": 1080,
            },
            timeout=25,
        )
        if r.status_code != 200:
            return None
        hits = r.json().get("hits") or []
        for h in hits:
            tags = str(h.get("tags", "")).lower()
            if not _is_pixabay_tag_allowed(tags):
                continue
            img_url = h.get("largeImageURL") or h.get("webformatURL")
            if not img_url:
                continue
            img_resp = requests.get(img_url, timeout=25)
            if img_resp.status_code == 200 and len(img_resp.content) > 15_000:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(img_resp.content)
                return out_path
    except Exception:
        pass
    return None


def make_fallback_plate(out_path: Path, width: int, height: int, seed_text: str = "apex") -> Path:
    """Luxury Obsidian–Navy–Gold–Cyan procedural fallback plate."""
    h = hashlib.sha256(seed_text.encode("utf-8")).digest()
    img = Image.new("RGB", (width, height), (5, 7, 13))
    draw = ImageDraw.Draw(img)

    # Subtle glowing nebula ellipses
    cx = int(width * (0.3 + (h[0] / 255.0) * 0.4))
    cy = int(height * (0.3 + (h[1] / 255.0) * 0.4))
    r = int(min(width, height) * 0.55)
    glow = Image.new("RGB", (width, height), (5, 7, 13))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(11, 24, 48))
    gd.ellipse((cx - r // 2, cy - r // 2, cx + r // 2, cy + r // 2), fill=(26, 62, 86))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(40, width // 16)))
    img = Image.blend(img, glow, 0.85)

    # Fine golden star-chart rings
    d2 = ImageDraw.Draw(img)
    mid_x, mid_y = width // 2, height // 2
    for frac in (0.28, 0.42, 0.58):
        rr = int(min(width, height) * frac)
        d2.ellipse((mid_x - rr, mid_y - rr, mid_x + rr, mid_y + rr), outline=(92, 74, 40), width=2)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, quality=92)
    return out_path


def image_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def fetch_scene_visual(
    visual_prompt: str,
    stock_query: str,
    out_path: Path,
    width: int,
    height: int,
    prefer_flux: bool = True,
) -> Tuple[Path, str]:
    """Fetch scene background via Flux-1-Schnell -> Pixabay -> procedural plate."""
    orientation = "vertical" if height > width else "horizontal"
    if prefer_flux:
        res = generate_flux_image(visual_prompt, out_path, steps=4)
        if res:
            return res, "flux"
    res = fetch_pixabay_image(stock_query, out_path, orientation=orientation)
    if res:
        return res, "pixabay"
    return make_fallback_plate(out_path, width, height, seed_text=visual_prompt), "fallback"
