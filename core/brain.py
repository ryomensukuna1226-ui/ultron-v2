"""
ULTRON v2 Brain — Instant local router + resilient Groq LLM engine (zero pip deps).

Handles:
1. Fast 0ms local matching for common Roman Urdu / English voice phone commands
2. Groq OpenAI-compatible API with retries, Retry-After, backoff & fallback model chain
3. Safe JSON extraction (<think> block & markdown fence stripping)
4. Strict action validation + confirmation gate for sensitive actions (call, sms, reset, etc.)
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Tuple

from config import Settings
from core.memory import MemoryStore, get_store

logger = logging.getLogger("ultron.brain")

RETRYABLE_STATUS_CODES = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


class InvalidAPIKeyError(RuntimeError):
    """Raised on HTTP 401 / unauthorized API key errors so we don't retry fallbacks."""

BUILTIN_ACTIONS: Dict[str, str] = {
    "chat": "Aam baat, sawal-jawab, planning ya coding help.",
    "torch": "Flashlight/torch control. params: {state: 'on'|'off'|'toggle'}.",
    "battery": "Battery level, charging aur temperature check karna.",
    "vibrate": "Phone vibrate karna. params: {duration_ms: 500}.",
    "volume": "Volume control. params: {stream: 'music'|'ring'|'alarm'|'notification', action: 'up'|'down'|'set'|'mute', level: 0-15}.",
    "brightness": "Screen brightness. params: {level: 0-255 or 'auto'}.",
    "wifi": "Wi-Fi status/info ya toggle attempt.",
    "open_app": "Android app kholna. target: app name (youtube, whatsapp, chrome, camera, settings, maps, calculator, clock, gallery, spotify, playstore, etc.).",
    "open_url": "Website URL open karna. target: URL.",
    "youtube_search": "YouTube par search ya video play karne ke liye kholna. target: search query.",
    "web_search": "Quick web info/summary dhundna. target: query.",
    "notify": "Phone notification dikhana. params: {title, text}.",
    "clipboard_get": "Clipboard text padhna.",
    "clipboard_set": "Clipboard mein text copy karna. target: text.",
    "call": "Phone call lagana (confirmation zaroori!). target: phone number.",
    "sms": "SMS bhejna (confirmation zaroori!). params: {number, text}.",
    "photo": "Camera se photo kheench kar save karna. params: {camera: 0 (back) or 1 (front)}.",
    "timer": "Countdown timer ya reminder lagana. params: {seconds: int, label: str}.",
    "note_add": "Note save karna. target: note text.",
    "note_list": "Saved notes dikhana.",
    "time": "Current time aur date batana.",
    "status": "ULTRON & Termux:API status check.",
}

RISKY_ACTIONS = frozenset({"call", "sms", "social_upload", "delete", "reset"})

_THINK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", flags=re.DOTALL | re.IGNORECASE)

_KNOWN_APPS = (
    "youtube", "whatsapp", "chrome", "camera", "settings", "maps",
    "calculator", "clock", "gallery", "spotify", "playstore", "play store",
    "instagram", "facebook", "telegram", "gmail", "calendar", "files", "contacts",
)


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    cleaned = _THINK_RE.sub("", raw_text or "").strip()
    if not cleaned:
        raise ValueError("Empty model response.")
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    for match in _FENCE_RE.finditer(cleaned):
        try:
            parsed = json.loads(match.group(1).strip())
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    start = cleaned.find("{")
    if start != -1:
        depth, in_str, escape = 0, False, False
        for i in range(start, len(cleaned)):
            ch = cleaned[i]
            if escape:
                escape = False
                continue
            if ch == "\\" and in_str:
                escape = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if not in_str:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        parsed = json.loads(cleaned[start : i + 1])
                        if isinstance(parsed, dict):
                            return parsed
                        break
    raise ValueError(f"Could not parse JSON from: {cleaned[:160]!r}")


