#!/bin/sh
# remote_probe.sh — 在「不熟的」容器里做只读体检，判断能不能取到画面、用哪种方式取。
# 用法（容器内）：sh remote_probe.sh
# 用法（宿主机）：docker exec -i CONTAINER sh -s < remote_probe.sh
# 只读：不装包、不改配置、不写容器内除 /tmp 外的任何路径。

HAVE_X=0; HAVE_FF=0; HAVE_CDP=0; NOTES=""

echo "===== 1. OS / init ====="
grep -E '^(PRETTY_NAME|ID)=' /etc/os-release 2>/dev/null || uname -a
echo "arch: $(uname -m)   kernel: $(uname -r)"
echo "pid1: $(cat /proc/1/comm 2>/dev/null)"
echo "user: $(id -un) uid=$(id -u)"

echo
echo "===== 2. 显示服务 ====="
echo "DISPLAY=${DISPLAY:-<unset>}"
if ls -a /tmp/.X11-unix/ 2>/dev/null | grep -q 'X'; then
  echo "  X socket: $(ls /tmp/.X11-unix/ 2>/dev/null | tr '\n' ' ')"
  HAVE_X=1
else
  echo "  /tmp/.X11-unix 里没有 X socket"
fi
echo "--- X / VNC / wayland 进程 ---"
XPROCS=$(ps -eo pid,comm,args 2>/dev/null \
  | grep -Ei 'xvfb|xorg|xdummy|x11vnc|Xtightvnc|weston|xpra' | grep -v grep)
if [ -n "$XPROCS" ]; then
  echo "$XPROCS" | head -6
  HAVE_X=1
else
  echo "  无"
fi
echo "--- xdpyinfo 探测 ---"
if command -v xdpyinfo >/dev/null 2>&1; then
  DIM=$(xdpyinfo 2>/dev/null | awk '/dimensions:/{print $2; exit}')
  if [ -n "$DIM" ]; then echo "  X 可连，屏幕 $DIM"; HAVE_X=1; else echo "  xdpyinfo 连不上"; fi
else
  echo "  无 xdpyinfo"
fi
echo "--- 监听端口（容器内） ---"
(ss -ltn 2>/dev/null || netstat -ltn 2>/dev/null) | head -25

echo
echo "===== 3. 可用取样工具 ====="
for t in ffmpeg ffprobe xwd import convert magick scrot gnome-screenshot \
         chromium chromium-browser google-chrome chrome python3 python node npm \
         curl wget base64 openssl tar gzip; do
  p=$(command -v "$t" 2>/dev/null)
  if [ -n "$p" ]; then echo "  OK   $t -> $p"; else echo "  --   $t"; fi
done
if command -v ffmpeg >/dev/null 2>&1; then
  HAVE_FF=1
  echo "  ffmpeg 版本: $(ffmpeg -hide_banner -version 2>/dev/null | head -1)"
  if ffmpeg -hide_banner -devices 2>/dev/null | grep -q x11grab; then
    echo "  ffmpeg 支持 x11grab"
  else
    echo "  ffmpeg 不支持 x11grab（这个构建没编 X11）"
  fi
fi
echo "--- python 图形库 ---"
python3 - <<'PY' 2>/dev/null || echo "  python3 不可用"
try:
    import PIL; print("  PIL", PIL.__version__)
except Exception:
    print("  PIL 缺失")
PY

echo
echo "===== 4. 浏览器 / 自动化 ====="
BPROCS=$(ps -eo pid,comm,args 2>/dev/null | grep -Ei 'chrom|firefox|playwright|puppeteer' | grep -v grep)
if [ -n "$BPROCS" ]; then echo "$BPROCS" | head -6; else echo "  无浏览器进程"; fi
echo "--- CDP 调试端口 ---"
for port in 9222 9223 9224 9229 9333; do
  if command -v curl >/dev/null 2>&1 \
     && curl -s -m 1 "http://127.0.0.1:$port/json/version" >/dev/null 2>&1; then
    echo "  可连: 127.0.0.1:$port"
    HAVE_CDP=1
  fi
done
[ "$HAVE_CDP" = 0 ] && echo "  没有可连的 CDP 端口"
echo "--- 常见浏览器路径 ---"
FOUND_BROWSER=""
for p in /usr/bin/chromium /usr/bin/chromium-browser /usr/bin/google-chrome \
         /usr/bin/google-chrome-stable /opt/google/chrome/chrome \
         /root/.cache/ms-playwright/*/chrome-linux/chrome \
         /ms-playwright/*/chrome-linux/chrome /usr/lib/chromium/chromium; do
  [ -e "$p" ] && { echo "  $p"; FOUND_BROWSER="$p"; }
done
[ -z "$FOUND_BROWSER" ] && echo "  没找到浏览器二进制"

echo
echo "===== 5. 结论 ====="
if [ "$HAVE_X" = 1 ] && [ "$HAVE_FF" = 1 ]; then
  echo "  → 有 X + ffmpeg：直接用 frames 或 video 模式"
  echo "     ./gifcap.sh grab -H HOST -c CONTAINER -n 24 -i 0.4 -o out.gif"
  echo "     ./gifcap.sh grab -H HOST -c CONTAINER --mode video -d 6 -o out.gif"
elif [ "$HAVE_X" = 1 ] && [ "$HAVE_FF" = 0 ]; then
  echo "  → 有 X 但没 ffmpeg：注一个静态 ffmpeg 进 /tmp（不改镜像）"
  echo "     ./gifcap.sh grab -H HOST -c CONTAINER --ffmpeg ./ffmpeg-linux-amd64 -n 24 -i 0.4 -o out.gif"
elif [ "$HAVE_CDP" = 1 ] || [ -n "$FOUND_BROWSER" ]; then
  echo "  → 无 X，但容器里有浏览器：走 CDP 截屏流"
  echo "     ./gifcap.sh grab -H HOST -c CONTAINER --mode cdp -n 24 -i 0.4 -o out.gif"
  [ "$HAVE_CDP" = 0 ] && echo "     注意：CDP 端口没开，需要带 --remote-debugging-port=9222 --remote-allow-origins=* 重启浏览器"
else
  echo "  → 既无 X 也无浏览器：容器本身没有可取的画面"
  [ "$HAVE_FF" = 1 ] && echo "     注意：ffmpeg 有，但没有 X 就没有可抓的屏（DISPLAY=${DISPLAY:-<unset>}）"
  echo "     可行方案（都要 操作者 批准）："
  echo "     a) 在容器里临时起 Xvfb + 你要观察的程序，再 x11grab"
  echo "     b) 另起一个侧车容器挂同一 volume / 网络，从外部观察"
  echo "     c) 若画面来自服务端渲染，直接在宿主机开浏览器访问该端口截屏"
fi
echo
echo "探测完成（未做任何修改）。"
