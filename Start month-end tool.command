#!/bin/bash
# Month-end tool: double-click to start. It opens in your web browser.
# The first start installs the tool for you, which takes a few minutes. After that it starts in
# a few seconds from Month-end tool in Launchpad, and this window is not needed.
#
# What this file does: it finds uv, the installer that comes in Tool files (or one already on
# this Mac), and has it download Python from github.com the first time. Then it hands over to
# monthend/launcher.py, the same on a Mac and on Windows, which copies the tool into this Mac's
# Application Support folder, has uv install the tool's parts from pypi.org, and starts it. It
# runs no installer script from the internet, and asks no questions.

quiet=""
[ "$1" = "--quiet" ] && quiet="--quiet"       # started by the Month-end tool app: no window to talk to

stop() {
  if [ -n "$quiet" ]; then
    echo "$1" >&2
  else
    echo
    echo "$1"
    echo
    read -r -p "Press Return to close this window. " _
  fi
  exit 1
}

here="$(cd "$(dirname "$0")" && pwd)" || stop "The tool's folder cannot be opened. Unzip the Month-end tool zip again and double-click Start month-end tool in the new folder."

# The download keeps everything but this file in "Tool files"; a copy someone works on has it alongside.
if [ -f "$here/Tool files/pyproject.toml" ]; then
  tool="$here/Tool files"
  install="--install"
elif [ -f "$here/pyproject.toml" ]; then
  tool="$here"
  install=""
else
  stop "Some of the tool's files are missing. Unzip the Month-end tool zip again, then double-click Start month-end tool in the new folder."
fi

# The tool's parts are made for macOS 13 and later.
version="$(sw_vers -productVersion 2>/dev/null)"
major="${version%%.*}"
if [ -n "$major" ] && [ "$major" -lt 13 ] 2>/dev/null; then
  stop "The month-end tool needs macOS 13 or later, and this Mac has macOS $version. Update it in System Settings, General, Software Update (or ask IT), then start the tool again."
fi

# A double-clicked file does not get the same PATH as a Terminal window. Never borrow another
# project's Python environment.
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
unset VIRTUAL_ENV
# Use the certificates this Mac already trusts (needed behind a company network filter).
export UV_SYSTEM_CERTS=1
export UV_NATIVE_TLS=1
# The same for this Mac's proxy, if it has one: uv only reads it from the environment.
if [ -z "$HTTPS_PROXY$https_proxy" ]; then
  proxies="$(scutil --proxy 2>/dev/null)"
  if echo "$proxies" | grep -q "HTTPSEnable : 1"; then
    proxy_host="$(echo "$proxies" | awk '/HTTPSProxy :/ {print $3}')"
    proxy_port="$(echo "$proxies" | awk '/HTTPSPort :/ {print $3}')"
    if [ -n "$proxy_host" ]; then
      export HTTPS_PROXY="http://$proxy_host:${proxy_port:-443}"
      export HTTP_PROXY="$HTTPS_PROXY"
      export NO_PROXY="127.0.0.1,localhost${NO_PROXY:+,$NO_PROXY}"
    fi
  fi
fi

# uv installs Python and the tool's parts: the copy that comes with the tool, or one already here.
uv=""
if [ -x "$tool/uv/$(uname -m)/uv" ]; then
  uv="$tool/uv/$(uname -m)/uv"
elif command -v uv >/dev/null 2>&1; then
  uv="$(command -v uv)"
fi
if [ -z "$uv" ]; then
  stop "This copy of the tool does not come with uv, the installer it needs. Use the Month-end tool for Mac zip, which has everything in it, or install uv (https://docs.astral.sh/uv/) and start the tool again."
fi

# Python itself, then the tool's own start, which does the rest.
python_version="$(head -n 1 "$tool/.python-version" | tr -d '[:space:]')"
if ! "$uv" python install --no-bin --quiet "$python_version" >/dev/null 2>&1; then
  stop "The first start needs the internet to download what the tool runs on (about 25 MB). Check that this Mac is connected and start the tool again. On a company network, IT may need to allow github.com, pypi.org and files.pythonhosted.org."
fi
"$uv" run --no-project --no-config --managed-python --python "$python_version" --quiet -- \
  python "$tool/monthend/launcher.py" start --uv "$uv" $install $quiet
status=$?
if [ $status -eq 0 ]; then
  [ -z "$quiet" ] && echo && echo "You can close this window."
  exit 0
fi
if [ $status -eq 3 ]; then
  # The launcher has said what to do.
  [ -z "$quiet" ] && echo && read -r -p "Press Return to close this window. " _
  exit 1
fi
stop "The tool could not start. Send whoever supports the tool the lines above, or the file ~/Library/Application Support/MonthEndTool/logs/start.log."
