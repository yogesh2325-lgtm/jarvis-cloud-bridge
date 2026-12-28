import html
import json
import re
import requests
from gemini_helper import call_gemini

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
}


def free_web_search(query: str) -> str:
    snippets = []
    q = query.strip()[:140]

    for lang in ("en", "hi"):
        try:
            r = requests.get(
                f"https://{lang}.wikipedia.org/w/api.php",
                params={
                    "action": "query", "list": "search", "srsearch": q,
                    "format": "json", "srlimit": 2, "utf8": 1,
                },
                headers=HEADERS, timeout=7,
            )
            if r.status_code == 200:
                for item in r.json().get("query", {}).get("search", [])[:2]:
                    t = item.get("title", "")
                    s = re.sub(r"<[^>]+>", "", html.unescape(item.get("snippet", "")))
                    if t and s:
                        snippets.append(f"[Wiki-{lang}: {t}] {s}")
        except Exception:
            pass

    try:
        r = requests.post(
            "https://html.duckduckgo.com/html/",
            data={"q": q},
            headers=HEADERS,
            timeout=9,
        )
        if r.status_code == 200:
            found = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', r.text, flags=re.DOTALL)
            for item in found[:4]:
                clean = re.sub(r"<[^>]+>", "", html.unescape(item)).strip()
                clean = re.sub(r"\s+", " ", clean)
                if clean:
                    snippets.append(f"[Web] {clean}")
    except Exception:
        pass

    return "\n".join(snippets)[:1800]


def answer_tutor(user_msg: str) -> str:
    search_q = f"NCERT Class 10 Science {user_msg}"
    web_ctx = free_web_search(search_q)
    prompt = f"""Tum JARVIS ho — Yogesh ke personal Class 10 (RBSE / NCERT) super-friendly AI Tutor.
User request: "{user_msg}"

Live Web / NCERT Reference Info:
{web_ctx or "Use verified NCERT Class 10 textbook knowledge."}

INSTRUCTIONS:
1. Bilkul aasan, crystal-clear Hinglish mein samjhao (jaise best dost/teacher samjhata hai).
2. Structure:
   - Short 2-line overview (chapter/topic ka asli matlab)
   - Main Concepts bullet points mein (real-life examples ke saath)
   - Important Formulas / Chemical Equations (agar topic mein hon)
   - Board Exam ke 2-3 Most Important Questions
3. Aakhir mein 1 chhoti line likho: "3D models aur animations ke liye tumhari ScienceVerse website (https://scienceverse-10.onrender.com/) par bhi dekh sakte ho!"
4. Clean, scannable aur exam-ready rakho."""

    ans, err = call_gemini(prompt)
    if ans:
        return ans
    return f"Tutor AI abhi connect nahi hua ({err[:55]}). ScienceVerse par direct dekh sakte ho: https://scienceverse-10.onrender.com/"


def answer_web_ai(user_msg: str) -> str:
    web_ctx = free_web_search(user_msg)
    prompt = f"""Tum JARVIS ho — Yogesh ke ultra-smart PC-level AI Assistant (real-time web knowledge ke saath).
User sawal: "{user_msg}"

Free Live Internet & Wikipedia Results:
{web_ctx or "No live snippet found, use accurate general knowledge."}

INSTRUCTIONS:
- Direct, accurate, practical aur natural Hinglish mein jawab do.
- Agar web results mein taza/exact detail hai toh uska use karo.
- Jawab concise aur samajhne mein aasan rakho."""

    ans, err = call_gemini(prompt)
    if ans:
        return ans
    return f"Live Web AI abhi connect nahi hua ({err[:55]})."


def answer_busy_caller(caller_name: str, caller_msg: str):
    prompt = f"""Tum JARVIS ho, Yogesh ke polite AI assistant. Yogesh abhi kaam mein busy hain.
Caller: {caller_name}
Caller ka SMS message: "{caller_msg}"

Sirf valid JSON return karo:
{{
  "sms_reply": "Caller ko 1-2 line ka polite Hinglish reply (batao ki message Yogesh ke liye note kar liya hai aur free hote hi woh call karenge, max 130 characters)",
  "summary": "Yogesh ke liye 1 crisp Hinglish summary line ki caller ko kya kaam tha"
}}"""
    raw, _ = call_gemini(prompt, expect_json=True)
    if raw:
        try:
            cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            obj = json.loads(m.group(0) if m else cleaned)
            sr = str(obj.get("sms_reply", "")).strip()[:150]
            sm = str(obj.get("summary", caller_msg)).strip()[:220]
            if sr and sm:
                return sr, sm
        except Exception:
            pass
    return (
        "Theek hai, maine aapka message Yogesh ke liye note kar liya hai. Free hote hi woh aapko call kar lenge.",
        f"{caller_name} ka message: {caller_msg[:150]}",
    )


def plan_screen_action(goal: str, active_app: str, screen_ui: str, history: str):
    prompt = f"""You are JARVIS — an ultra-smart human-like Android Screen Agent operating Yogesh's phone.
USER GOAL: "{goal}"
ACTIVE APP: {active_app}
PREVIOUS STEPS DONE: {history or "None yet"}

CURRENT VISIBLE SCREEN ELEMENTS:
{screen_ui[:4500]}

THINK LIKE A REAL HUMAN AND PICK THE SINGLE BEST NEXT ACTION.
RULES:
1. Fix obvious voice typos in search text naturally (e.g. "udu udi" -> "udi udi", "keshariya" -> "kesariya").
2. For music/video apps (Spotify, JioSaavn, YouTube):
   - If you are on Home, tap the "Search" tab first.
   - If you see a search bar or fake search box ("What do you want to listen to?", "Search", EDIT box) and you have NOT typed the query yet, return action "TYPE" with its index, clean "text", and "submit": true.
   - After search results appear, TAP the actual song/video item (NEVER tap the EditText search box again).
   - Once the requested song/video is playing or the task is complete, return action "DONE" with a short natural Hinglish message!
3. For messaging/social/shopping apps (Instagram, Flipkart, Amazon, Settings, etc.):
   - Navigate cleanly step by step: Search -> Open profile/item -> Type/Tap -> Done.
4. SAFETY RULE: NEVER tap final money/delete buttons ("Pay Now", "Place Order", "Buy Now", "Delete", "Uninstall"). Stop on that screen and return "DONE" telling Yogesh to confirm manually.
5. ANTI-LOOP: Check PREVIOUS STEPS DONE. Never repeat the exact same failed TAP or TYPE twice. If needed item isn't visible, use "SCROLL_DOWN".

Return ONLY valid JSON (no markdown, no extra text):
{{
  "thought": "short 1-line reasoning",
  "action": "TAP" | "TYPE" | "OPEN_APP" | "SCROLL_DOWN" | "SCROLL_UP" | "BACK" | "ENTER" | "WAIT" | "DONE" | "FAIL",
  "index": 0,
  "text": "",
  "submit": true,
  "app_name": "",
  "message": "Short natural Hinglish reply for Yogesh (required when DONE or FAIL)"
}}"""
    raw, err = call_gemini(prompt, expect_json=True)
    if raw:
        try:
            cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            obj = json.loads(m.group(0) if m else cleaned)
            if isinstance(obj, dict) and obj.get("action"):
                return obj
        except Exception:
            pass
    return {
        "thought": "AI response parse fallback",
        "action": "FAIL",
        "message": f"Screen AI abhi respond nahi kar paya ({err[:45]}). Dobara try karo.",
    }
