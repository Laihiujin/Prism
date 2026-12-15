# Prism 云端镜像。
# 浏览器：Playwright Firefox（发布 / 创作者中心）+ 项目 Fingerprint Chromium（登录二维码）。
# 不安装、不启用 Chrome for Testing。
#
# 国内构建加速：默认值全走官方源，CI/境外不受影响；国内网络传下面这组 build-arg 即可
# （实测 npmmirror 6.3MB/s vs 官方 0.8MB/s，github codeload 常超时）：
#   --build-arg NPM_REGISTRY=https://registry.npmmirror.com
#   --build-arg NODE_DIST_MIRROR=https://mirrors.aliyun.com/nodejs-release
#   --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple
#   --build-arg GITHUB_TARBALL_PROXY=https://gh-proxy.com   # 可选，代理 codeload.github.com
# 一并传给对应 stage：frontend / hermes-web 吃 NPM_REGISTRY，最终 stage 吃其余。

ARG BASE_IMAGE_PREFIX=
ARG NPM_REGISTRY=https://registry.npmjs.org
ARG GITHUB_TARBALL_PROXY=

FROM ${BASE_IMAGE_PREFIX}node:22-bookworm AS frontend
ARG NPM_REGISTRY
WORKDIR /src/prism_frontend
COPY prism_frontend/package.json prism_frontend/package-lock.json ./
# 只在非官方源时改 registry，避免给官方构建多写一层配置
RUN if [ "$NPM_REGISTRY" != "https://registry.npmjs.org" ]; then \
        npm config set registry "$NPM_REGISTRY" --location=global; \
    fi \
    && npm ci
COPY prism_frontend/ ./
ENV NEXT_TELEMETRY_DISABLED=1 \
    NODE_OPTIONS=--max-old-space-size=4096 \
    PRISM_INTERNAL_BACKEND_URL=http://backend:7000 \
    PRISM_BACKEND_URL=http://backend:7000 \
    PRISM_CMS_URL=http://cms:8441 \
    PRISM_BACKEND_PORT=7000
RUN npm run build \
    && test -d .next/standalone \
    && test -d .next/static

