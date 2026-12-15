#!/bin/bash
# 把镜像里的项目浏览器种进持久卷，并准备数据目录。由各服务脚本 source。
set -euo pipefail

export PRISM_APP_ROOT="${PRISM_APP_ROOT:-/app}"
export PRISM_RUNTIME_DATA_DIR="${PRISM_RUNTIME_DATA_DIR:-/app/runtime-data}"
export PRISM_DATA_DIR="${PRISM_DATA_DIR:-$PRISM_RUNTIME_DATA_DIR/data}"
export PRISM_ENV="${PRISM_ENV:-production}"
export PLAYWRIGHT_HEADLESS="${PLAYWRIGHT_HEADLESS:-true}"
export PLAYWRIGHT_AUTO_INSTALL="${PLAYWRIGHT_AUTO_INSTALL:-0}"
export PRISM_CHROMIUM_SANDBOX="${PRISM_CHROMIUM_SANDBOX:-auto}"

SEED="${PRISM_BROWSER_SEED:-/opt/prism/seed-runtime/components/browsers}"
DEST="$PRISM_RUNTIME_DATA_DIR/components/browsers"

# 爬虫 config.yaml 含 cookie，被 gitignore。镜像里只放 example，启动时缺文件就复制一份空模板。
if [ -d /app/prism_backend/douyin_tiktok_api/crawlers ]; then
  while IFS= read -r example; do
    target="${example%.example.yaml}.yaml"
    if [ ! -f "$target" ]; then
      cp "$example" "$target"
    fi
  done < <(find /app/prism_backend/douyin_tiktok_api/crawlers -name 'config.example.yaml' -print)
fi

mkdir -p \
  "$PRISM_DATA_DIR/cookiesFile" \
  "$PRISM_DATA_DIR/browser_profiles" \
  "$PRISM_DATA_DIR/fingerprints" \
  "$PRISM_DATA_DIR/videoFile" \
  "$PRISM_DATA_DIR/uploads" \
  "$PRISM_DATA_DIR/logs" \
  "$PRISM_RUNTIME_DATA_DIR/logs" \
  "$PRISM_RUNTIME_DATA_DIR/tmp" \
  "$PRISM_RUNTIME_DATA_DIR/hermes-home/gateway-locks" \
  "$PRISM_RUNTIME_DATA_DIR/feishu" \
  "$PRISM_RUNTIME_DATA_DIR/secrets"

if ! find "$DEST/patchright/versions/current" -type f -name firefox -print -quit 2>/dev/null | grep -q .; then
  mkdir -p "$DEST"
  cp -a "$SEED/." "$DEST/"
fi
chmod -R a+rX "$DEST" || true

export PLAYWRIGHT_BROWSERS_PATH="$DEST/patchright/versions/current"
export PRISM_HERMES_HOME="${PRISM_HERMES_HOME:-$PRISM_RUNTIME_DATA_DIR/hermes-home}"
export HERMES_HOME="${HERMES_HOME:-$PRISM_HERMES_HOME}"
export HERMES_INSTALL_ROOT="${HERMES_INSTALL_ROOT:-$HERMES_HOME}"
export HERMES_GATEWAY_LOCK_DIR="${HERMES_GATEWAY_LOCK_DIR:-$HERMES_HOME/gateway-locks}"
mkdir -p "$HERMES_GATEWAY_LOCK_DIR"

python - <<'PY'
import json, os
from pathlib import Path
dest = Path(os.environ["PRISM_RUNTIME_DATA_DIR"]) / "components" / "browsers"
provider = dest / "fingerprint-chromium"
current = json.loads((provider / "current.json").read_text(encoding="utf-8"))
version_dir = provider / "versions" / current["version"]
manifest = json.loads((version_dir / "manifest.json").read_text(encoding="utf-8"))
executable = (version_dir / manifest["executableRelativePath"]).resolve()
if not executable.is_file():
    raise SystemExit(f"project chromium missing: {executable}")
active_path = dest / "active.json"
rewrite = True
if active_path.is_file():
    try:
        recorded = Path(json.loads(active_path.read_text(encoding="utf-8")).get("executablePath", ""))
        rewrite = not recorded.is_file()
    except (OSError, ValueError):
        rewrite = True
if rewrite:
    active_path.write_text(json.dumps({
        "provider": "fingerprint-chromium",
        "name": "Fingerprint Chromium",
        "kind": "chromium",
        "version": current["version"],
        "executablePath": str(executable),
    }, indent=2), encoding="utf-8")
prefs = Path(os.environ["PRISM_RUNTIME_DATA_DIR"]) / "platform-browser-preferences.json"
if not prefs.exists():
    prefs.write_text(json.dumps({
        "douyin": "firefox",
        "kuaishou": "firefox",
        "xiaohongshu": "firefox",
        "channels": "firefox",
        "bilibili": "firefox",
        "tiktok": "firefox",
        "youtube": "firefox",
        "creator_center": "firefox",
    }, indent=2), encoding="utf-8")
runtime = Path(os.environ["PRISM_RUNTIME_DATA_DIR"]) / "runtime.json"
if not runtime.exists():
    runtime.write_text(json.dumps({
        "backend_host": os.environ.get("PRISM_BACKEND_HOST", "0.0.0.0"),
        "backend_port": int(os.environ.get("PRISM_BACKEND_PORT", "7000")),
        "backend_url": os.environ.get("PRISM_BACKEND_URL", "http://127.0.0.1:7000"),
        "source": "PRISM_BACKEND_PORT",
    }, indent=2) + "\n", encoding="utf-8")
print(executable)
PY

if [ -z "${LOCAL_CHROME_PATH:-}" ]; then
  LOCAL_CHROME_PATH="$(python -c 'import json,os; from pathlib import Path; p=Path(os.environ["PRISM_RUNTIME_DATA_DIR"])/"components"/"browsers"/"active.json"; print(json.loads(p.read_text(encoding="utf-8"))["executablePath"])')"
  export LOCAL_CHROME_PATH
fi

if [ -z "${SECRET_KEY:-}" ]; then
  umask 077
  key_file="$PRISM_RUNTIME_DATA_DIR/secrets/secret_key"
  if [ ! -s "$key_file" ]; then
    python -c 'import os,pathlib,secrets; p=pathlib.Path(os.environ["PRISM_RUNTIME_DATA_DIR"])/"secrets"/"secret_key"; p.write_text(secrets.token_urlsafe(48), encoding="utf-8")'
  fi
  SECRET_KEY="$(cat "$key_file")"
  export SECRET_KEY
fi
