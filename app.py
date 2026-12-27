import asyncio
import base64
import json
import os
import re
import shutil
import smtplib
import subprocess
import time
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

import edge_tts
import requests
from fastapi import BackgroundTasks, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from gtts import gTTS
from PIL import Image, ImageDraw
from pydantic import BaseModel

app = FastAPI(title="JARVIS Pro Video Studio")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY", "").strip()
SECRET_TOKEN = os.getenv("JARVIS_SECRET_TOKEN", "").strip()
GMAIL_USER = os.getenv("GMAIL_USER", "").strip()
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
PUBLIC_URL = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")

VIDEO_DIR = Path("/tmp/jarvis_videos")
VIDEO_DIR.mkdir(parents=True, exist_ok=True)
JOBS = {}


class JarvisRequest(BaseModel):
    command: str
    user: Optional[str] = "Yogesh"
    assistant: Optional[str] = "J.A.R.V.I.S"
    source: Optional[str] = "jarvis"
    timestamp: Optional[int] = None


def call_gemini(prompt: str, audio_b64: Optional[str] = None) -> str:
    if not GEMINI_API_KEY:
        return ""
    parts = [{"text": prompt}]
    if audio_b64:
        parts.append({"inline_data": {"mime_type": "audio/mp3", "data": audio_b64}})
    for model in ("gemini-2.5-flash", "gemini-2.0-flash"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        try:
            r = requests.post(url, json={"contents": [{"parts": parts}]}, timeout=45)
            if r.ok:
                return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception:
            pass
    return ""


def parse_json_block(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except Exception:
        return {}


def send_direct_gmail(to_email: str, subject: str, body: str) -> tuple[bool, str]:
    if not GMAIL_USER or not GMAIL_APP_PASSWORD:
        return False, "Direct Gmail ke liye Render mein GMAIL_USER aur GMAIL_APP_PASSWORD set karo."
    if "@" not in to_email:
        return False, "Sahi email address bolo (jaise dost@gmail.com)."
    try:
        msg = EmailMessage()
        msg["From"] = GMAIL_USER
        msg["To"] = to_email.strip()
        msg["Subject"] = subject.strip() or "Message from JARVIS"
        msg.set_content(body.strip())
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as smtp:
            smtp.login(GMAIL_USER, GMAIL_APP_PASSWORD)
            smtp.send_message(msg)
        return True, f"Done! {to_email} ko seedha Gmail bhej diya hai."
    except Exception as e:
        return False, f"Gmail send error: {str(e)[:70]}"


def send_telegram_alert(text: str) -> bool:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        return requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": text}, timeout=10).ok
    except Exception:
        return False


def run_ffmpeg(args: list):
    proc = subprocess.run(["ffmpeg", "-y"] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-220:] if proc.stderr else "FFmpeg failed")


def get_duration(media_path: Path, default: float = 15.0) -> float:
    try:
        out = subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(media_path)
        ], text=True).strip()
        return max(3.0, float(out))
    except Exception:
        return default


def has_audio_stream(media_path: Path) -> bool:
    try:
        out = subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(media_path)
        ], text=True).strip()
        return "audio" in out
    except Exception:
        return False


def generate_voiceover(text: str, out_mp3: Path):
    clean = re.sub(r"[*_`#]", "", text).strip() or "JARVIS Pro Video ready hai!"
    try:
        asyncio.run(edge_tts.Communicate(clean, "hi-IN-MadhurNeural", rate="+7%").save(str(out_mp3)))
        if out_mp3.exists() and out_mp3.stat().st_size > 1500:
            return
    except Exception:
        pass
    gTTS(text=clean, lang="hi", slow=False).save(str(out_mp3))


