#!/bin/bash
set -euo pipefail
bash /app/deploy/docker/sync-skills.sh
# shellcheck disable=SC1091
source /app/deploy/docker/seed-runtime.sh
export PRISM_HERMES_SOURCE="${PRISM_HERMES_SOURCE:-/opt/hermes-agent}"
export PRISM_HERMES_PYTHON="${PRISM_HERMES_PYTHON:-/opt/hermes-venv/bin/python}"
export HERMES_WEB_DIST="${HERMES_WEB_DIST:-$PRISM_HERMES_SOURCE/hermes_cli/web_dist}"
port="${PRISM_HERMES_DASHBOARD_PORT:-9119}"
# 非回环地址必须有登录（Hermes 自身不允许无认证的公开面板）。
# 密码只写在持久卷里，不进镜像、不进日志；默认 prism，可在 Prism 设置页（/settings）修改。
# 优先级：HERMES_DASHBOARD_PASSWORD 环境变量 > 持久卷里的密码 > 默认值。
"$PRISM_HERMES_PYTHON" - <<'PY'
import os
from pathlib import Path
import yaml
home = Path(os.environ["HERMES_HOME"])
home.mkdir(parents=True, exist_ok=True)
secret_path = Path(os.environ["PRISM_RUNTIME_DATA_DIR"]) / "secrets" / "hermes_dashboard_password"
secret_path.parent.mkdir(parents=True, exist_ok=True)
password = os.environ.get("HERMES_DASHBOARD_PASSWORD", "").strip()
if not password:
    if secret_path.is_file() and secret_path.read_text(encoding="utf-8").strip():
        password = secret_path.read_text(encoding="utf-8").strip()
    else:
        # 首次启动用固定默认密码，不再随机生成——用户能记住、也能在设置页改
        password = "prism"
        secret_path.write_text(password, encoding="utf-8")
        secret_path.chmod(0o600)
import sys
sys.path.insert(0, os.environ.get("PRISM_HERMES_SOURCE", "/opt/hermes-agent"))
from plugins.dashboard_auth.basic import hash_password
cfg_path = home / "config.yaml"
cfg = {}
if cfg_path.is_file():
    loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    if isinstance(loaded, dict):
        cfg = loaded
dashboard = cfg.setdefault("dashboard", {})
if not isinstance(dashboard, dict):
    dashboard = {}
    cfg["dashboard"] = dashboard
basic = dashboard.setdefault("basic_auth", {})
if not isinstance(basic, dict):
    basic = {}
    dashboard["basic_auth"] = basic
username = str(basic.get("username") or "").strip()
# Migrate the old out-of-box pair, without replacing a customized login.
if username == "prism" and password == "prism":
    username = ""
basic["username"] = os.environ.get("HERMES_DASHBOARD_USERNAME", "").strip() or username or "prism"
basic["password_hash"] = hash_password(password)
gw = cfg.get("gateway")
if not isinstance(gw, dict):
    gw = {}
    cfg["gateway"] = gw
# Keep container gateway permanently alive even when optional chat adapters are off.
gw["unmanaged_idle_exit_seconds"] = 0
cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
cfg_path.chmod(0o600)
PY
unset PYTHONPATH

_hermes_cli() {
  local cli="${PRISM_HERMES_VENV_CLI:-/opt/hermes-venv/bin/hermes}"
  if [[ -x "$cli" ]]; then
    "$cli" "$@"
  else
    PYTHONPATH="$PRISM_HERMES_SOURCE${PYTHONPATH:+:$PYTHONPATH}" "$PRISM_HERMES_PYTHON" -m hermes_cli.main "$@"
  fi
}

