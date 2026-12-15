#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gifcap.py — 本地（macOS/任意有 Python+Pillow 的机器）把取样帧合成 GIF。

两种输入：
  1) 一串 PNG/JPEG 帧（来自容器内截屏，见 remote_capture.sh）
  2) 一个 mp4/webm 视频（来自容器内 x11grab / ffmpeg 录制）

用法：
  python3 gifcap.py frames  -i ./frames -o out.gif --fps 8 --width 720 --dither
  python3 gifcap.py video   -i rec.mp4    -o out.gif --fps 10 --width 720 --start 1.5 --dur 6

依赖：Pillow>=9（python3 -m pip install --user pillow）。视频模式额外需要 ffmpeg 在 PATH。
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:
    from PIL import Image
except ImportError:
    sys.exit("缺少 Pillow：python3 -m pip install --user pillow")


FRAME_RE = re.compile(r"(\d+)")


def _sorted_frames(folder):
    files = [f for f in os.listdir(folder)
             if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
    def key(name):
        m = FRAME_RE.search(os.path.splitext(name)[0][::-1] and os.path.splitext(name)[0])
        nums = FRAME_RE.findall(os.path.splitext(name)[0])
        return (int(nums[-1]) if nums else 0, name)
    return [os.path.join(folder, f) for f in sorted(files, key=key)]


def _even(n):
    n = int(round(n))
    return n if n % 2 == 0 else n + 1


def _resize(im, width, height):
    if width:
        w = width
        h = _even(im.height * w / im.width)
    elif height:
        h = height
        w = _even(im.width * h / im.height)
    else:
        return im
    return im.resize((_even(w), _even(h)), Image.LANCZOS)


def _palette(im, colors, dither):
    conv = Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE
    return im.convert("RGB").quantize(colors=colors, method=Image.MEDIANCUT,
                                      dither=conv)


def build_from_images(paths, out, fps, width, height, colors, dither, loop, crop=None):
    if not paths:
        sys.exit("没有找到帧文件")
    delay = max(20, int(round(1000.0 / max(fps, 1))))
    frames = []
    for p in paths:
        im = Image.open(p).convert("RGB")
        if crop:
            im = im.crop(crop)
        im = _resize(im, width, height)
        frames.append(_palette(im, colors, dither))

    base = frames[0]
    rest = []
    for f in frames[1:]:
        # 与上一帧做差，透明区域让 GIF 更小
        rest.append(f)

    base.save(out, save_all=True, append_images=rest, duration=delay,
              loop=loop, optimize=True, disposal=2)
    return len(frames)


def build_from_video(src, out, fps, width, height, colors, dither, loop, start, dur):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        sys.exit("视频模式需要 ffmpeg 在 PATH（brew install ffmpeg / 或用 apt 装）")
    tmpdir = tempfile.mkdtemp(prefix="gifcap-")
    try:
        vf = [f"fps={fps}"]
        if width:
            vf.append(f"scale={width}:-2:flags=lanczos")
        elif height:
            vf.append(f"scale=-2:{height}:flags=lanczos")
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error"]
        if start:
            cmd += ["-ss", str(start)]
        cmd += ["-i", src]
        if dur:
            cmd += ["-t", str(dur)]
        cmd += ["-vf", ",".join(vf), os.path.join(tmpdir, "f_%05d.png")]
        subprocess.run(cmd, check=True)
        paths = _sorted_frames(tmpdir)
        return build_from_images(paths, out, fps, None, None, colors, dither, loop)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description="把取样帧/视频合成为 GIF")
    sub = ap.add_subparsers(dest="mode", required=True)

    for name in ("frames", "video"):
        p = sub.add_parser(name)
        p.add_argument("-i", "--input", required=True,
                       help="frames: 帧目录；video: 视频文件")
        p.add_argument("-o", "--output", required=True, help="输出 .gif")
        p.add_argument("--fps", type=float, default=8.0)
        p.add_argument("--width", type=int, default=720, help="0 表示不缩放")
        p.add_argument("--height", type=int, default=0)
        p.add_argument("--colors", type=int, default=128, help="2-256")
        p.add_argument("--dither", action="store_true", help="开启抖动，体积更大但过渡更顺")
        p.add_argument("--no-loop", action="store_true", help="只播一次")
        if name == "video":
            p.add_argument("--start", type=float, default=0.0)
            p.add_argument("--dur", type=float, default=0.0, help="0 表示到结尾")

    a = ap.parse_args()
    if a.mode == "frames":
        n = build_from_images(_sorted_frames(a.input), a.output, a.fps,
                              a.width or None, a.height or None,
                              a.colors, a.dither, 0 if a.no_loop else 1)
    else:
        n = build_from_video(a.input, a.output, a.fps, a.width or None,
                             a.height or None, a.colors, a.dither,
                             0 if a.no_loop else 1, a.start, a.dur)

    size = os.path.getsize(a.output)
    print(f"OK {a.output}  frames={n}  size={size/1024:.1f} KiB")


if __name__ == "__main__":
    main()
