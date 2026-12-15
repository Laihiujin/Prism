#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cdp_capture.py — 容器里没有 X、只有浏览器的场合，用 Chrome DevTools Protocol 取画面。

只用标准库（socket + 手写 WebSocket 帧），不需要 pip 装 websocket-client。
在容器内运行，输出 PNG 序列到 /tmp，再由宿主机取回。

用法：
  # 1) 先看有没有可连的 CDP
  python3 cdp_capture.py --list

  # 2) 采 24 帧，每 0.4 秒一帧
  python3 cdp_capture.py -n 24 -i 0.4 -o /tmp/cap

  # 3) 用 screencast 连续录 6 秒（帧更密，体积也更大）
  python3 cdp_capture.py --screencast -d 6 -o /tmp/cap

  # 4) 指定端口 / 指定 target
  python3 cdp_capture.py -p 9222 --target 0 -n 12 -o /tmp/cap
"""
import argparse
import base64
import json
import os
import socket
import struct
import sys
import time
import urllib.request

DEFAULT_PORTS = (9222, 9223, 9229, 9333)


# ---------------- 极简 WebSocket 客户端 ----------------
class WS:
    def __init__(self, url, timeout=10.0):
        assert url.startswith("ws://"), "只支持 ws://"
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        path = "/" + path
        host, _, port = hostport.partition(":")
        port = int(port or 80)
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {hostport}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise IOError("WebSocket 握手失败")
            buf += chunk
        head, _, self._rest = buf.partition(b"\r\n\r\n")
        if b"101" not in head.split(b"\r\n")[0]:
            raise IOError("WebSocket 握手被拒: " + head.split(b"\r\n")[0].decode("latin1"))
        self._buf = self._rest
        self._id = 0

    def _recv_exact(self, n):
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise IOError("连接被关闭")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, text):
        payload = text.encode()
        header = bytearray([0x81])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def recv(self):
        b1, b2 = self._recv_exact(2)
        opcode = b1 & 0x0F
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._recv_exact(8))[0]
        data = self._recv_exact(length)
        if opcode == 0x8:
            raise IOError("收到 close 帧")
        if opcode == 0x9:      # ping -> pong
            self.sock.sendall(b"\x8a\x80" + os.urandom(4))
            return self.recv()
        return data

    def call(self, method, params=None, timeout=10.0):
        self._id += 1
        mid = self._id
        self.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = json.loads(self.recv().decode())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise IOError(f"{method} 失败: {msg['error']}")
                return msg.get("result", {})
        raise TimeoutError(f"{method} 超时")

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


# ---------------- 发现 target ----------------
def http_json(port, path="/json/version"):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as r:
        return json.loads(r.read().decode())


def find_targets(ports):
    found = []
    for p in ports:
        try:
            http_json(p, "/json/version")
        except Exception:
            continue
        try:
            pages = http_json(p, "/json/list")
        except Exception:
            pages = []
        for i, pg in enumerate(pages):
            if pg.get("type") not in ("page", "webview"):
                continue
            found.append({"port": p, "index": i, "title": pg.get("title", ""),
                          "url": pg.get("url", ""),
                          "ws": pg.get("webSocketDebuggerUrl")})
    return found


def main():
    ap = argparse.ArgumentParser(description="用 CDP 从浏览器取画面帧")
    ap.add_argument("--list", action="store_true", help="只列出可连的 target")
    ap.add_argument("-p", "--port", type=int, action="append", default=None,
                    help=f"CDP 端口，可重复；默认 {DEFAULT_PORTS}")
    ap.add_argument("--target", type=int, default=0, help="第几个 target（默认 0）")
    ap.add_argument("-n", "--count", type=int, default=20, help="帧数（逐帧模式）")
    ap.add_argument("-i", "--interval", type=float, default=0.5, help="帧间隔秒")
    ap.add_argument("-d", "--duration", type=float, default=6.0, help="screencast 时长")
    ap.add_argument("-o", "--out", default="/tmp/cap", help="输出目录")
    ap.add_argument("--screencast", action="store_true", help="连续抓帧（更密）")
    ap.add_argument("--quality", type=int, default=0, help=">0 时用 JPEG 质量")
    a = ap.parse_args()

    ports = a.port or list(DEFAULT_PORTS)
    targets = find_targets(ports)
    if a.list or not targets:
        if not targets:
            print("没找到可连的 CDP target。检查：")
            print("  1) 浏览器是否带 --remote-debugging-port=9222 启动")
            print("  2) 是否 --remote-allow-origins=* （新版 Chrome 必需）")
            print("  3) 端口是否只监听 127.0.0.1 而你在别的 netns")
        for t in targets:
            print(f"  [{t['port']}#{t['index']}] {t['title'][:40]}  {t['url'][:70]}")
        return 0 if targets else 1

    t = targets[min(a.target, len(targets) - 1)]
    print(f"target: {t['title'][:50]}  {t['url'][:80]}")
    ws = WS(t["ws"])
    ws.call("Page.enable")
    os.makedirs(a.out, exist_ok=True)

    if a.screencast:
        ws.call("Page.startScreencast", {"format": "png" if not a.quality else "jpeg",
                                         "quality": a.quality, "everyNthFrame": 1})
        ws.sock.settimeout(1.0)   # 帧是推送的，别让 recv 卡满 10 秒
        start = time.time()
        idx = 0
        while time.time() - start < a.duration:
            try:
                msg = json.loads(ws.recv().decode())
            except (IOError, socket.timeout):
                if time.time() - start >= a.duration:
                    break
                continue
            if msg.get("method") != "Page.screencastFrame":
                continue
            idx += 1
            data = msg["params"]["data"]
            sid = msg["params"]["sessionId"]
            ext = "jpg" if a.quality else "png"
            with open(os.path.join(a.out, f"f_{idx:04d}.{ext}"), "wb") as fh:
                fh.write(base64.b64decode(data))
            ws.call("Page.screencastFrameAck", {"sessionId": sid})
            print(f"  frame {idx:04d}  {time.time()-start:.2f}s")
        ws.call("Page.stopScreencast")
    else:
        for i in range(1, a.count + 1):
            params = {"format": "png"}
            if a.quality:
                params = {"format": "jpeg", "quality": a.quality}
            res = ws.call("Page.captureScreenshot", params)
            ext = "jpg" if a.quality else "png"
            with open(os.path.join(a.out, f"f_{i:04d}.{ext}"), "wb") as fh:
                fh.write(base64.b64decode(res["data"]))
            print(f"  frame {i:04d}")
            if i < a.count:
                time.sleep(a.interval)

    ws.close()
    n = len([f for f in os.listdir(a.out) if not f.startswith(".")])
    print(f"完成：{a.out}（{n} 个文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
