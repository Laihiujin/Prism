#!/usr/bin/env bash
# gifcap.sh — 一条命令：macOS → SSH → Windows → Docker 容器 → 取样 → 取回 → 合成 GIF
#
# 用法：
#   ./gifcap.sh list    -H win                              # 列出 Windows 上的容器
#   ./gifcap.sh probe   -H win -c CONTAINER                 # 只读体检，判断能不能取画面
#   ./gifcap.sh grab    -H win -c CONTAINER -n 24 -i 0.4 -o out.gif
#   ./gifcap.sh grab    -H win -c CONTAINER --mode video -d 6 -o out.gif
#   ./gifcap.sh grab    -H win -c CONTAINER --mode cdp  -n 24 -i 0.4 -o out.gif
#
# 常用附加项：
#   --ffmpeg /path/to/linux-amd64/ffmpeg   容器里没 ffmpeg 时注入到 /tmp 用（不改镜像）
#   --geometry 1280x800+0+0                指定抓屏区域
#   --dither --colors 128 -w 720           控制 GIF 体积
#   --keep                                 保留中间帧便于复查
#
# -H 接受 ~/.ssh/config 里的别名，或 user@host。
# 只写容器 /tmp；不装包、不改容器配置、不重启任何东西。
#
# 关键约定：所有远端命令行里不出现引号、管道、重定向等元字符。
# Windows OpenSSH 默认 shell 是 cmd.exe，单引号不是引号，混用必然出错。
# 需要复杂逻辑时把脚本经 stdin 送进容器的 `sh -s`，绕开 Windows 那层解析。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
CMD=""; HOST=""; CONT=""; MODE=frames; COUNT=24; INTERVAL=0.4
DURATION=6; FPS=8; WIDTH=720; COLORS=128; DITHER=""; OUT=gifcap.gif
KEEP=""; GEOM=""; FFMPEG_BIN=""

usage() { sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

while [ $# -gt 0 ]; do
  case "$1" in
    probe|list|grab) CMD="$1"; shift ;;
    -H|--host)   HOST="$2"; shift 2 ;;
    -c|--container) CONT="$2"; shift 2 ;;
    --mode)      MODE="$2"; shift 2 ;;
    -n|--count)  COUNT="$2"; shift 2 ;;
    -i|--interval) INTERVAL="$2"; shift 2 ;;
    -d|--duration) DURATION="$2"; shift 2 ;;
    -f|--fps)    FPS="$2"; shift 2 ;;
    -w|--width)  WIDTH="$2"; shift 2 ;;
    --colors)    COLORS="$2"; shift 2 ;;
    -g|--geometry) GEOM="$2"; shift 2 ;;
    --ffmpeg)    FFMPEG_BIN="$2"; shift 2 ;;
    --dither)    DITHER="--dither"; shift ;;
    -o|--out)    OUT="$2"; shift 2 ;;
    --keep)      KEEP=1; shift ;;
    -h|--help)   usage ;;
    *) echo "未知参数: $1"; usage ;;
  esac
done

[ -n "$CMD" ]  || usage
[ -n "$HOST" ] || { echo "缺少 -H <ssh别名|user@host>"; exit 2; }

SSH_OPTS=(-o ConnectTimeout=10 -o ServerAliveInterval=15)
say() { printf '\033[36m[gifcap]\033[0m %s\n' "$*"; }
die() { printf '\033[31m[gifcap] %s\033[0m\n' "$*" >&2; exit 1; }

# Windows 宿主上执行一条「无引号」命令
rsh() { ssh "${SSH_OPTS[@]}" "$HOST" "$@"; }

# 在容器内跑一段脚本（脚本走 stdin，Windows 那层不解析）
cin_script() { ssh "${SSH_OPTS[@]}" "$HOST" docker exec -i "$CONT" sh -s -- "$@"; }

# 在容器内跑一行简单命令（无引号）
cin() { printf '%s\n' "$1" | cin_script; }

# 把本地静态 ffmpeg 塞进容器 /tmp（只在容器自己没 ffmpeg 时用）
inject_ffmpeg() {
  [ -n "$FFMPEG_BIN" ] || return 0
  [ -f "$FFMPEG_BIN" ] || die "--ffmpeg 指定的文件不存在：$FFMPEG_BIN"
  say "注入静态 ffmpeg → 容器 /tmp/ffmpeg（$(du -h "$FFMPEG_BIN" | cut -f1)）"
  rsh docker cp "$FFMPEG_BIN" "${CONT}:/tmp/ffmpeg" >/dev/null || die "docker cp ffmpeg 失败"
  cin "chmod +x /tmp/ffmpeg" || die "chmod 失败（容器 /tmp 是否 noexec？）"
}

