import os
import re
import time
from typing import Dict, Any, List, Tuple
import requests

_WORKING_TARGET: Tuple[str, str] = ("", "")


def _discover_gla_models(api_key: str) -> List[str]:
    found: List[str] = []
    bad = ("embedding", "aqa", "imagen", "veo", "tts", "audio", "image", "robotics", "computer-use", "deep-research", "gemma", "2.0", "pro")
    try:
        r = requests.get(
            f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}",
            timeout=6,
        )
        if r.status_code == 200:
            for item in r.json().get("models", []):
                if "generateContent" not in item.get("supportedGenerationMethods", []):
                    continue
                short = str(item.get("name", "")).replace("models/", "").strip()
                low = short.lower()
                if low.startswith("gemini") and "flash" in low and not any(b in low for b in bad):
                    found.append(short)
    except Exception:
        pass
    return found[:3]


def call_gemini(prompt: str, expect_json: bool = False) -> Tuple[str, str]:
    global _WORKING_TARGET
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "", "GEMINI_API_KEY empty hai"

    payload: Dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.7},
    }
    if expect_json:
        payload["generationConfig"]["responseMimeType"] = "application/json"

    targets: List[Tuple[str, str]] = []
    if _WORKING_TARGET[0]:
        targets.append(_WORKING_TARGET)

    is_aq = api_key.startswith("AQ.")
    if is_aq:
        for m in ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-flash-latest"]:
            targets.append((
                f"https://aiplatform.googleapis.com/v1/publishers/google/models/{m}:generateContent?key={api_key}",
                f"vertex/{m}",
            ))
        for m in ["gemini-2.5-flash", "gemini-2.5-flash-lite"]:
            targets.append((
                f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={api_key}",
                f"gla/{m}",
            ))
    else:
        gla_models = _discover_gla_models(api_key)
        for m in ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-flash-latest"]:
            if m not in gla_models:
                gla_models.append(m)
        for m in gla_models[:4]:
            targets.append((
                f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={api_key}",
                f"gla/{m}",
            ))

    seen = set()
    v_err, g_err = "", ""
    for url, tag in targets:
        if tag in seen:
            continue
        seen.add(tag)
        try:
            r = requests.post(url, headers={"Content-Type": "application/json"}, json=payload, timeout=10)
            if r.status_code == 400 and expect_json and "responseMimeType" in r.text:
                p2 = {"contents": payload["contents"], "generationConfig": {"temperature": 0.7}}
                r = requests.post(url, headers={"Content-Type": "application/json"}, json=p2, timeout=10)
            if r.status_code == 200:
                cands = r.json().get("candidates", [])
                if cands:
                    parts = cands[0].get("content", {}).get("parts", [])
                    txt = "".join(p.get("text", "") for p in parts).strip()
                    if txt:
                        _WORKING_TARGET = (url, tag)
                        return txt, ""
            else:
                try:
                    msg = r.json().get("error", {}).get("message", "")[:75]
                except Exception:
                    msg = r.text[:75]
                err_str = f"{tag}({r.status_code}): {msg}"
                if tag.startswith("vertex/") and not v_err:
                    v_err = err_str
                elif tag.startswith("gla/") and not g_err:
                    g_err = err_str
        except Exception as e:
            err_str = f"{tag}: {str(e)[:55]}"
            if tag.startswith("vertex/") and not v_err:
                v_err = err_str
            elif tag.startswith("gla/") and not g_err:
                g_err = err_str

    summary = " | ".join([x for x in (v_err, g_err) if x])
    return "", summary or "Gemini connect failed"
