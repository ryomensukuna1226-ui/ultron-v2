"""Safe, structured Android/Termux device controller (zero shell=True calls)."""

from __future__ import annotations

import json
import shutil
import subprocess
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import DATA_DIR, detect_termux_tools

# Common Android app launch URIs / intents usable with `am start` or `termux-open-url`
APP_INTENTS: Dict[str, Dict[str, str]] = {
    "youtube": {"pkg": "com.google.android.youtube", "url": "https://www.youtube.com"},
    "whatsapp": {"pkg": "com.whatsapp", "url": "https://wa.me/"},
    "chrome": {"pkg": "com.android.chrome", "url": "https://www.google.com"},
    "maps": {"pkg": "com.google.android.apps.maps", "url": "https://maps.google.com"},
    "playstore": {"pkg": "com.android.vending", "url": "market://search?q="},
    "instagram": {"pkg": "com.instagram.android", "url": "https://www.instagram.com"},
    "facebook": {"pkg": "com.facebook.katana", "url": "https://www.facebook.com"},
    "telegram": {"pkg": "org.telegram.messenger", "url": "https://t.me/"},
    "spotify": {"pkg": "com.spotify.music", "url": "https://open.spotify.com"},
    "gmail": {"pkg": "com.google.android.gm"},
    "camera": {"action": "android.media.action.IMAGE_CAPTURE"},
    "settings": {"action": "android.settings.SETTINGS"},
    "clock": {"action": "android.intent.action.SHOW_ALARMS"},
    "calendar": {"pkg": "com.google.android.calendar"},
    "calculator": {"pkg": "com.google.android.calculator"},
    "contacts": {"action": "android.intent.action.VIEW", "data": "content://contacts/people/"},
    "gallery": {"action": "android.intent.action.VIEW", "data": "content://media/internal/images/media"},
    "files": {"pkg": "com.google.android.apps.nbu.files"},
}

TORCH_STATE_FILE = DATA_DIR / "torch_state.txt"


def _run(cmd: List[str], timeout: int = 12) -> Tuple[bool, str]:
    if not cmd or shutil.which(cmd[0]) is None:
        return False, f"'{cmd[0]}' install nahi hai. Termux mein `pkg install termux-api` chalao."
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        if proc.returncode == 0:
            return True, out
        return False, err or out or f"Command exit code {proc.returncode}"
    except subprocess.TimeoutExpired:
        return False, f"Command timeout ho gayi ({cmd[0]})."
    except (subprocess.SubprocessError, OSError) as exc:
        return False, str(exc)


def _read_torch_state() -> bool:
    try:
        return TORCH_STATE_FILE.read_text(encoding="utf-8").strip() == "on"
    except OSError:
        return False


def _save_torch_state(is_on: bool) -> None:
    try:
        TORCH_STATE_FILE.write_text("on" if is_on else "off", encoding="utf-8")
    except OSError:
        pass


def set_torch(state: str = "toggle") -> str:
    s = (state or "toggle").strip().lower()
    if s == "toggle":
        target = "off" if _read_torch_state() else "on"
    elif s in {"on", "off"}:
        target = s
    else:
        return f"Invalid torch state: {state}"

    ok, msg = _run(["termux-torch", target])
    if ok:
        _save_torch_state(target == "on")
        return f"Torch {target} kar di, Boss."
    return f"Torch control failed: {msg}"


def get_battery() -> str:
    ok, raw = _run(["termux-battery-status"])
    if not ok:
        return f"Battery check failed: {raw}"
    try:
        info = json.loads(raw)
        pct = info.get("percentage", "?")
        status = str(info.get("status", "UNKNOWN")).lower()
        temp = info.get("temperature", "?")
        plugged = str(info.get("plugged", "UNPLUGGED")).lower()
        return f"Battery {pct}% hai ({status}, {plugged}), temperature {temp}°C."
    except json.JSONDecodeError:
        return f"Battery status: {raw}"


def vibrate(duration_ms: int = 500) -> str:
    ms = max(50, min(int(duration_ms), 5000))
    ok, msg = _run(["termux-vibrate", "-d", str(ms)])
    return f"Phone {ms}ms vibrate kiya." if ok else f"Vibrate failed: {msg}"


def control_volume(stream: str = "music", action: str = "up", level: Optional[int] = None) -> str:
    stream = stream if stream in {"music", "ring", "alarm", "notification", "call", "system"} else "music"
    ok, raw = _run(["termux-volume"])
    current, max_vol = 5, 15
    if ok and raw:
        try:
            for item in json.loads(raw):
                if item.get("stream") == stream:
                    current = int(item.get("volume", current))
                    max_vol = int(item.get("max_volume", max_vol))
                    break
        except (json.JSONDecodeError, ValueError, TypeError):
            pass

    act = (action or "up").lower()
    if act == "mute":
        new_vol = 0
    elif act == "set" and level is not None:
        raw_lvl = int(level)
        if raw_lvl > max_vol and raw_lvl <= 100:
            new_vol = round(raw_lvl * max_vol / 100)
        else:
            new_vol = raw_lvl
    elif act == "up":
        new_vol = current + max(1, round(max_vol * 0.2))
    elif act == "down":
        new_vol = current - max(1, round(max_vol * 0.2))
    else:
        return f"{stream.title()} volume abhi {current}/{max_vol} hai."

    new_vol = max(0, min(max_vol, new_vol))
    ok, msg = _run(["termux-volume", stream, str(new_vol)])
    if ok:
        return f"{stream.title()} volume {new_vol}/{max_vol} par set kar diya."
    return f"Volume control failed: {msg}"


