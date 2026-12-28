"""Text-to-Speech output using Termux:API (`termux-tts-speak`) with safe print fallback."""

from __future__ import annotations

import shutil
import subprocess
from typing import Optional

from config import Settings


class Speaker:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or Settings()
        self._has_tts = shutil.which("termux-tts-speak") is not None

    @property
    def available(self) -> bool:
        return self._has_tts

    def speak(self, text: str, *, wait: bool = True) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        print(f"ULTRON > {clean}")
        if not (self.settings.tts_enabled and self._has_tts):
            return

        cmd = ["termux-tts-speak", "-r", self.settings.tts_rate]
        if self.settings.tts_language:
            cmd.extend(["-l", self.settings.tts_language])
        cmd.append(clean)

        try:
            if wait:
                subprocess.run(cmd, check=False, timeout=25, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (subprocess.SubprocessError, OSError):
            pass

    def stop(self) -> None:
        if shutil.which("termux-tts-stop") is not None:
            try:
                subprocess.run(["termux-tts-stop"], check=False, timeout=5)
            except (subprocess.SubprocessError, OSError):
                pass
