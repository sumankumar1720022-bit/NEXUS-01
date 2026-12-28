#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

# NEXUS-01 Termux Setup & Safe Launch Helper
echo "=== NEXUS-01 Termux Setup ==="

if command -v pkg >/dev/null 2>&1; then
  pkg update -y
  pkg install -y python git clang libffi openssl
fi

python3 -m pip install --upgrade pip
# Install core runtime deps (skip optional heavy wheels if Termux build fails)
python3 -m pip install "fastapi>=0.115,<1.0" "uvicorn>=0.30,<1.0" "python-dotenv>=1.0,<2.0" "httpx2>=2.0,<3.0" "websockets>=12.0"

echo ""
echo "Setup complete! Starting NEXUS-01..."
echo "Open in phone browser or NEXUS-01 Android APK: http://127.0.0.1:8000/ui"
echo ""
exec python3 run.py