def set_brightness(level: Any = "auto") -> str:
    if str(level).lower() == "auto":
        ok, msg = _run(["termux-brightness", "auto"])
        return "Auto brightness enable kar di." if ok else f"Brightness failed: {msg}"
    try:
        val = max(0, min(255, int(level)))
    except (TypeError, ValueError):
        return f"Invalid brightness level: {level}"
    ok, msg = _run(["termux-brightness", str(val)])
    return f"Brightness {val}/255 par set kar di." if ok else f"Brightness failed: {msg}"


def wifi_control(state: str = "status") -> str:
    s = (state or "status").lower()
    if s in {"on", "off"}:
        flag = "true" if s == "on" else "false"
        ok, msg = _run(["termux-wifi-enable", flag])
        if ok:
            return f"Wi-Fi {s} kar diya, Boss."
        return (
            f"Android 10+ par direct Wi-Fi {s} restricted hota hai ({msg}). "
            "Quick Settings ya Wi-Fi settings se change karna hoga."
        )

    ok, raw = _run(["termux-wifi-connectioninfo"])
    if not ok:
        return f"Wi-Fi status check failed: {raw}"
    try:
        info = json.loads(raw)
        ssid = info.get("ssid", "Unknown")
        speed = info.get("link_speed_mbps", "?")
        ip = info.get("ip", "?")
        return f"Wi-Fi connected: {ssid} ({speed} Mbps, IP {ip})."
    except json.JSONDecodeError:
        return f"Wi-Fi info: {raw}"


def open_url(url: str) -> str:
    clean = (url or "").strip()
    if not clean:
        return "URL khaali hai, Boss."
    if not clean.startswith(("http://", "https://", "market://")):
        clean = "https://" + clean
    ok, msg = _run(["termux-open-url", clean])
    return f"Open kar diya: {clean}" if ok else f"URL open failed: {msg}"


def open_app(app_name: str) -> str:
    key = (app_name or "").strip().lower().replace(" ", "")
    spec = APP_INTENTS.get(key)
    if not spec:
        return f"'{app_name}' ka app mapping nahi mila, Boss. URL ya exact package name add kar sakte hain."

    if "action" in spec and shutil.which("am") is not None:
        cmd = ["am", "start", "-a", spec["action"]]
        if "data" in spec:
            cmd.extend(["-d", spec["data"]])
        ok, msg = _run(cmd)
        if ok:
            return f"{app_name.title()} khol diya, Boss."

    if "pkg" in spec and shutil.which("monkey") is not None:
        ok, msg = _run(["monkey", "-p", spec["pkg"], "-c", "android.intent.category.LAUNCHER", "1"])
        if ok:
            return f"{app_name.title()} khol diya, Boss."

    if "url" in spec:
        return open_url(spec["url"])

    return f"{app_name.title()} open nahi ho saka (Termux/Android intent permission check karein)."


def youtube_search(query: str) -> str:
    q = (query or "").strip()
    if not q:
        return open_app("youtube")
    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
    return open_url(url)


def send_notification(title: str, text: str) -> str:
    ok, msg = _run(["termux-notification", "--title", title or "ULTRON", "--content", text or ""])
    return "Notification bhej diya." if ok else f"Notification failed: {msg}"


def clipboard_get() -> str:
    ok, out = _run(["termux-clipboard-get"])
    if not ok:
        return f"Clipboard read failed: {out}"
    return f"Clipboard mein hai: {out}" if out else "Clipboard khaali hai."


def clipboard_set(text: str) -> str:
    ok, msg = _run(["termux-clipboard-set", text or ""])
    return "Clipboard mein copy kar diya." if ok else f"Clipboard write failed: {msg}"


def make_call(number: str) -> str:
    clean = "".join(ch for ch in (number or "") if ch.isdigit() or ch == "+")
    if not clean:
        return "Valid phone number nahi mila."
    ok, msg = _run(["termux-telephony-call", clean])
    return f"{clean} par call lagayi ja rahi hai." if ok else f"Call failed: {msg}"


def send_sms(number: str, text: str) -> str:
    clean_num = "".join(ch for ch in (number or "") if ch.isdigit() or ch == "+")
    if not clean_num or not (text or "").strip():
        return "SMS ke liye number aur message dono chahiye."
    ok, msg = _run(["termux-sms-send", "-n", clean_num, text.strip()])
    return f"{clean_num} ko SMS bhej diya." if ok else f"SMS failed: {msg}"


def take_photo(camera: int = 0) -> str:
    cam_id = "1" if str(camera) == "1" else "0"
    photos_dir = DATA_DIR / "photos"
    photos_dir.mkdir(parents=True, exist_ok=True)
    target = photos_dir / f"ultron_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
    ok, msg = _run(["termux-camera-photo", "-c", cam_id, str(target)], timeout=20)
    if ok and target.is_file():
        return f"Photo save ho gayi: {target}"
    return f"Camera photo failed: {msg}"


def device_status() -> str:
    tools = detect_termux_tools()
    installed = [k for k, v in tools.items() if v]
    missing = [k for k, v in tools.items() if not v]
    msg = f"Termux:API tools available: {len(installed)}/{len(tools)}."
    if missing:
        msg += f" Missing: {', '.join(missing[:5])}"
        if len(missing) > 5:
            msg += f" (+{len(missing) - 5} aur)"
    return msg
