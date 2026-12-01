#!/bin/bash
# Month-end tool: double-click to start. It opens in your web browser.
# Keep this window open while you use the tool; close it to stop.

cd "$(dirname "$0")" || exit 1

# A double-clicked file does not get the same PATH as a Terminal window, so say where uv may be.
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
# Never borrow another project's Python environment.
unset VIRTUAL_ENV

if ! command -v uv >/dev/null 2>&1; then
  echo "This tool needs \"uv\", a free installer from Astral (astral.sh), to set itself up."
  read -r -p "Install it now? [y/N] " answer
  case "$answer" in
    y|Y|yes|Yes)
      curl -LsSf https://astral.sh/uv/install.sh | sh || { echo "The install did not finish. See docs/HANDOVER.md."; read -r -p "Press Return to close."; exit 1; }
      export PATH="$HOME/.local/bin:$PATH"
      ;;
    *)
      echo "Not installed. docs/HANDOVER.md explains how to install it by hand."
      read -r -p "Press Return to close."
      exit 1
      ;;
  esac
fi

echo
echo "Starting the month-end tool."
echo "The first start downloads what it needs (about 250 MB) and can take a few minutes."
echo "After that it starts in a few seconds. Your browser will open by itself."
echo

uv run --frozen --no-dev --extra ocr streamlit run app/ui.py
status=$?
if [ $status -ne 0 ]; then
  echo
  echo "The tool stopped with an error (code $status). The lines above say why."
  echo "docs/HANDOVER.md has a section on what to check."
  read -r -p "Press Return to close."
fi
