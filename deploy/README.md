# 部署与启动入口

当前 Windows 推荐入口是根目录的 `start.bat`，停止服务使用 `stop.bat`。
`scripts/compat/deploy.cmd` 与 `scripts/compat/deploy.ps1` 保留为兼容入口，默认也执行相同的启动流程。
启动器会检查并补齐运行环境，再执行 `bootstrap.py start`；成功后打开前端页面。

## 日志

- `logs/startup-error.log`：失败摘要。
- `runtime-data/installation.log`：安装、环境检查与服务启动的详细输出。
- `prism_backend/logs/`：后端日志。

## 旧部署工具

本目录保留独立部署编排器和 Web UI 源码。兼容入口 `scripts/compat/deploy.cmd` 不直接调用它们，
也不会默认打开 `127.0.0.1:8440`。已有 Python 环境时，可从项目根目录手动运行：

```powershell
.\prismenv\python.exe deploy\deploy.py plan
.\prismenv\python.exe deploy\deploy.py status
.\prismenv\python.exe deploy\deploy.py webui
```

`plan` 只检查环境；`status` 查看状态；`webui` 启动旧部署界面。
需要修改环境或重启服务时，先阅读 `deploy.py` 对应子命令。
Web UI 默认仅绑定本机地址。