import os
import re
import json
import time
import uuid
import glob
import shutil
import asyncio
import tempfile
import threading
import subprocess
from pathlib import Path
from typing import Dict, Any, List
import requests
import edge_tts
from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse

app = FastAPI(title="JARVIS Cloud Bridge v3.0")

SECRET_TOKEN = os.environ.get("JARVIS_TOKEN", "yogesh123").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "59427099-69883285e79528fdef576fce5").strip()

BASE_DIR = Path("studio_data")
VIDEOS_DIR = BASE_DIR / "videos"
UPLOADS_DIR = BASE_DIR / "uploads"
VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

JOBS: Dict[str, Dict[str, Any]] = {}


def cleanup_old_videos(keep: int = 12):
    files = sorted(VIDEOS_DIR.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except Exception:
            pass


def call_gemini(prompt: str, expect_json: bool = False) -> str:
    if not GEMINI_API_KEY:
        return ""
    models = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": GEMINI_API_KEY,
    }
    payload: Dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.75},
    }
    if expect_json:
        payload["generationConfig"]["responseMimeType"] = "application/json"

    for model in models:
        url = f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent?key={GEMINI_API_KEY}" if GEMINI_API_KEY.startswith("AQ.") else f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            r = requests.post(url, headers=headers, json=payload, timeout=30)
            if r.status_code == 200:
                data = r.json()
                cands = data.get("candidates", [])
                if cands:
                    parts = cands[0].get("content", {}).get("parts", [])
                    txt = "".join(p.get("text", "") for p in parts).strip()
                    if txt:
                        return txt
        except Exception:
            continue
    return ""


def clean_topic(raw: str) -> str:
    t = raw.strip()
    t = re.sub(r"https?://\S+", "", t)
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
    return cleaned if len(cleaned) >= 3 else t


def get_scenes_for_topic(topic: str) -> List[Dict[str, str]]:
    prompt = f"""
Tum ek viral Indian YouTube Shorts / Instagram Reels scriptwriter ho.
Topic: "{topic}"

Is topic par EXACT 6 scenes ki high-retention 35-second script banao.
Har scene mein 3 fields honi chahiye:
1. "voice_hi": Energetic Hindi narration Devanagari script mein (12 se 16 shabd, natural bolne jaisa, koi emoji ya asterisk nahi).
2. "caption_hinglish": Wahi exact line Hinglish (English alphabet) mein, short & punchy viral captions ke liye (koi emoji nahi).
3. "keyword": Pixabay HD stock video ke liye 1-2 simple English words (jaise "galaxy space", "human brain", "earth orbit", "science lab").

Scene 1 mein strong hook ho, Scene 2-5 mein shocking real facts ho, aur Scene 6 mein subscribe/follow call-to-action ho.
Sirf valid JSON array return karo, koi extra text nahi.
"""
    raw = call_gemini(prompt, expect_json=True)
    if raw:
        try:
            m = re.search(r"\[.*\]", raw, flags=re.DOTALL)
            arr = json.loads(m.group(0) if m else raw)
            valid = []
            for item in arr:
                vh = str(item.get("voice_hi", "")).strip()
                ch = str(item.get("caption_hinglish", "")).strip()
                kw = str(item.get("keyword", topic)).strip()
                if vh and ch:
                    valid.append({"voice_hi": vh, "caption_hinglish": ch, "keyword": kw})
            if len(valid) >= 4:
                return valid[:6]
        except Exception:
            pass

    safe_t = topic.strip() or "Science Facts"
    return [
        {
            "voice_hi": f"Kya aapko pata hai {safe_t} ke baare mein aisi baatein jo aapka dimaag hila dengi?",
            "caption_hinglish": f"Kya aapko pata hai {safe_t} ke shocking secrets?",
            "keyword": "mystery universe",
        },
        {
            "voice_hi": f"Sabse pehla sach ye hai ki {safe_t} jitna simple dikhta hai andar se utna hi amazing hai.",
            "caption_hinglish": f"Fact 1: {safe_t} andar se bohot hi amazing hai",
            "keyword": "science technology",
        },
        {
            "voice_hi": f"Vaigyanikon ne jab {safe_t} par gehri research ki toh sabke hosh ud gaye.",
            "caption_hinglish": f"Fact 2: Scientists ki research ne sabke hosh uda diye",
            "keyword": "laboratory research",
        },
        {
            "voice_hi": f"Har roz hum isse jude rehte hain par 99 percent log iska asli raaz nahi jaante.",
            "caption_hinglish": "Fact 3: 99 percent log iska asli raaz nahi jaante",
            "keyword": "nature earth",
        },
        {
            "voice_hi": f"Aane wale samay mein {safe_t} hamari zindagi aur bhavishya dono ko poori tarah badal dega.",
            "caption_hinglish": f"Future mein {safe_t} sab kuch badal kar rakh dega",
            "keyword": "future city",
        },
        {
            "voice_hi": "Agar ye jaankari pasand aayi toh video ko like karo aur aise hi facts ke liye subscribe karo!",
            "caption_hinglish": "Pasand aaya toh LIKE aur SUBSCRIBE zaroor karo!",
            "keyword": "stars night",
        },
    ]


