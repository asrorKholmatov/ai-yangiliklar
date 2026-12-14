#!/bin/zsh
# Agentni ~/AI-yangiliklar ga o'rnatadi va har 3 soatda avtomatik ishga tushiradi (launchd).
# O'chirish:  ./ornatish.sh ochirish
set -e
LABEL="uz.ai-yangiliklar.agent"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DEST="$HOME/AI-yangiliklar"
PY="$(command -v python3)"

if [[ "$1" == "ochirish" ]]; then
  launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Avtomatik ishga tushirish o'chirildi. Ma'lumotlar $DEST da qoldi."
  exit 0
fi

mkdir -p "$DEST" "$HOME/Library/LaunchAgents"
cp "$(dirname "$0")/agent.py" "$DEST/agent.py"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>$PY</string><string>$DEST/agent.py</string></array>
  <key>StartInterval</key><integer>10800</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$DEST/agent.log</string>
  <key>StandardErrorPath</key><string>$DEST/agent.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "O'rnatildi. Har 3 soatda yangilanadi."
echo "Sahifa:  open $DEST/index.html"
