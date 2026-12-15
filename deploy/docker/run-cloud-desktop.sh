#!/bin/bash
# Prism 虚拟电脑桌面 —— 移植自 ProkBot 的 box desktop（不要自己另起一套）。
#
# 这脚本就是 ProkBot 桌面那套的等价物，组件逐项对齐：
#   Xvfb → xfwm4（窗口管理器）→ picom（合成器）→ plank（停靠栏）→
#   x11vnc → websockify(noVNC)
#
# 已经踩过并在这里固化的坑（改回去就会复现）：
#   * xfwm4 自带合成在 Xvfb 下不广播 _NET_WM_CM_S0，Plank 会渲染成不透明色块，
#     所以 --compositor=off，合成交给 picom。
#   * picom 必须 --backend xrender（Xvfb 无 GPU，glx/egl 直接 abort）；
#     --no-use-damage 是全屏重绘的关键——残留的 damage 记录就是"画面断层/
#     壁纸盖住浏览器"那类残影的根源。
#   * x11vnc 用 -noxdamage 同理：XDamage 漏掉合成重绘会让 noVNC 画面卡住。
#   * 壁纸要在 x11vnc 之前铺好，否则首帧黑色会被客户端缓存住。
#   * Docker 重启会留下上一代 Xvfb（锁文件删了但抽象套接字还活着），
#     必须按套接字/进程表把旧 Xvfb 收掉再起，不能只 rm 锁文件。
#   * 桌面必须常驻：xfwm4 / picom / plank / x11vnc / websockify 任何一个挂掉
#     都要就地拉起，不能让整个容器退出（否则账号会话和窗口全丢）。
set -euo pipefail

export DISPLAY=:99
# XAUTHORITY 由 compose 决定：本地私有栈是 /desktop-secrets，云端栈是
# /run/prism-desktop。这里只按调用方给的路径取，不写死，否则换一套编排就起不来。
export XAUTHORITY="${XAUTHORITY:-/desktop-secrets/Xauthority}"
export XDG_RUNTIME_DIR=/tmp/xdg-runtime
mkdir -p "$XDG_RUNTIME_DIR" /tmp/.X11-unix
chmod 700 "$XDG_RUNTIME_DIR" || true

SCREEN_WIDTH=1440
SCREEN_HEIGHT=900
VNC_PORT=5900
NOVNC_PORT=6080
# 空闲桌面没有 RFB 帧，心跳别让中间的 NAT/代理把连接判成空闲掐掉
NOVNC_HEARTBEAT_S=30

if [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ] && command -v dbus-launch >/dev/null 2>&1; then
  eval "$(dbus-launch --sh-syntax)"
fi

# 单实例锁：重复启动第二份桌面会让 plank/x11vnc/Xvfb 各起两套，
# VNC 上出现两层窗口和撕裂的残影。已有一份在跑就直接让位。
if command -v flock >/dev/null 2>&1; then
  exec 9>/tmp/prism-desktop.lock
  if ! flock -n 9; then
    echo "[desktop] another desktop instance already owns :99, exiting" >&2
    exit 0
  fi
fi

