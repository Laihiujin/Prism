# 兼容启动入口

旧根目录的 `deploy.cmd`、`deploy.ps1`、`deploy.sh` 已集中到这里。
Windows 日常启动请用根目录 `start.bat`，停止请用 `stop.bat`。
macOS 使用根目录 `start-mac.sh` 和 `stop.sh`。
这里的兼容脚本仍调用相同启动流程，不提供独立部署模式。
