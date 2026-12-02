#!/bin/zsh
set -eu
cd "${0:A:h}"
page="$HOME/Downloads/台股多空訊號研究.html"
if [[ -f "$page" ]]; then
  open "$page"
fi
exec python3 lab.py --follow --output "$page"
