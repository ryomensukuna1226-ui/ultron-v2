"""Speech-to-Text listener using Termux:API (`termux-speech-to-text`) + optional Groq Whisper."""

from __future__ import annotations

import json
import mimetypes
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Optional

from config import Settings


class SpeechListener:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or Settings()
        self._has_stt = shutil.which("termux-speech-to-text") is not None
        self._has_rec = shutil.which("termux-microphone-record") is not None
        self.last_error: str = ""

    @property
    def available(self) -> bool:
        return self._has_stt

    @property
    def whisper_available(self) -> bool:
        return self._has_rec and bool(self.settings.refresh_key())

    def listen(self, *, timeout: int = 20, use_whisper: bool = False, record_seconds: int = 5) -> str:
        """Listen once from the phone mic and return recognized text (empty string on silence/error)."""
        self.last_error = ""
        if use_whisper and self.whisper_available:
            return self.listen_whisper(record_seconds=record_seconds)

        if not self._has_stt:
            self.last_error = "termux-speech-to-text install nahi hai."
            return ""

        try:
            proc = subprocess.run(
                ["termux-speech-to-text"],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            out = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
            if proc.returncode != 0:
                self.last_error = err or out or f"STT exit code {proc.returncode}"
                return ""
            # Termux:API prints recognition errors on stdout with exit code 0!
            upper = out.upper()
            if not out or upper.startswith("ERROR:") or upper.startswith("ERROR_"):
                if "NO_MATCH" in upper:
                    self.last_error = "Awaaz samajh nahi aayi — microphone ke qareeb thoda saaf bolein."
                elif "SPEECH_TIMEOUT" in upper:
                    self.last_error = "Koi awaaz record nahi hui — bolna jaldi shuru karein."
                elif "PERMISSION" in upper:
                    self.last_error = "Microphone permission allow karein (Settings -> Apps -> Termux:API)."
                elif "NETWORK" in upper:
                    self.last_error = "STT ko internet chahiye ya `--whisper` mode try karein."
                elif out:
                    self.last_error = out
                return ""
            return out
        except subprocess.TimeoutExpired:
            self.last_error = "Mic sunne ka time khatam ho gaya."
            return ""
        except (subprocess.SubprocessError, OSError) as exc:
            self.last_error = str(exc)
            return ""

    def listen_whisper(self, record_seconds: int = 5) -> str:
        """Record a short clip via Termux:API and transcribe via Groq Whisper (zero extra pip deps)."""
        api_key = self.settings.refresh_key()
        if not (self._has_rec and api_key):
            return ""

        with tempfile.TemporaryDirectory() as tmp:
            audio_path = Path(tmp) / "cmd.m4a"
            try:
                subprocess.run(
                    [
                        "termux-microphone-record",
                        "-f", str(audio_path),
                        "-l", str(max(2, min(record_seconds, 15))),
                        "-e", "aac",
                    ],
                    timeout=record_seconds + 8,
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                # Wait briefly for file flush
                import time
                time.sleep(record_seconds + 0.5)
                subprocess.run(
                    ["termux-microphone-record", "-q"],
                    timeout=5,
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if not audio_path.is_file() or audio_path.stat().st_size == 0:
                    return ""
                return self.transcribe_file(audio_path, api_key)
            except (subprocess.SubprocessError, OSError):
                return ""

    def transcribe_file(self, audio_path: Path, api_key: Optional[str] = None) -> str:
        """Upload an audio file to Groq Whisper via pure-stdlib multipart/form-data."""
        key = (api_key or self.settings.refresh_key()).strip()
        if not key or not audio_path.is_file():
            return ""

        boundary = f"----UltronBoundary{uuid.uuid4().hex}"
        mime_type, _ = mimetypes.guess_type(str(audio_path))
        mime_type = mime_type or "audio/m4a"
        file_bytes = audio_path.read_bytes()

        parts = [
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="model"\r\n\r\n'
            f"{self.settings.whisper_model}\r\n".encode("utf-8"),
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="response_format"\r\n\r\n'
            f"json\r\n".encode("utf-8"),
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{audio_path.name}"\r\n'
            f"Content-Type: {mime_type}\r\n\r\n".encode("utf-8"),
            file_bytes,
            f"\r\n--{boundary}--\r\n".encode("utf-8"),
        ]
        body = b"".join(parts)

        req = urllib.request.Request(
            self.settings.groq_whisper_url,
            data=body,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "ULTRON-Termux/2.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                return str(data.get("text", "")).strip()
        except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError):
            return ""

    def strip_wake_word(self, text: str) -> Optional[str]:
        """Return command text if wake word is present, otherwise None."""
        raw = (text or "").strip()
        wake = self.settings.wake_word
        if not wake:
            return raw
        low = raw.lower()
        for prefix in (f"hey {wake}", f"ok {wake}", f"hi {wake}", f"hello {wake}", wake):
            idx = low.find(prefix)
            if idx != -1:
                after = raw[idx + len(prefix) :].lstrip(" ,.:;!-")
                return after
        return None
