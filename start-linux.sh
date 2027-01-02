#!/usr/bin/env bash
# Starts photoharness. The first run sets it up in this folder, which takes a minute or two.
#   ./start-linux.sh          open it in your browser
#   ./start-linux.sh --menu   also add it to your apps menu
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
here=$PWD
if [ ! -x .venv/bin/ph ]; then
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || { echo "photoharness needs Python 3.11 or newer."; exit 1; }
  python3 -c 'import ensurepip' 2>/dev/null || { echo "Python's venv part is missing. On Ubuntu or Debian: sudo apt install python3-venv"; exit 1; }
  echo "Setting up photoharness..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --quiet -e ".[raw]" || .venv/bin/python -m pip install --quiet -e .
fi
if [ "${1:-}" = --menu ]; then
  data=${XDG_DATA_HOME:-$HOME/.local/share}
  mkdir -p "$data/applications" "$data/icons/hicolor/256x256/apps"
  .venv/bin/python -c 'import sys; from PIL import Image; i = Image.open(sys.argv[1]); i.size = max(i.info["sizes"]); i.convert("RGBA").resize((256, 256)).save(sys.argv[2])' \
    packaging/photoharness.ico "$data/icons/hicolor/256x256/apps/photoharness.png"
  cat > "$data/applications/photoharness.desktop" <<D
[Desktop Entry]
Type=Application
Name=photoharness
Comment=Gather, de-duplicate and sort your photos
Exec="$here/start-linux.sh"
Icon=photoharness
Terminal=true
Categories=Graphics;Photography;
D
  echo "Added to your apps menu. To remove it, delete $data/applications/photoharness.desktop"
  exit 0
fi
exec .venv/bin/ph web "$@"
