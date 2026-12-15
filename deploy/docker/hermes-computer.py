"""Small operator surface for the X display of the current Hermes gateway."""
import argparse
import ctypes as c
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("status", "screenshot", "open", "move", "click", "key", "collector"))
    parser.add_argument("values", nargs="*")
    args = parser.parse_args()
    if not re.fullmatch(r":[0-9]+", os.environ.get("DISPLAY", "")) or not os.environ.get("XAUTHORITY"):
        parser.error("this process is not running on a private Hermes display")
    if args.action == "status":
        subprocess.run(["xdpyinfo"], stdout=subprocess.DEVNULL, check=True)
        print("private desktop ready")
        return
    if args.action == "collector":
        root = Path("/var/lib/prism-bot-desktop/collector-original-v1.2.1")
        if not (root / "manifest.json").is_file():
            parser.error("the original collector is not installed for this bot")
        import base64
        import hashlib
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8-sig"))
        if manifest.get("version") != "1.2.1" or manifest.get("action", {}).get("default_popup") != "popup.html":
            parser.error("unexpected original collector manifest")
        ident = hashlib.sha256(base64.b64decode(manifest["key"], validate=True)).hexdigest()[:32]
        ident = ident.translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
        platforms = ("weibo", "douyin", "bilibili", "wechat", "channels", "xiaohongshu")
        launch = root.parent / "prism-open-original-collector"
        if args.values == ["status"]:
            print(f"original collector v1.2.1; platforms: {', '.join(platforms)}")
            return
        if len(args.values) != 2 or args.values[0] != "open" or args.values[1] not in platforms:
            parser.error("use collector open with one of the supported platforms")
        url = f"chrome-extension://{ident}/popup.html"
        if not launch.is_file():
            parser.error("the built-in collector launcher has not been deployed")
        state = launch.parent
        env = {**os.environ, "PRISM_USE_INTERNAL_COLLECTOR": "1",
               "PRISM_DESKTOP_PROFILE": str(state / "collector-browser-profile")}
        with (state / "collector-launch.log").open("ab") as log:
            subprocess.Popen(["bash", str(launch), url], env=env, stdout=log, stderr=log, start_new_session=True)
        return
    if args.action == "open":
        if len(args.values) != 1 or urlsplit(args.values[0]).scheme not in ("http", "https") or not urlsplit(args.values[0]).hostname:
            parser.error("open takes one HTTP or HTTPS URL")
        subprocess.Popen(["bash", "/app/deploy/docker/prism-open-browser", args.values[0]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return
    if args.action == "screenshot":
        name, = args.values or ["screen.png"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+\.png", name):
            parser.error("use a simple .png filename")
        directory = Path(os.environ["PRISM_BOT_SCREENSHOTS"])
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        destination = directory / name
        with destination.open("xb") as canvas:
            subprocess.run(["import", "-window", "root", "png:-"], stdout=canvas, check=True)
        print(destination)
        return

    x, t = c.CDLL("libX11.so.6"), c.CDLL("libXtst.so.6")
    x.XOpenDisplay.argtypes, x.XOpenDisplay.restype = [c.c_char_p], c.c_void_p
    x.XCloseDisplay.argtypes = [c.c_void_p]
    x.XSync.argtypes = [c.c_void_p, c.c_int]
    x.XStringToKeysym.argtypes, x.XStringToKeysym.restype = [c.c_char_p], c.c_ulong
    x.XKeysymToKeycode.argtypes, x.XKeysymToKeycode.restype = [c.c_void_p, c.c_ulong], c.c_ubyte
    t.XTestFakeMotionEvent.argtypes = [c.c_void_p, c.c_int, c.c_int, c.c_int, c.c_ulong]
    t.XTestFakeButtonEvent.argtypes = t.XTestFakeKeyEvent.argtypes = [c.c_void_p, c.c_uint, c.c_int, c.c_ulong]
    display = x.XOpenDisplay(None)
    if not display:
        parser.error("could not connect to private display")
    try:
        if args.action in ("move", "click"):
            px, py = map(int, args.values)
            if not (0 <= px < 1280 and 0 <= py < 800):
                parser.error("coordinates must be inside 1280x800")
            t.XTestFakeMotionEvent(display, -1, px, py, 0)
            if args.action == "click":
                for press in (1, 0):
                    t.XTestFakeButtonEvent(display, 1, press, 0)
        else:
            name, = args.values
            code = x.XKeysymToKeycode(display, x.XStringToKeysym(name.encode("ascii")))
            if not code:
                parser.error("unknown X11 key")
            for press in (1, 0):
                t.XTestFakeKeyEvent(display, code, press, 0)
        x.XSync(display, 0)
    finally:
        x.XCloseDisplay(display)


if __name__ == "__main__":
    main()