pids=()
cleanup() {
  if (( ${#pids[@]} )); then
    for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done
    wait || true
  fi
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

spawn() { "$@" & pids+=("$!"); }

# 常驻：组件退出就地重启（间隔 1s），容器不会跟着退出。
keep_alive() {
  local tag="$1"; shift
  (
    while true; do
      "$@" || true
      echo "[desktop] $tag exited, restarting" >&2
      sleep 1
    done
  ) &
  pids+=("$!")
}

x_display_owner_pids() {
  local n="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -lpxH "src = @/tmp/.X11-unix/X${n}" 2>/dev/null \
      | grep -oE 'pid=[0-9]+' | cut -d= -f2 || true
  fi
  if command -v fuser >/dev/null 2>&1; then
    fuser "/tmp/.X11-unix/X${n}" 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+$' || true
  fi
  for path in $(grep -slz -- 'Xvfb' /proc/[0-9]*/cmdline 2>/dev/null); do
    printf '%s\n' "${path%/cmdline}" | sed 's#^/proc/##'
  done
}

reap_stale_xvfb() {
  local n="$1" pid
  for pid in $(x_display_owner_pids "$n" | sort -un); do
    [ -n "$pid" ] && [ "$pid" != "$$" ] || continue
    grep -qa 'Xvfb' "/proc/$pid/cmdline" 2>/dev/null || continue
    grep -qa -- ":${n}\b" "/proc/$pid/cmdline" 2>/dev/null || continue
    kill "$pid" 2>/dev/null || true
  done
  rm -f "/tmp/.X${n}-lock" "/tmp/.X11-unix/X${n}"
}

reap_stale_xvfb 99

# Xvfb 是整个桌面的根：它退出就整体退出，交给 compose restart policy 拉起。
Xvfb :99 -screen 0 "${SCREEN_WIDTH}x${SCREEN_HEIGHT}x24" \
  -nolisten tcp -ac +extension GLX +render -noreset -auth "$XAUTHORITY" &
XVFB_PID=$!
pids+=("$XVFB_PID")

for _ in $(seq 1 100); do
  xdpyinfo >/dev/null 2>&1 && break
  sleep 0.2
done
xdpyinfo >/dev/null 2>&1 || { echo "X display did not become ready" >&2; exit 1; }

# 先铺壁纸：x11vnc 暴露首帧之前，否则黑色首帧可能被缓存。
paint_wallpaper() {
  if command -v hsetroot >/dev/null 2>&1; then
    hsetroot -solid "#1e2330" 2>/dev/null && return 0
  fi
  xsetroot -solid "#1e2330" 2>/dev/null || true
}
paint_wallpaper

# 窗口管理器：标题栏 / 关闭 / 最小化 / 拖动
keep_alive xfwm4 xfwm4 --compositor=off
for _ in $(seq 1 50); do
  xprop -root _NET_SUPPORTING_WM_CHECK >/dev/null 2>&1 && break
  sleep 0.2
done

# 合成器：xfwm4 在 Xvfb 下不广播 _NET_WM_CM_S0，Plank 会渲染成实色块，
# 所以关掉 xfwm4 的合成、改由 picom 负责。
# 参数与 ProkBot 完全一致：--config /dev/null（不读用户配置，避免被环境带偏）、
# --backend xrender（Xvfb 无 GPU）、--no-use-damage（全屏重绘，解决画面断层/残影）。
# picom v9 没有 --no-vsync / --no-frame-pacing，默认就不启用，所以不传。
# 改了 WM 之后要重铺一次壁纸，避免合成器接管时把根窗口留成黑的。
keep_alive picom picom --config /dev/null --backend xrender --no-use-damage
sleep 0.5
paint_wallpaper

# 停靠栏图标：项目内 Chrome 自带 product_logo_*.png，但没有装进系统图标主题，
# 直接写 Icon=google-chrome 会找不到、Plank 画成白块。先把图标装进 hicolor。
# 这是"图标全白"的直接原因（ProkBot 的镜像里是 deb 包自带这些图标）。
RUNTIME="${PRISM_RUNTIME_DATA_DIR:-/app/runtime-data}"
install_chrome_icons() {
  local logo size
  for logo in "$RUNTIME"/components/browsers/google-chrome-linux/versions/*/opt/google/chrome/product_logo_*.png; do
    [ -f "$logo" ] || continue
    size=$(basename "$logo" | sed -n 's/product_logo_\([0-9]*\)\.png/\1/p')
    [ -n "$size" ] || continue
    install -d "/usr/share/icons/hicolor/${size}x${size}/apps" 2>/dev/null || true
    install -m 0644 "$logo" "/usr/share/icons/hicolor/${size}x${size}/apps/google-chrome.png" 2>/dev/null || true
  done
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
  fi
}
install_chrome_icons

mkdir -p "$HOME/.config/plank/dock1/launchers" \
         "$HOME/.local/share/applications" "$HOME/.config"

cat > "$HOME/.local/share/applications/prism-chrome.desktop" <<'EOF'
[Desktop Entry]
Version=1.0
Type=Application
Name=Google Chrome
Exec=/bin/bash /app/deploy/docker/prism-open-browser
Icon=google-chrome
StartupWMClass=prism-chrome
Categories=Network;WebBrowser;
MimeType=x-scheme-handler/http;x-scheme-handler/https;
EOF

cat > "$HOME/.local/share/applications/prism-terminal.desktop" <<'EOF'
[Desktop Entry]
Version=1.0
Type=Application
Name=Terminal
Exec=xfce4-terminal
Icon=utilities-terminal
Categories=System;TerminalEmulator;
EOF

cat > "$HOME/.local/share/applications/prism-files.desktop" <<'EOF'
[Desktop Entry]
Version=1.0
Type=Application
Name=Files
Exec=thunar
Icon=system-file-manager
Categories=System;FileManager;
EOF

printf '[PlankDockItemPreferences]\nLauncher=file://%s\n' \
  "$HOME/.local/share/applications/prism-chrome.desktop" \
  > "$HOME/.config/plank/dock1/launchers/chrome.dockitem"
printf '[PlankDockItemPreferences]\nLauncher=file://%s\n' \
  "$HOME/.local/share/applications/prism-files.desktop" \
  > "$HOME/.config/plank/dock1/launchers/thunar.dockitem"
printf '[PlankDockItemPreferences]\nLauncher=file://%s\n' \
  "$HOME/.local/share/applications/prism-terminal.desktop" \
  > "$HOME/.config/plank/dock1/launchers/terminal.dockitem"

# Plank 从 dconf 读停靠项；必须先写好再首次启动，否则会把这些 dockitem 剪掉。
# 沿用 ProkBot 的三项和 48px 图标；Prism 为最大化后的操作保留底栏。
if command -v dconf >/dev/null 2>&1; then
  dconf write /net/launchpad/plank/docks/dock1/dock-items \
    "['chrome.dockitem', 'thunar.dockitem', 'terminal.dockitem']" || true
  dconf write /net/launchpad/plank/docks/dock1/position "'bottom'" || true
  dconf write /net/launchpad/plank/docks/dock1/theme "'Transparent'" || true
  dconf write /net/launchpad/plank/docks/dock1/icon-size 48 || true
  dconf write /net/launchpad/plank/docks/dock1/hide-mode "'none'" || true
  dconf write /net/launchpad/plank/docks/dock1/hide-delay 0 || true
  dconf write /net/launchpad/plank/docks/dock1/unhide-delay 250 || true
fi
keep_alive plank plank --name dock1
# BAMF may drop pinned items when an app starts or its last window closes.
# Restore only the two managed pins; preserve all other dock preferences.
(
  while kill -0 "$XVFB_PID" 2>/dev/null; do
    sleep 10
    command -v dconf >/dev/null 2>&1 || break
    python3 - <<'PYDOCK' || true
import ast
import os
import subprocess
from pathlib import Path

home = Path.home()
dock = Path(os.getenv("XDG_CONFIG_HOME") or home / ".config") / "plank/dock1/launchers"
apps = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share") / "applications"
key = "/net/launchpad/plank/docks/dock1/dock-items"
raw = subprocess.check_output(["dconf", "read", key], text=True).strip()
current = ast.literal_eval(raw.removeprefix("@as ")) if raw else []
if not isinstance(current, list) or not all(isinstance(name, str) for name in current):
    raise ValueError("Unexpected Plank dock configuration")
missing = []
for name, application in (("chrome.dockitem", "prism-chrome.desktop"),
                          ("thunar.dockitem", "prism-files.desktop")):
    target = apps / application
    if not target.is_file():
        continue
    item = dock / name
    if not item.exists():
        try:
            with item.open("x", encoding="utf-8") as file:
                file.write(f"[PlankDockItemPreferences]\nLauncher={target.as_uri()}\n")
        except FileExistsError:
            pass
    if name not in current:
        missing.append(name)
if missing:
    subprocess.run(["dconf", "write", key, repr(missing + current)], check=True)
PYDOCK
  done
) &

keep_alive x11vnc x11vnc -display :99 -auth "$XAUTHORITY" -localhost -nopw -shared -forever \
  -noxdamage -rfbport "$VNC_PORT" -quiet

keep_alive websockify websockify --web=/usr/share/novnc --heartbeat="$NOVNC_HEARTBEAT_S" \
  "0.0.0.0:${NOVNC_PORT}" "localhost:${VNC_PORT}"

# 只有 Xvfb 是生命周期锚点：它挂了容器才退出（其余组件由 keep_alive 就地拉起）。
wait "$XVFB_PID" || true
echo "[desktop] Xvfb exited, container will restart" >&2
exit 1