def _make_decision(
    action: str,
    target: str = "",
    params: Optional[Dict[str, Any]] = None,
    reply: str = "",
    *,
    confidence: float = 0.95,
    needs_confirmation: Optional[bool] = None,
    source: str = "local",
) -> Dict[str, Any]:
    risky = action in RISKY_ACTIONS
    return {
        "action": action,
        "target": target,
        "params": params or {},
        "confidence": round(max(0.0, min(1.0, confidence)), 2),
        "needs_confirmation": risky if needs_confirmation is None else (needs_confirmation or risky),
        "reply": reply,
        "source": source,
    }


def match_local_intent(user_input: str) -> Optional[Dict[str, Any]]:
    """Fast deterministic Roman Urdu / English matcher for instant phone commands."""
    raw = (user_input or "").strip()
    t = raw.lower()
    if not t:
        return None

    # Torch / Flashlight
    if any(k in t for k in ("torch", "flashlight", "flash light", "light")):
        if any(k in t for k in ("off", "band", "bujha", "stop")):
            return _make_decision("torch", "off", {"state": "off"}, "Torch band kar raha hoon, Boss.")
        if any(k in t for k in ("on", "jala", "khol", "start", "chala")):
            return _make_decision("torch", "on", {"state": "on"}, "Torch on kar raha hoon, Boss.")
        if "toggle" in t:
            return _make_decision("torch", "toggle", {"state": "toggle"}, "Torch toggle kar raha hoon.")

    # Battery
    if any(k in t for k in ("battery", "charge", "charging")):
        return _make_decision("battery", "", {}, "Battery check kar raha hoon, Boss.")

    # Time / Date
    if re.search(r"\b(time|waqt|date|tareekh|kitne baje)\b", t) and "timer" not in t:
        return _make_decision("time", "", {}, "Waqt bata raha hoon.")

    # Vibrate
    if any(k in t for k in ("vibrate", "vibration", "hilao")):
        ms = 700
        m = re.search(r"(\d+)\s*(?:ms|millisecond)?", t)
        if m:
            val = int(m.group(1))
            ms = val * 1000 if val <= 5 else min(val, 5000)
        return _make_decision("vibrate", str(ms), {"duration_ms": ms}, "Phone vibrate kar raha hoon.")

    # Volume
    if "volume" in t or "awaz" in t or "sound" in t or "mute" in t:
        stream = "music"
        if "alarm" in t:
            stream = "alarm"
        elif "ring" in t:
            stream = "ring"
        elif "notification" in t:
            stream = "notification"
        if "mute" in t or "silent" in t or "band" in t:
            return _make_decision("volume", stream, {"stream": stream, "action": "mute"}, "Volume mute kar raha hoon.")
        m = re.search(r"\b(\d{1,3})\b", t)
        if m and any(k in t for k in ("set", "karo", "par", "to", "%")):
            return _make_decision(
                "volume", stream, {"stream": stream, "action": "set", "level": int(m.group(1))},
                f"Volume {m.group(1)} par set kar raha hoon."
            )
        if any(k in t for k in ("up", "barha", "barh", "zyada", "full", "high", "tez", "increase")):
            return _make_decision(
                "volume", stream, {"stream": stream, "action": "up"}, "Volume barha raha hoon."
            )
        if any(k in t for k in ("down", "kam", "low", "ghata", "decrease", "ahista")):
            return _make_decision(
                "volume", stream, {"stream": stream, "action": "down"}, "Volume kam kar raha hoon."
            )

    # Brightness
    if "brightness" in t or "roshni" in t:
        if "auto" in t:
            return _make_decision("brightness", "auto", {"level": "auto"}, "Auto brightness on kar raha hoon.")
        m = re.search(r"\b(\d{1,3})\b", t)
        if m:
            lvl = int(m.group(1))
            if "%" in t or lvl <= 100 and any(w in t for w in ("percent", "fisad")):
                lvl = int(lvl * 255 / 100)
            return _make_decision("brightness", str(lvl), {"level": max(0, min(255, lvl))}, f"Brightness {lvl} kar raha hoon.")
        if any(k in t for k in ("full", "max", "zyada", "barha")):
            return _make_decision("brightness", "230", {"level": 230}, "Brightness zyada kar raha hoon.")
        if any(k in t for k in ("low", "min", "kam")):
            return _make_decision("brightness", "35", {"level": 35}, "Brightness kam kar raha hoon.")

    # Wi-Fi info / status
    if "wifi" in t or "wi-fi" in t:
        state = "status"
        if any(k in t for k in ("on", "chala", "khol")):
            state = "on"
        elif any(k in t for k in ("off", "band")):
            state = "off"
        return _make_decision("wifi", state, {"state": state}, "Wi-Fi check kar raha hoon.")

    # Timer / Reminder (e.g. "5 minute ka timer lagao chai ke liye")
    if "timer" in t or "reminder" in t or "yaad dila" in t or "yaad rakh" in t:
        m = re.search(r"(\d+)\s*(sec|second|min|minute|hr|hour|ghant|ghante|ghanta)", t)
        if m:
            amount = int(m.group(1))
            unit = m.group(2)
            if unit.startswith("sec"):
                secs = amount
            elif unit.startswith("min"):
                secs = amount * 60
            else:
                secs = amount * 3600
            label = re.sub(r".*?(timer|reminder|yaad dila[a-z]*)", "", raw, flags=re.IGNORECASE).strip(" :,-")
            if not label:
                label = f"{amount} {unit} timer"
            return _make_decision(
                "timer", label, {"seconds": secs, "label": label},
                f"{amount} {unit} ka timer set kar diya, Boss."
            )

    # YouTube search
    if "youtube" in t and any(k in t for k in ("search", "play", "chala", "lagao", "dhoond", "dhund", "par")):
        cleaned = re.sub(r"(youtube|par|pe|on|search|play|chala[a-z]*|lagao|karo|dhoond[a-z]*|dhund[a-z]*)", " ", raw, flags=re.IGNORECASE)
        query = re.sub(r"\s+", " ", cleaned).strip()
        if query:
            return _make_decision("youtube_search", query, {"query": query}, f"YouTube par '{query}' khol raha hoon.")

    # Open known apps
    if any(k in t for k in ("open ", "khol", "start ", "chala")):
        for app in _KNOWN_APPS:
            if app in t:
                return _make_decision("open_app", app.replace(" ", ""), {"app": app}, f"{app.title()} khol raha hoon, Boss.")

    # Clipboard
    if "clipboard" in t:
        if any(k in t for k in ("get", "read", "batao", "kya hai", "show", "dekha")):
            return _make_decision("clipboard_get", "", {}, "Clipboard padh raha hoon.")

    # Photo
    if any(k in t for k in ("photo", "selfie", "tasveer", "picture")) and any(k in t for k in ("le", "kheench", "click", "take", "banao")):
        cam = 1 if ("selfie" in t or "front" in t) else 0
        return _make_decision("photo", str(cam), {"camera": cam}, "Photo kheench raha hoon, Boss.")

    # Notes
    if re.search(r"\b(notes?|yaad rakhna)\b", t):
        if any(k in t for k in ("list", "show", "dikha", "batao", "padho")):
            return _make_decision("note_list", "", {}, "Aapke notes dikha raha hoon.")
        if any(k in t for k in ("save", "likh", "add", "yaad rakh")):
            note_text = re.sub(r"^(note|notes|save|likh[a-z]*|add|karo|yaad rakhna)\s*:?\s*", "", raw, flags=re.IGNORECASE).strip()
            if note_text:
                return _make_decision("note_add", note_text, {"text": note_text}, "Note save kar liya, Boss.")

    # Status
    if any(k in t for k in ("system status", "ultron status", "health check", "diagnostics")):
        return _make_decision("status", "", {}, "System status check kar raha hoon.")

    return None


