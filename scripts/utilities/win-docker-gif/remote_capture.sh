#!/bin/sh
# remote_capture.sh — 在不熟的容器内取帧/录像，输出到容器 /tmp，再由宿主机取回。
# 只写 /tmp。不装包、不改容器配置。
#
# 模式 A（推荐，容器内有 X）：定时截屏成 PNG 序列
#   sh remote_capture.sh frames -n 24 -i 0.4 -o /tmp/cap
# 模式 B（容器内有 X + ffmpeg）：直接录 mp4
#   sh remote_capture.sh video -d 6 -o /tmp/cap.mp4
# 模式 C（无 X，容器内是浏览器）：走 cdp_capture.py
#   python3 cdp_capture.py -n 24 -i 0.4 -o /tmp/cap
#
# 容器里没有 ffmpeg 时：宿主机把静态 ffmpeg 二进制 docker cp 到 /tmp/ffmpeg，
# 再用 FFMPEG=/tmp/ffmpeg 调本脚本即可（gifcap.sh 的 --ffmpeg 会自动这么做）。
set -u

FFMPEG="${FFMPEG:-}"
MODE="${1:-frames}"; shift 2>/dev/null || true
OUT=/tmp/cap; COUNT=20; INTERVAL=0.5; DURATION=6; FPS=10; GEOM=""

while [ $# -gt 0 ]; do
  case "$1" in
    -o) OUT="$2"; shift 2 ;;
    -n) COUNT="$2"; shift 2 ;;
    -i) INTERVAL="$2"; shift 2 ;;
    -d) DURATION="$2"; shift 2 ;;
    -f) FPS="$2"; shift 2 ;;
    -g) GEOM="$2"; shift 2 ;;   # 例如 1280x800+0+0
    *) echo "未知参数: $1"; exit 2 ;;
  esac
done

say() { echo "[capture] $*"; }

# 找出可用的 ffmpeg：显式指定的优先，其次 PATH
find_ffmpeg() {
  if [ -n "$FFMPEG" ] && [ -x "$FFMPEG" ]; then echo "$FFMPEG"; return 0; fi
  for c in ffmpeg /tmp/ffmpeg /tmp/gifcap-ffmpeg /usr/bin/ffmpeg /usr/local/bin/ffmpeg; do
    if command -v "$c" >/dev/null 2>&1; then echo "$c"; return 0; fi
    if [ -x "$c" ]; then echo "$c"; return 0; fi
  done
  return 1
}

pick_geom() {
  [ -n "$GEOM" ] && { echo "$GEOM"; return; }
  if command -v xdpyinfo >/dev/null 2>&1; then
    g=$(xdpyinfo 2>/dev/null | awk '/dimensions:/{print $2; exit}')
    [ -n "$g" ] && { echo "${g}+0+0"; return; }
  fi
  echo "1280x800+0+0"   # 探测不到就按 16:10 兜底
}

FF="$(find_ffmpeg || true)"

case "$MODE" in
frames)
  export DISPLAY="${DISPLAY:-:99}"
  G=$(pick_geom); say "DISPLAY=$DISPLAY geometry=$G frames=$COUNT interval=${INTERVAL}s"
  rm -rf "$OUT"; mkdir -p "$OUT" || exit 1
  i=0
  if [ -n "$FF" ]; then
    say "取帧工具：$FF"
    while [ "$i" -lt "$COUNT" ]; do
      i=$((i+1)); n=$(printf '%04d' "$i")
      # 带 -video_size 更快；X 不接受这个尺寸时退回自动探测
      "$FF" -hide_banner -loglevel error -f x11grab -video_size "${G%%+*}" \
            -i "$DISPLAY" -frames:v 1 "$OUT/f_$n.png" 2>/dev/null \
        || "$FF" -hide_banner -loglevel error -f x11grab -i "$DISPLAY" \
                 -frames:v 1 "$OUT/f_$n.png" 2>/dev/null
      [ -s "$OUT/f_$n.png" ] || { say "第 $n 帧为空，X 可能没跑或 DISPLAY 不对"; exit 4; }
      say "  frame $n"
      sleep "$INTERVAL"
    done
  elif command -v import >/dev/null 2>&1; then
    say "取帧工具：import (ImageMagick)"
    while [ "$i" -lt "$COUNT" ]; do
      i=$((i+1)); n=$(printf '%04d' "$i")
      import -window root "$OUT/f_$n.png" && say "  frame $n" || exit 4
      sleep "$INTERVAL"
    done
  else
    say "容器内没有 ffmpeg / ImageMagick。两条路："
    say "  1) 宿主机 docker cp 一个静态 ffmpeg 到容器 /tmp/ffmpeg（gifcap.sh --ffmpeg 自动做）"
    say "  2) 容器里是浏览器 → 改用 cdp_capture.py 走 DevTools 截屏流"
    exit 3
  fi
  say "完成：$OUT（$(ls -1 "$OUT" | wc -l | tr -d ' ') 个文件）"
  ;;

video)
  export DISPLAY="${DISPLAY:-:99}"
  [ -n "$FF" ] || { say "容器内没有 ffmpeg（用 gifcap.sh --ffmpeg 注入）"; exit 3; }
  G=$(pick_geom); say "DISPLAY=$DISPLAY geometry=$G duration=${DURATION}s fps=$FPS"
  "$FF" -hide_banner -loglevel error -y -f x11grab -framerate "$FPS" \
        -video_size "${G%%+*}" -i "$DISPLAY" -t "$DURATION" \
        -c:v libx264 -preset veryfast -crf 20 -pix_fmt yuv420p "$OUT" \
    || "$FF" -hide_banner -loglevel error -y -f x11grab -framerate "$FPS" \
             -i "$DISPLAY" -t "$DURATION" -c:v libx264 -preset veryfast \
             -crf 20 -pix_fmt yuv420p "$OUT"
  [ -s "$OUT" ] || { say "录制失败（X 未就绪？）"; exit 4; }
  say "完成：$OUT（$(du -h "$OUT" 2>/dev/null | cut -f1)）"
  ;;

*)
  echo "用法: sh remote_capture.sh {frames|video} [-o 输出] [-n 帧数] [-i 间隔] [-d 时长] [-f 帧率] [-g 几何]"
  echo "环境变量: FFMPEG=/path/to/ffmpeg  DISPLAY=:99"
  exit 2
  ;;
esac