_gateway_alive() {
  "$PRISM_HERMES_PYTHON" - "${HERMES_HOME:-/app/runtime-data/hermes-home}/gateway.pid" <<'PY'
import json
import os
import pathlib
import sys

pid_file = pathlib.Path(sys.argv[1])
if not pid_file.is_file():
    raise SystemExit(1)
raw = pid_file.read_text(encoding="utf-8", errors="replace").strip()
pid = None
if raw.startswith("{"):
    try:
        pid = int(json.loads(raw).get("pid") or 0)
    except Exception:
        pid = None
elif raw.isdigit():
    pid = int(raw)
if not pid or pid <= 1:
    raise SystemExit(1)
try:
    os.kill(pid, 0)
except OSError:
    raise SystemExit(1)
cmdline_path = pathlib.Path(f"/proc/{pid}/cmdline")
if not cmdline_path.is_file():
    raise SystemExit(1)
cmd = cmdline_path.read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace")
if "hermes" not in cmd or "gateway" not in cmd:
    raise SystemExit(1)
PY
}

_ensure_gateway() {
  local home_dir="${HERMES_HOME:-/app/runtime-data/hermes-home}"
  mkdir -p "$home_dir/logs"
  if _hermes_cli gateway ensure --help >/dev/null 2>&1; then
    _hermes_cli gateway ensure --json --timeout 30 >/dev/null 2>&1 || true
  fi
  if ! _gateway_alive; then
    if [[ -x "${PRISM_HERMES_VENV_CLI:-/opt/hermes-venv/bin/hermes}" ]]; then
      nohup "${PRISM_HERMES_VENV_CLI:-/opt/hermes-venv/bin/hermes}" gateway run --quiet >>"$home_dir/logs/gateway-stdio.log" 2>&1 </dev/null &
    else
      nohup env PYTHONPATH="$PRISM_HERMES_SOURCE${PYTHONPATH:+:$PYTHONPATH}" "$PRISM_HERMES_PYTHON" -m hermes_cli.main gateway run --quiet >>"$home_dir/logs/gateway-stdio.log" 2>&1 </dev/null &
    fi
  fi
}

AUTO_GW="${PRISM_HERMES_AUTO_GATEWAY:-1}"
GW_INTERVAL="${PRISM_HERMES_GATEWAY_CHECK_INTERVAL:-15}"
WATCHDOG_PID=""
DASH_PID=""

cleanup() {
  trap - TERM INT EXIT
  if [[ -n "$WATCHDOG_PID" ]]; then
    kill "$WATCHDOG_PID" 2>/dev/null || true
  fi
  if [[ -n "$DASH_PID" ]]; then
    kill -TERM "$DASH_PID" 2>/dev/null || true
    wait "$DASH_PID" 2>/dev/null || true
  fi
}
trap cleanup TERM INT EXIT

if [[ "$AUTO_GW" == "1" ]]; then
  (
    sleep 3
    if ! _gateway_alive; then
      _ensure_gateway || true
    fi
    while true; do
      sleep "$GW_INTERVAL"
      if ! _gateway_alive; then
        sleep 3
        if ! _gateway_alive; then
          _ensure_gateway || true
        fi
      fi
    done
  ) &
  WATCHDOG_PID="$!"
fi

"$PRISM_HERMES_PYTHON" - dashboard --host 0.0.0.0 --port "$port" --no-open --skip-build --isolated <<'PY' &
import html
import os
import runpy
import sys
from pathlib import Path

import yaml

sys.path.insert(0, os.environ["PRISM_HERMES_SOURCE"])
from hermes_cli.dashboard_auth import login_page

config = yaml.safe_load((Path(os.environ["HERMES_HOME"]) / "config.yaml").read_text(encoding="utf-8"))
username = html.escape(config["dashboard"]["basic_auth"]["username"], quote=True)
render_password_form = login_page._render_password_form

def render_with_username(provider, *args, **kwargs):
    form = render_password_form(provider, *args, **kwargs)
    if provider.name == "basic":
        return form.replace('name="username" autocomplete="username"', f'name="username" value="{username}" autocomplete="username"', 1)
    return form

login_page._render_password_form = render_with_username
runpy.run_module("hermes_cli.main", run_name="__main__")
PY
DASH_PID="$!"
wait "$DASH_PID"
rc=$?
exit "$rc"