FROM ${BASE_IMAGE_PREFIX}node:22-bookworm AS hermes-web
ARG HERMES_REV=71f8c60f6a6ab8f2fab1e4d5c22d6dd9c856b63e
ARG NPM_REGISTRY
ARG GITHUB_TARBALL_PROXY
WORKDIR /src
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl tar \
    && rm -rf /var/lib/apt/lists/* \
    && url="https://codeload.github.com/NousResearch/hermes-agent/tar.gz/${HERMES_REV}" \
    && if [ -n "$GITHUB_TARBALL_PROXY" ]; then url="${GITHUB_TARBALL_PROXY}/https://codeload.github.com/NousResearch/hermes-agent/tar.gz/${HERMES_REV}"; fi \
    && for attempt in 1 2 3 4 5; do \
         curl -fL --retry 3 --retry-delay 2 -A 'prism-docker' -o /tmp/hermes.tar.gz "$url" && break; \
         sleep $((attempt * 5)); \
       done \
    && test -s /tmp/hermes.tar.gz \
    && tar -xzf /tmp/hermes.tar.gz -C /src \
    && rm /tmp/hermes.tar.gz \
    && mv /src/hermes-agent-* /src/hermes-agent
WORKDIR /src/hermes-agent
ENV NODE_OPTIONS=--max-old-space-size=4096
RUN if [ "$NPM_REGISTRY" != "https://registry.npmjs.org" ]; then \
        npm config set registry "$NPM_REGISTRY" --location=global; \
    fi \
    && npm install --workspace web \
    && npm run build -w web \
    && if [ ! -f hermes_cli/web_dist/index.html ]; then \
         if [ -d web/dist ]; then mkdir -p hermes_cli/web_dist && cp -a web/dist/. hermes_cli/web_dist/; fi; \
       fi \
    && test -f hermes_cli/web_dist/index.html \
    && npm ci --include=dev --workspace ui-tui --no-audit --no-fund \
    && npm run build --workspace ui-tui \
    && mkdir -p hermes_cli/tui_dist \
    && cp ui-tui/dist/entry.js hermes_cli/tui_dist/entry.js

FROM ${BASE_IMAGE_PREFIX}python:3.11-bookworm
ARG TARGETARCH
ARG WEBUI_REV=e168b67e4278df618d1cab61fdb3a8dc55b29a81
ARG NPM_REGISTRY=https://registry.npmjs.org
ARG NODE_DIST_MIRROR=https://nodejs.org/dist
ARG GITHUB_TARBALL_PROXY=
# 国内网络下 files.pythonhosted.org 常读超时：传 --build-arg PIP_INDEX_URL=<镜像源> 即启用；
# 不传就不写 /etc/pip.conf，CI（GitHub Actions）仍走官方源。
ARG PIP_INDEX_URL=
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore \
    PRISM_APP_ROOT=/app \
    PRISM_ENV=production \
    PRISM_RUNTIME_DATA_DIR=/opt/prism/seed-runtime \
    PLAYWRIGHT_BROWSERS_PATH=/opt/prism/seed-runtime/components/browsers/patchright/versions/current \
    PLAYWRIGHT_HEADLESS=true \
    PLAYWRIGHT_AUTO_INSTALL=0 \
    PRISM_CHROMIUM_SANDBOX=auto \
    PYTHONPATH=/app/prism_backend \
    PATH=/opt/node/bin:$PATH \
    NODE_ENV=production

# PRISM_CHROMIUM_SANDBOX 不写死 off：off 会让所有 Chromium 退化成 --no-sandbox
# （平台据此判定自动化）。auto = 由 launch_sandbox 按「真的能否 unshare userns」
# 自动判定；容器还需要 security_opt: seccomp=unconfined 才能真正开沙箱。

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git tar xz-utils tini build-essential pkg-config libffi-dev libssl-dev novnc websockify openbox x11-utils x11vnc xvfb xauth \
        xfwm4 picom plank thunar xfce4-terminal hsetroot desktop-file-utils dbus-x11 dconf-cli \
        fonts-dejavu-core fonts-noto-cjk adwaita-icon-theme \
    && rm -rf /var/lib/apt/lists/* \
    && arch="${TARGETARCH:-$(dpkg --print-architecture)}" \
    && node_arch="$(case "${arch}" in arm64) echo arm64 ;; *) echo x64 ;; esac)" \
    && curl -fsSL -o /tmp/node.tar.xz "${NODE_DIST_MIRROR}/v22.22.0/node-v22.22.0-linux-${node_arch}.tar.xz" \
    && tar -xJf /tmp/node.tar.xz -C /opt \
    && mv "/opt/node-v22.22.0-linux-${node_arch}" /opt/node \
    && rm /tmp/node.tar.xz \
    && node --version

WORKDIR /app
RUN if [ -n "$PIP_INDEX_URL" ]; then mkdir -p /etc/pip && echo "[global]" > /etc/pip.conf && echo "index-url = $PIP_INDEX_URL" >> /etc/pip.conf && echo "timeout = 120" >> /etc/pip.conf && echo "retries = 5" >> /etc/pip.conf && cat /etc/pip.conf; fi
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && python -m playwright install-deps firefox chromium \
    && mkdir -p "$PLAYWRIGHT_BROWSERS_PATH" \
    && python -m playwright install firefox

COPY --from=hermes-web /src/hermes-agent /opt/hermes-agent
COPY deploy/docker/patch-hermes-empty-sessions.py /tmp/patch-hermes-empty-sessions.py
RUN python /tmp/patch-hermes-empty-sessions.py /opt/hermes-agent/hermes_state_sessions.py
# Hermes' local gateway control socket imports aiohttp even without chat platforms.
# New upstream releases only declare it as a core dependency on Python 3.14+.
RUN url="https://codeload.github.com/nesquena/hermes-webui/tar.gz/${WEBUI_REV}" \
    && if [ -n "$GITHUB_TARBALL_PROXY" ]; then url="${GITHUB_TARBALL_PROXY}/https://codeload.github.com/nesquena/hermes-webui/tar.gz/${WEBUI_REV}"; fi \
    && for attempt in 1 2 3 4 5; do \
         curl -fL --retry 3 --retry-delay 2 -A 'prism-docker' -o /tmp/webui.tar.gz "$url" && break; \
         sleep $((attempt * 5)); \
       done \
    && test -s /tmp/webui.tar.gz \
    && tar -xzf /tmp/webui.tar.gz -C /opt \
    && mv /opt/hermes-webui-* /opt/hermes-webui \
    && rm /tmp/webui.tar.gz \
    && python -m venv /opt/hermes-venv \
    && /opt/hermes-venv/bin/pip install --upgrade pip \
    && /opt/hermes-venv/bin/pip install --no-cache-dir -e '/opt/hermes-agent[mcp]' 'aiohttp==3.14.5' \
    && /opt/hermes-venv/bin/pip install --no-cache-dir -r /opt/hermes-webui/requirements.txt

# 统一钉住 websockets 版本，避免与上游依赖冲突
RUN pip install --no-cache-dir "websockets==15.0.1" \
    && /opt/hermes-venv/bin/pip install --no-cache-dir "websockets==15.0.1"

# npm registry 写进镜像：上面的 stage 只影响构建期，最终 stage 从不跑 npm，
# 所以 /root/.npmrc 不存在；容器里 hermes 装插件/技能时仍会走官方源（国内很慢）。
# 与构建期同一个 build-arg 驱动，官方源时不留配置。
RUN if [ "$NPM_REGISTRY" != "https://registry.npmjs.org" ]; then \
        npm config set registry "$NPM_REGISTRY" --location=global; \
    fi

# hermes CLI：只把 venv 里的 hermes 软链到 /usr/local/bin，不把 /opt/hermes-venv/bin 整体加进
# PATH。整体前插会让 python/pip 被 venv 抢走，而 run-backend.sh / run-worker.sh 用裸 python 起
# Prism，venv 里没有 celery/redis/sqlalchemy/playwright，服务会直接起不来。
# .install_method 标成 docker：代码树是 tarball 解包，无 .git 也无安装印，否则 hermes 回落成
# unknown 并建议 git 更新（在镜像里必失败）；标成 docker 后 hermes update 提示 docker pull。
RUN ln -sf /opt/hermes-venv/bin/hermes /usr/local/bin/hermes \
    && printf 'docker\n' > /opt/hermes-agent/.install_method \
    && hermes --version \
    && touch /opt/hermes-venv/.hermes-runtime-ready

# Chromium install only needs this script and PRISM_RUNTIME_DATA_DIR; keep it before COPY . for layer cache.
COPY deploy/docker/install-project-chromium.py /tmp/install-project-chromium.py
# GITHUB_TARBALL_PROXY 只在这一层生效，不写进镜像 ENV，免得运行时误以为该代理仍然可用。
RUN arch="${TARGETARCH:-$(dpkg --print-architecture)}" \
    && if [ "${arch}" = "amd64" ]; then \
        GITHUB_TARBALL_PROXY="${GITHUB_TARBALL_PROXY}" python /tmp/install-project-chromium.py; \
    else \
        echo "skipping fingerprint-chromium on ${arch} (upstream provides x86_64 only)"; \
    fi \
    && rm -f /tmp/install-project-chromium.py

COPY deploy/docker/prism-chrome-external-protocol.json /etc/opt/chrome/policies/managed/prism-chrome-external-protocol.json
COPY . /app
# Windows 检出默认 core.autocrlf=true，脚本带 CRLF 进镜像会让 bash 报 `set: pipefail: invalid option`。
# 构建层统一剥 CR，免得必须从 LF 快照构建。 # CONVERT_CRLF_SHELL
RUN find /app -type f \( -name '*.sh' -o -name '*.bash' \) -exec sed -i 's/$//' {} +
COPY --from=frontend /src/prism_frontend/.next/standalone /opt/frontend
COPY --from=frontend /src/prism_frontend/.next/static /opt/frontend-static
COPY --from=frontend /src/prism_frontend/public /opt/frontend-public

RUN TARGETARCH="${TARGETARCH:-$(dpkg --print-architecture)}" python - <<'PY'
import os, sys
sys.path.insert(0, "/app/prism_backend")
os.environ["PRISM_RUNTIME_DATA_DIR"] = "/opt/prism/seed-runtime"
from tools.project_browsers import installed_browsers
browsers = installed_browsers()
kinds = {item["kind"] for item in browsers}
print(browsers)
required = {"firefox", "chromium"} if os.environ.get("TARGETARCH", "amd64") == "amd64" else {"firefox"}
if not required.issubset(kinds):
    raise SystemExit(f"project browsers incomplete: {kinds} (required {required})")
for item in browsers:
    path = item["executablePath"].replace("\\", "/").lower()
    if "chrome-for-testing" in path or "/chromium-" in path or "/chromium_headless_shell-" in path:
        raise SystemExit(f"disabled browser layout: {item['executablePath']}")
PY

WORKDIR /app
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-c", "print('prism image ready')"]
