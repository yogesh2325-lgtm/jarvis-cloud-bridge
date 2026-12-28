import os
import re
import json
import time
import uuid
import shutil
import asyncio
import tempfile
import threading
import subprocess
from pathlib import Path
from typing import Dict, Any, List, Tuple
import requests
import edge_tts
from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from gemini_helper import call_gemini, call_gemini_vision
from web_brain import answer_tutor, answer_web_ai, answer_busy_caller, plan_screen_action, plan_master_command

app = FastAPI(title="JARVIS Pro Studio v6.0")

SECRET_TOKEN = os.environ.get("JARVIS_TOKEN", "yogesh123").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "59427099-69883285e79528fdef576fce5").strip()
PEXELS_API_KEY = os.environ.get("PEXELS_API_KEY", "").strip()
ELEVENLABS_API_KEY = os.environ.get("ELEVENLABS_API_KEY", "").strip()
ELEVENLABS_VOICE_ID = os.environ.get("ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJgB").strip()

BASE_DIR = Path("studio_data")
VIDEOS_DIR = BASE_DIR / "videos"
UPLOADS_DIR = BASE_DIR / "uploads"
VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

JOBS: Dict[str, Dict[str, Any]] = {}


def cleanup_old_videos(keep: int = 10):
    files = sorted(VIDEOS_DIR.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except Exception:
            pass


def clean_topic(raw: str) -> str:
    t = re.sub(r"https?://\S+", "", raw.strip())
    remove_words = [
        r"\bjarvis\b", r"\bshort\b", r"\bshorts\b", r"\bvideo\b", r"\breel\b", r"\breels\b",
        r"\bbanao\b", r"\bbana\b", r"\bke\s+do\b", r"\bdo\b", r"\bmujhe\b", r"\bmuje\b",
        r"\bek\b", r"\bak\b", r"\bdam\b", r"\bnext\s+level\b", r"\beditinge?\b",
        r"\bviral\b", r"\bplease\b", r"\bpls\b", r"\bpar\b", r"\bpe\b", r"\bper\b",
    ]
    cleaned = t
    for w in remove_words:
        cleaned = re.sub(w, " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-?!")
    return cleaned if len(cleaned) >= 3 else raw.strip()


def get_pro_script(topic: str) -> Tuple[Dict[str, Any], str]:
    prompt = f"""
Tum India ke top viral documentary Shorts / Reels director ho (Dhruv Rathee / FactTechz style).
User Topic: "{topic}"

STRICT RULES:
1. Sirf ASLI, VERIFIED, SPECIFIC, SHOCKING FACTS do jo 100% "{topic}" ke baare mein hon — real numbers, scientific naam, ya mind-blowing comparisons ke saath.
2. Koi generic bakwas ya filler line mat likhna (jaise "99 percent log nahi jaante" ya "vaigyanikon ne research ki" bina asli fact ke — STRICTLY FORBIDDEN).
3. EXACT 7 scenes banao (total ~35-42 second reel):
   - Scene 1: Ultra-strong 1-line Hook directly about "{topic}".
   - Scene 2 to 6: Har scene mein ek alag, solid, concrete fact about "{topic}" with exact detail/number.
   - Scene 7: Punchy ending twist + short subscribe CTA.
4. Har scene mein ye 3 exact fields hon:
   - "voice_hi": Conversational, dramatic Hindi narration Devanagari script mein (11 se 15 shabd, bolne mein natural aur smooth, koi emoji/asterisk/bracket nahi).
   - "caption_hinglish": WAHI exact line Hinglish (sirf English A-Z letters aur numbers) mein, word-for-word match karti hui, koi emoji nahi.
   - "visuals": 2 alag specific English stock video search keywords ki list (2-3 words each), jo us scene ke visual se 100% match karein.

Sirf valid JSON object return karo is exact format mein:
{{
  "badge": "SHORT 2-3 WORD UPPERCASE TOPIC TITLE",
  "scenes": [
    {{
      "voice_hi": "...",
      "caption_hinglish": "...",
      "visuals": ["query 1", "query 2"]
    }}
  ]
}}
"""
    raw, err = call_gemini(prompt, expect_json=True)
    if not raw:
        return {}, f"Gemini AI connect nahi hua ({err}). Render par GEMINI_API_KEY check karo."

    try:
        cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
        m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        obj = json.loads(m.group(0) if m else cleaned)
        scenes = obj.get("scenes", [])
        valid = []
        for s in scenes:
            vh = str(s.get("voice_hi", "")).strip()
            ch = str(s.get("caption_hinglish", "")).strip()
            vis = s.get("visuals", [])
            if isinstance(vis, str):
                vis = [vis]
            vis = [str(v).strip() for v in vis if str(v).strip()]
            if not vis:
                vis = [topic, "cinematic science"]
            if len(vis) == 1:
                vis.append(vis[0])
            if vh and ch:
                valid.append({"voice_hi": vh, "caption_hinglish": ch, "visuals": vis[:2]})
        if len(valid) < 4:
            return {}, "Gemini ne incomplete script bheji, dubara try karo."
        badge = re.sub(r"[^A-Za-z0-9\s-]", "", str(obj.get("badge", topic))).upper().strip()[:28] or "SHOCKING FACTS"
        return {"badge": badge, "scenes": valid[:7]}, ""
    except Exception as e:
        return {}, f"Script JSON parse error: {str(e)[:80]}"


def get_duration(path: str, default: float = 4.5) -> float:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", path,
            ],
            stderr=subprocess.DEVNULL,
        ).decode().strip()
        val = float(out)
        return val if val > 0.4 else default
    except Exception:
        return default


def has_audio_stream(path: str) -> bool:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-select_streams", "a",
                "-show_entries", "stream=codec_type", "-of", "csv=p=0", path,
            ],
            stderr=subprocess.DEVNULL,
        ).decode().strip()
        return bool(out)
    except Exception:
        return False