def ass_ts(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = min(99, int(round((sec - int(sec)) * 100)))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def clean_ass_text(t: str) -> str:
    t = t.encode("ascii", "ignore").decode("ascii")
    t = t.replace("{", "").replace("}", "").replace("\n", " ").strip()
    return re.sub(r"\s+", " ", t)


def write_viral_ass(out_ass: Path, captions: list, hook_text: str = ""):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 720
PlayResY: 1280
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Viral,DejaVu Sans,54,&H0000F2FF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,5,3,2,42,42,235,1
Style: Hook,DejaVu Sans,44,&H00FFFFFF,&H0000F2FF,&H00000000,&HB0000000,-1,0,0,0,100,100,1,0,3,4,0,8,40,40,110,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    hk = clean_ass_text(hook_text).upper()[:42]
    if hk:
        lines.append(f"Dialogue: 1,{ass_ts(0.0)},{ass_ts(3.2)},Hook,,0,0,0,,{hk}")

    for c in captions:
        st = float(c.get("start", 0.0))
        en = float(c.get("end", st + 1.5))
        txt = clean_ass_text(str(c.get("text", ""))).upper()
        if not txt or en <= st:
            continue
        words = txt.split()
        if len(words) >= 2:
            styled = f"{{\\c&HFFFFFF&}}{' '.join(words[:-1])} {{\\c&H00E5FF&}}{words[-1]}"
        else:
            styled = f"{{\\c&H00E5FF&}}{txt}"
        lines.append(
            f"Dialogue: 0,{ass_ts(st)},{ass_ts(en)},Viral,,0,0,0,,"
            f"{{\\fscx92\\fscy92\\t(0,90,\\fscx104\\fscy104)}}{styled}"
        )

    out_ass.write_text("\n".join(lines), encoding="utf-8")


def build_auto_captions_from_text(text: str, total_dur: float) -> list:
    words = clean_ass_text(text).split()
    if not words:
        return [{"start": 0.0, "end": total_dur, "text": "JARVIS STUDIO"}]
    chunks = [" ".join(words[i:i + 3]) for i in range(0, len(words), 3)]
    step = total_dur / max(1, len(chunks))
    return [{"start": i * step, "end": (i + 1) * step, "text": ch} for i, ch in enumerate(chunks)]


def fetch_pixabay_clip(keyword: str, out_raw: Path, used_ids: set) -> bool:
    if not PIXABAY_API_KEY:
        return False
    queries = [keyword.strip()]
    parts = keyword.strip().split()
    if len(parts) > 1:
        queries.append(parts[0])
    queries.append("cinematic abstract")

    for q in queries:
        if not q:
            continue
        try:
            r = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": PIXABAY_API_KEY, "q": q[:90], "per_page": 8, "safesearch": "true"},
                timeout=12
            )
            if not r.ok:
                continue
            hits = r.json().get("hits", [])
            for hit in hits:
                hid = hit.get("id")
                if hid in used_ids:
                    continue
                vids = hit.get("videos", {})
                link = None
                for size_key in ("medium", "small", "tiny", "large"):
                    cand = vids.get(size_key, {}).get("url")
                    if cand:
                        link = cand
                        break
                if not link:
                    continue
                vr = requests.get(link, stream=True, timeout=22)
                if vr.ok:
                    with open(out_raw, "wb") as fp:
                        for chunk in vr.iter_content(65536):
                            fp.write(chunk)
                    if out_raw.exists() and out_raw.stat().st_size > 30_000:
                        used_ids.add(hid)
                        return True
        except Exception:
            continue
    return False


