# ULTRON v2 — Voice-Controlled Termux Assistant

Zero external `pip` dependencies (pure Python standard library). Works offline for instant phone commands and uses Groq (`qwen/qwen3.8-27b` + automatic fallback models) for smart Roman Urdu/English conversations.

## Quick Setup (Termux)
1. Install **Termux:API** companion app (same source as Termux — F-Droid recommended).
2. Inside `ultron_v2/`:
   ```bash
   chmod +x setup_termux.sh && ./setup_termux.sh
   ```
3. Add your Groq API key in `.env`:
   ```bash
   nano .env
   ```
4. Run ULTRON:
   ```bash
   python3 main.py          # Mode menu
   python3 main.py --ptt    # Push-to-Talk Voice (Recommended)
   python3 main.py --voice  # Continuous Voice (wake word: "ultron")
   python3 main.py --text   # Text mode
   ```

## Example Voice Commands (Roman Urdu / English)
- "Torch on karo" / "Flashlight band karo"
- "Battery kitni hai?"
- "Volume barhao" / "Volume 60% par set karo" / "Mute karo"
- "Brightness kam karo" / "Auto brightness on karo"
- "WhatsApp kholo" / "YouTube par lo-fi music search karo"
- "5 minute ka timer lagao chai ke liye"
- "Note save karo kal assignment submit karni hai"
- "Photo le lo" / "Selfie kheench do"
- "Wi-Fi status batao"
- "Time kya hua hai?"
- "Clipboard mein kya hai?"
