#!/bin/bash
# Month-end tool: double-click to start. It opens in your web browser.
# Keep this window open while you use the tool; close it to stop.

cd "$(dirname "$0")" || exit 1

# A double-clicked file does not get the same PATH as a Terminal window, so say where uv may be.
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
# Never borrow another project's Python environment.
unset VIRTUAL_ENV
# Keep the tool's own Python files out of its folder, as the Windows launcher does: the folder
# may be in iCloud Drive (Desktop and Documents often are), and it may be a copy someone works
# on, whose own environment keeps its test tools.
export UV_PROJECT_ENVIRONMENT="$HOME/Library/Application Support/MonthEndTool/venv"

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

# Install (or check) everything, including the built-in text recognition (OCR) for scans
# and photos. Its packages need macOS 14 or later; where they cannot install, start
# without them rather than not at all.
if ! uv sync --frozen --no-dev --extra ocr; then
  echo
  echo "The built-in text recognition for scans and photos could not be installed on this Mac"
  echo "(it needs macOS 14 or later), so the tool will start without it. Typed PDFs and"
  echo "spreadsheets are read as usual. docs/HANDOVER.md says how to read scans and photos too."
  echo
  if ! uv sync --frozen --no-dev; then
    echo
    echo "The tool could not be installed. The lines above say why."
    echo "docs/HANDOVER.md has a section on what to check."
    read -r -p "Press Return to close."
    exit 1
  fi
fi

uv run --frozen --no-sync --no-dev streamlit run app/ui.py
status=$?
if [ $status -ne 0 ]; then
  echo
  echo "The tool stopped with an error (code $status). The lines above say why."
  echo "docs/HANDOVER.md has a section on what to check."
  read -r -p "Press Return to close."
fi