def make_cinematic_motion_clip(work: Path, idx: int, dur: float, out_clip: Path):
    palettes = [
        ((10, 14, 38), (38, 20, 88), (0, 229, 255)),
        ((24, 10, 42), (92, 22, 68), (255, 195, 0)),
        ((8, 28, 36), (18, 72, 92), (80, 250, 175)),
        ((28, 16, 12), (98, 44, 20), (255, 130, 80)),
    ]
    c1, c2, acc = palettes[idx % len(palettes)]
    img_path = work / f"bg_{idx}.png"
    w, h = 720, 1280
    img = Image.new("RGB", (w, h), c1)
    draw = ImageDraw.Draw(img)
    for y in range(h):
        ratio = y / h
        col = tuple(int(c1[k] + (c2[k] - c1[k]) * ratio) for k in range(3))
        draw.line([(0, y), (w, y)], fill=col)
    for r_idx in range(1, 7):
        rad = r_idx * 110
        cx, cy = (w // 2) + ((idx % 2) * 140 - 70), (h // 3) + (r_idx * 45)
        draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], outline=acc, width=2)
    img.save(img_path)

    frames = max(24, int(dur * 24))
    z_expr = "min(zoom+0.0014,1.18)" if idx % 2 == 0 else "if(eq(on,1),1.16,max(zoom-0.0014,1.0))"
    run_ffmpeg([
        "-loop", "1", "-i", str(img_path),
        "-vf", f"zoompan=z='{z_expr}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=720x1280:fps=24,format=yuv420p",
        "-t", f"{dur:.2f}", "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2", "-an", str(out_clip)
    ])


def download_video_from_url(url: str, out_path: Path):
    u = url.strip()
    m = re.search(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?id=)([a-zA-Z0-9_-]+)", u)
    if m:
        fid = m.group(1)
        u = f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t"
    with requests.get(u, stream=True, timeout=90, allow_redirects=True) as r:
        r.raise_for_status()
        ct = r.headers.get("Content-Type", "").lower()
        if "text/html" in ct:
            raise RuntimeError("Link public video nahi hai. Google Drive par 'Anyone with the link' ON karo.")
        with open(out_path, "wb") as fp:
            for chunk in r.iter_content(131072):
                fp.write(chunk)
    if not out_path.exists() or out_path.stat().st_size < 20_000:
        raise RuntimeError("Video link se file download nahi ho paayi.")


