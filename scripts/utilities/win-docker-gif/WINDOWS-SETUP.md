# Windows 侧准备（一次性）

macOS 侧要能 `ssh win` 进去跑 `docker`。三件事。

## 1. 开 OpenSSH Server

管理员 PowerShell：

```powershell
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Start-Service sshd
Set-Service sshd -StartupType Automatic
New-NetFirewallRule -Name sshd -DisplayName 'OpenSSH Server' `
  -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22
```

验证（在 Windows 自己身上）：

```powershell
Get-Service sshd
ssh localhost whoami
```

## 2. 公钥登录（免密码）

macOS 侧：

```bash
ssh-keygen -t ed25519 -f ~/.ssh/win_ed25519 -N ''    # 已有可跳过
cat ~/.ssh/win_ed25519.pub
```

Windows 侧，**注意权限**——这是最常见的失败点：

```powershell
$key = 'ssh-ed25519 AAAA...你的公钥...'
$f = "$env:ProgramData\ssh\administrators_authorized_keys"
Add-Content -Path $f -Value $key
# 只有 Administrators 和 SYSTEM 能读写，否则 sshd 拒绝使用该文件
icacls $f /inheritance:r
icacls $f /grant "Administrators:F"
icacls $f /grant "SYSTEM:F"
```

普通用户则写 `$env:USERPROFILE\.ssh\authorized_keys`，同样收紧 ACL：

```powershell
icacls "$env:USERPROFILE\.ssh\authorized_keys" /inheritance:r
icacls "$env:USERPROFILE\.ssh\authorized_keys" /grant "${env:USERNAME}:F"
```

macOS 侧 `~/.ssh/config`：

```
Host win
    HostName 192.168.1.50          # 换成实际 IP
    User laihiujin
    IdentityFile ~/.ssh/win_ed25519
    IdentitiesOnly yes
    ServerAliveInterval 15
```

验证：

```bash
ssh win docker ps
```

## 3. 确认默认 shell 不影响工具

```bash
ssh win 'echo %COMSPEC%'     # cmd.exe → 本工具已按无引号命令设计，可直接用
ssh win 'echo $PSVersionTable.PSVersion'   # PowerShell → 同样可用
```

如果 `ssh win docker ps` 报 `docker: command not found`，说明 docker CLI 不在该用户的 PATH：

```powershell
# 通常在这里，确认后加进 PATH 或直接用绝对路径
& "$env:ProgramFiles\Docker\Docker\resources\bin\docker.exe" ps
```

## 4. 常见报错对照

| 现象 | 原因 | 处理 |
|---|---|---|
| `Permission denied (publickey)` | authorized_keys 的 ACL 太宽 | 按上面 `icacls` 收紧 |
| `docker: command not found` | 非管理员用户看不到 Docker CLI | 加 PATH，或用绝对路径 |
| `error during connect: ... docker_engine` | 该用户不在 `docker-users` 组 | `net localgroup docker-users USER /add`，重登 |
| `scp: subsystem request failed` | sshd 没启用 sftp 子系统 | 本工具不走 scp，无需处理；要用 scp 则检查 `sshd_config` 的 `Subsystem sftp` |
| 命令里的 `'...'` 没生效 | cmd.exe 不认单引号 | 本工具已避免；自己写时改用无引号命令或 PowerShell `-EncodedCommand` |

## 5. 拿一个 Linux 静态 ffmpeg（备用）

容器里没 ffmpeg 时用。在 macOS 上取，再 `--ffmpeg` 注入：

```bash
curl -fsSL -o ffmpeg-linux-amd64 \
  https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz
tar -xf ffmpeg-linux-amd64 && mv ffmpeg-*-static/ffmpeg . && rm -rf ffmpeg-*-static ffmpeg-linux-amd64
chmod +x ffmpeg
```

ARM64 容器（Windows 上少见，但 WSL 里可能有）：

```bash
# 换 arm64 构建：ffmpeg-release-arm64-static.tar.xz
```

注入后容器 `/tmp/ffmpeg` 就能跑，镜像不用重建。
若 `/tmp` 挂载带 `noexec`，`chmod +x` 后会报 permission denied，改用 `/dev/shm`。
