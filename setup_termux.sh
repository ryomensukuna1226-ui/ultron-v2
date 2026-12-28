#!/data/data/com.termux/files/usr/bin/bash
set -e

echo "=== ULTRON v2 Termux Setup ==="
pkg update -y
pkg install -y python termux-api

if [ ! -f .env ] && [ -f .env.example ]; then
  cp .env.example .env
  echo ".env bana di gayi hai — apni GROQ_API_KEY .env mein add karein!"
fi

echo ""
echo "Important: Play Store/F-Droid se 'Termux:API' companion app bhi install hona chahiye"
echo "aur Android Settings -> Apps -> Termux:API -> Permissions (Microphone, Camera, Phone, SMS) allow karein."
echo ""
python3 main.py --check
