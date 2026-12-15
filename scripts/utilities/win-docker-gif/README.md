# 从 Windows 上的陌生 Docker 容器取样做 GIF

一条链路：**macOS → ssh → Windows → docker exec → 容器内取帧 → 流式取回 → 本地合成 GIF**。

原则：只写容器 `/tmp`；不装包、不改容器配置、不重启、不提交任何凭据。
取样是"只读旁路"，容器该跑什么还跑什么。

## 文件

| 文件 | 跑在哪 | 干什么 |
|---|---|---|
| `gifcap.sh` | macOS | 主入口：`list` / `probe` / `grab` |
| `remote_probe.sh` | 容器内 | 只读体检：有没有 X、有没有 ffmpeg、浏览器在不在 |
| `remote_capture.sh` | 容器内 | 取帧（PNG 序列）或录 mp4 |
| `cdp_capture.py` | 容器内 | 容器没 X 只有浏览器时，走 DevTools 截屏流（纯标准库） |
| `gifcap.py` | macOS | 帧/视频 → GIF，控制体积 |

本地依赖：`python3` + `Pillow`（视频模式额外要 `ffmpeg`）。

```bash
python3 -m pip install --user pillow
# ffmpeg（只在 --mode video 时需要）
#   macOS:  brew install ffmpeg
```

## 三步

### 1. 找到容器

```bash
./gifcap.sh list -H win
```

`-H` 是 `~/.ssh/config` 里的别名，或 `user@host`。Windows 的 OpenSSH 服务端要先开着：

```powershell
# Windows（管理员 PowerShell，一次性）
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Start-Service sshd
Set-Service sshd -StartupType Automatic
```

如果 ssh 进去默认落到 `cmd.exe`，本工具的所有远端命令都刻意不含引号和管道，
所以不需要改默认 shell。

### 2. 体检这个"不熟"的容器

```bash
./gifcap.sh probe -H win -c CONTAINER
```

看最后一节的结论，它会给三选一：

| 体检结果 | 走哪条路 |
|---|---|
| 有 `Xvfb`/`Xorg`/`x11vnc` 且有 `ffmpeg` | `--mode frames` 或 `--mode video`（最稳） |
| 有 X 没 ffmpeg | `--ffmpeg <静态二进制>` 注入，或 `--mode cdp` |
| 没有 X，容器里跑的是浏览器 | `--mode cdp` |

### 3. 取样出 GIF

```bash
# A. 截屏序列（推荐，体积可控）
./gifcap.sh grab -H win -c CONTAINER -n 24 -i 0.4 -o demo.gif

# B. 先录 mp4 再转（动作快、帧要密）
./gifcap.sh grab -H win -c CONTAINER --mode video -d 6 -o demo.gif

# C. 无 X，走浏览器 DevTools
./gifcap.sh grab -H win -c CONTAINER --mode cdp -n 24 -i 0.4 -o demo.gif

# 容器没 ffmpeg：把 Linux 静态 ffmpeg 注进 /tmp（不改镜像、不联网装包）
./gifcap.sh grab -H win -c CONTAINER --ffmpeg ./ffmpeg-linux-amd64 -n 24 -i 0.4 -o demo.gif
```

## 体积控制

GIF 体积 ≈ 帧数 × 分辨率 × 调色板。按这个顺序砍：

```bash
./gifcap.sh grab ... -n 16 -i 0.5 -w 640 --colors 64 -o small.gif   # 约 1-3 MB
./gifcap.sh grab ... -n 24 -i 0.4 -w 720 --colors 128 -o mid.gif    # 约 3-8 MB
./gifcap.sh grab ... --dither                                        # 过渡更顺，但更大
```

- `-n` 帧数、`-i` 间隔：总时长 = `n × i`。界面演示 8-12 fps 就够，不必 30。
- `-w 640`：README 里 `<img width="860">` 那种用法，720 够；再大只是浪费。
- `--colors 64`：扁平 UI 足够；有照片/渐变才上 128 或 256。
- 关掉抖动（默认关）通常能省 30-40%，代价是渐变出现色带。

## 单独用各部件

```bash
# 容器内直接取帧（不经过 gifcap.sh）
docker exec -it CONTAINER sh -s -- -n 24 -i 0.4 -o /tmp/cap < remote_capture.sh

# 容器内 CDP：先看有没有可连的 target
docker exec CONTAINER python3 /tmp/cdp_capture.py --list
docker exec CONTAINER python3 /tmp/cdp_capture.py -n 24 -i 0.4 -o /tmp/cap

# 本地把已有帧/视频转 GIF
python3 gifcap.py frames -i ./frames -o out.gif --fps 8 --width 720 --colors 128
python3 gifcap.py video  -i rec.mp4   -o out.gif --fps 10 --width 720 --start 1.5 --dur 6
```

## 踩过的坑

1. **Windows OpenSSH 的默认 shell 是 `cmd.exe`**。`ssh host "cmd 'a b'"` 里的单引号
   不是引号，`|`、`>`、`&&` 会在 Windows 侧被解释。所以远端命令行一律不含元字符；
   要复杂逻辑就把脚本经 stdin 送进容器的 `sh -s`。
2. **`docker ps --format` 的值里不能有空格或 `|`**。ssh 会把参数用空格拼成一行，
   加了引号也会丢。用 `~~` 这种不含元字符的分隔符。
3. **别指望 Windows 上的 `scp` 回传**：需要 sshd 启用 sftp 子系统，很多机器没开。
   本工具用 `ssh host docker exec C tar -cf -` 直接流到本地，不落 Windows 磁盘。
4. **容器 `/tmp` 可能 `noexec`**。注入 ffmpeg 后 `chmod +x` 成功但执行报 permission denied
   就是它；改放 `/dev/shm` 或直接走 `--mode cdp`。
5. **`cmd < file` 会盖掉管道**。`{ echo env; cat script; } | sh -s` 是对的，
   `echo env | sh -s < script` 里 `<` 优先，`echo` 那行直接丢了。
6. **CDP 要 `--remote-allow-origins=*`**。新版 Chrome 不给这个参数，WebSocket 握手会被拒。
7. **`Page.startScreencast` 是推送式**，帧不来时 `recv` 会一直阻塞。客户端已把 socket
   超时压到 1 秒并按时长退出，不会挂死。
8. **Xvfb 的默认几何**探测不到就按 `1280x800+0+0` 兜底；实际不符时用 `-g` 显式指定，
   否则 `x11grab` 会报 `Cannot open display` 或抓到黑边。

## 合规边界

- 取样只读：不 `docker commit`、不 `docker cp` 覆盖容器内文件、不动容器进程。
- 不抓取、不落盘任何凭据、cookie、账号原始标识。
- 素材来自容器内画面时，按 `AGENT.md` 的发布铁律处理：先预览，再由 操作者 批准。
