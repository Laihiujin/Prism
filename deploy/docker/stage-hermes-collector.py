"""Build a local, read-only bot variant from the pinned internal ZIP."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

PIN = "c22b65f6a8b5c872e92f2cdc79c2b03269f88782fc5f60410b58177a83746f89"
HOSTS = {
    "weibo": ["e.weibo.com", "weibo.com", "dss.sc.weibo.com"],
    "douyin": ["creator.douyin.com"],
    "bilibili": ["member.bilibili.com", "space.bilibili.com"],
    "wechat": ["mp.weixin.qq.com"],
    "channels": ["channels.weixin.qq.com"],
    "xiaohongshu": ["creator.xiaohongshu.com"],
}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def stage(archive, root, platform, slot):
    raw = archive.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError("archive does not match the reviewed release")
    with ZipFile(archive) as source:
        m = json.loads(source.read("manifest.json"))
        script = source.read("worker.js").decode("utf-8-sig")
    if m["version"] != "1.2.1" or m["manifest_version"] != 3:
        raise ValueError("unexpected extension version")
    ext_id = hashlib.sha256(base64.b64decode(m["key"], validate=True)).hexdigest()[:32]
    ext_id = ext_id.translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
    # The variant never copies the package's collectorKey or original popup.
    worker = script[:script.index("async function applySchedule(")]
    worker = worker.replace("importScripts('default-config.js');", "")
    worker = worker.replace("const DEFAULT_CFG = globalThis.PRISM_DEFAULT_CONFIG || {};", "")
    start = worker.index("async function apiFetch(")
    end = worker.index("\n}", start) + 2
    worker = worker[:start] + worker[end:]
    sig = "async function runDirectCollect({endpoint, collectorKey, platforms, windowId, triggerLabel = '', dryRun = false}) {"
    assert worker.count(sig) == 1
    worker = worker.replace(sig, "async function runDirectCollect({platforms, windowId, triggerLabel = ''}) {\n  const dryRun = true;")
    # Drop the database-write branch, not just its caller. Do not persist raw diagnostics.
    start = worker.index("        if (dryRun) {", worker.index("async function runDirectCollect("))
    end = worker.index("      } catch (err)", start)
    worker = worker[:start] + """        results.push({platform, ok: true, worksCount: payload.works.length,
          dailyCount: (payload.daily || []).length});
""" + worker[end:]
    worker = worker.replace("results.push({platform, ok: false, error: err?.message || String(err)});",
                            "results.push({platform, ok: false, error: '未获取到数据，请检查授权页面和登录状态'});")
    worker = worker.replace("const summaryText = formatSummaryText(results, triggerLabel, dryRun);",
                            "const summaryText = JSON.stringify(results);")
    assert "/openapi/brand/official-media/" not in worker and "collectorKey" not in worker
    platforms = list(HOSTS) if platform == "all" else [platform]
    worker += f"""
const BOT_PLATFORMS = {json.dumps(platforms)};
chrome.runtime.onMessage.addListener((message, sender, reply) => {{
  const expected = chrome.runtime.getURL('prism-bot.html');
  if (sender.id !== chrome.runtime.id || sender.url?.split('?')[0] !== expected ||
      message?.type !== 'PRISM_DRY_RUN' || !BOT_PLATFORMS.includes(message.platform) ||
      !Number.isInteger(message.windowId)) {{
    reply({{ok:false,error:'操作不允许'}});
    return false;
  }}
  runDirectCollect({{platforms:[message.platform],windowId:message.windowId}})
    .then(result => {{
      const first = result.results?.[0];
      reply({{ok:first?.ok === true, works:first?.worksCount ?? 0, days:first?.dailyCount ?? 0}});
    }})
    .catch(() => reply({{ok:false}}));
  return true;
}});
"""
    meta = {"id": ext_id, "platform": platform, "platforms": platforms, "slot": slot, "mode": "dry-run"}
    manifest = {k: m[k] for k in ("manifest_version", "version", "key")}
    manifest.update({
        "name": "Prism 官媒采集器 (Bot 只读)",
        "permissions": ["storage", "tabs", "scripting"],
        "host_permissions": ["https://" + host + "/*" for p in platforms for host in HOSTS[p]],
        "background": {"service_worker": "worker.js"},
        "action": {"default_popup": "prism-bot.html"},
    })
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    bundle = root / "extension"
    bundle.mkdir(mode=0o700)
    write_json(bundle / "manifest.json", manifest)
    write_json(bundle / "prism-collector-scope.json", meta)
    (bundle / "worker.js").write_text(worker, encoding="utf-8", newline="\n")
    (bundle / "prism-bot.html").write_text("""<!doctype html><meta charset="utf-8">
<title>Prism 官媒只读试采</title><h1>官媒只读试采</h1>
<p id="scope"></p><label>平台 <select id="platform"><option value="">请选择</option></select></label>
<button id="run" disabled>试采，不同步</button>
<pre id="result" aria-live="polite"></pre><script src="prism-bot.js"></script>
""", encoding="utf-8")
    (bundle / "prism-bot.js").write_text(f"""'use strict';
const platforms = {json.dumps(platforms)};
const run = document.getElementById('run');
const select = document.getElementById('platform');
document.getElementById('scope').textContent = platforms.join(' / ');
for (const p of platforms) select.add(new Option(p, p));
select.addEventListener('change', () => {{run.disabled = !platforms.includes(select.value);}});
const requested = new URLSearchParams(location.search).get('platform');
if (platforms.includes(requested)) {{select.value = requested; run.disabled = false;}}
else if (platforms.length === 1) {{select.value = platforms[0]; run.disabled = false;}}
run.addEventListener('click', async () => {{
  const platform = select.value;
  if (!platforms.includes(platform)) return;
  run.disabled = true;
  const result = document.getElementById('result');
  result.textContent = '正在试采，未写入妙搭';
  try {{
    const win = await chrome.windows.getCurrent();
    const answer = await chrome.runtime.sendMessage({{type:'PRISM_DRY_RUN',platform,windowId:win.id}});
    result.textContent = answer?.ok ? `试采成功：作品 ${{answer.works}}，日报 ${{answer.days}} 天；未写入妙搭` : '未完成，请检查当前窗口的平台登录';
  }} catch {{result.textContent = '未完成，请检查扩展和平台登录';}}
  finally {{run.disabled = !platforms.includes(select.value);}}
}});
""", encoding="utf-8")
    # JSON is valid Compose YAML too, and avoids host-shell quoting differences.
    slots = range(1, 5) if slot == "all" else [slot]
    compose = {"services": {f"hermes-bot-{i}": {
        "volumes": [{"type": "bind", "source": bundle.resolve().as_posix(), "target": "/opt/prism/internal-collector", "read_only": True}],
        "environment": {"PRISM_COLLECTOR_ROOT": "/opt/prism/internal-collector"},
    } for i in slots}}
    write_json(root / "compose.collector.json", compose)
    print(f"Staged internal Bot {slot}, {platform}, mode=dry-run: {root.resolve()}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("archive", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--platform", choices=[*sorted(HOSTS), "all"], required=True)
    p.add_argument("--slot", choices=["1", "2", "3", "4", "all"], required=True)
    a = p.parse_args()
    stage(a.archive, a.output, a.platform, a.slot)
