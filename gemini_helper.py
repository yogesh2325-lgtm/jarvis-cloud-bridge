import os
import re
import time
from typing import Dict, Any, List, Tuple
import requests

_CACHE_MODELS: List[str] = []
_CACHE_TS: float = 0.0


def _score_model(name: str) -> Tuple[int, float, int]:
    low = name.lower()
    is_flash = 1 if "flash" in low else 0
    is_lite = 0 if "lite" in low else 1
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", low)
    ver = float(m.group(1)) if m else 0.0
    is_stable = 0 if any(x in low for x in ["exp", "preview", "001"]) else 1
    return (is_flash, ver, is_stable + is_lite)


def discover_models(api_key: str) -> List[str]:
    global _CACHE_MODELS, _CACHE_TS
    if _CACHE_MODELS and (time.time() - _CACHE_TS) < 600:
        return _CACHE_MODELS

    found: List[str] = []
    bad = (
        "embedding", "aqa", "imagen", "veo", "tts", "audio",
        "image", "robotics", "computer-use", "deep-research", "gemma", "2.0"
    )
    try:
        r = requests.get(
            f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}",
            timeout=15,
        )
        if r.status_code == 200:
            for item in r.json().get("models", []):
                methods = item.get("supportedGenerationMethods", [])
                if "generateContent" not in methods:
                    continue
                short = str(item.get("name", "")).replace("models/", "").strip()
                low = short.lower()
                if not low.startswith("gemini"):
                    continue
                if any(b in low for b in bad):
                    continue
                found.append(short)
    except Exception:
        pass

    found.sort(key=_score_model, reverse=True)
    defaults = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-flash-latest", "gemini-2.5-pro"]
    for d in defaults:
        if d not in found:
            found.append(d)

    _CACHE_MODELS = found[:8]
    _CACHE_TS = time.time()
    return _CACHE_MODELS


def call_gemini(prompt: str, expect_json: bool = False) -> Tuple[str, str]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "", "GEMINI_API_KEY empty hai"

    models = discover_models(api_key)
    payload: Dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.7},
    }
    if expect_json:
        payload["generationConfig"]["responseMimeType"] = "application/json"

    urls = []
    for m in models:
        urls.append((
            f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={api_key}",
            f"gla/{m}",
        ))
    if api_key.startswith("AQ."):
        for m in models[:3]:
            urls.append((
                f"https://aiplatform.googleapis.com/v1/publishers/google/models/{m}:generateContent?key={api_key}",
                f"vertex/{m}",
            ))

    errs: List[str] = []
    for url, tag in urls:
        try:
            r = requests.post(url, headers={"Content-Type": "application/json"}, json=payload, timeout=30)
            if r.status_code == 400 and expect_json and "responseMimeType" in r.text:
                p2 = {"contents": payload["contents"], "generationConfig": {"temperature": 0.7}}
                r = requests.post(url, headers={"Content-Type": "application/json"}, json=p2, timeout=30)
            if r.status_code == 200:
                cands = r.json().get("candidates", [])
                if cands:
                    parts = cands[0].get("content", {}).get("parts", [])
                    txt = "".join(p.get("text", "") for p in parts).strip()
                    if txt:
                        return txt, ""
            else:
                msg = ""
                try:
                    msg = r.json().get("error", {}).get("message", "")[:70]
                except Exception:
                    msg = r.text[:70]
                errs.append(f"{tag}({r.status_code}): {msg}")
        except Exception as e:
            errs.append(f"{tag}: {str(e)[:50]}")

    return "", " | ".join(errs[:3]) or "Gemini connect failed"
