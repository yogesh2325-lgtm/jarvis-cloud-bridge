import html
import re
import urllib.parse
import requests
from gemini_helper import call_gemini

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
}


def free_web_search(query: str) -> str:
    snippets = []
    q = query.strip()[:140]

    # 1. Free Wikipedia Search (English + Hindi)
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

    # 2. Free DuckDuckGo HTML Search (Live Internet)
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
4. Clean, scannable aur exam-ready rakho (koi lambi bakwas nahi)."""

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
- Jawab concise aur samajhne mein aasan rakho (bolne aur padhne dono ke liye best)."""

    ans, err = call_gemini(prompt)
    if ans:
        return ans
    return f"Live Web AI abhi connect nahi hua ({err[:55]})."
