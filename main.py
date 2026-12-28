#!/usr/bin/env python3
"""
ULTRON v2 — Voice-Controlled Android/Termux Assistant.

Modes:
    python main.py              # Interactive menu (Voice / Push-to-Talk / Text)
    python main.py --voice      # Continuous voice loop (wake word optional)
    python main.py --ptt        # Push-to-talk (Enter dabao, phir bolo)
    python main.py --text       # Fast text command mode
    python main.py --whisper    # Use Groq Whisper instead of termux-speech-to-text
    python main.py --check      # Diagnostics only
"""

from __future__ import annotations

import argparse
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional

from config import Settings, detect_termux_tools, is_termux
from core.brain import UltronBrain
from core.memory import MemoryStore
from modules import android, research
from voice.speaker import Speaker
from voice.speech import SpeechListener

YES_WORDS = frozenset({"yes", "haan", "han", "ha", "ji", "confirm", "ok", "okay", "kar do", "kardo", "y"})
NO_WORDS = frozenset({"no", "nahi", "nai", "na", "cancel", "stop", "mat", "n"})


class UltronApp:
    def __init__(self, *, use_whisper: bool = False) -> None:
        self.settings = Settings()
        self.memory = MemoryStore(self.settings.db_path)
        self.brain = UltronBrain(self.settings, self.memory)
        self.speaker = Speaker(self.settings)
        self.listener = SpeechListener(self.settings)
        self.use_whisper = use_whisper
        self._stop_event = threading.Event()
        self._reminder_thread: Optional[threading.Thread] = None

    def start_reminder_watcher(self) -> None:
        if self._reminder_thread and self._reminder_thread.is_alive():
            return
        self._stop_event.clear()
        self._reminder_thread = threading.Thread(target=self._watch_reminders, daemon=True)
        self._reminder_thread.start()

    def _watch_reminders(self) -> None:
        while not self._stop_event.is_set():
            try:
                due = self.memory.pop_due_reminders()
                for item in due:
                    msg = f"Reminder: {item['text']}"
                    android.send_notification("ULTRON Reminder", str(item["text"]))
                    android.vibrate(400)
                    self.speaker.speak(msg, wait=False)
            except Exception:
                pass
            self._stop_event.wait(2.0)

    def stop(self) -> None:
        self._stop_event.set()
        self.speaker.stop()

    def print_diagnostics(self) -> None:
        tools = detect_termux_tools()
        ok_count = sum(1 for v in tools.values() if v)
        key_ok = bool(self.settings.refresh_key())
        print("\n=== ULTRON v2 Diagnostics ===")
        print(f"Termux detected : {'YES' if is_termux() else 'NO (PC/Desktop fallback mode)'}")
        print(f"GROQ_API_KEY    : {self.settings.key_hint()}")
        print(f"Model chain     : {' -> '.join(self.settings.model_chain())}")
        print(f"Termux:API      : {ok_count}/{len(tools)} tools ready")
        print(f"Voice STT       : {'termux-speech-to-text' if self.listener.available else 'MISSING'}")
        print(f"Whisper STT     : {'READY' if self.listener.whisper_available else 'OFF/MISSING'}")
        print(f"Voice TTS       : {'termux-tts-speak' if self.speaker.available else 'Print-only fallback'}")
        print(f"Wake word       : '{self.settings.wake_word}'")
        print(f"Memory DB       : {self.settings.db_path}")
        print("=============================\n")

    def _confirm(self, prompt_text: str, *, via_voice: bool) -> bool:
        self.speaker.speak(f"{prompt_text} Confirm karein? (haan/nahi)")
        if via_voice and (self.listener.available or self.listener.whisper_available):
            ans = self.listener.listen(use_whisper=self.use_whisper)
            print(f"YOU (voice) > {ans}")
        else:
            try:
                ans = input("Confirm (haan/nahi) > ").strip()
            except (EOFError, KeyboardInterrupt):
                return False
        low = ans.lower().strip()
        if any(w == low or low.startswith(w + " ") for w in YES_WORDS):
            return True
        if any(w == low or low.startswith(w + " ") for w in NO_WORDS):
            return False
        return False

    def execute_decision(self, decision: Dict[str, Any], *, via_voice: bool = False) -> str:
        action = decision.get("action", "chat")
        target = str(decision.get("target", "") or "")
        params = decision.get("params") or {}
        reply = str(decision.get("reply", "") or "").strip()

        if decision.get("needs_confirmation") and action in {"call", "sms", "social_upload", "delete", "reset"}:
            detail = target or str(params)
            if not self._confirm(f"Action '{action}' ({detail}) chalane wala hoon.", via_voice=via_voice):
                return "Cancel kar diya, Boss."

        if action == "chat":
            return reply or "Ji Boss, batayein."
        if action == "torch":
            return android.set_torch(params.get("state") or target or "toggle")
        if action == "battery":
            return android.get_battery()
        if action == "vibrate":
            return android.vibrate(params.get("duration_ms", 500))
        if action == "volume":
            return android.control_volume(
                stream=params.get("stream", "music"),
                action=params.get("action", "up"),
                level=params.get("level"),
            )
        if action == "brightness":
            return android.set_brightness(params.get("level", target or "auto"))
        if action == "wifi":
            return android.wifi_control(params.get("state") or target or "status")
        if action == "open_app":
            return android.open_app(params.get("app") or target)
        if action == "open_url":
            return android.open_url(params.get("url") or target)
        if action == "youtube_search":
            return android.youtube_search(params.get("query") or target)
        if action == "web_search":
            return research.quick_search(params.get("query") or target)
        if action == "notify":
            return android.send_notification(
                str(params.get("title", "ULTRON")),
                str(params.get("text") or target),
            )
        if action == "clipboard_get":
            return android.clipboard_get()
        if action == "clipboard_set":
            return android.clipboard_set(params.get("text") or target)
        if action == "call":
            return android.make_call(params.get("number") or target)
        if action == "sms":
            return android.send_sms(str(params.get("number", "")), str(params.get("text") or target))
        if action == "photo":
            return android.take_photo(params.get("camera", 0))
        if action == "timer":
            secs = max(1, int(params.get("seconds", 60)))
            label = str(params.get("label") or target or f"{secs}s timer")
            self.memory.add_reminder(label, time.time() + secs)
            return f"Timer set: '{label}' ({secs} sec baad alert dunga)."
        if action == "note_add":
            note = str(params.get("text") or target).strip()
            if not note:
                return "Note ka text khaali hai."
            nid = self.memory.add_note(note)
            return f"Note #{nid} save kar liya, Boss."
        if action == "note_list":
            notes = self.memory.list_notes(5)
            if not notes:
                return "Abhi koi note save nahi hai."
            return "Notes: " + " | ".join(f"#{n['id']} {n['text']}" for n in notes)
        if action == "time":
            return datetime.now().strftime("Abhi waqt %I:%M %p hai, %d %B %Y (%A).")
        if action == "status":
            return android.device_status()

        return reply or f"Action '{action}' abhi supported nahi hai."

    def handle_command(self, text: str, *, via_voice: bool = False) -> bool:
        clean = (text or "").strip()
        if not clean:
            return True
        if clean.lower() in {"exit", "quit", "bye", "band ho jao", "so jao", "allah hafiz"}:
            self.speaker.speak("Ultron offline. Allah Hafiz, Boss.")
            return False

        decision = self.brain.think(clean)
        result = self.execute_decision(decision, via_voice=via_voice)
        meta = f"[{self.brain.last_model or '?'} | {self.brain.last_latency_ms or 0}ms | action={decision['action']}]"
        print(f"  {meta}")
        self.speaker.speak(result)
        return True

    def run_text(self) -> None:
        self.start_reminder_watcher()
        self.speaker.speak("Text mode online, Boss. 'exit' likh kar band karein.")
        while True:
            try:
                cmd = input("\nBoss > ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not self.handle_command(cmd, via_voice=False):
                break

    def run_ptt(self) -> None:
        self.start_reminder_watcher()
        if not (self.listener.available or self.listener.whisper_available):
            self.speaker.speak("Mic STT available nahi hai. Text mode mein switch kar raha hoon.")
            self.run_text()
            return
        self.speaker.speak("Push-to-talk mode ready. Enter dabao aur bolo.")
        while True:
            try:
                typed = input("\n[Enter = Bolo | 'q' = Exit | ya text likho] > ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if typed.lower() in {"q", "exit", "quit"}:
                self.speaker.speak("Ultron offline.")
                break
            if typed:
                if not self.handle_command(typed, via_voice=False):
                    break
                continue
            print("Listening...")
            spoken = self.listener.listen(use_whisper=self.use_whisper)
            if not spoken:
                hint = self.listener.last_error or "Kuch sunai nahi diya — dobara try karein."
                print(f"({hint})")
                continue
            print(f"Boss (voice) > {spoken}")
            if not self.handle_command(spoken, via_voice=True):
                break

    def run_voice(self, *, require_wake_word: bool = True) -> None:
        self.start_reminder_watcher()
        if not (self.listener.available or self.listener.whisper_available):
            self.speaker.speak("Mic STT tool missing hai (`pkg install termux-api`). Text mode chalao.")
            self.run_text()
            return
        wake = self.settings.wake_word
        if require_wake_word:
            self.speaker.speak(f"Continuous voice mode active. '{wake}' bol kar command dein.")
        else:
            self.speaker.speak("Continuous voice mode active. Seedha command bolein.")

        while True:
            try:
                heard = self.listener.listen(use_whisper=self.use_whisper)
                if not heard:
                    time.sleep(0.3)
                    continue
                print(f"Heard > {heard}")
                if require_wake_word:
                    cmd = self.listener.strip_wake_word(heard)
                    if cmd is None:
                        continue
                    if not cmd:
                        self.speaker.speak("Ji Boss, sun raha hoon.")
                        cmd = self.listener.listen(use_whisper=self.use_whisper)
                        if not cmd:
                            continue
                else:
                    cmd = heard
                print(f"Boss (voice) > {cmd}")
                if not self.handle_command(cmd, via_voice=True):
                    break
            except KeyboardInterrupt:
                print()
                self.speaker.speak("Voice mode band kar diya, Boss.")
                break


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="ULTRON v2 — Voice-Controlled Termux Assistant")
    p.add_argument("--voice", action="store_true", help="Continuous voice loop (wake word)")
    p.add_argument("--direct-voice", action="store_true", help="Continuous voice loop without wake word")
    p.add_argument("--ptt", action="store_true", help="Push-to-talk mode")
    p.add_argument("--text", action="store_true", help="Text command mode")
    p.add_argument("--whisper", action="store_true", help="Use Groq Whisper for voice transcription")
    p.add_argument("--check", action="store_true", help="Print diagnostics and exit")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    app = UltronApp(use_whisper=args.whisper)
    try:
        app.print_diagnostics()
        if args.check:
            return
        if args.voice:
            app.run_voice(require_wake_word=True)
        elif args.direct_voice:
            app.run_voice(require_wake_word=False)
        elif args.ptt:
            app.run_ptt()
        elif args.text:
            app.run_text()
        else:
            print("Mode select karein:")
            print("  1) Push-to-Talk Voice (Recommended)")
            print("  2) Continuous Voice (wake word: 'ultron')")
            print("  3) Text Mode")
            choice = input("Choice (1/2/3) > ").strip()
            if choice == "2":
                app.run_voice(require_wake_word=True)
            elif choice == "3":
                app.run_text()
            else:
                app.run_ptt()
    finally:
        app.stop()


if __name__ == "__main__":
    main()
