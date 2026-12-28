"""Configuration loader for ULTRON v2 (Termux-ready, zero external deps)."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Tuple

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


def load_dotenv(env_path: Path | None = None) -> None:
    """Minimal .env reader so we don't need python-dotenv in Termux."""
    path = env_path or (BASE_DIR / ".env")
    if not path.is_file():
        return
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


load_dotenv()

DEFAULT_FALLBACK_MODELS: Tuple[str, ...] = (
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3-32b",
)

TERMUX_TOOLS = (
    "termux-speech-to-text",
    "termux-tts-speak",
    "termux-torch",
    "termux-battery-status",
    "termux-volume",
    "termux-brightness",
    "termux-vibrate",
    "termux-notification",
    "termux-open-url",
    "termux-clipboard-get",
    "termux-clipboard-set",
    "termux-wifi-connectioninfo",
    "termux-telephony-call",
    "termux-sms-send",
    "termux-camera-photo",
)


def detect_termux_tools() -> Dict[str, bool]:
    return {tool: shutil.which(tool) is not None for tool in TERMUX_TOOLS}


def is_termux() -> bool:
    return bool(os.getenv("TERMUX_VERSION")) or Path("/data/data/com.termux").exists()


@dataclass
class Settings:
    groq_api_key: str = field(default_factory=lambda: os.getenv("GROQ_API_KEY", "").strip())
    groq_base_url: str = field(
        default_factory=lambda: os.getenv(
            "GROQ_BASE_URL", "https://api.groq.com/openai/v1/chat/completions"
        ).strip()
    )
    groq_whisper_url: str = field(
        default_factory=lambda: os.getenv(
            "GROQ_WHISPER_URL", "https://api.groq.com/openai/v1/audio/transcriptions"
        ).strip()
    )
    primary_model: str = field(
        default_factory=lambda: os.getenv("ULTRON_MODEL", "qwen/qwen3.8-27b").strip()
    )
    fallback_models: Tuple[str, ...] = field(default_factory=lambda: _parse_fallbacks())
    whisper_model: str = field(
        default_factory=lambda: os.getenv("ULTRON_WHISPER_MODEL", "whisper-large-v3-turbo").strip()
    )
    reasoning_effort: str = field(
        default_factory=lambda: os.getenv("ULTRON_REASONING_EFFORT", "low").strip().lower()
    )
    timeout: int = field(default_factory=lambda: int(os.getenv("ULTRON_TIMEOUT", "20")))
    max_retries: int = field(default_factory=lambda: int(os.getenv("ULTRON_MAX_RETRIES", "2")))
    max_completion_tokens: int = field(
        default_factory=lambda: int(os.getenv("ULTRON_MAX_TOKENS", "700"))
    )
    temperature: float = field(default_factory=lambda: float(os.getenv("ULTRON_TEMPERATURE", "0.35")))
    history_limit: int = field(default_factory=lambda: int(os.getenv("ULTRON_HISTORY_LIMIT", "8")))
    wake_word: str = field(default_factory=lambda: os.getenv("ULTRON_WAKE_WORD", "ultron").strip().lower())
    user_label: str = field(default_factory=lambda: os.getenv("ULTRON_USER_LABEL", "Boss").strip() or "Boss")
    tts_language: str = field(default_factory=lambda: os.getenv("ULTRON_TTS_LANG", "en-US").strip())
    tts_rate: str = field(default_factory=lambda: os.getenv("ULTRON_TTS_RATE", "1.05").strip())
    tts_enabled: bool = field(
        default_factory=lambda: os.getenv("ULTRON_TTS_ENABLED", "1").strip().lower() not in {"0", "false", "no"}
    )
    db_path: Path = field(default_factory=lambda: DATA_DIR / "ultron_memory.db")

    def refresh_key(self) -> str:
        env_file = BASE_DIR / ".env"
        if env_file.is_file():
            try:
                for raw_line in env_file.read_text(encoding="utf-8").splitlines():
                    line = raw_line.strip()
                    if line.startswith("GROQ_API_KEY="):
                        val = line.split("=", 1)[1].strip().strip('"').strip("'")
                        if val and "your_groq_api_key" not in val.lower():
                            return val
            except OSError:
                pass
        return (os.getenv("GROQ_API_KEY", "") or self.groq_api_key).strip().strip('"').strip("'")

    def key_hint(self) -> str:
        key = self.refresh_key()
        if not key:
            return "MISSING"
        if key.startswith("gsk_"):
            return f"SET (Groq gsk_...{key[-4:]})"
        return f"SET (WARNING: '{key[:4]}...' Groq key nahi lag rahi — gsk_ se shuru honi chahiye)"

    def model_chain(self) -> Tuple[str, ...]:
        seen = set()
        out = []
        for m in (self.primary_model, *self.fallback_models):
            if m and m not in seen:
                seen.add(m)
                out.append(m)
        return tuple(out)


def _parse_fallbacks() -> Tuple[str, ...]:
    raw = os.getenv("ULTRON_FALLBACK_MODELS", "").strip()
    if not raw:
        return DEFAULT_FALLBACK_MODELS
    return tuple(m.strip() for m in raw.split(",") if m.strip())
