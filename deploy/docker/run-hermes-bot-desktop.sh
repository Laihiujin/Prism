#!/usr/bin/env bash
set -euo pipefail
umask 077
# Use the same Plank launcher layout as the ProkBot desktop, with a reserved
# bottom strip so the controls remain visible even while Chrome is maximized.
if [[ "${1:-}" == --desktop-dock ]]; then
  state="${PRISM_BOT_DESKTOP_STATE:-/var/lib/prism-bot-desktop}"
  export XDG_CONFIG_HOME="$state/plank-config"
  export XDG_DATA_HOME="$state/plank-data"
  exec dbus-run-session -- bash "$0" --desktop-dock-session
fi
if [[ "${1:-}" == --desktop-dock-session ]]; then
  : "${DISPLAY:?}" "${XAUTHORITY:?}"
  state="${PRISM_BOT_DESKTOP_STATE:-/var/lib/prism-bot-desktop}"
  export XDG_CONFIG_HOME="$state/plank-config"
  export XDG_DATA_HOME="$state/plank-data"
  export XDG_CURRENT_DESKTOP=XFCE
  dock="$XDG_CONFIG_HOME/plank/hermes/launchers"
  apps="$XDG_DATA_HOME/applications"
  mkdir -p "$dock" "$apps"
  cat >"$apps/prism-browser.desktop" <<'APP'
[Desktop Entry]
Type=Application
Name=浏览器
Exec=bash /app/deploy/docker/prism-open-browser
Icon=google-chrome
StartupWMClass=prism-chrome
Terminal=false
APP
  cat >"$apps/prism-files.desktop" <<'APP'
[Desktop Entry]
Type=Application
Name=文件
Exec=thunar
Icon=system-file-manager
Terminal=false
APP
  cat >"$apps/prism-terminal.desktop" <<'APP'
[Desktop Entry]
Type=Application
Name=终端
Exec=xfce4-terminal --disable-server
Icon=utilities-terminal
Terminal=false
APP
  for app in browser files terminal; do
    printf '[PlankDockItemPreferences]\nLauncher=file://%s/prism-%s.desktop\n' "$apps" "$app" >"$dock/$app.dockitem"
  done
  key=/net/launchpad/plank/docks/hermes
  dconf write "$key/dock-items" "['browser.dockitem', 'files.dockitem', 'terminal.dockitem']"
  dconf write "$key/position" "'bottom'"
  dconf write "$key/theme" "'Default'"
  dconf write "$key/icon-size" 48
  dconf write "$key/hide-mode" "'none'"
  hsetroot -add '#182538' -add '#3b5068' -gradient 45 >/dev/null 2>&1 || true
  exec plank --name hermes
fi