def master_voice_audio(in_mp3: str, out_wav: str) -> str:
    cmd = [
        "ffmpeg", "-y", "-i", in_mp3,
        "-af", "highpass=f=75,acompressor=threshold=-16dB:ratio=3:attack=5:release=60,loudnorm=I=-14:TP=-1.5:LRA=11",
        "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "160k",
        out_wav,
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if res.returncode == 0 and os.path.exists(out_wav) and os.path.getsize(out_wav) > 1500:
        return out_wav
    return in_mp3


def generate_pro_voice(text: str, out_raw: str) -> Tuple[bool, str]:
    clean_txt = re.sub(r"[*_#`~\[\](){}]", "", text).strip()
    if not clean_txt:
        return False, "Empty voice text"

    err_log = []
    if ELEVENLABS_API_KEY:
        try:
            r = requests.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVENLABS_VOICE_ID}",
                headers={
                    "xi-api-key": ELEVENLABS_API_KEY,
                    "Content-Type": "application/json",
                    "Accept": "audio/mpeg",
                },
                json={
                    "text": clean_txt,
                    "model_id": "eleven_multilingual_v2",
                    "voice_settings": {
                        "stability": 0.45,
                        "similarity_boost": 0.78,
                        "style": 0.35,
                        "use_speaker_boost": True,
                    },
                },
                timeout=30,
            )
            if r.status_code == 200 and len(r.content) > 2000:
                with open(out_raw, "wb") as f:
                    f.write(r.content)
                return True, "ElevenLabs Studio"
            err_log.append(f"ElevenLabs HTTP {r.status_code}")
        except Exception as e:
            err_log.append(f"ElevenLabs err: {str(e)[:50]}")

    for voice_name, pitch in [("hi-IN-MadhurNeural", "-2Hz"), ("hi-IN-SwaraNeural", "+0Hz")]:
        # Fallback voice if primary fails
        fallback_voice = "en-IN-NeerjaNeural"
        try:
            async def _run():
                comm = edge_tts.Communicate(clean_txt, voice=voice_name, rate="+6%", pitch=pitch)
                await comm.save(out_raw)

            asyncio.run(_run())
            if os.path.exists(out_raw) and os.path.getsize(out_raw) > 1500:
                return True, f"Edge Neural ({voice_name})"
        except Exception as e:
            err_log.append(f"{voice_name}: {str(e)[:60]}")

    return False, " | ".join(err_log) or "Voice engine failed"


def download_pexels_clip(query: str, out_path: str, used_ids: set) -> bool:
    if not PEXELS_API_KEY:
        return False
    try:
        r = requests.get(
            "https://api.pexels.com/videos/search",
            headers={"Authorization": PEXELS_API_KEY},
            params={"query": query, "orientation": "portrait", "per_page": 10},
            timeout=15,
        )
        if r.status_code != 200:
            return False
        for vid in r.json().get("videos", []):
            vid_key = f"pxl_{vid.get('id')}"
            if vid_key in used_ids:
                continue
            files = sorted(
                [f for f in vid.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("link")],
                key=lambda f: abs((f.get("width") or 720) - 720),
            )
            if not files:
                continue
            vr = requests.get(files[0]["link"], stream=True, timeout=25)
            if vr.status_code == 200:
                with open(out_path, "wb") as f:
                    for ch in vr.iter_content(65536):
                        f.write(ch)
                if os.path.getsize(out_path) > 35000:
                    used_ids.add(vid_key)
                    return True
    except Exception:
        pass
    return False


def download_pixabay_clip(query: str, out_path: str, used_ids: set) -> bool:
    if not PIXABAY_API_KEY:
        return False
    words = query.split()
    attempts = [query]
    if len(words) > 2:
        attempts.append(" ".join(words[:2]))
    if len(words) >= 1:
        attempts.append(words[0])

    for q in attempts:
        try:
            r = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": PIXABAY_API_KEY, "q": q, "per_page": 12, "safesearch": "true"},
                timeout=15,
            )
            if r.status_code != 200:
                continue
            for hit in r.json().get("hits", []):
                vid_key = f"pxb_{hit.get('id')}"
                if vid_key in used_ids:
                    continue
                vids = hit.get("videos", {})
                url = (
                    vids.get("medium", {}).get("url")
                    or vids.get("large", {}).get("url")
                    or vids.get("small", {}).get("url")
                )
                if not url:
                    continue
                vr = requests.get(url, stream=True, timeout=25)
                if vr.status_code == 200:
                    with open(out_path, "wb") as f:
                        for ch in vr.iter_content(65536):
                            f.write(ch)
                    if os.path.getsize(out_path) > 35000:
                        used_ids.add(vid_key)
                        return True
        except Exception:
            continue
    return False


def fetch_hd_clip(query: str, out_path: str, used_ids: set) -> bool:
    if download_pexels_clip(query, out_path, used_ids):
        return True
    if download_pixabay_clip(query, out_path, used_ids):
        return True
    for fb in ["cinematic space", "technology abstract", "nature earth"]:
        if download_pexels_clip(fb, out_path, used_ids) or download_pixabay_clip(fb, out_path, used_ids):
            return True
    return False


def download_video_from_url(url: str, out_path: str) -> Tuple[bool, str]:
    u = url.strip()
    if not u:
        return False, "URL empty hai"
    m = re.search(r"/file/d/([a-zA-Z0-9_-]+)", u)
    if m:
        u = f"https://drive.google.com/uc?export=download&id={m.group(1)}"

    # Try yt-dlp first for Instagram / YouTube / social reel links
    if any(dom in u.lower() for dom in ["instagram.com", "youtu.be", "youtube.com", "tiktok.com", "facebook.com", "fb.watch"]):
        try:
            cmd = [
                "yt-dlp", "-f", "best[height<=720][ext=mp4]/best[ext=mp4]/best",
                "--no-playlist", "--max-filesize", "80M",
                "-o", out_path, u,
            ]
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=55)
            if os.path.exists(out_path) and os.path.getsize(out_path) > 20000:
                return True, ""
            return False, "Link download block hua (Insta login limit) — trending reel file sidhe upload karo!"
        except Exception as e:
            return False, f"Link download fail: {str(e)[:60]}"

    try:
        r = requests.get(u, stream=True, timeout=60)
        if r.status_code == 200:
            with open(out_path, "wb") as f:
                for ch in r.iter_content(131072):
                    f.write(ch)
            if os.path.exists(out_path) and os.path.getsize(out_path) > 20000:
                return True, ""
    except Exception as e:
        return False, f"Direct download error: {str(e)[:60]}"
    return False, "Video link se download nahi ho paya"


def fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int((sec - int(sec)) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_hormozi_ass(caption_text: str, duration: float, ass_path: str, top_badge: str = ""):
    clean = re.sub(r"[^A-Za-z0-9\s!?.,'-]", "", caption_text).upper().strip()
    words = clean.split()
    if not words:
        words = ["WATCH", "THIS"]

    weights = [max(len(w), 2) + 1.5 for w in words]
    total_w = sum(weights)
    times = []
    cur = 0.0
    for wt in weights:
        w_dur = (wt / total_w) * duration
        times.append((cur, cur + w_dur))
        cur += w_dur

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 720
PlayResY: 1280
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: PopCap,DejaVu Sans,58,&H00FFFFFF,&H0000EAFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,6,3,2,40,40,280,1
Style: Badge,DejaVu Sans,34,&H0000EAFF,&H00FFFFFF,&H00000000,&HB0000000,-1,0,0,0,100,100,2,0,3,10,0,8,40,40,105,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    if top_badge:
        safe_b = top_badge.replace("{", "").replace("}", "")
        lines.append(f"Dialogue: 1,0:00:00.00,{fmt_ass_time(duration)},Badge,,0,0,0,,{safe_b}\n")

    group_size = 3
    for g_start in range(0, len(words), group_size):
        g_words = words[g_start:g_start + group_size]
        g_times = times[g_start:g_start + group_size]
        for active_idx in range(len(g_words)):
            t0, t1 = g_times[active_idx]
            rendered = []
            for j, w in enumerate(g_words):
                sw = w.replace("{", "").replace("}", "")
                if j == active_idx:
                    rendered.append(r"{\c&H00E5FF&\t(0,75,\fscx110\fscy110)\t(75,160,\fscx100\fscy100)}" + sw + r"{\c&HFFFFFF&}")
                else:
                    rendered.append(r"{\c&HFFFFFF&}" + sw)
            lines.append(f"Dialogue: 0,{fmt_ass_time(t0)},{fmt_ass_time(t1)},PopCap,,0,0,0,,{' '.join(rendered)}\n")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.writelines(lines)


def render_fast_shot(
    clip_path: str,
    dur: float,
    out_mp4: str,
    shot_idx: int,
    start_sec: float = 0.0,
    contrast: float = 1.10,
    saturation: float = 1.24,
    brightness: float = -0.03,
    use_vignette: bool = True,
    keep_audio: bool = False,
) -> bool:
    if clip_path and os.path.exists(clip_path):
        if start_sec > 0.0:
            inputs = ["-ss", f"{start_sec:.2f}", "-stream_loop", "-1", "-i", clip_path]
        else:
            inputs = ["-stream_loop", "-1", "-i", clip_path]
    else:
        inputs = ["-f", "lavfi", "-i", f"color=c=#110924:s=800x1422:d={dur:.2f}"]

    if shot_idx % 2 == 0:
        crop_expr = "crop=720:1280:'max(0,min(iw-720,(iw-720)/2+30*sin(t*0.9)))':'max(0,min(ih-1280,(ih-1280)/2-22*cos(t*0.7)))'"
    else:
        crop_expr = "crop=720:1280:'max(0,min(iw-720,(iw-720)/2-30*sin(t*0.9)))':'max(0,min(ih-1280,(ih-1280)/2+22*cos(t*0.7)))'"

    vig = ",vignette=PI/5" if use_vignette else ""
    vf = (
        f"scale=800:1422:force_original_aspect_ratio=increase,crop=800:1422,"
        f"{crop_expr},fps=30,eq=contrast={contrast:.2f}:saturation={saturation:.2f}:brightness={brightness:.2f}{vig}"
    )
    audio_flags = ["-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2"] if keep_audio else ["-an"]
    cmd = [
        "ffmpeg", "-y", "-threads", "2", *inputs,
        "-t", f"{dur:.2f}",
        "-vf", vf,
        *audio_flags,
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        out_mp4,
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return res.returncode == 0 and os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 3000


def render_pro_scene(clip1: str, clip2: str, audio_path: str, caption: str, badge: str, out_mp4: str, work_dir: str, scene_idx: int) -> bool:
    dur = get_duration(audio_path, 4.5)
    half1 = dur * 0.52
    half2 = max(0.6, dur - half1)

    s1 = os.path.join(work_dir, f"s_{scene_idx}_a.mp4")
    s2 = os.path.join(work_dir, f"s_{scene_idx}_b.mp4")
    ok1 = render_fast_shot(clip1, half1, s1, scene_idx * 2)
    ok2 = render_fast_shot(clip2 if clip2 else clip1, half2, s2, scene_idx * 2 + 1)

    if not ok1 and not ok2:
        return False

    shots_txt = os.path.join(work_dir, f"shots_{scene_idx}.txt")
    with open(shots_txt, "w", encoding="utf-8") as f:
        if ok1:
            f.write(f"file '{s1}'\n")
        if ok2:
            f.write(f"file '{s2}'\n")

    vis_merged = os.path.join(work_dir, f"vis_{scene_idx}.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-threads", "2", "-f", "concat", "-safe", "0", "-i", shots_txt, "-c", "copy", vis_merged],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    ass_name = f"cap_{scene_idx}.ass"
    ass_path = os.path.join(work_dir, ass_name)
    build_hormozi_ass(caption, dur, ass_path, top_badge=badge if scene_idx == 0 else "")

    cmd = [
        "ffmpeg", "-y", "-threads", "2",
        "-i", vis_merged, "-i", audio_path,
        "-t", f"{dur:.2f}",
        "-vf", f"ass={ass_name}",
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2",
        out_mp4,
    ]
    res = subprocess.run(cmd, cwd=work_dir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    for tmp in (s1, s2, vis_merged, clip1, clip2):
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass

    return res.returncode == 0 and os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 5000


def mix_ambient_bgm(in_video: str, out_video: str) -> bool:
    dur = get_duration(in_video, 35.0)
    fade_out_st = max(0.5, dur - 1.5)
    bgm_expr = (
        "0.22*sin(2*PI*55*t)"
        "+0.15*sin(2*PI*82.41*t)"
        "+0.12*sin(2*PI*110*t)*(0.7+0.3*sin(2*PI*0.35*t))"
        "+0.08*sin(2*PI*164.81*t)*(0.6+0.4*sin(2*PI*0.22*t))"
    )
    cmd = [
        "ffmpeg", "-y", "-threads", "2",
        "-i", in_video,
        "-f", "lavfi", "-t", f"{dur:.2f}", "-i", f"aevalsrc={bgm_expr}:s=44100",
        "-filter_complex",
        f"[1:a]lowpass=f=260,volume=0.14,afade=t=in:st=0:d=1.2,afade=t=out:st={fade_out_st:.2f}:d=1.4[bgm];"
        f"[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]",
        "-map", "0:v:0", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
        out_video,
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return res.returncode == 0 and os.path.exists(out_video) and os.path.getsize(out_video) > 20000


def detect_scene_cuts(ref_path: str, total_dur: float) -> List[Tuple[float, float]]:
    cuts = [0.0]
    try:
        proc = subprocess.run(
            ["ffmpeg", "-i", ref_path, "-t", f"{total_dur:.2f}", "-vf", "select='gt(scene,0.28)',showinfo", "-f", "null", "-"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=35,
        )
        txt = proc.stderr.decode("utf-8", errors="ignore")
        for m in re.finditer(r"pts_time:([0-9.]+)", txt):
            t = float(m.group(1))
            if t - cuts[-1] >= 1.15 and t < (total_dur - 0.8):
                cuts.append(t)
                if len(cuts) >= 14:
                    break
    except Exception:
        pass

    if len(cuts) < 3:
        # Smooth viral beat-pacing fallback (~2.3s per cut)
        cuts = []
        step = max(1.8, min(2.6, total_dur / max(3, int(total_dur / 2.3))))
        cur = 0.0
        while cur < total_dur - 0.8 and len(cuts) < 14:
            cuts.append(cur)
            cur += step

    segments = []
    for i, t0 in enumerate(cuts):
        t1 = cuts[i + 1] if i + 1 < len(cuts) else total_dur
        if t1 - t0 >= 0.6:
            segments.append((t0, t1))
    return segments or [(0.0, total_dur)]


def analyze_reference_look(ref_path: str, ref_dur: float, work_dir: str) -> Dict[str, Any]:
    style = {"contrast": 1.12, "saturation": 1.24, "brightness": -0.02, "vignette": True, "style_name": "Viral High-Contrast"}
    f1 = os.path.join(work_dir, "rf1.jpg")
    f2 = os.path.join(work_dir, "rf2.jpg")
    for idx, ts in enumerate([ref_dur * 0.25, ref_dur * 0.65]):
        out_f = f1 if idx == 0 else f2
        subprocess.run(
            ["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", ref_path, "-frames:v", "1", "-vf", "scale=480:-1", "-q:v", "4", out_f],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    prompt = """Analyze these 2 frames from a trending Instagram Reel.
Return ONLY valid JSON with FFmpeg color grading values to match its exact visual vibe:
{
  "style_name": "2-3 word style name",
  "contrast": 1.12,
  "saturation": 1.25,
  "brightness": -0.02,
  "vignette": true
}
Keep contrast between 0.95 and 1.28, saturation between 0.85 and 1.45, brightness between -0.08 and 0.08."""
    raw, _ = call_gemini_vision(prompt, [f1, f2], expect_json=True)
    if raw:
        try:
            cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            obj = json.loads(m.group(0) if m else cleaned)
            style["contrast"] = max(0.95, min(1.28, float(obj.get("contrast", 1.12))))
            style["saturation"] = max(0.85, min(1.45, float(obj.get("saturation", 1.24))))
            style["brightness"] = max(-0.08, min(0.08, float(obj.get("brightness", -0.02))))
            style["vignette"] = bool(obj.get("vignette", True))
            sn = str(obj.get("style_name", "Viral Reel Look")).strip()[:30]
            if sn:
                style["style_name"] = sn
        except Exception:
            pass
    return style


def run_clone_style_job(job_id: str, my_path: str, my_url: str, ref_path: str, ref_url: str, audio_mode: str, caption_text: str):
    work_dir = tempfile.mkdtemp(prefix="jarvis_clone_")
    try:
        src_my = my_path
        if not src_my and my_url:
            JOBS[job_id]["status"] = "Tumhari raw video download ho rahi hai..."
            src_my = os.path.join(work_dir, "my_src.mp4")
            ok, err = download_video_from_url(my_url, src_my)
            if not ok:
                JOBS[job_id]["status"] = f"❌ Tumhari video error: {err}"
                JOBS[job_id]["done"] = True
                return

        src_ref = ref_path
        if not src_ref and ref_url:
            JOBS[job_id]["status"] = "Trending reference reel download ho rahi hai..."
            src_ref = os.path.join(work_dir, "ref_src.mp4")
            ok, err = download_video_from_url(ref_url, src_ref)
            if not ok:
                JOBS[job_id]["status"] = f"❌ Reference reel error: {err}"
                JOBS[job_id]["done"] = True
                return

        if not src_my or not os.path.exists(src_my) or not src_ref or not os.path.exists(src_ref):
            JOBS[job_id]["status"] = "❌ Dono videos (Tumhari video + Reference reel) zaroori hain."
            JOBS[job_id]["done"] = True
            return

        ref_dur = min(45.0, max(4.0, get_duration(src_ref, 15.0)))
        my_dur = max(2.0, get_duration(src_my, 15.0))

        JOBS[job_id]["status"] = "Gemini Vision + FFmpeg trending reel ke cuts & color style analyze kar rahe hain..."
        segments = detect_scene_cuts(src_ref, ref_dur)
        look = analyze_reference_look(src_ref, ref_dur, work_dir)

        JOBS[job_id]["status"] = f"Style mil gaya ({look['style_name']})! {len(segments)} matched cuts render ho rahe hain..."
        keep_my_audio = audio_mode in ("orig", "mix") and has_audio_stream(src_my)
        part_files = []
        n_segs = len(segments)
        for idx, (t0, t1) in enumerate(segments):
            seg_dur = max(0.6, t1 - t0)
            max_start = max(0.0, my_dur - seg_dur - 0.1)
            start_pos = (idx / max(1, n_segs)) * max_start if max_start > 0.2 else 0.0
            part_out = os.path.join(work_dir, f"p_{idx}.mp4")
            ok = render_fast_shot(
                src_my, seg_dur, part_out, idx,
                start_sec=start_pos,
                contrast=look["contrast"],
                saturation=look["saturation"],
                brightness=look["brightness"],
                use_vignette=look["vignette"],
                keep_audio=keep_my_audio,
            )
            if ok:
                part_files.append(part_out)

        if not part_files:
            JOBS[job_id]["status"] = "❌ Clone render fail hua."
            JOBS[job_id]["done"] = True
            return

        concat_txt = os.path.join(work_dir, "clone_concat.txt")
        with open(concat_txt, "w", encoding="utf-8") as f:
            for pf in part_files:
                f.write(f"file '{pf}'\n")

        merged = os.path.join(work_dir, "clone_merged.mp4")
        subprocess.run(
            ["ffmpeg", "-y", "-threads", "2", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", merged],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        # Optional Hormozi pop captions
        vis_ready = merged
        if caption_text.strip():
            JOBS[job_id]["status"] = "Pop captions apply ho rahe hain..."
            ass_name = "clone_cap.ass"
            build_hormozi_ass(caption_text.strip(), ref_dur, os.path.join(work_dir, ass_name))
            captioned = os.path.join(work_dir, "clone_cap.mp4")
            cmd_cap = [
                "ffmpeg", "-y", "-threads", "2", "-i", merged,
                "-vf", f"ass={ass_name}",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "copy", captioned,
            ]
            if subprocess.run(cmd_cap, cwd=work_dir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                vis_ready = captioned

        JOBS[job_id]["status"] = "Trending audio sync aur final master ho raha hai..."
        filename = f"cloned_reel_{int(time.time())}.mp4"
        final_path = str(VIDEOS_DIR / filename)
        ref_has_aud = has_audio_stream(src_ref)
        my_has_aud = has_audio_stream(vis_ready)

        if audio_mode == "ref" and ref_has_aud:
            cmd_fin = [
                "ffmpeg", "-y", "-threads", "2",
                "-i", vis_ready, "-i", src_ref,
                "-t", f"{ref_dur:.2f}",
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest",
                final_path,
            ]
            subprocess.run(cmd_fin, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif audio_mode == "mix" and ref_has_aud and my_has_aud:
            cmd_fin = [
                "ffmpeg", "-y", "-threads", "2",
                "-i", vis_ready, "-i", src_ref,
                "-t", f"{ref_dur:.2f}",
                "-filter_complex", "[1:a]volume=0.28[bg];[0:a][bg]amix=inputs=2:duration=first:normalize=0[aout]",
                "-map", "0:v:0", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                final_path,
            ]
            subprocess.run(cmd_fin, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            shutil.copyfile(vis_ready, final_path)

        if not os.path.exists(final_path) or os.path.getsize(final_path) < 10000:
            shutil.copyfile(vis_ready, final_path)

        cleanup_old_videos()
        aud_tag = "Ref Trending Audio" if (audio_mode == "ref" and ref_has_aud) else ("Mixed Audio" if audio_mode == "mix" else "Original Audio")
        JOBS[job_id]["status"] = f"✅ Style Cloned! ({int(ref_dur)}s | {len(part_files)} Cuts | {look['style_name']} | {aud_tag})"
        JOBS[job_id]["video"] = filename
        JOBS[job_id]["done"] = True
    except Exception as e:
        JOBS[job_id]["status"] = f"❌ Clone error: {str(e)[:85]}"
        JOBS[job_id]["done"] = True
    finally:
        for p in (my_path, ref_path):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass
        shutil.rmtree(work_dir, ignore_errors=True)


def run_viral_shorts_job(job_id: str, topic: str):
    work_dir = tempfile.mkdtemp(prefix="jarvis_v4_")
    try:
        JOBS[job_id]["status"] = "Director AI real verified facts likh raha hai..."
        script_data, err = get_pro_script(topic)
        if err:
            JOBS[job_id]["status"] = f"❌ {err}"
            JOBS[job_id]["done"] = True
            return

        badge = script_data["badge"]
        scenes = script_data["scenes"]
        used_ids = set()
        scene_mp4s = []
        voice_engine_used = ""

        for idx, sc in enumerate(scenes):
            JOBS[job_id]["status"] = f"Scene {idx + 1}/{len(scenes)}: Studio Voice + 2 Fast HD Cuts + Pop Captions..."
            raw_mp3 = os.path.join(work_dir, f"vraw_{idx}.mp3")
            mas_m4a = os.path.join(work_dir, f"vmas_{idx}.m4a")
            c1 = os.path.join(work_dir, f"c1_{idx}.mp4")
            c2 = os.path.join(work_dir, f"c2_{idx}.mp4")
            scene_out = os.path.join(work_dir, f"scene_{idx}.mp4")

            ok_tts, v_info = generate_pro_voice(sc["voice_hi"], raw_mp3)
            if not ok_tts:
                JOBS[job_id]["status"] = f"❌ Voice fail hui ({v_info})."
                JOBS[job_id]["done"] = True
                return
            voice_engine_used = v_info
            audio_ready = master_voice_audio(raw_mp3, mas_m4a)

            ok_c1 = fetch_hd_clip(sc["visuals"][0], c1, used_ids)
            ok_c2 = fetch_hd_clip(sc["visuals"][1], c2, used_ids)

            if render_pro_scene(c1 if ok_c1 else "", c2 if ok_c2 else "", audio_ready, sc["caption_hinglish"], badge, scene_out, work_dir, idx):
                scene_mp4s.append(scene_out)

        if not scene_mp4s:
            JOBS[job_id]["status"] = "❌ Render error: Koi scene compile nahi hua."
            JOBS[job_id]["done"] = True
            return

        JOBS[job_id]["status"] = "Final Pro Cut + Cinematic Ambient BGM mix ho raha hai..."
        concat_txt = os.path.join(work_dir, "concat.txt")
        with open(concat_txt, "w", encoding="utf-8") as f:
            for sp in scene_mp4s:
                f.write(f"file '{sp}'\n")

        merged_raw = os.path.join(work_dir, "merged.mp4")
        subprocess.run(
            ["ffmpeg", "-y", "-threads", "2", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", merged_raw],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        filename = f"pro_reel_{int(time.time())}.mp4"
        final_path = str(VIDEOS_DIR / filename)
        if not mix_ambient_bgm(merged_raw, final_path):
            shutil.copyfile(merged_raw, final_path)

        dur_total = get_duration(final_path, 0.0)
        cleanup_old_videos()
        JOBS[job_id]["status"] = f"✅ Ready! ({int(dur_total)}s | {voice_engine_used} | {len(scene_mp4s)*2} Fast Cuts)"
        JOBS[job_id]["video"] = filename
        JOBS[job_id]["done"] = True
    except Exception as e:
        JOBS[job_id]["status"] = f"❌ Error: {str(e)[:90]}"
        JOBS[job_id]["done"] = True
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def run_link_to_reel_job(job_id: str, url: str):
    try:
        JOBS[job_id]["status"] = "Link analyze ho raha hai..."
        title = ""
        try:
            out = subprocess.check_output(
                ["yt-dlp", "--dump-json", "--no-download", url],
                stderr=subprocess.DEVNULL, timeout=25,
            ).decode()
            info = json.loads(out.splitlines()[0])
            title = info.get("title") or info.get("description", "")[:90]
        except Exception:
            title = ""

        topic = title.strip() if title.strip() else f"Viral topic from {url}"
        JOBS[job_id]["topic"] = f"Link-to-Reel: {topic[:40]}"
        run_viral_shorts_job(job_id, topic)
    except Exception as e:
        JOBS[job_id]["status"] = f"❌ Link error: {str(e)[:75]}"
        JOBS[job_id]["done"] = True


def run_edit_video_job(job_id: str, input_path: str, drive_url: str, style: str, custom_note: str):
    work_dir = tempfile.mkdtemp(prefix="jarvis_edit_")
    try:
        src = input_path
        if not src and drive_url:
            JOBS[job_id]["status"] = "Video link se download ho raha hai..."
            src = os.path.join(work_dir, "input.mp4")
            ok, err = download_video_from_url(drive_url, src)
            if not ok:
                JOBS[job_id]["status"] = f"❌ {err}"
                JOBS[job_id]["done"] = True
                return

        if not src or not os.path.exists(src):
            JOBS[job_id]["status"] = "❌ Video file nahi mili"
            JOBS[job_id]["done"] = True
            return

        JOBS[job_id]["status"] = "Pro 9:16 Color Grade + Audio Mastering chal rahi hai..."
        vf = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,eq=contrast=1.10:saturation=1.24,vignette=PI/5"
        if "cinematic" in (style + custom_note).lower():
            vf = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,eq=contrast=1.14:saturation=1.15:brightness=-0.03,vignette=PI/4"

        filename = f"edited_{int(time.time())}.mp4"
        out_path = str(VIDEOS_DIR / filename)
        cmd = [
            "ffmpeg", "-y", "-threads", "2", "-i", src,
            "-vf", vf,
            "-af", "highpass=f=75,loudnorm=I=-14:TP=-1.5:LRA=11",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k",
            out_path,
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cleanup_old_videos()
        JOBS[job_id]["status"] = "✅ Pro Edited Video Ready!"
        JOBS[job_id]["video"] = filename
        JOBS[job_id]["done"] = True
    except Exception as e:
        JOBS[job_id]["status"] = f"❌ Edit error: {str(e)[:75]}"
        JOBS[job_id]["done"] = True
    finally:
        if input_path and os.path.exists(input_path):
            try:
                os.remove(input_path)
            except Exception:
                pass
        shutil.rmtree(work_dir, ignore_errors=True)


def start_short_task(topic: str) -> str:
    jid = uuid.uuid4().hex[:8]
    JOBS[jid] = {"id": jid, "topic": topic, "status": "Queued...", "done": False, "video": ""}
    threading.Thread(target=run_viral_shorts_job, args=(jid, topic), daemon=True).start()
    return jid


@app.get("/", response_class=HTMLResponse)
def studio_home():
    key_mode = "AQ (Live Auto-Discovery)" if GEMINI_API_KEY.startswith("AQ.") else ("AIza (AI Studio)" if GEMINI_API_KEY else "MISSING ❌")
    voice_st = "ELEVENLABS STUDIO HUMAN VOICE ✅" if ELEVENLABS_API_KEY else "EDGE NEURAL HINDI + MIC MASTERING ✅"
    footage_st = "PEXELS 9:16 + PIXABAY HD ✅" if PEXELS_API_KEY else "PIXABAY HD ✅"
    return (
        HTML_PAGE
        .replace("__GEMINI_STATUS__", f"READY ({key_mode})")
        .replace("__VOICE_STATUS__", voice_st)
        .replace("__FOOTAGE_STATUS__", footage_st)
    )


@app.get("/api/test")
def api_test():
    txt, g_err = call_gemini("Sirf 'OK' likho.")
    work = tempfile.mkdtemp()
    v_ok, v_info = generate_pro_voice("Namaste Yogesh, Jarvis Pro Studio ready hai.", os.path.join(work, "t.mp3"))
    shutil.rmtree(work, ignore_errors=True)
    return {
        "gemini_ok": bool(txt),
        "gemini_info": "Connected ✅" if txt else f"Failed ❌: {g_err}",
        "voice_ok": v_ok,
        "voice_info": f"Working ✅ ({v_info})" if v_ok else f"Failed ❌: {v_info}",
    }


@app.get("/api/state")
def get_state():
    vids = sorted(VIDEOS_DIR.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    jobs_list = list(JOBS.values())[-6:][::-1]
    return {
        "jobs": jobs_list,
        "videos": [{"name": v.name, "url": f"/videos/{v.name}"} for v in vids],
    }


@app.get("/videos/{filename}")
def serve_video(filename: str):
    p = VIDEOS_DIR / Path(filename).name
    if not p.exists():
        return JSONResponse({"error": "Not found"}, status_code=404)
    return FileResponse(str(p), media_type="video/mp4")


@app.post("/api/generate")
async def api_generate(request: Request):
    data = await request.json()
    topic = str(data.get("topic", "")).strip()
    if not topic:
        return JSONResponse({"error": "Topic required"}, status_code=400)
    if topic.startswith("http://") or topic.startswith("https://"):
        jid = uuid.uuid4().hex[:8]
        JOBS[jid] = {"id": jid, "topic": "Link-to-Reel", "status": "Analyzing link...", "done": False, "video": ""}
        threading.Thread(target=run_link_to_reel_job, args=(jid, topic), daemon=True).start()
        return {"ok": True, "job_id": jid}
    jid = start_short_task(topic)
    return {"ok": True, "job_id": jid}


@app.post("/api/upload_chunk")
async def upload_chunk(
    upload_id: str = Form(...),
    chunk_index: int = Form(...),
    file: UploadFile = File(...),
):
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", upload_id)
    dest = UPLOADS_DIR / f"{safe_id}.part"
    mode = "wb" if chunk_index == 0 else "ab"
    content = await file.read()
    with open(dest, mode) as f:
        f.write(content)
    return {"ok": True}


@app.post("/api/start_clone")
async def api_start_clone(request: Request):
    data = await request.json()
    my_uid = re.sub(r"[^a-zA-Z0-9_-]", "", str(data.get("my_upload_id", "")))
    ref_uid = re.sub(r"[^a-zA-Z0-9_-]", "", str(data.get("ref_upload_id", "")))
    my_url = str(data.get("my_url", "")).strip()
    ref_url = str(data.get("ref_url", "")).strip()
    audio_mode = str(data.get("audio_mode", "ref")).strip()
    caption = str(data.get("caption", "")).strip()

    my_path = str(UPLOADS_DIR / f"{my_uid}.part") if my_uid else ""
    ref_path = str(UPLOADS_DIR / f"{ref_uid}.part") if ref_uid else ""
    if my_path and not os.path.exists(my_path):
        my_path = ""
    if ref_path and not os.path.exists(ref_path):
        ref_path = ""

    jid = uuid.uuid4().hex[:8]
    JOBS[jid] = {"id": jid, "topic": "🎯 Reference Reel Clone", "status": "Queued...", "done": False, "video": ""}
    threading.Thread(
        target=run_clone_style_job,
        args=(jid, my_path, my_url, ref_path, ref_url, audio_mode, caption),
        daemon=True,
    ).start()
    return {"ok": True, "job_id": jid}


@app.post("/api/start_edit")
async def api_start_edit(request: Request):
    data = await request.json()
    upload_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(data.get("upload_id", "")))
    drive_url = str(data.get("drive_url", "")).strip()
    style = str(data.get("style", "")).strip()
    note = str(data.get("note", "")).strip()

    part_path = str(UPLOADS_DIR / f"{upload_id}.part") if upload_id else ""
    if part_path and not os.path.exists(part_path):
        part_path = ""

    jid = uuid.uuid4().hex[:8]
    JOBS[jid] = {"id": jid, "topic": "Pro Video Edit", "status": "Queued...", "done": False, "video": ""}
    threading.Thread(target=run_edit_video_job, args=(jid, part_path, drive_url, style, note), daemon=True).start()
    return {"ok": True, "job_id": jid}


@app.get("/tts")
@app.post("/tts")
async def jarvis_swara_tts(request: Request):
    import edge_tts
    from fastapi.responses import Response

    text = ""
    voice = "hi-IN-SwaraNeural"
    rate = "+4%"
    pitch = "+3Hz"
    token = (
        request.headers.get("X-Jarvis-Token")
        or request.headers.get("Authorization", "").replace("Bearer ", "").strip()
        or request.query_params.get("token", "")
    )

    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = {}
        token = body.get("token") or token
        text = str(body.get("text") or body.get("message") or "").strip()
        voice = str(body.get("voice") or voice).strip() or "hi-IN-SwaraNeural"
        rate = str(body.get("rate") or rate).strip() or "+4%"
        pitch = str(body.get("pitch") or pitch).strip() or "+3Hz"
    else:
        text = str(request.query_params.get("text") or "Namaste Yogesh! Main tumhari nayi cute AI voice Swara bol rahi hoon.").strip()
        voice = str(request.query_params.get("voice") or voice).strip() or "hi-IN-SwaraNeural"
        rate = str(request.query_params.get("rate") or rate).strip() or "+4%"
        pitch = str(request.query_params.get("pitch") or pitch).strip() or "+3Hz"

    if SECRET_TOKEN and token and token != SECRET_TOKEN:
        return JSONResponse({"error": "Invalid token"}, status_code=403)

    clean = re.sub(r"https?://\S+", "", text)
    clean = re.sub(r"[*#`_~<>]+", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()[:900]
    if not clean:
        return JSONResponse({"error": "Empty text"}, status_code=400)

    try:
        comm = edge_tts.Communicate(clean, voice=voice, rate=rate, pitch=pitch)
        chunks = []
        async for chunk in comm.stream():
            if chunk.get("type") == "audio":
                chunks.append(chunk["data"])
        audio_bytes = b"".join(chunks)
        if not audio_bytes:
            return JSONResponse({"error": "No audio generated"}, status_code=500)
        return Response(content=audio_bytes, media_type="audio/mpeg")
    except Exception as e:
        return JSONResponse({"error": f"TTS failed: {str(e)[:120]}"}, status_code=500)


@app.post("/jarvis")
async def jarvis_webhook(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}

    token = (
        body.get("token")
        or body.get("secret")
        or request.headers.get("X-Jarvis-Token")
        or request.headers.get("Authorization", "").replace("Bearer ", "").strip()
    )
    if SECRET_TOKEN and token and token != SECRET_TOKEN:
        return JSONResponse({"error": "Invalid token"}, status_code=403)

    msg = str(
        body.get("command")
        or body.get("message")
        or body.get("text")
        or body.get("prompt")
        or ""
    ).strip()

    low = msg.lower()
    mode = str(body.get("mode", "")).strip().lower()

    if mode == "screen_agent":
        plan = plan_screen_action(
            msg,
            str(body.get("active_app", "")),
            str(body.get("screen_ui", "")),
            str(body.get("history", "")),
        )
        return {"ok": True, "reply": plan.get("message", ""), "plan": plan}

    if mode == "busy_reply":
        cname = str(body.get("caller_name", "Caller")).strip() or "Caller"
        sms_r, summ = answer_busy_caller(cname, msg)
        return {"ok": True, "reply": summ, "sms_reply": sms_r, "summary": summ}

    if not msg or low in ("test", "ping", "hello test"):
        return {
            "ok": True,
            "reply": "JARVIS v6.0 True AI Brain connected hai Yogesh! Ab har command khud analyze karke execute karunga.",
            "steps": [],
        }

    # Direct URL Reel Clone shortcut
    url_match = re.search(r"https?://\S+", msg)
    if url_match and any(k in low for k in ["reel", "video", "short", "bana", "clone", "copy"]):
        url = url_match.group(0)
        jid = uuid.uuid4().hex[:8]
        JOBS[jid] = {"id": jid, "topic": "Link-to-Reel", "status": "Analyzing link...", "done": False, "video": ""}
        threading.Thread(target=run_link_to_reel_job, args=(jid, url), daemon=True).start()
        return {"ok": True, "reply": "Link mil gaya Yogesh! Pro v6.0 style mein nayi HD Reel ban rahi hai.", "steps": []}

    # Master AI Brain Orchestrator (Analyzes EVERY command!)
    if mode == "brain_plan":
        plan = plan_master_command(
            msg,
            str(body.get("active_app", "")),
            str(body.get("installed_apps", "")),
        )
        intent = str(plan.get("intent", "CHAT")).upper()
        steps = plan.get("steps") if isinstance(plan.get("steps"), list) else []
        reply = str(plan.get("reply", "")).strip()

        if intent == "CREATE_REEL":
            topic = str(plan.get("topic") or clean_topic(msg)).strip()
            start_short_task(topic)
            return {
                "ok": True,
                "reply": f"Shuru kar diya Yogesh! '{topic}' par Pro v6.0 HD Reel ban rahi hai. 1 minute baad 'reel bani kya' bolna!",
                "steps": [],
            }

        if intent == "REEL_STATUS":
            latest = list(JOBS.values())[-1] if JOBS else None
            if latest:
                if latest.get("done") and latest.get("video"):
                    return {
                        "ok": True,
                        "reply": f"Yogesh, '{latest['topic']}' Pro Reel ready hai! Link: https://jarvis-cloud-bridge-9hu8.onrender.com/videos/{latest['video']}",
                        "steps": [],
                    }
                return {"ok": True, "reply": f"Status ({latest['topic']}): {latest['status']}", "steps": []}
            return {"ok": True, "reply": "Abhi koi active reel nahi hai Yogesh. Topic bolo, main Pro HD Reel bana deta hoon!", "steps": []}

        if intent == "TUTOR":
            return {"ok": True, "reply": answer_tutor(msg), "steps": steps}

        if intent == "WEB_SEARCH":
            sq = str(plan.get("search_query") or msg).strip()
            return {"ok": True, "reply": answer_web_ai(sq), "steps": steps}

        return {"ok": True, "reply": reply or "Theek hai Yogesh!", "steps": steps}

    # Legacy fallback for direct webhook calls without mode
    return {"ok": True, "reply": answer_web_ai(msg), "steps": []}


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>JARVIS Pro Studio v6.0</title>
<style>
  body { background:#090616; color:#f3efff; font-family:system-ui,sans-serif; margin:0; padding:16px; }
  .wrap { max-width:680px; margin:0 auto; }
  h1 { font-size:20px; margin:0 0 12px; color:#fff; }
  .card { background:#140d2b; border:1px solid #35236b; border-radius:14px; padding:14px; margin-bottom:14px; }
  .card-hot { border:1px solid #a855f7; background:linear-gradient(180deg,#1a1038,#120b26); }
  .status { font-size:13px; line-height:1.75; color:#d8d0ff; }
  label { display:block; font-size:12px; color:#c4b5fd; margin-top:6px; }
  input, select, textarea { width:100%; box-sizing:border-box; background:#0b071d; color:#fff; border:1px solid #412d7d; border-radius:10px; padding:10px; margin:5px 0 8px; font-size:14px; }
  button { width:100%; background:linear-gradient(90deg,#7c3aed,#a855f7); color:#fff; border:none; border-radius:10px; padding:12px; font-weight:700; font-size:14px; cursor:pointer; }
  .btn-hot { background:linear-gradient(90deg,#db2777,#9333ea); }
  .btn-sub { background:#23174a; border:1px solid #5b3fd1; margin-top:8px; padding:9px; font-size:13px; }
  .job { background:#1b1238; border:1px solid #3d2a78; border-radius:10px; padding:10px; margin-bottom:8px; font-size:13px; }
  .vid-card { background:#140d2b; border:1px solid #35236b; border-radius:12px; padding:12px; margin-bottom:14px; }
  video { width:100%; max-height:480px; border-radius:10px; background:#000; }
  .dl { display:block; text-align:center; background:#8b5cf6; color:#fff; text-decoration:none; padding:10px; border-radius:9px; margin-top:8px; font-weight:700; }
  #testOut { margin-top:8px; font-size:12px; color:#fde047; white-space:pre-line; }
</style>
</head>
<body>
<div class="wrap">
  <h1>⚡ JARVIS Pro Editor Studio v6.0</h1>
  <div class="card status">
    Director AI: <b>__GEMINI_STATUS__</b><br>
    Studio Voice: <b>__VOICE_STATUS__</b><br>
    Footage Engine: <b>__FOOTAGE_STATUS__</b><br>
    Modes: <b>Pro Fact Reels + Reference Reel Style Clone ✅</b>
    <button class="btn-sub" onclick="runDiag()">🧪 TEST AI & VOICE ENGINE</button>
    <div id="testOut"></div>
  </div>

  <div class="card">
    <b>🎬 Pro Viral Reel / Link-to-Reel Banao</b>
    <input id="topic" placeholder="Topic likho (e.g. Black hole ke 3 shocking facts) YA YouTube/Insta link paste karo...">
    <button onclick="genShort()">⚡ GENERATE PRO REEL</button>
  </div>

  <div class="card card-hot">
    <b>🎯 Reference Reel Style Clone (Trending Reel Copy)</b>
    <label>1. Tumhari Apni Video (File upload ya Drive link):</label>
    <input type="file" id="cloneMyFile" accept="video/*">
    <input id="cloneMyUrl" placeholder="YA apni video ka Google Drive / direct link...">
    <label>2. Trending Insta/YT Reference Reel (Downloaded MP4 best hai, ya link):</label>
    <input type="file" id="cloneRefFile" accept="video/*">
    <input id="cloneRefUrl" placeholder="YA Trending Insta / YouTube Reel link paste karo...">
    <label>3. Audio Option:</label>
    <select id="cloneAudio">
      <option value="ref">Trending Reference Reel ka Exact Audio lagao (Best)</option>
      <option value="mix">Meri Voice + Reference Reel Music (Mix)</option>
      <option value="orig">Sirf Meri Original Audio rakho</option>
    </select>
    <input id="cloneCap" placeholder="Optional: Pop Caption / Hook line (Hinglish)...">
    <button id="cloneBtn" class="btn-hot" onclick="startClone()">🔥 ANALYZE & CLONE TRENDING STYLE</button>
  </div>

  <div class="card">
    <b>✂️ Quick Pro Edit My Video (9:16 + Color Grade)</b>
    <input type="file" id="vidFile" accept="video/*">
    <input id="driveUrl" placeholder="YA Google Drive / Direct Video Link paste karo...">
    <select id="style">
      <option>Trending Reels / Shorts (9:16 + Vibrant + Audio Master)</option>
      <option>Cinematic Dark Look (9:16 + Vignette)</option>
    </select>
    <textarea id="note" rows="2" placeholder="Editing instructions..."></textarea>
    <button id="editBtn" onclick="startEdit()">🚀 START PRO AI EDITING</button>
  </div>

  <div class="card">
    <b>📡 Live Jobs (Auto-Refreshing)</b>
    <div id="jobsBox" style="margin-top:8px;">Loading...</div>
  </div>

  <div>
    <b>🎬 Ready Pro Videos</b>
    <div id="vidsBox" style="margin-top:8px;">Loading...</div>
  </div>
</div>

<script>
async function uploadChunked(file, btn, tag) {
  const uid = tag + '_' + Date.now();
  const chunkSize = 2 * 1024 * 1024;
  const total = Math.ceil(file.size / chunkSize);
  for (let i = 0; i < total; i++) {
    btn.innerText = `Uploading ${tag} ${Math.round(((i+1)/total)*100)}%...`;
    const fd = new FormData();
    fd.append('upload_id', uid);
    fd.append('chunk_index', i);
    fd.append('file', file.slice(i*chunkSize, (i+1)*chunkSize));
    await fetch('/api/upload_chunk', {method:'POST', body:fd});
  }
  return uid;
}

async function runDiag() {
  const out = document.getElementById('testOut');
  out.innerText = 'Checking Gemini AI & Studio Voice...';
  try {
    const r = await fetch('/api/test');
    const d = await r.json();
    out.innerText = `Gemini: ${d.gemini_info}\nVoice: ${d.voice_info}`;
  } catch (e) {
    out.innerText = 'Test failed: ' + e;
  }
}

async function genShort() {
  const t = document.getElementById('topic').value.trim();
  if (!t) return alert('Topic ya link likho!');
  await fetch('/api/generate', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({topic: t})
  });
  document.getElementById('topic').value = '';
  refreshState();
}

async function startClone() {
  const myF = document.getElementById('cloneMyFile').files[0];
  const refF = document.getElementById('cloneRefFile').files[0];
  const my_url = document.getElementById('cloneMyUrl').value.trim();
  const ref_url = document.getElementById('cloneRefUrl').value.trim();
  const audio_mode = document.getElementById('cloneAudio').value;
  const caption = document.getElementById('cloneCap').value.trim();
  if ((!myF && !my_url) || (!refF && !ref_url)) {
    return alert('Apni video aur Trending Reference Reel dono select ya paste karo!');
  }
  const btn = document.getElementById('cloneBtn');
  let my_upload_id = '', ref_upload_id = '';
  if (myF) my_upload_id = await uploadChunked(myF, btn, 'my');
  if (refF) ref_upload_id = await uploadChunked(refF, btn, 'ref');
  btn.innerText = '🔥 ANALYZE & CLONE TRENDING STYLE';
  await fetch('/api/start_clone', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({my_upload_id, ref_upload_id, my_url, ref_url, audio_mode, caption})
  });
  refreshState();
}

async function startEdit() {
  const f = document.getElementById('vidFile').files[0];
  const drive_url = document.getElementById('driveUrl').value.trim();
  const style = document.getElementById('style').value;
  const note = document.getElementById('note').value;
  const btn = document.getElementById('editBtn');
  let upload_id = '';
  if (f) {
    upload_id = await uploadChunked(f, btn, 'ed');
    btn.innerText = '🚀 START PRO AI EDITING';
  }
  await fetch('/api/start_edit', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({upload_id, drive_url, style, note})
  });
  refreshState();
}

let lastVidKey = '__init__';
async function refreshState() {
  try {
    const r = await fetch('/api/state');
    const d = await r.json();
    const jb = document.getElementById('jobsBox');
    jb.innerHTML = d.jobs.length ? d.jobs.map(j =>
      `<div class="job"><b>${j.done ? '🏁' : '⏳'} ${j.topic}</b><br>${j.status}</div>`
    ).join('') : '<div style="opacity:.7">Abhi koi job nahi hai.</div>';

    const key = d.videos.map(v => v.name).join(',');
    if (key !== lastVidKey) {
      lastVidKey = key;
      const vb = document.getElementById('vidsBox');
      vb.innerHTML = d.videos.length ? d.videos.map(v =>
        `<div class="vid-card"><div style="margin-bottom:6px;font-weight:600">${v.name}</div>
         <video controls playsinline src="${v.url}"></video>
         <a class="dl" href="${v.url}" download="${v.name}">⬇ Download MP4</a></div>`
      ).join('') : '<div style="opacity:.7">Abhi koi video ready nahi hai.</div>';
    }
  } catch (e) {}
}
refreshState();
setInterval(refreshState, 4000);
</script>
</body>
</html>
"""