def build_video_job(job_id: str, command: str, user: str, base_url: str):
    JOBS[job_id] = {"status": "rendering", "step": "Writing viral script...", "topic": command, "file": None, "error": None}
    work = VIDEO_DIR / f"work_{job_id}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        prompt = (
            f"Create a super engaging 22-second viral YouTube Shorts / Instagram Reels plan for: '{command}'. "
            "Return ONLY valid JSON: "
            '{"title":"Catchy 3-4 word English hook","narration":"Energetic human-style Roman Hinglish voiceover in 50-65 words (pure ASCII Roman Hindi, no emojis)","keywords":["simple 1-2 word English stock video query 1","query 2","query 3","query 4","query 5"]}. '
            "Use simple Pixabay-friendly English keywords like 'galaxy space', 'earth orbit', 'astronaut', 'nebula stars'."
        )
        plan = parse_json_block(call_gemini(prompt))
        title = str(plan.get("title") or "MIND BLOWING FACTS").strip()
        narration = str(plan.get("narration") or f"Kya aapko pata hai {command} ke baare mein ek hairaan karne wala sach? Aakhir tak dekhna kyunki last fact aapka dimaag hila dega!").strip()
        keywords = plan.get("keywords")
        if not isinstance(keywords, list) or len(keywords) < 3:
            keywords = ["galaxy space", "earth space", "nebula stars", "astronaut", "universe cosmos"]
        keywords = [str(k) for k in keywords[:5]]

        JOBS[job_id]["step"] = "Generating human-like Hindi voiceover..."
        audio_path = work / "voice.mp3"
        generate_voiceover(narration, audio_path)
        total_dur = max(get_duration(audio_path, 35.0), 30.0)

        JOBS[job_id]["step"] = "Downloading Real HD Pixabay Clips..."
        per_clip = max(total_dur / max(len(keywords), 1), 5.0)
        clip_paths = []
        used_ids = set()
        for i, kw in enumerate(keywords):
            raw_dl = work / f"raw_{i}.mp4"
            norm_clip = work / f"clip_{i}.mp4"
            if fetch_pixabay_clip(kw, raw_dl, used_ids):
                run_ffmpeg([
                    "-stream_loop", "-1", "-i", str(raw_dl),
                    "-t", f"{per_clip:.2f}",
                    "-vf", "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,fps=24,eq=contrast=1.08:saturation=1.24,format=yuv420p",
                    "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2", "-an", str(norm_clip)
                ])
            else:
                make_cinematic_motion_clip(work, i, per_clip, norm_clip)
            clip_paths.append(norm_clip)

        concat_txt = work / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in clip_paths), encoding="utf-8")

        JOBS[job_id]["step"] = "Burning trending viral captions..."
        ass_path = work / "captions.ass"
        caps = build_auto_captions_from_text(narration, total_dur)
        write_viral_ass(ass_path, caps, hook_text=title)

        out_name = f"viral_{job_id}.mp4"
        out_mp4 = VIDEO_DIR / out_name
        run_ffmpeg([
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-i", str(audio_path),
            "-vf", f"subtitles={ass_path.as_posix()}",
            "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2",
            "-c:a", "aac", "-b:a", "128k", "-t", f"{total_dur:.2f}", "-movflags", "+faststart",
            str(out_mp4)
        ])

        video_link = f"{base_url}/videos/{out_name}"
        JOBS[job_id] = {"status": "ready", "step": "Done!", "topic": title, "file": out_name, "url": video_link, "error": None}
        send_telegram_alert(f"🎬 JARVIS Viral Video Ready!\nTitle: {title}\nDownload: {video_link}")
    except Exception as e:
        JOBS[job_id] = {"status": "failed", "step": "Failed", "topic": command, "file": None, "error": str(e)[:180]}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def edit_user_video_job(job_id: str, in_path: Path, instructions: str, preset: str, base_url: str, source_url: str = ""):
    JOBS[job_id] = {"status": "rendering", "step": "Preparing your video...", "topic": f"Edit: {instructions[:40]}", "file": None, "error": None}
    work = VIDEO_DIR / f"editwork_{job_id}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        if source_url:
            JOBS[job_id]["step"] = "Downloading video from link on cloud server..."
            download_video_from_url(source_url, in_path)

        JOBS[job_id]["step"] = "Analyzing video & speech (up to 5 min)..."
        dur = get_duration(in_path, 15.0)
        has_aud = has_audio_stream(in_path)
        audio_b64 = None
        if has_aud:
            aud_mp3 = work / "extracted.mp3"
            try:
                run_ffmpeg(["-i", str(in_path), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "24k", "-t", "300", str(aud_mp3)])
                if aud_mp3.exists() and aud_mp3.stat().st_size < 1_800_000:
                    audio_b64 = base64.b64encode(aud_mp3.read_bytes()).decode("ascii")
            except Exception:
                pass

        JOBS[job_id]["step"] = "AI Director planning pro edit & captions..."
        plan_prompt = (
            f"You are a pro Reels/Shorts video editor. User request: '{instructions}'. Preset: '{preset}'. Duration: {dur:.1f}s. "
            "If audio is attached, transcribe spoken speech into short punchy 2-4 word Roman Hinglish/English viral captions with accurate start/end timestamps in seconds. "
            "Return ONLY valid JSON: "
            '{"crop_9_16":true,"color_style":"vibrant|cinematic|warm|bw|natural","speed":1.0,"hook_text":"optional 3-word top hook or empty","captions":[{"start":0.0,"end":1.8,"text":"SHORT WORDS"}]}. '
            "Keep speed between 0.9 and 1.3. Pure ASCII text only."
        )
        plan = parse_json_block(call_gemini(plan_prompt, audio_b64=audio_b64))

        crop_9_16 = bool(plan.get("crop_9_16", preset in ("reels", "fast")))
        color_style = str(plan.get("color_style") or ("cinematic" if preset == "cinematic" else "vibrant"))
        try:
            speed = float(plan.get("speed", 1.1 if preset == "fast" else 1.0))
        except Exception:
            speed = 1.0
        speed = max(0.85, min(1.35, speed))
        hook_text = str(plan.get("hook_text") or "")
        caps = plan.get("captions") if isinstance(plan.get("captions"), list) else []

        if preset == "cinematic":
            color_style = "cinematic"

        v_filters = []
        if abs(speed - 1.0) > 0.02:
            v_filters.append(f"setpts=PTS/{speed:.3f}")
        if crop_9_16:
            v_filters.append("scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280")
        else:
            v_filters.append("scale='min(720,iw)':-2")

        grade_map = {
            "vibrant": "eq=contrast=1.10:saturation=1.28:brightness=0.02",
            "cinematic": "eq=contrast=1.16:saturation=0.90:brightness=-0.03,vignette=PI/5",
            "warm": "eq=contrast=1.08:saturation=1.22:gamma_r=1.08:gamma_b=0.92",
            "bw": "hue=s=0,eq=contrast=1.20",
            "natural": "eq=contrast=1.04:saturation=1.08",
        }
        v_filters.append(grade_map.get(color_style, grade_map["vibrant"]))

        if caps or hook_text:
            scaled_caps = []
            for c in caps:
                try:
                    scaled_caps.append({
                        "start": float(c["start"]) / speed,
                        "end": float(c["end"]) / speed,
                        "text": str(c["text"])
                    })
                except Exception:
                    pass
            ass_path = work / "edit_caps.ass"
            write_viral_ass(ass_path, scaled_caps, hook_text=hook_text)
            v_filters.append(f"subtitles={ass_path.as_posix()}")

        v_filters.append("format=yuv420p")

        JOBS[job_id]["step"] = "Rendering pro-edited video..."
        out_name = f"edited_{job_id}.mp4"
        out_mp4 = VIDEO_DIR / out_name
        ff_args = ["-i", str(in_path), "-vf", ",".join(v_filters)]
        if has_aud:
            if abs(speed - 1.0) > 0.02:
                ff_args += ["-af", f"atempo={speed:.3f}"]
            ff_args += ["-c:a", "aac", "-b:a", "128k"]
        else:
            ff_args += ["-an"]
        ff_args += ["-c:v", "libx264", "-preset", "ultrafast", "-threads", "2", "-movflags", "+faststart", str(out_mp4)]
        run_ffmpeg(ff_args)

        video_link = f"{base_url}/videos/{out_name}"
        JOBS[job_id] = {"status": "ready", "step": "Edited & Ready!", "topic": f"Edited: {instructions[:36]}", "file": out_name, "url": video_link, "error": None}
    except Exception as e:
        JOBS[job_id] = {"status": "failed", "step": "Failed", "topic": "Custom Edit", "file": None, "error": str(e)[:180]}
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            in_path.unlink(missing_ok=True)
        except Exception:
            pass