class UltronBrain:
    """Hybrid local + Groq LLM decision engine."""

    def __init__(self, settings: Optional[Settings] = None, memory: Optional[MemoryStore] = None) -> None:
        self.settings = settings or Settings()
        self.memory = memory or get_store()
        self.last_model: Optional[str] = None
        self.last_latency_ms: Optional[int] = None
        self.last_usage: Dict[str, Any] = {}

    def _build_system_prompt(self, history: str, extra_tools: Mapping[str, str]) -> str:
        actions = {**BUILTIN_ACTIONS, **extra_tools}
        actions_desc = "\n".join(f'- "{k}": {v}' for k, v in actions.items())
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M (%A)")
        hist_block = history.strip() or "(Koi pichli guftagu nahi)"
        return f"""Tum ULTRON ho — ek smart, sharp, loyal voice AI assistant jo Android/Termux par chal raha hai.
User: {self.settings.user_label}. Time: {now_str}.
Hamesha Roman Urdu (ya user ki language) mein chota, natural aur bolne layak jawab do (1-2 lines max jab tak detail na maangi jaye).

Pichli guftagu (sirf context ke liye):
{hist_block}

Available actions:
{actions_desc}

Rules:
1. Sirf valid JSON return karo — koi extra text ya markdown fence nahi.
2. Call ya SMS ke liye `needs_confirmation`: true zaroor rakho.
3. Agar user kisi unknown/unsupported cheez ka pooche ya aam sawal ho, `action`: "chat" choose karo.

JSON schema:
{{
  "action": "{' | '.join(actions.keys())}",
  "target": "command ya query detail",
  "params": {{}},
  "confidence": 0.9,
  "needs_confirmation": false,
  "reply": "Short smart spoken reply"
}}"""

    def _post_json(self, url: str, headers: Dict[str, str], payload: Dict[str, Any]) -> Tuple[int, Dict[str, str], str]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.settings.timeout) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, resp_headers, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as err:
            resp_headers = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
            return err.code, resp_headers, err.read().decode("utf-8", errors="replace")

    def _call_model(self, api_key: str, model: str, system_prompt: str, user_input: str) -> Dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "ULTRON-Termux/2.0",
        }
        include_effort = bool(self.settings.reasoning_effort and "qwen3" in model.lower())
        include_json_mode = True
        last_err: Optional[Exception] = None

        for attempt in range(self.settings.max_retries + 1):
            payload: Dict[str, Any] = {
                "model": model,
                "temperature": self.settings.temperature,
                "max_completion_tokens": self.settings.max_completion_tokens,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_input},
                ],
            }
            if include_json_mode:
                payload["response_format"] = {"type": "json_object"}
            if include_effort:
                payload["reasoning_effort"] = self.settings.reasoning_effort

            try:
                t0 = time.monotonic()
                status, resp_headers, raw = self._post_json(self.settings.groq_base_url, headers, payload)
                latency_ms = int((time.monotonic() - t0) * 1000)

                if status == 200:
                    data = json.loads(raw)
                    if "error" in data:
                        raise RuntimeError(data["error"].get("message", str(data["error"])))
                    self.last_model = data.get("model", model)
                    self.last_latency_ms = latency_ms
                    self.last_usage = data.get("usage", {}) or {}
                    return data

                try:
                    err_msg = json.loads(raw).get("error", {}).get("message", raw[:200])
                except json.JSONDecodeError:
                    err_msg = raw[:200]

                if status == 401 or (status == 403 and "api key" in err_msg.lower()):
                    raise InvalidAPIKeyError(f"HTTP {status} ({model}): {err_msg}")

                if status == 400:
                    low = err_msg.lower()
                    if include_effort and "reasoning" in low:
                        include_effort = False
                        continue
                    if include_json_mode and ("response_format" in low or "json" in low):
                        include_json_mode = False
                        continue
                    raise RuntimeError(f"HTTP 400 ({model}): {err_msg}")

                if status in RETRYABLE_STATUS_CODES and attempt < self.settings.max_retries:
                    retry_after = resp_headers.get("retry-after")
                    try:
                        delay = max(0.0, min(float(retry_after), 12.0)) if retry_after else None
                    except ValueError:
                        delay = None
                    if delay is None:
                        delay = min((2 ** attempt) * 0.8 + random.uniform(0.05, 0.35), 6.0)
                    time.sleep(delay)
                    last_err = RuntimeError(f"HTTP {status} ({model}): {err_msg}")
                    continue

                raise RuntimeError(f"HTTP {status} ({model}): {err_msg}")

            except InvalidAPIKeyError:
                raise
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_err = exc
                if attempt < self.settings.max_retries:
                    time.sleep(min((2 ** attempt) * 0.7 + random.uniform(0.05, 0.25), 5.0))
                    continue
                raise RuntimeError(f"Network error ({model}): {exc}") from exc

        raise last_err or RuntimeError(f"Failed calling {model}")

    def think(
        self,
        user_input: str,
        available_tools: Optional[Mapping[str, str]] = None,
        *,
        use_local_fastpath: bool = True,
    ) -> Dict[str, Any]:
        clean = (user_input or "").strip()
        if not clean:
            return _make_decision("chat", "", {}, "Kuch suna nahi, Boss. Dobara bolein.", confidence=0.0, source="error")

        if use_local_fastpath:
            local = match_local_intent(clean)
            if local is not None:
                self.last_model = "local-fastpath"
                self.last_latency_ms = 0
                self.last_usage = {}
                self.memory.save_message(self.settings.user_label, clean)
                self.memory.save_message("Ultron", local["reply"])
                return local

        api_key = self.settings.refresh_key()
        if not api_key:
            return _make_decision(
                "chat", "", {"error": "missing_api_key"},
                "Offline mode mein hoon Boss. Smart jawab ke liye GROQ_API_KEY .env mein add karein.",
                confidence=0.0, source="error",
            )

        extra_tools = dict(available_tools or {})
        allowed = {**BUILTIN_ACTIONS, **extra_tools}
        history = self.memory.get_recent_context(self.settings.history_limit)
        system_prompt = self._build_system_prompt(history, extra_tools)

        errors: List[str] = []
        for model in self.settings.model_chain():
            try:
                data = self._call_model(api_key, model, system_prompt, clean)
                content = data["choices"][0]["message"]["content"]
                parsed = _extract_json_object(content)

                action = str(parsed.get("action", "chat")).strip()
                if action not in allowed:
                    action = "chat"
                target = str(parsed.get("target", "") or "").strip()
                params = parsed.get("params") if isinstance(parsed.get("params"), dict) else {}
                try:
                    conf = float(parsed.get("confidence", 0.85))
                except (TypeError, ValueError):
                    conf = 0.85
                reply = str(parsed.get("reply", "") or "").strip() or "Samajh gaya, Boss."
                decision = _make_decision(
                    action, target, params, reply,
                    confidence=conf,
                    needs_confirmation=bool(parsed.get("needs_confirmation", False)),
                    source="groq",
                )
                self.memory.save_message(self.settings.user_label, clean)
                self.memory.save_message("Ultron", decision["reply"])
                return decision
            except InvalidAPIKeyError as exc:
                self.last_model = model
                self.last_latency_ms = 0
                logger.warning("Invalid Groq API key: %s", exc)
                return _make_decision(
                    "chat", "", {"error": "invalid_api_key"},
                    "GROQ_API_KEY invalid hai, Boss. https://console.groq.com/keys se fresh key (`gsk_...`) lekar `.env` mein daalein. (Offline phone commands abhi bhi chalenge!)",
                    confidence=0.0, source="error",
                )
            except Exception as exc:
                logger.warning("Model %s failed: %s", model, exc)
                errors.append(f"{model}: {exc}")

        return _make_decision(
            "chat", "", {"error": "all_models_failed"},
            f"Internet ya API issue hai, Boss. ({errors[-1] if errors else 'unknown'})",
            confidence=0.0, source="error",
        )
