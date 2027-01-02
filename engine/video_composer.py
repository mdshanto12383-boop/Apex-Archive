import subprocess
from pathlib import Path
from typing import Dict, List

from engine.config import FORMAT_SPECS, WATERMARK_PATH
from engine.voice_synthesizer import apply_light_atempo, probe_duration


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc_ass(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def _clamp_overlay_text(text: str, max_chars: int, max_words: int, lang: str) -> str:
    """Enforce strict safe-zone character and word limits for burned-in overlay headers."""
    clean = " ".join((text or "").strip().split())
    if not clean:
        return ""
    if lang in ("ja", "ko"):
        return clean[:max_chars]
    words = clean.split()[:max_words]
    out = " ".join(words)
    if len(out) > max_chars:
        out = out[:max_chars].rsplit(" ", 1)[0].strip() or out[:max_chars]
    return out


def _chunk_cjk_text(text: str, max_chars: int = 14) -> List[List[str]]:
    """Split Japanese/Korean sentences without spaces into clean compact chunks."""
    clean = text.replace(" ", "")
    if not clean:
        return []
    chunks: List[List[str]] = []
    cur = ""
    punct = set("。、！？.,!?・：:")
    for ch in clean:
        cur += ch
        if (len(cur) >= max_chars) or (ch in punct and len(cur) >= max_chars // 2):
            chunks.append([cur])
            cur = ""
    if cur:
        if chunks and len(cur) <= 3:
            chunks[-1][0] += cur
        else:
            chunks.append([cur])
    return chunks


def _group_karaoke_chunks(words: List[str], max_words: int = 4) -> List[List[str]]:
    """Group words into short punchy karaoke chunks and merge 1-word orphans."""
    if not words:
        return []
    chunks = [words[i : i + max_words] for i in range(0, len(words), max_words)]
    if len(chunks) >= 2 and len(chunks[-1]) == 1:
        chunks[-2].extend(chunks[-1])
        chunks.pop()
    return chunks


def generate_ass_subtitles(
    scenes: List[Dict],
    hook_text: str,
    era_badge: str,
    lang: str,
    width: int,
    height: int,
    out_ass: Path,
) -> Path:
    """Clean, high-retention gold karaoke .ass subtitles locked in the bottom safe-zone.
    - On 16:9 long-form (medium/deep_dive): NO distracting top text boxes!
    - On 9:16 vertical Shorts/Reels: sleek subtle opening Hook/Era placed safely below top UI (2.8s max).
    - Smart CJK chunking for Japanese/Korean so lines never overflow or jump upward.
    """
    font_name = "Noto Sans CJK JP" if lang == "ja" else ("Noto Sans CJK KR" if lang == "ko" else "Montserrat")
    is_vert = height > width
    sub_size = 58 if is_vert else 42
    # Bottom safe-zone: clears Shorts/Reels buttons on vertical, clean lower-third on horizontal
    margin_v = 430 if is_vert else 82
    hook_size = 44 if is_vert else 32
    era_size = 28 if is_vert else 22

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,{font_name},{sub_size},&H0042B9F5,&H00FCFAF8,&H000D0705,&H88000000,-1,0,0,0,100,100,0.5,0,1,4.5,2.5,2,85,85,{margin_v},1
Style: Hook,{font_name},{hook_size},&H00FCFAF8,&H00FCFAF8,&H000D0705,&H96000000,-1,0,0,0,100,100,1.5,0,1,4,2,8,90,90,295,1
Style: Era,{font_name},{era_size},&H00EED322,&H00EED322,&H000D0705,&H96000000,-1,0,0,0,100,100,2.5,0,1,3,1.5,8,90,90,360,1
Style: CTACard,{font_name},{era_size + 4},&H00FCFAF8,&H0042B9F5,&H000D0705,&H8C080C16,-1,0,0,0,100,100,1.2,0,3,14,0,8,90,90,{305 if is_vert else 78},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    total_dur = sum(s["duration"] for s in scenes)

    # Opening subtle Hook/Era ONLY on vertical Shorts (strict char caps, no bulky boxes, safe below top bar)
    if is_vert and hook_text:
        short_hook = _clamp_overlay_text(
            hook_text,
            max_chars=12 if lang in ("ja", "ko") else 28,
            max_words=5,
            lang=lang,
        )
        if short_hook:
            lines.append(
                f"Dialogue: 2,0:00:00.00,{_fmt_ass_time(min(2.8, total_dur))},Hook,,0,0,0,,{{\\fad(180,350)}}{_esc_ass(short_hook.upper() if lang not in ('ja', 'ko') else short_hook)}\n"
            )
    if is_vert and era_badge:
        short_era = _clamp_overlay_text(
            era_badge,
            max_chars=14 if lang in ("ja", "ko") else 24,
            max_words=4,
            lang=lang,
        )
        if short_era:
            lines.append(
                f"Dialogue: 2,0:00:00.00,{_fmt_ass_time(min(3.2, total_dur))},Era,,0,0,0,,{{\\fad(180,400)}}{_esc_ass(short_era)}\n"
            )

    cursor = 0.0
    for sc in scenes:
        dur = sc["duration"]
        text = (sc.get("narration") or "").strip()
        if lang in ("ja", "ko"):
            chunks = _chunk_cjk_text(text, max_chars=14 if is_vert else 22)
        else:
            words = text.split()
            chunks = _group_karaoke_chunks(words, max_words=4 if is_vert else 7)

        if chunks:
            total_chars = max(1, sum(len(" ".join(c)) for c in chunks))
            t_local = cursor
            for c in chunks:
                chunk_str = " ".join(c)
                c_dur = dur * (len(chunk_str) / total_chars)
                k_parts = []
                w_total_chars = max(1, sum(len(w) for w in c))
                for w in c:
                    cs = max(8, int(round(c_dur * 100 * (len(w) / w_total_chars))))
                    k_parts.append(f"{{\\k{cs}}}{_esc_ass(w)}")
                kara_text = " ".join(k_parts)
                # Explicit bottom-center alignment anchor ensures text stays firmly at bottom safe-zone
                lines.append(
                    f"Dialogue: 1,{_fmt_ass_time(t_local)},{_fmt_ass_time(t_local + c_dur)},Karaoke,,0,0,0,,{{\\an2}}{kara_text}\n"
                )
                t_local += c_dur
        cursor += dur

    # Concise localized closing CTA during the final ~4.0s (3-5s) on a subtle dark scrim/card
    cta_text = CLOSING_CTA_TEXT.get(lang, CLOSING_CTA_TEXT["en"])
    if cta_text and total_dur >= 12.0:
        cta_start = max(0.0, total_dur - 4.0)
        cta_clamped = _clamp_overlay_text(
            cta_text,
            max_chars=18 if lang in ("ja", "ko") else 34,
            max_words=6,
            lang=lang,
        )
        if cta_clamped:
            lines.append(
                f"Dialogue: 2,{_fmt_ass_time(cta_start)},{_fmt_ass_time(total_dur)},CTACard,,0,0,0,,{{\\an8\\fad(300,400)}}{_esc_ass(cta_clamped)}\n"
            )

    out_ass.parent.mkdir(parents=True, exist_ok=True)
    out_ass.write_text("".join(lines), encoding="utf-8")
    return out_ass


# Concise localized closing CTAs (shown during final ~3.5s in safe-zone)
CLOSING_CTA_TEXT: Dict[str, str] = {
    "en": "Follow for the next mystery",
    "es": "Sigue para el próximo misterio",
    "de": "Folge für das nächste Rätsel",
    "fr": "Abonne-toi pour le prochain mystère",
    "pt": "Siga para o próximo mistério",
    "ja": "次の謎を見逃さないようフォロー",
    "ko": "다음 미스터리를 위해 팔로우하세요",
}

BROLL_PRIORITY_KEYWORDS = (
    "control room", "telescope", "observatory", "waveform", "oscilloscope",
    "starfield", "galaxy", "nebula", "dark space", "cosmos", "cosmic",
    "space", "deep space", "satellite", "radar", "signal", "antenna",
    "universe", "planet", "orbit", "spectrum", "anomaly",
)


def _split_long_shots(scenes: List[Dict], pad: float, is_short: bool = True) -> List[Dict]:
    """Subdivide long holds (especially telescope, waveform, nebula & dark space B-roll):
    - Shorts: 2.5–3.5s crisp cuts
    - Long-form (medium/deep_dive): 3.5–5.5s varied documentary cuts
    Each sub-shot receives a distinct Ken Burns zoom/pan motion preset.
    """
    expanded: List[Dict] = []
    motion_idx = 0
    total_scenes = len(scenes)
    min_seg, max_seg, broll_trigger, gen_trigger = (
        (2.5, 3.5, 3.6, 5.0) if is_short else (3.5, 5.5, 5.6, 7.0)
    )

    for idx, sc in enumerate(scenes):
        clip_dur = float(sc["duration"]) + (pad if idx < total_scenes - 1 else 0.0)
        prompt_blob = (
            f"{sc.get('visual_prompt', '')} {sc.get('stock_query', '')} {sc.get('narration', '')}"
        ).lower()
        is_broll = any(k in prompt_blob for k in BROLL_PRIORITY_KEYWORDS)

        if clip_dur > (broll_trigger if is_broll else gen_trigger):
            target_seg = (min_seg + max_seg) / 2.0
            parts = max(2, int(round(clip_dur / target_seg)))
            while parts > 1 and (clip_dur / parts) < min_seg:
                parts -= 1
            while (clip_dur / parts) > max_seg:
                parts += 1
            # Slight deterministic variation across sub-cuts on long-form, clamped strictly within [min_seg, max_seg]
            if not is_short and parts >= 2:
                avg = clip_dur / parts
                room = min(avg - min_seg, max_seg - avg, 0.45)
                if room > 0.05:
                    durs = []
                    for i in range(parts):
                        if parts % 2 == 1 and i == parts - 1:
                            durs.append(avg)
                        else:
                            durs.append(avg + (room if i % 2 == 0 else -room))
                else:
                    durs = [avg] * parts
            else:
                durs = [clip_dur / parts] * parts
            for seg_dur in durs:
                expanded.append({
                    "image_path": sc["image_path"],
                    "duration": seg_dur,
                    "motion_idx": motion_idx,
                })
                motion_idx += 1
        else:
            expanded.append({
                "image_path": sc["image_path"],
                "duration": clip_dur,
                "motion_idx": motion_idx,
            })
            motion_idx += 1
    return expanded


def _render_scene_clip(image_path: Path, duration: float, width: int, height: int, fps: int, out_mp4: Path, idx: int) -> Path:
    """Render dynamic Ken Burns clip with 6 distinct zoom/pan motion presets."""
    frames = max(int(duration * fps), fps)
    mode = idx % 6
    if mode == 0:
        # Smooth zoom-in center
        z_expr = "min(zoom+0.0010,1.14)"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif mode == 1:
        # Smooth zoom-out center
        z_expr = "if(lte(zoom,1.0),1.14,max(1.001,zoom-0.0010))"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif mode == 2:
        # Slow pan left -> right at slight zoom
        z_expr = "1.12"
        x_expr = f"(iw-iw/zoom)*(on/{frames})"
        y_expr = "ih/2-(ih/zoom/2)"
    elif mode == 3:
        # Slow pan right -> left at slight zoom
        z_expr = "1.12"
        x_expr = f"(iw-iw/zoom)*(1-on/{frames})"
        y_expr = "ih/2-(ih/zoom/2)"
    elif mode == 4:
        # Subtle push upward
        z_expr = "min(zoom+0.0008,1.13)"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = f"(ih-ih/zoom)*(1-on/{frames})*0.75"
    else:
        # Subtle pull downward
        z_expr = "if(lte(zoom,1.0),1.13,max(1.001,zoom-0.0008))"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = f"(ih-ih/zoom)*(on/{frames})*0.75"

    vf = (
        f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
        f"crop={width * 2}:{height * 2},"
        f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={frames}:s={width}x{height}:fps={fps},"
        "format=yuv420p"
    )
    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-i", str(image_path),
        "-vf", vf,
        "-t", f"{duration:.3f}",
        "-r", str(fps),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        "-an", str(out_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out_mp4


def _concat_with_xfade(clips: List[Path], durations: List[float], xfade_dur: float, out_mp4: Path) -> Path:
    if len(clips) == 1:
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(clips[0]), "-c", "copy", str(out_mp4)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return out_mp4

    if len(clips) > 18:
        list_file = out_mp4.parent / "clips_concat.txt"
        with open(list_file, "w", encoding="utf-8") as f:
            for c in clips:
                safe = str(c.resolve()).replace("\\", "/").replace("'", "'\\''")
                f.write(f"file '{safe}'\n")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", str(out_mp4)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return out_mp4

    inputs: List[str] = []
    for c in clips:
        inputs += ["-i", str(c)]

    filters: List[str] = []
    last_label = "[0:v]"
    offset = max(0.2, durations[0] - xfade_dur)
    for i in range(1, len(clips)):
        out_label = f"[v{i}]" if i < len(clips) - 1 else "[vout]"
        filters.append(f"{last_label}[{i}:v]xfade=transition=fade:duration={xfade_dur}:offset={offset:.3f}{out_label}")
        last_label = out_label
        offset += max(0.2, durations[i] - xfade_dur)

    cmd = [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", ";".join(filters),
        "-map", "[vout]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out_mp4


def verify_mp4(path: Path, video_format: str) -> float:
    """Pre-upload MP4 existence, size, and duration safety guard."""
    if not path.exists() or path.stat().st_size < 100_000:
        raise RuntimeError(f"Invalid output MP4 (missing or too small): {path}")
    dur = probe_duration(path)
    if video_format == "short" and (dur < 20 or dur > 95):
        raise RuntimeError(f"Short duration out of safe bounds: {dur:.2f}s")
    if dur < 10:
        raise RuntimeError(f"Video duration suspiciously short: {dur:.2f}s")
    return dur


def compose_video(
    scenes: List[Dict],
    mixed_audio: Path,
    hook_text: str,
    era_badge: str,
    lang: str,
    video_format: str,
    work_dir: Path,
    out_mp4: Path,
) -> float:
    spec = FORMAT_SPECS[video_format]
    width, height, fps = spec["width"], spec["height"], spec["fps"]
    xfade_dur = 0.35

    total_audio_dur = probe_duration(mixed_audio)
    if video_format == "short" and total_audio_dur > 80.0:
        adjusted_audio = work_dir / "audio_atempo.wav"
        factor = total_audio_dur / 75.0
        total_audio_dur = apply_light_atempo(mixed_audio, adjusted_audio, factor)
        mixed_audio = adjusted_audio
        scale = total_audio_dur / max(0.1, sum(s["duration"] for s in scenes))
        for s in scenes:
            s["duration"] = max(1.0, s["duration"] * scale)

    clips: List[Path] = []
    durs: List[float] = []
    is_short = video_format == "short"
    # Use xfade only on compact short-form clip counts; long subdivided renders use fast concat
    base_pad = xfade_dur if (is_short and len(scenes) <= 18) else 0.0
    shots = _split_long_shots(scenes, pad=base_pad, is_short=is_short)
    if len(shots) > 18 and base_pad > 0:
        shots = _split_long_shots(scenes, pad=0.0, is_short=is_short)
    for idx, sh in enumerate(shots):
        clip_path = work_dir / f"clip_{idx:03d}.mp4"
        _render_scene_clip(Path(sh["image_path"]), sh["duration"], width, height, fps, clip_path, sh["motion_idx"])
        clips.append(clip_path)
        durs.append(sh["duration"])

    raw_video = work_dir / "raw_video.mp4"
    _concat_with_xfade(clips, durs, xfade_dur, raw_video)

    ass_path = generate_ass_subtitles(scenes, hook_text, era_badge, lang, width, height, work_dir / "subs.ass")
    ass_escaped = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")

    inputs = ["-i", str(raw_video), "-i", str(mixed_audio)]
    if WATERMARK_PATH.exists():
        inputs += ["-i", str(WATERMARK_PATH)]
        wm_w = 96 if height > width else 82
        fc = (
            f"[0:v]subtitles='{ass_escaped}'[sub];"
            f"[2:v]scale={wm_w}:-1,format=rgba,colorchannelmixer=aa=0.50[wm];"
            f"[sub][wm]overlay=W-w-36:36[vout]"
        )
    else:
        fc = f"[0:v]subtitles='{ass_escaped}'[vout]"

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", fc,
        "-map", "[vout]", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-r", str(fps),
        "-shortest",
        "-movflags", "+faststart",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return verify_mp4(out_mp4, video_format)