@app.get("/", response_class=HTMLResponse)
def dashboard():
    any_rendering = any(j.get("status") == "rendering" for j in JOBS.values())
    refresh_meta = "<meta http-equiv='refresh' content='6'>" if any_rendering else ""

    job_html = ""
    for _, j in list(JOBS.items())[-5:][::-1]:
        st = j.get("status")
        badge = "⏳ RENDERING..." if st == "rendering" else ("✅ READY" if st == "ready" else "❌ ERROR")
        err = f"<div style='color:#ff7b7b;font-size:13px;margin-top:4px'>{j.get('error')}</div>" if j.get("error") else ""
        job_html += f"<div class='card'><b>{badge}</b> — {j.get('topic')}<br><small>{j.get('step','')}</small>{err}</div>"

    files = sorted(VIDEO_DIR.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    items = ""
    for f in files[:15]:
        items += (
            f"<div class='card'><b>{f.name}</b><br>"
            f"<video src='/videos/{f.name}' controls playsinline width='260' style='border-radius:10px;margin-top:8px'></video><br>"
            f"<a class='btn' href='/videos/{f.name}' download>⬇ Download MP4</a></div>"
        )
    if not items:
        items = "<p style='color:#aaa'>Abhi koi video ready nahi hai. Upar se topic likho, apna video upload karo, ya JARVIS ko bolo!</p>"

    g_ok = "CONNECTED ✅" if GEMINI_API_KEY else "MISSING ❌"
    p_ok = "REAL HD PIXABAY CLIPS ✅" if PIXABAY_API_KEY else "NOT SET ❌"

    return f"""
    <html><head><meta name='viewport' content='width=device-width,initial-scale=1'>{refresh_meta}
    <title>JARVIS Pro Video Studio</title>
    <style>
      body{{background:#0b0917;color:#f3f2ff;font-family:sans-serif;padding:16px;max-width:620px;margin:auto}}
      .card{{background:#17132b;border:1px solid #4c33a8;border-radius:14px;padding:14px;margin:12px 0}}
      .btn{{display:inline-block;margin-top:8px;padding:10px 16px;background:#7c4dff;color:#fff;text-decoration:none;border:none;border-radius:10px;font-weight:bold;cursor:pointer;width:100%;text-align:center;box-sizing:border-box}}
      input,textarea,select{{width:100%;padding:10px;margin:6px 0 10px 0;border-radius:8px;border:1px solid #5c43b8;background:#0f0c20;color:#fff;box-sizing:border-box}}
      #progWrap{{display:none;background:#0f0c20;border:1px solid #5c43b8;border-radius:8px;overflow:hidden;margin:8px 0}}
      #progBar{{height:22px;width:0%;background:linear-gradient(90deg,#7c4dff,#00e5ff);text-align:center;font-size:12px;line-height:22px;font-weight:bold;color:#000}}
    </style></head><body>
      <h2>⚡ JARVIS Pro Auto-Video & Editing Studio</h2>
      <div class='card'>
        Gemini AI Brain: <b>{g_ok}</b><br>
        HD Footage Engine: <b>{p_ok}</b><br>
        Upload Engine: <b>CHUNKED PRO (Up to 300MB / 5 Min) ✅</b>
      </div>

      <div class='card'>
        <h3>✨ Instant Viral Shorts Banao (Topic Likho)</h3>
        <form action='/create-short' method='post'>
          <input type='text' name='topic' placeholder='Jaise: Space ke 3 shocking facts, Black hole mystery...' required>
          <button class='btn' type='submit'>🎬 GENERATE VIRAL SHORTS</button>
        </form>
      </div>

      <div class='card'>
        <h3>✂️ Upload & Edit My Video (Up to 300MB / 5 Min)</h3>
        <label>Option 1: Phone Gallery se Video Chuno (Kitni bhi badi HD/4K video):</label>
        <input type='file' id='vidFile' accept='video/*'>
        <label>YA Option 2: Google Drive / Direct Video Link Paste Karo (Zero Upload Data!):</label>
        <input type='url' id='vidUrl' placeholder='https://drive.google.com/file/d/...'>
        <label>Trending Style Preset:</label>
        <select id='vidPreset'>
          <option value='reels'>🔥 Trending Reels / Shorts (9:16 + Viral Captions + Vibrant)</option>
          <option value='cinematic'>🎬 Cinematic Dark Movie Look</option>
          <option value='fast'>⚡ Fast Viral Pace (1.1x + Bold Captions)</option>
          <option value='natural'>✨ Clean Auto-Captions Only</option>
        </select>
        <label>Tumhe Kaisi Editing Chahiye? (Apni Marzi Likho):</label>
        <textarea id='vidPrompt' rows='3' placeholder='Jaise: Trending viral Hinglish captions lagao, 9:16 vertical crop karo, bright cinematic look do...'></textarea>
        <div id='progWrap'><div id='progBar'>0%</div></div>
        <div id='upStatus' style='font-size:13px;color:#00e5ff;margin-bottom:6px'></div>
        <button class='btn' id='startEditBtn' onclick='startChunkedEdit()'>🚀 START PRO AI EDITING</button>
      </div>

      {f"<h3>📡 Live Jobs</h3>{job_html}" if job_html else ""}
      <h3>🎬 Ready Videos (Download)</h3>
      {items}

      <script>
      async function startChunkedEdit() {{
        const fileEl = document.getElementById('vidFile');
        const urlVal = document.getElementById('vidUrl').value.trim();
        const preset = document.getElementById('vidPreset').value;
        const prompt = document.getElementById('vidPrompt').value.trim() || 'Trending viral edit with Hinglish captions';
        const statusEl = document.getElementById('upStatus');
        const progWrap = document.getElementById('progWrap');
        const progBar = document.getElementById('progBar');
        const btn = document.getElementById('startEditBtn');

        if (!fileEl.files.length && !urlVal) {{
          alert('Pehle koi video select karo ya Google Drive link paste karo!');
          return;
        }}
        btn.disabled = true;

        if (urlVal) {{
          statusEl.innerText = 'Link server par bhej rahe hain...';
          const fd = new FormData();
          fd.append('video_url', urlVal);
          fd.append('preset', preset);
          fd.append('instructions', prompt);
          await fetch('/edit-url', {{ method: 'POST', body: fd }});
          window.location.href = '/';
          return;
        }}

        const file = fileEl.files[0];
        const CHUNK = 4 * 1024 * 1024;
        const totalChunks = Math.max(1, Math.ceil(file.size / CHUNK));
        const uploadId = Date.now() + '_' + Math.floor(Math.random() * 9999);
        progWrap.style.display = 'block';

        try {{
          for (let i = 0; i < totalChunks; i++) {{
            const start = i * CHUNK;
            const end = Math.min(file.size, start + CHUNK);
            const fd = new FormData();
            fd.append('upload_id', uploadId);
            fd.append('chunk_index', String(i));
            fd.append('total_chunks', String(totalChunks));
            fd.append('preset', preset);
            fd.append('instructions', prompt);
            fd.append('chunk', file.slice(start, end), 'part.mp4');

            const mbDone = (end / (1024 * 1024)).toFixed(1);
            const mbTot = (file.size / (1024 * 1024)).toFixed(1);
            statusEl.innerText = 'Uploading chunk ' + (i + 1) + '/' + totalChunks + ' (' + mbDone + ' / ' + mbTot + ' MB)...';

            const res = await fetch('/upload-chunk', {{ method: 'POST', body: fd }});
            if (!res.ok) throw new Error('Upload failed at chunk ' + (i + 1));

            const pct = Math.round(((i + 1) / totalChunks) * 100);
            progBar.style.width = pct + '%';
            progBar.innerText = pct + '%';
          }}
          statusEl.innerText = 'Upload complete! AI Editing shuru ho gayi hai...';
          window.location.href = '/';
        }} catch (e) {{
          statusEl.innerText = 'Error: ' + e.message;
          btn.disabled = false;
        }}
      }}
      </script>
    </body></html>
    """


@app.post("/create-short")
def create_short_form(bg: BackgroundTasks, request: Request, topic: str = Form(...)):
    job_id = str(int(time.time()))
    base_url = PUBLIC_URL or str(request.base_url).rstrip("/")
    bg.add_task(build_video_job, job_id, topic.strip(), "Yogesh", base_url)
    return RedirectResponse(url="/", status_code=303)


@app.post("/edit-url")
def edit_from_url(
    bg: BackgroundTasks,
    request: Request,
    video_url: str = Form(...),
    preset: str = Form("reels"),
    instructions: str = Form("Trending viral edit with Hinglish captions")
):
    job_id = str(int(time.time()))
    in_path = VIDEO_DIR / f"url_{job_id}.mp4"
    base_url = PUBLIC_URL or str(request.base_url).rstrip("/")
    bg.add_task(edit_user_video_job, job_id, in_path, instructions, preset, base_url, video_url.strip())
    return JSONResponse({"ok": True, "job_id": job_id})


@app.post("/upload-chunk")
async def upload_video_chunk(
    bg: BackgroundTasks,
    request: Request,
    upload_id: str = Form(...),
    chunk_index: int = Form(...),
    total_chunks: int = Form(...),
    preset: str = Form("reels"),
    instructions: str = Form("Trending viral edit with Hinglish captions"),
    chunk: UploadFile = File(...)
):
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", upload_id)[:40] or str(int(time.time()))
    in_path = VIDEO_DIR / f"upload_{safe_id}.mp4"
    mode = "wb" if chunk_index == 0 else "ab"
    with open(in_path, mode) as fp:
        shutil.copyfileobj(chunk.file, fp)

    if chunk_index >= total_chunks - 1:
        base_url = PUBLIC_URL or str(request.base_url).rstrip("/")
        bg.add_task(edit_user_video_job, safe_id, in_path, instructions, preset, base_url)
        return JSONResponse({"ok": True, "done": True})
    return JSONResponse({"ok": True, "done": False})


@app.get("/videos/{filename}")
def serve_video(filename: str):
    safe = Path(filename).name
    target = VIDEO_DIR / safe
    if not target.exists():
        raise HTTPException(status_code=404, detail="Video not found")
    return FileResponse(target, media_type="video/mp4", filename=safe)


@app.post("/jarvis")
def jarvis_endpoint(req: JarvisRequest, bg: BackgroundTasks, request: Request, authorization: Optional[str] = Header(default=None)):
    if SECRET_TOKEN and authorization != f"Bearer {SECRET_TOKEN}":
        raise HTTPException(status_code=401, detail="Invalid Secret Token")

    cmd = req.command.strip()
    low = cmd.lower()
    base_url = PUBLIC_URL or str(request.base_url).rstrip("/")

    if cmd == "PING_TEST":
        return {"reply": "JARVIS Pro Video Studio 100% Connected! Pixabay HD Shorts aur 300MB Custom Editor ready hain."}

    if any(k in low for k in ["video status", "video ready", "video bana kya", "वीडियो स्टेटस"]):
        if not JOBS:
            return {"reply": "Abhi koi video task nahi chal raha. Bolo 'Space facts par shorts video banao'."}
        j = JOBS[list(JOBS.keys())[-1]]
        if j["status"] == "ready":
            return {"reply": f"Video ready hai: {j['topic']}! Studio page khol kar download kar lo."}
        if j["status"] == "rendering":
            return {"reply": f"Video ban raha hai ({j.get('step','')}), 20 second baad check karo."}
        return {"reply": f"Video error: {j.get('error')}"}

    if any(k in low for k in ["video banao", "video bana do", "shorts banao", "reel banao", "auto video", "वीडियो बनाओ", "वीडियो बना दो"]):
        job_id = str(int(time.time()))
        bg.add_task(build_video_job, job_id, cmd, req.user or "Yogesh", base_url)
        return {"reply": f"Shuru kar diya {req.user}! 30-40 second mein real HD clips aur viral captions ke saath Shorts ready ho jayega."}

    if any(k in low for k in ["gmail", "email", "mail bhejo", "send mail"]):
        parsed = parse_json_block(call_gemini(
            f"Extract email fields from: '{cmd}'. Return ONLY JSON: "
            '{"to":"email@domain.com","subject":"Short subject","body":"Polite complete message"}'
        ))
        _, msg = send_direct_gmail(
            str(parsed.get("to", "")),
            str(parsed.get("subject", "Message from JARVIS")),
            str(parsed.get("body", cmd))
        )
        return {"reply": msg}

    if "telegram" in low:
        ok = send_telegram_alert(f"JARVIS ({req.user}): {cmd}")
        return {"reply": "Telegram par bhej diya!" if ok else "Telegram ke liye Render mein TELEGRAM_BOT_TOKEN aur TELEGRAM_CHAT_ID set karo."}

    ans = call_gemini(f"Reply in 2 short friendly Hinglish lines to {req.user}: {cmd}")
    return {"reply": ans or "Cloud Bridge active hai!"}