case "$CMD" in
list)
  say "Windows 上的容器（$HOST）"
  # --format 的值里不能有空格、| & > 等元字符：ssh 会把参数用空格拼成一行再交给
  # Windows 的 cmd.exe，加了引号也会在这一步丢掉。用不含元字符的 ~~ 作分隔符。
  rsh docker ps -a --format '{{.Names}}~~{{.Image}}~~{{.Status}}' | tr -d '\r' \
    | awk -F'~~' 'BEGIN{printf "%-26s %-46s %s\n","NAME","IMAGE","STATUS"}
                   $1=="NAMES"{next}
                   NF>=3{printf "%-26s %-46s %s\n",$1,$2,$3}'
  ;;

probe)
  [ -n "$CONT" ] || die "probe 需要 -c CONTAINER（先跑 list）"
  say "在容器 $CONT 内做只读体检"
  cin_script < "$HERE/remote_probe.sh"
  ;;

grab)
  [ -n "$CONT" ] || die "grab 需要 -c CONTAINER"
  WORK="$(mktemp -d "${TMPDIR:-/tmp}/gifcap.XXXXXX")"
  say "本地工作目录 $WORK"

  cleanup() {
    if [ -z "$KEEP" ]; then
      cin "rm -rf /tmp/cap /tmp/cap.mp4 /tmp/cdp_capture.py" >/dev/null 2>&1 || true
      rm -rf "$WORK"
    else
      say "已保留：本地 $WORK ；容器 /tmp/cap*"
    fi
  }
  trap cleanup EXIT

  case "$MODE" in
  frames|video)
    say "容器内取样（mode=$MODE）"
    inject_ffmpeg
    if [ "$MODE" = frames ]; then
      SET=(-n "$COUNT" -i "$INTERVAL" -o /tmp/cap)
    else
      SET=(-d "$DURATION" -f 10 -o /tmp/cap.mp4)
    fi
    [ -n "$GEOM" ] && SET=("${SET[@]}" -g "$GEOM")
    if [ -n "$FFMPEG_BIN" ]; then
      # 注意：`cmd < file` 会盖掉管道，所以 env 前缀必须拼进脚本本身，不能靠管道喂
      { printf 'FFMPEG=/tmp/ffmpeg\nexport FFMPEG\n'; cat "$HERE/remote_capture.sh"; } \
        | cin_script "$MODE" "${SET[@]}" \
        || die "容器内取样失败（先跑 probe：看有没有 X / ffmpeg）"
    else
      cin_script "$MODE" "${SET[@]}" < "$HERE/remote_capture.sh" \
        || die "容器内取样失败（先跑 probe：看有没有 X / ffmpeg）"
    fi
    TARGET=/tmp/cap
    [ "$MODE" = video ] && TARGET=/tmp/cap.mp4
    ;;
  cdp)
    say "容器内走 CDP 截屏流"
    {
      printf "cat > /tmp/cdp_capture.py <<'__GIFCAP_PY__'\n"
      cat "$HERE/cdp_capture.py"
      printf "__GIFCAP_PY__\n"
      printf 'python3 /tmp/cdp_capture.py -n %s -i %s -o /tmp/cap\n' "$COUNT" "$INTERVAL"
    } | cin_script || die "CDP 取样失败（先在容器里跑 python3 /tmp/cdp_capture.py --list）"
    TARGET=/tmp/cap
    ;;
  *) die "未知 mode: $MODE（frames|video|cdp）" ;;
  esac

  say "流式取回（ssh + docker exec tar，不落 Windows 磁盘）"
  if ! rsh docker exec "$CONT" tar -cf - -C /tmp "$(basename "$TARGET")" > "$WORK/cap.tar" 2>"$WORK/tar.err"; then
    die "取回失败：$(head -3 "$WORK/tar.err" 2>/dev/null)"
  fi
  [ -s "$WORK/cap.tar" ] || die "取回 0 字节（容器内 $TARGET 可能不存在）"
  tar -xf "$WORK/cap.tar" -C "$WORK"

  if [ "$MODE" = video ]; then
    SRC="$WORK/cap.mp4"
    [ -f "$SRC" ] || die "取回的 mp4 不存在：$SRC"
    say "合成 GIF（video → gif）"
    python3 "$HERE/gifcap.py" video -i "$SRC" -o "$OUT" --fps "$FPS" \
      --width "$WIDTH" --colors "$COLORS" $DITHER
  else
    SRC="$WORK/cap"
    [ -d "$SRC" ] || die "取回的帧目录不存在：$SRC"
    n=$(ls -1 "$SRC" 2>/dev/null | wc -l | tr -d ' ')
    [ "$n" -gt 0 ] || die "取回 0 帧"
    say "合成 GIF（$n 帧 → gif）"
    python3 "$HERE/gifcap.py" frames -i "$SRC" -o "$OUT" --fps "$FPS" \
      --width "$WIDTH" --colors "$COLORS" $DITHER
  fi

  say "完成：$OUT"
  ;;
esac
