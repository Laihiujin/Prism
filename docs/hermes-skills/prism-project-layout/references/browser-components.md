# 浏览器组件目录与解析（项目内嵌专用）

一条铁律：Prism 启动的浏览器必须来自项目组件目录，不得使用系统浏览器。

## 目录结构

```text
runtime-data/components/browsers/
├── active.json                        # 全局唯一 active（kind + executablePath + provider）
├── hibbiki-chromium-win64/
│   ├── current.json                   # {"version": "v155..."}
│   └── versions/<ver>/                # 目录含 manifest.json
│       └── Chrome-bin/chrome.exe
├── winchrome/versions/<ver>/…/chrome.exe
├── fingerprint-chromium/versions/<ver>/…/chrome.exe
├── helium-windows/versions/<ver>/…/chrome.exe
└── patchright/versions/current/
    ├── firefox-<build>/firefox/firefox.exe    # patchright 自带 Firefox（项目组件）
    └── chromium-* / chromium_headless_shell-*  # = Chrome for Testing build，已禁用
```

`versions/<ver>/manifest.json` 的 `executableRelativePath` 是唯一可靠的二进制相对路径
（Hibbiki 是 `Chrome-bin\chrome.exe`，ungoogled 系是 `<解压目录>\chrome.exe`）。
`.staging` 后缀目录是未完成安装，一律跳过。

## 平台选择文件

`runtime-data/platform-browser-preferences.json`，形如
`{"douyin": "firefox", "kuaishou": "chromium", "channels": "firefox", ...}`。
取值支持三种：`auto`、`chromium`/`firefox`（该引擎的默认组件）、
`browser:<provider>@<version>`（固定到具体组件，id 与 `project_browsers.installed_browsers()` 一致）。
`PUT /api/v1/system/browser-runtime/platform-preferences` 用 `resolve_browser_id` 校验，
未安装的组件 id 返回 400。解析优先级：平台固定组件 → 引擎默认组件 →
（`auto`/未设置）当前 active 组件 → 平台默认引擎（chromium）→ 报错。
前端选项数据源：`GET /api/v1/system/browser-runtime/available-browsers`
（`browsers[]` + `platformPreferences` + `platformEffective` + `disabledProviders` + `allowLocalBrowsers`）。

设置页只有一处浏览器版本入口：「平台浏览器偏好」（每个平台下拉里列出全部已安装组件，
外加 `auto`/`chromium`/`firefox`）。原「选择浏览器版本」全局单选卡片已移除——
它只读单个 active 组件，下拉里永远只有一行，与平台偏好重复且不完整。

`platformEffective[<平台>]` 给出该平台**实际会启动**的组件（`id`/`name`/`kind`/
`executablePath`/`matchesPreference`/`explicit`），设置页用它显示"当前生效"，
只有与所选不一致时才提示"已回退"。`explicit === false` 表示该平台还没单独设置、
沿用了当前 active 组件。

## 解析入口（改浏览器行为要同步改的地方）

| 文件 | 作用 |
|---|---|
| `tools/project_browsers.py` | **唯一解析来源**：候选枚举、禁用项过滤、按平台解析、`available_browsers()` |
| `myUtils/browser_context.py` | `resolve_browser_launch_opts` / `launch_optional_browser`：只启动解析到的项目组件，失败不换浏览器 |
| `fastapi_app/services/browser_backend.py` | `PatchrightBackend._resolve_local_browser`：发布走平台偏好，创作者中心走 `resolve_for_creator_center` |
| `myUtils/automation_context_factory.py` | `create_context_with_policy`：登录用 `engine_override`，创作者中心用 `creator_center=True`；缺组件抛错 |
| `config/conf.py` | `LOCAL_CHROME_PATH` 初始化，已改为只接受项目内组件；配置指向系统/失效路径时自动改成组件路径 |
| `utils/chrome_detector.py` | `list_detected_browsers` 的 `source`（`system` / `repo`） |
| `fastapi_app/api/v1/system/router.py` | `/browser-runtime/*`：status、platform-preferences、install/apply/uninstall |
| `tools/browser_provider_registry.py` | provider 目录表 + `active_provider_executable(kind)` |
| `tools/browser_components.py` | 组件安装/卸载/路径探测 |

扫描候选里出现 `chrome-for-testing`、`patchright/versions/current/chromium-*` 时，
安装、解析、前端下拉都必须剔除，而不只是「排序靠后」。

固化后的行为（改这些要同步更新本文件）：

- `install_component('chromium'|'chrome-for-testing')`、`apply_provider('chromium')` 返回 `chrome_for_testing_disabled`。
- `apply_local_browser()` 返回 `local_browser_disabled`，除非显式 `PRISM_ALLOW_LOCAL_BROWSERS=1`。
- `PatchrightBackend._resolve_local_browser(platform)` 按账号所属平台解析；无组件时报错，不回落系统浏览器。`creator_center=True` 时改走 `resolve_for_creator_center`。
- `utils/chrome_detector.list_detected_browsers()` 只返回 `source=component` 条目，系统浏览器不再出现在候选里。
- 登录（扫码、短信、手动登录页）固定项目内 Chromium 的临时上下文。发布走平台偏好。创作者中心走 `creator_center`（默认 firefox）；组件变化时保存接口会关闭已打开的创作者中心会话。
- Windows 默认关闭沙箱（`chromium_sandbox=false`，驱动追加恰好一份 `--no-sandbox`，args 里不写第二份）。Firefox 同时把内容/GPU 沙箱级别设为 0，并在 driver `start()` 前设置 `MOZ_DISABLE_*_SANDBOX`。macOS 与具备 user namespace 的 Linux 保持沙箱，不写这些关闭标记。`PRISM_CHROMIUM_SANDBOX=on` 可强制开启。

## Agent 入口（MCP / CLI / tool-catalog 共用）

| 工具 | 参数 | 作用 |
|---|---|---|
| `list_available_browsers` | 无 | 已装组件（id/provider/version/kind/executablePath）、各平台选择、`disabledProviders`、`allowLocalBrowsers` |
| `set_platform_browser_preferences` | `preferences: {平台: auto\|chromium\|firefox\|browser:<id>}` | 写平台偏好，未安装 id 由后端 400 拒绝 |
| `apply_browser_provider` | `provider_id`（如 `hibbiki-chromium-win64`） | 设为全局 active；`chromium`/`chrome-for-testing` 被拒 |

调用方式：MCP 直接 tools/call（宿主缓存旧 schema 时用 `prism_invoke_tool`）；
CLI `prism tool invoke list_available_browsers --json '{}'`；
API `POST /api/v1/tool-catalog/list_available_browsers`。
实现在 `prism_backend/utils/browser_tools.py`（\(@prism_tool 纯 AST 扫描，新增后 MCP 无需重启）。

## 校验口令

改完先跑一遍再声称生效（系统 python 缺依赖，一律用项目解释器）：

```bash
./prismenv/python.exe -c "import sys;sys.path.insert(0,'prism_backend');from tools import project_browsers as pb;print([b['id'] for b in pb.installed_browsers()]);print(pb.default_executable('chromium')['id'], pb.default_executable('firefox')['id']);print(pb.resolve_for_platform('douyin')['id'])"
```

同时验证 `PatchrightBackend._resolve_local_browser('<platform>')` 返回的 path 在组件目录内。

再 `get_browser_runtime` 确认 `providerRegistry.active.executablePath` 落在
`runtime-data/components/browsers/` 内；只有 status 变了不算，要实际起一次会话验证。
