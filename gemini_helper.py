import base64
import os
import re
import time
from typing import Dict, Any, List, Tuple
import requests

_WORKING_TARGET: Tuple[str, str] = ("", "")
_CACHE_MODELS: List[str] = []
_CACHE_TS: float = 0.0


def _score_model(name: str) -> Tuple[int, float, int, int]:
    low = name.lower()
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", low)
    ver = float(m.group(1)) if m else 0.0
    is_flash = 1 if "flash" in low else 0
    is_stable = 0 if any(x in low for x in ["exp", "preview", "001"]) else 1
    is_latest = 1 if "latest" in low else 0
    return (is_flash, ver, is_stable, is_latest)


def _discover_live_models(api_key: str) -> List[str]:
    global _CACHE_MODELS, _CACHE_TS
    if _CACHE_MODELS and (time.time() - _CACHE_TS) < 600:
        return _CACHE_MODELS

    found: List[str] = []
    bad = (
        "embedding", "aqa", "imagen", "veo", "tts", "audio",
        "image", "robotics", "computer-use", "deep-research",
        "gemma", "learnlm", "2.0", "1.5", "1.0", "vision",
    )
    skip_exact = {"gemini-2.5-flash", "gemini-2.0-flash"}
    try:
        r = requests.get(
            f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}",
            timeout=8,
        )
        if r.status_code == 200:
            for item in r.json().get("models", []):
                if "generateContent" not in item.get("supportedGenerationMethods", []):
                    continue
                short = str(item.get("name", "")).replace("models/", "").strip()
                low = short.lower()
                if low in skip_exact:
                    continue
                if low.startswith("gemini") and not any(b in low for b in bad):
                    found.append(short)
    except Exception:
        pass

    found.sort(key=_score_model, reverse=True)
    for d in ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3-flash", "gemini-flash-latest", "gemini-2.5-flash-lite"]:
        if d not in found:
            found.append(d)

    _CACHE_MODELS = found[:8]
    _CACHE_TS = time.time()
    return _CACHE_MODELS


def _post_gemini(parts: List[Dict[str, Any]], expect_json: bool = False) -> Tuple[str, str]:
    global _WORKING_TARGET
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "", "GEMINI_API_KEY empty hai"

    payload: Dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.7},
    }
    if expect_json:
        payload["generationConfig"]["responseMimeType"] = "application/json"

    targets: List[Tuple[str, str]] = []
    if _WORKING_TARGET[0]:
        targets.append(_WORKING_TARGET)

    for m in _discover_live_models(api_key):
        targets.append((
            f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={api_key}",
            m,
        ))

    seen = set()
    errs: List[str] = []
    for url, tag in targets:
        if tag in seen:
            continue
        seen.add(tag)
        try:
            r = requests.post(url, headers={"Content-Type": "application/json"}, json=payload, timeout=18)
            if r.status_code == 400 and expect_json and "responseMimeType" in r.text:
                p2 = {"contents": payload["contents"], "generationConfig": {"temperature": 0.7}}
                r = requests.post(url, headers={"Content-Type": "application/json"}, json=p2, timeout=18)
            if r.status_code == 200:
                cands = r.json().get("candidates", [])
                if cands:
                    out_parts = cands[0].get("content", {}).get("parts", [])
                    txt = "".join(p.get("text", "") for p in out_parts).strip()
                    if txt:
                        _WORKING_TARGET = (url, tag)
                        return txt, ""
            else:
                try:
                    msg = r.json().get("error", {}).get("message", "")[:65]
                except Exception:
                    msg = r.text[:65]
                errs.append(f"{tag}({r.status_code}): {msg}")
        except Exception as e:
            errs.append(f"{tag}: {str(e)[:50]}")

    return "", " | ".join(errs[:2]) or "Gemini connect failed"


def call_gemini(prompt: str, expect_json: bool = False) -> Tuple[str, str]:
    return _post_gemini([{"text": prompt}], expect_json=expect_json)


def call_gemini_vision(prompt: str, image_paths: List[str], expect_json: bool = False) -> Tuple[str, str]:
    parts: List[Dict[str, Any]] = [{"text": prompt}]
    for p in image_paths:
        if p and os.path.exists(p):
            try:
                with open(p, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode("utf-8")
                parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})
            except Exception:
                pass
    return _post_gemini(parts, expect_json=expect_json)