slot="${PRISM_BOT_DESKTOP_SLOT:?set the bot desktop slot}"
[[ "$slot" =~ ^[1-4]$ ]]
export DISPLAY="${PRISM_BOT_TEST_DISPLAY:-:77}"
[[ "$DISPLAY" =~ ^:[0-9]+$ ]]
state="${PRISM_BOT_DESKTOP_STATE:-/var/lib/prism-bot-desktop}"
mkdir -p "$state"
[[ ! -L "$state" ]]
# The existing browser launcher drops privileges; permit traversal, not listing.
chmod 0711 "$state"
auth="$(mktemp /tmp/prism-bot-xauth.XXXXXXXX)"
export XAUTHORITY="$auth"
export PRISM_DESKTOP_PROFILE="$state/browser-profile"
export PRISM_BOT_SCREENSHOTS="$state/screenshots"
pids=()
finish() {
  trap - EXIT
  if [[ -n "${dock_pid:-}" ]]; then kill -TERM "$dock_pid" 2>/dev/null || true; fi
  if (( ${#pids[@]} )); then
    kill -TERM "${pids[@]}" 2>/dev/null || true
    wait "${pids[@]}" 2>/dev/null || true
  fi
  rm -f -- "$auth" "$auth.vnc"
}
trap finish EXIT
trap 'exit 0' TERM INT
disp_num="${DISPLAY#:}"
lock_file="/tmp/.X${disp_num}-lock"
sock_file="/tmp/.X11-unix/X${disp_num}"
display_busy=0
if [[ -e "$lock_file" ]]; then
  lock_pid="$(tr -dc '0-9' < "$lock_file" 2>/dev/null || true)"
  if [[ -n "$lock_pid" ]] && kill -0 "$lock_pid" 2>/dev/null && tr '\0' ' ' < "/proc/$lock_pid/cmdline" 2>/dev/null | grep -q "Xvfb"; then
    display_busy=1
  fi
fi
if [[ "$display_busy" -eq 0 && -S "$sock_file" ]]; then
  for proc_cmd in /proc/[0-9]*/cmdline; do
    [[ -r "$proc_cmd" ]] || continue
    cmd_line="$(tr '\0' ' ' < "$proc_cmd" 2>/dev/null || true)"
    if [[ "$cmd_line" == *Xvfb*" $DISPLAY "* || "$cmd_line" == *Xvfb*" $DISPLAY" ]]; then
      display_busy=1
      break
    fi
  done
fi
if [[ "$display_busy" -eq 1 ]]; then
  echo "Hermes desktop display is already occupied" >&2
  exit 1
fi
rm -f -- "$lock_file" "$sock_file"
xauth -f "$auth" add "$DISPLAY" MIT-MAGIC-COOKIE-1 "$(mcookie)"
Xvfb "$DISPLAY" -screen 0 1280x800x24 -nolisten tcp -auth "$auth" &
pids+=("$!")
for _ in {1..60}; do
  xdpyinfo >/dev/null 2>&1 && break
  kill -0 "${pids[0]}" 2>/dev/null || exit 1
  sleep .1
done
xdpyinfo >/dev/null
config="$state/desktop-config/openbox"
mkdir -p "$config"
sed '\|/var/lib/openbox/debian-menu.xml|d' /etc/xdg/openbox/rc.xml > "$config/rc.xml"
cat > "$config/menu.xml" <<'MENU'
<?xml version="1.0" encoding="UTF-8"?>
<openbox_menu xmlns="http://openbox.org/3.4/menu">
  <menu id="root-menu" label="Hermes 内置电脑">
    <item label="打开项目浏览器"><action name="Execute"><command>bash /app/deploy/docker/prism-open-browser</command></action></item>
    <item label="打开终端"><action name="Execute"><command>xfce4-terminal --disable-server</command></action></item>
    <item label="打开文件管理器"><action name="Execute"><command>thunar</command></action></item>
  </menu>
</openbox_menu>
MENU
XDG_CONFIG_HOME="$state/desktop-config" openbox --sm-disable --config-file "$config/rc.xml" &
pids+=("$!")
bash "$0" --desktop-dock &
dock_pid="$!"
if [[ "${PRISM_BOT_DESKTOP_VNC:-1}" == 1 ]]; then
  # 默认免密：这四个入口只绑在宿主机 127.0.0.1（见 compose.hermes-desktops.yml），
  # 外部本来就连不上，随机密码只会挡住本人。x11vnc 仍加 -localhost、noVNC 仍只由
  # websockify 反代，容器内不直接暴露 5900。
  # 需要密码时（例如把端口转出去给同事看）设 PRISM_BOT_DESKTOP_VNC_PASSWORD=1，
  # 密码取本卷的 vnc-password，首次随机生成，可在卷里直接改。
  if [[ "${PRISM_BOT_DESKTOP_VNC_PASSWORD:-0}" == 1 ]]; then
    [[ ! -L "$state/vnc-password" ]]
    if [[ ! -s "$state/vnc-password" ]]; then
      python -c 'import secrets,string; print("".join(secrets.choice(string.ascii_letters+string.digits) for _ in range(8)))' > "$state/vnc-password"
    fi
    chmod 600 "$state/vnc-password"
    read -r password < "$state/vnc-password"
    [[ "$password" =~ ^[A-Za-z0-9]{8}$ ]]
    x11vnc -storepasswd "$password" "$auth.vnc" >/dev/null
    unset password
    x11vnc -display "$DISPLAY" -auth "$auth" -localhost -no6 -rfbport 5900 -rfbauth "$auth.vnc" -forever -shared &
  else
    x11vnc -display "$DISPLAY" -auth "$auth" -localhost -no6 -rfbport 5900 -nopw -forever -shared &
  fi
  pids+=("$!")
  listen="${PRISM_BOT_NOVNC_BIND:-0.0.0.0}"
  [[ "$listen" == 0.0.0.0 || "$listen" == 127.0.0.1 ]]
  local_port=$((16180 + slot))
  origins="http://127.0.0.1:$local_port http://localhost:$local_port http://[::1]:$local_port"
  # The noVNC page is in its own iframe origin. Deny WebSockets from arbitrary web pages.
  websockify --auth-plugin=ExpectOrigin --auth-source="$origins" --web=/usr/share/novnc \
    "$listen:6080" 127.0.0.1:5900 &
  pids+=("$!")
fi
echo "Hermes Bot $slot private screen is ready"
if (( $# )); then
  "$@" &
  pids+=("$!")
fi
# Any required child failing takes down this supervisor; Docker owns the restart policy.
if wait -n "${pids[@]}"; then exit 0; else exit $?; fi
