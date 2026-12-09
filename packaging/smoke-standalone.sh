#!/usr/bin/env bash
# Smoke-test the installed browser application with Chromium.
# Usage (from repo root): packaging/smoke-standalone.sh
# Needs AB_VERSION in the environment (same stamp as Build Executable).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

AB_VERSION="${AB_VERSION:?AB_VERSION must be set (e.g. 3.0.0b…-stand-alone)}"
mkdir -p "${ROOT}/dist"

resolve_binary() {
  case "$(uname -s)" in
    Linux*)
      local appimage="dist/installers/ActivityBrowser-${AB_VERSION}-linux-x86_64.AppImage"
      if [[ ! -f "$appimage" ]]; then
        echo "Missing AppImage: $appimage" >&2
        exit 1
      fi
      chmod +x "$appimage"
      printf '%s' "$appimage"
      ;;
    Darwin*)
      local bin="dist/Activity Hub.app/Contents/MacOS/activity-browser"
      if [[ ! -x "$bin" ]]; then
        echo "Missing macOS app binary: $bin" >&2
        exit 1
      fi
      printf '%s' "$bin"
      ;;
    MINGW*|MSYS*|CYGWIN*)
      local setup="dist/installers/ActivityBrowser-${AB_VERSION}-windows-x64-setup.exe"
      local dest="${ROOT}/dist/smoke-install"
      if [[ ! -f "$setup" ]]; then
        echo "Missing Windows installer: $setup" >&2
        exit 1
      fi
      rm -rf "$dest"
      mkdir -p "$dest"
      # Inno: silent install into the workspace (PrivilegesRequired=lowest).
      "$setup" //VERYSILENT //NORESTART //SUPPRESSMSGBOXES //DIR="$(cygpath -w "$dest" 2>/dev/null || echo "$dest")"
      local bin="${dest}/activity-browser.exe"
      if [[ ! -f "$bin" ]]; then
        echo "Installer finished but missing: $bin" >&2
        exit 1
      fi
      # Guard against upgrade leftovers: only one activity_hub dist-info.
      local infos
      infos="$(find "$dest/_internal" -maxdepth 1 -type d -name 'activity_hub-*.dist-info' 2>/dev/null | wc -l | tr -d ' ')"
      if [[ "${infos}" != "1" ]]; then
        echo "FAIL: expected exactly one activity_hub-*.dist-info under _internal, found ${infos}:" >&2
        find "$dest/_internal" -maxdepth 1 -type d -name 'activity_hub-*.dist-info' -print >&2 || true
        exit 1
      fi
      printf '%s' "$bin"
      ;;
    *)
      echo "Unsupported OS for smoke-standalone: $(uname -s)" >&2
      exit 1
      ;;
  esac
}

BIN="$(resolve_binary)"
# Avoid FUSE on GitHub-hosted runners. Export outside resolve_binary so the
# subprocesses keep it after the command substitution has finished.
if [[ "$(uname -s)" == Linux* ]]; then
  export APPIMAGE_EXTRACT_AND_RUN=1
fi
smoke_args=()
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) smoke_args+=(--windows-shortcut) ;;
esac
smoke_python="${ACTIVITY_HUB_SMOKE_PYTHON:-python}"
"$smoke_python" -u packaging/smoke-web.py "$BIN" "${smoke_args[@]}" 2>&1 | tee "${ROOT}/dist/smoke-web.log"
