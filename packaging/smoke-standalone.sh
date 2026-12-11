#!/usr/bin/env bash
# Smoke-test the installed browser application with Chromium.
# Usage (from repo root): packaging/smoke-standalone.sh
# Needs AB_VERSION in the environment (same stamp as Build Executable).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

export AB_VERSION="${AB_VERSION:-$(<"$ROOT/VERSION.txt")-stand-alone}"
INSTALLER_VERSION="${AB_VERSION%-stand-alone}"
mkdir -p "${ROOT}/dist"

resolve_binary() {
  case "$(uname -s)" in
    Linux*)
      local appimage="dist/installers/ActivityHub-${INSTALLER_VERSION}-linux-x86_64.AppImage"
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
      local setup="dist/installers/ActivityHub-${INSTALLER_VERSION}-windows-x64-setup.exe"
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
      # An editable freeze can carry egg-info. Reject duplicate metadata either way.
      local infos
      infos="$(find "$dest/_internal" -maxdepth 1 -type d \( -name 'activity_hub-*.dist-info' -o -name 'activity_hub.egg-info' -o -name 'activity_hub-*.egg-info' \) -print)"
      if [[ -z "$infos" || "$infos" == *$'\n'* ]]; then
        echo "FAIL: expected one Activity Hub metadata directory under _internal:" >&2
        printf '%s\n' "$infos" >&2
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