def get_duration(path: str, default: float = 5.0) -> float:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", path,
            ],
            stderr=subprocess.DEVNULL,
        ).decode().strip()
        val = float(out)
        return val if val > 0.6 else default
    except Exception:
        return default


def generate_tts(text: str, out_mp3: str) -> bool:
    clean_txt = re.sub(r"[*_#`~]+", "", text).strip()
    if not clean_txt:
        return False
    # Primary: Microsoft Edge Neural Hindi Voice
    try:
        async def _run():
            comm = edge_tts.Communicate(clean_txt, voice="hi-IN-MadhurNeural", rate="+7%")
            await comm.save(out_mp3)

        asyncio.run(_run())
        if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 1500:
            return True
    except Exception:
        pass

    # Fallback: Google Translate TTS (so voice is NEVER missing)
    try:
        chunks = [clean_txt[i:i + 170] for i in range(0, len(clean_txt), 170)]
        with open(out_mp3, "wb") as f:
            for ch in chunks:
                r = requests.get(
                    "https://translate.google.com/translate_tts",
                    params={"ie": "UTF-8", "q": ch, "tl": "hi", "client": "tw-ob"},
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=15,
                )
                if r.status_code == 200 and len(r.content) > 500:
                    f.write(r.content)
        return os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 1000
    except Exception:
        return False


def download_pixabay_clip(keyword: str, out_path: str, used_ids: set) -> bool:
    if not PIXABAY_API_KEY:
        return False
    queries = [keyword, keyword.split()[0] if keyword.split() else "abstract", "space galaxy", "nature abstract"]
    for q in queries:
        try:
            r = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": PIXABAY_API_KEY, "q": q, "per_page": 10, "safesearch": "true"},
                timeout=15,
            )
            if r.status_code != 200:
                continue
            hits = r.json().get("hits", [])
            for hit in hits:
                vid_id = hit.get("id")
                if vid_id in used_ids and len(hits) > 1:
                    continue
                vids = hit.get("videos", {})
                url = (
                    vids.get("medium", {}).get("url")
                    or vids.get("small", {}).get("url")
                    or vids.get("large", {}).get("url")
                )
                if not url:
                    continue
                vr = requests.get(url, stream=True, timeout=25)
                if vr.status_code == 200:
                    with open(out_path, "wb") as f:
                        for chunk in vr.iter_content(65536):
                            f.write(chunk)
                    if os.path.getsize(out_path) > 30000:
                        used_ids.add(vid_id)
                        return True
        except Exception:
            continue
    return False


def fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int((sec - int(sec)) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_synced_ass(caption_text: str, duration: float, ass_path: str):
    clean = re.sub(r"[^A-Za-z0-9\s!?.,'-]", "", caption_text).upper().strip()
    words = clean.split()
    if not words:
        words = ["AMAZING", "FACTS"]

    # Group into 3-word punchy Reels chunks
    chunks = [" ".join(words[i:i + 3]) for i in range(0, len(words), 3)]
    step = duration / max(len(chunks), 1)

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 720
PlayResY: 1280
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Viral,DejaVu Sans,54,&H0000FFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,5,2,2,45,45,210,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for idx, ch in enumerate(chunks):
        t0 = fmt_ass_time(idx * step)
        t1 = fmt_ass_time((idx + 1) * step)
        safe_ch = ch.replace("{", "").replace("}", "").replace("\n", " ")
        lines.append(f"Dialogue: 0,{t0},{t1},Viral,,0,0,0,,{safe_ch}\n")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.writelines(lines)


def render_single_scene(clip_path: str, mp3_path: str, caption: str, out_mp4: str, work_dir: str) -> bool:
    dur = get_duration(mp3_path, 5.0)
    ass_file = os.path.join(work_dir, "sub.ass")
    build_synced_ass(caption, dur, ass_file)

    if clip_path and os.path.exists(clip_path):
        inputs = ["-stream_loop", "-1", "-i", clip_path, "-i", mp3_path]
    else:
        inputs = ["-f", "lavfi", "-i", f"color=c=#130a2a:s=720x1280:d={dur:.2f}", "-i", mp3_path]

    vf_ass = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,fps=30,eq=contrast=1.06:saturation=1.20,ass=sub.ass"
    cmd = [
        "ffmpeg", "-y", *inputs,
        "-t", f"{dur:.2f}",
        "-vf", vf_ass,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        out_mp4,
    ]
    res = subprocess.run(cmd, cwd=work_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if res.returncode == 0 and os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 5000:
        return True

    # Fallback without ASS if libass unavailable
    safe_txt = re.sub(r"[^A-Za-z0-9\s!?.,-]", "", caption).upper()[:42]
    vf_dt = f"scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,fps=30,drawtext=text='{safe_txt}':fontcolor=yellow:fontsize=42:borderw=4:bordercolor=black:x=(w-text_w)/2:y=h-240"
    cmd_fb = [
        "ffmpeg", "-y", *inputs,
        "-t", f"{dur:.2f}",
        "-vf", vf_dt,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        out_mp4,
    ]
    res2 = subprocess.run(cmd_fb, cwd=work_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return res2.returncode == 0 and os.path.exists(out_mp4)


def run_viral_shorts_job(job_id: str, topic: str):
    work_dir = tempfile.mkdtemp(prefix="jarvis_short_")
    try:
        JOBS[job_id]["status"] = "Writing 6-scene Hindi script..."
        scenes = get_scenes_for_topic(topic)
        used_ids = set()
        scene_mp4s = []

        for idx, sc in enumerate(scenes):
            JOBS[job_id]["status"] = f"Scene {idx + 1}/{len(scenes)}: Voice + HD Clip + Synced Captions..."
            mp3_path = os.path.join(work_dir, f"voice_{idx}.mp3")
            clip_path = os.path.join(work_dir, f"clip_{idx}.mp4")
            scene_out = os.path.join(work_dir, f"scene_{idx}.mp4")

            ok_tts = generate_tts(sc["voice_hi"], mp3_path)
            if not ok_tts:
                continue

            ok_clip = download_pixabay_clip(sc["keyword"], clip_path, used_ids)
            ok_render = render_single_scene(
                clip_path if ok_clip else "",
                mp3_path,
                sc["caption_hinglish"],
                scene_out,
                work_dir,
            )
            if ok_render:
                scene_mp4s.append(scene_out)

        if not scene_mp4s:
            JOBS[job_id]["status"] = "Failed: Could not render scenes"
            JOBS[job_id]["done"] = True
            return

        JOBS[job_id]["status"] = "Merging final HD Reel..."
        concat_txt = os.path.join(work_dir, "concat.txt")
        with open(concat_txt, "w", encoding="utf-8") as f:
            for sp in scene_mp4s:
                f.write(f"file '{sp}'\n")

        filename = f"viral_{int(time.time())}.mp4"
        final_path = str(VIDEOS_DIR / filename)
        res = subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", final_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        if res.returncode != 0:
            subprocess.run(
                ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", final_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )

        dur_total = get_duration(final_path, 0.0)
        cleanup_old_videos()
        JOBS[job_id]["status"] = f"Done! ({int(dur_total)}s Synced HD)"
        JOBS[job_id]["video"] = filename
        JOBS[job_id]["done"] = True
    except Exception as e:
        JOBS[job_id]["status"] = f"Error: {str(e)[:80]}"
        JOBS[job_id]["done"] = True
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def run_link_to_reel_job(job_id: str, url: str):
    try:
        JOBS[job_id]["status"] = "Reading Reel/Video link info..."
        title = ""
        try:
            out = subprocess.check_output(
                ["yt-dlp", "--dump-json", "--no-download", url],
                stderr=subprocess.DEVNULL,
                timeout=25,
            ).decode()
            info = json.loads(out.splitlines()[0])
            title = info.get("title") or info.get("description", "")[:80]
        except Exception:
            title = ""

        topic = title.strip() if title.strip() else f"Trending viral topic inspired by {url}"
        JOBS[job_id]["topic"] = f"Clone: {topic[:40]}"
        run_viral_shorts_job(job_id, topic)
    except Exception as e:
        JOBS[job_id]["status"] = f"Link error: {str(e)[:70]}"
        JOBS[job_id]["done"] = True


def run_edit_video_job(job_id: str, input_path: str, drive_url: str, style: str, custom_note: str):
    work_dir = tempfile.mkdtemp(prefix="jarvis_edit_")
    try:
        src = input_path
        if not src and drive_url:
            JOBS[job_id]["status"] = "Downloading video from link..."
            dl_url = drive_url.strip()
            m = re.search(r"/file/d/([a-zA-Z0-9_-]+)", dl_url)
            if m:
                dl_url = f"https://drive.google.com/uc?export=download&id={m.group(1)}"
            src = os.path.join(work_dir, "input.mp4")
            r = requests.get(dl_url, stream=True, timeout=60)
            with open(src, "wb") as f:
                for ch in r.iter_content(131072):
                    f.write(ch)

        if not src or not os.path.exists(src):
            JOBS[job_id]["status"] = "Failed: Video file not found"
            JOBS[job_id]["done"] = True
            return

        JOBS[job_id]["status"] = "Applying Pro AI Editing (9:16 + Vibrant)..."
        vf = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,eq=contrast=1.08:saturation=1.22"
        if "cinematic" in (style + custom_note).lower():
            vf = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,eq=contrast=1.12:saturation=1.15:brightness=-0.02"

        filename = f"edited_{int(time.time())}.mp4"
        out_path = str(VIDEOS_DIR / filename)
        cmd = [
            "ffmpeg", "-y", "-i", src,
            "-vf", vf,
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            out_path,
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        cleanup_old_videos()
        JOBS[job_id]["status"] = "Done! Pro Edited Ready"
        JOBS[job_id]["video"] = filename
        JOBS[job_id]["done"] = True
    except Exception as e:
        JOBS[job_id]["status"] = f"Edit error: {str(e)[:70]}"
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
    JOBS[jid] = {"id": jid, "topic": topic, "status": "Starting...", "done": False, "video": ""}
    threading.Thread(target=run_viral_shorts_job, args=(jid, topic), daemon=True).start()
    return jid


@app.get("/", response_class=HTMLResponse)
def studio_home():
    gemini_st = "CONNECTED ✅" if GEMINI_API_KEY else "MISSING KEY ❌"
    pixabay_st = "REAL HD PIXABAY CLIPS ✅" if PIXABAY_API_KEY else "FALLBACK MODE"
    return (
        HTML_PAGE
        .replace("__GEMINI_STATUS__", gemini_st)
        .replace("__PIXABAY_STATUS__", pixabay_st)
    )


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
    if not msg or low in ("test", "ping", "hello test"):
        return {
            "ok": True,
            "reply": "JARVIS Cloud Studio v3.0 connected hai Yogesh! Synced Voice + Captions ready hain.",
        }

    # Status query
    if any(k in low for k in ["bani", "status", "ready", "kya hua", "check reel"]):
        latest = list(JOBS.values())[-1] if JOBS else None
        if latest:
            if latest.get("done") and latest.get("video"):
                return {
                    "ok": True,
                    "reply": f"Yogesh, '{latest['topic']}' reel ready hai! Studio kholo aur download karo: https://jarvis-cloud-bridge-9hu8.onrender.com/videos/{latest['video']}",
                }
            return {"ok": True, "reply": f"Abhi render chal raha hai ({latest['topic']}): {latest['status']}"}
        return {"ok": True, "reply": "Abhi koi active job nahi hai Yogesh. Topic bolo, main 35s HD reel bana deta hoon!"}

    # Link-to-Reel
    url_match = re.search(r"https?://\S+", msg)
    if url_match:
        url = url_match.group(0)
        jid = uuid.uuid4().hex[:8]
        JOBS[jid] = {"id": jid, "topic": "Link-to-Reel", "status": "Analyzing link...", "done": False, "video": ""}
        threading.Thread(target=run_link_to_reel_job, args=(jid, url), daemon=True).start()
        return {"ok": True, "reply": "Link mil gaya Yogesh! Trending style mein nayi synced Hindi HD Reel bana raha hoon."}

    # Video / Short / Reel creation
    if any(k in low for k in ["short", "reel", "video", "bana"]):
        topic = clean_topic(msg)
        start_short_task(topic)
        return {
            "ok": True,
            "reply": f"Shuru kar diya Yogesh! '{topic}' par 35-40s ki synced Hindi voice + viral captions HD Reel ban rahi hai. 45 sec baad Studio mein dekh lena.",
        }

    # General AI Brain fallback (so JARVIS phone app NEVER fails on Gemini!)
    ai_reply = call_gemini(f"Tum JARVIS ho, Yogesh ke friendly smart Hinglish AI assistant. Short, helpful Hinglish mein jawab do:\nUser: {msg}")
    if ai_reply:
        return {"ok": True, "reply": ai_reply}
    return {"ok": True, "reply": "Command mil gaya Yogesh! Reel banane ke liye bolo: 'space fact par short banao'."}


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>JARVIS Pro Studio v3.0</title>
<style>
  body { background:#0b071a; color:#f3efff; font-family:system-ui,sans-serif; margin:0; padding:16px; }
  .wrap { max-width:680px; margin:0 auto; }
  h1 { font-size:20px; margin:0 0 12px; color:#fff; }
  .card { background:#150e2e; border:1px solid #35236b; border-radius:14px; padding:14px; margin-bottom:14px; }
  .status { font-size:13px; line-height:1.7; color:#d5ccff; }
  input, select, textarea { width:100%; box-sizing:border-box; background:#0d0820; color:#fff; border:1px solid #412d7d; border-radius:10px; padding:11px; margin:6px 0 10px; font-size:14px; }
  button { width:100%; background:linear-gradient(90deg,#7c3aed,#a855f7); color:#fff; border:none; border-radius:10px; padding:12px; font-weight:700; font-size:14px; cursor:pointer; }
  .job { background:#1c133b; border:1px solid #3d2a78; border-radius:10px; padding:10px; margin-bottom:8px; font-size:13px; }
  .vid-card { background:#150e2e; border:1px solid #35236b; border-radius:12px; padding:12px; margin-bottom:14px; }
  video { width:100%; max-height:460px; border-radius:10px; background:#000; }
  .dl { display:block; text-align:center; background:#8b5cf6; color:#fff; text-decoration:none; padding:10px; border-radius:9px; margin-top:8px; font-weight:700; }
</style>
</head>
<body>
<div class="wrap">
  <h1>⚡ JARVIS Pro Auto-Video Studio v3.0 (Synced HD)</h1>
  <div class="card status">
    Gemini AI Brain: <b>__GEMINI_STATUS__</b><br>
    HD Footage Engine: <b>__PIXABAY_STATUS__</b><br>
    Voice + Caption Sync: <b>SCENE-LOCKED PRO (35-40s Zero Silence) ✅</b>
  </div>

  <div class="card">
    <b>✨ Instant Viral Shorts / Link-to-Reel</b>
    <input id="topic" placeholder="Topic likho (e.g. Space ke 3 shocking facts) YA YouTube/Insta link paste karo...">
    <button onclick="genShort()">🎬 GENERATE SYNCED HD SHORTS</button>
  </div>

  <div class="card">
    <b>✂️ Upload & Edit My Video (Up to 300MB / Drive Link)</b>
    <input type="file" id="vidFile" accept="video/*">
    <input id="driveUrl" placeholder="YA Google Drive / Direct Video Link paste karo...">
    <select id="style">
      <option>Trending Reels / Shorts (9:16 + Vibrant)</option>
      <option>Cinematic Dark Look (9:16)</option>
    </select>
    <textarea id="note" rows="2" placeholder="Editing instructions..."></textarea>
    <button id="editBtn" onclick="startEdit()">🚀 START PRO AI EDITING</button>
  </div>

  <div class="card">
    <b>📡 Live Jobs (Auto-Refreshing)</b>
    <div id="jobsBox" style="margin-top:8px;">Loading...</div>
  </div>

  <div>
    <b>🎬 Ready Videos (Download)</b>
    <div id="vidsBox" style="margin-top:8px;">Loading...</div>
  </div>
</div>

<script>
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

async function startEdit() {
  const f = document.getElementById('vidFile').files[0];
  const drive_url = document.getElementById('driveUrl').value.trim();
  const style = document.getElementById('style').value;
  const note = document.getElementById('note').value;
  const btn = document.getElementById('editBtn');
  let upload_id = '';

  if (f) {
    upload_id = 'u_' + Date.now();
    const chunkSize = 2 * 1024 * 1024;
    const total = Math.ceil(f.size / chunkSize);
    for (let i = 0; i < total; i++) {
      btn.innerText = `Uploading ${Math.round(((i+1)/total)*100)}%...`;
      const fd = new FormData();
      fd.append('upload_id', upload_id);
      fd.append('chunk_index', i);
      fd.append('file', f.slice(i*chunkSize, (i+1)*chunkSize));
      await fetch('/api/upload_chunk', {method:'POST', body:fd});
    }
    btn.innerText = '🚀 START PRO AI EDITING';
  }
  await fetch('/api/start_edit', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({upload_id, drive_url, style, note})
  });
  refreshState();
}

let lastVidKey = '';
async function refreshState() {
  try {
    const r = await fetch('/api/state');
    const d = await r.json();
    const jb = document.getElementById('jobsBox');
    jb.innerHTML = d.jobs.length ? d.jobs.map(j =>
      `<div class="job"><b>${j.done ? '✅' : '⏳'} ${j.topic}</b><br>${j.status}</div>`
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
