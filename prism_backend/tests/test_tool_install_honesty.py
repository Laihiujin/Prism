"""安装接口不能「假成功」：命令没跑、或跑完没装上，都必须如实报错。

回归现场（2026-11-22）：界面上 computer-use-linux 弹出「安装完成」，卡片却仍是
「未安装」。根因是 install_path 为空时被当成「外部应用」，直接返回安装完成，
install_cmd（npm install -g）从未执行——接口 0.1s 就返回，而真实安装要 15s。
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi_app.services import tool_registry as tr


def _make_tool(*, install_cmd="", install_url="", check="command -v zz-fake-tool"):
    """复刻「全局安装工具」的形状：install_path 为空，靠 check 判定装没装。"""
    return tr.DevTool(
        id="zz-fake-tool", name="zz-fake-tool", type="mcp", repo="", description="",
        install_path="", install_cmd=install_cmd, check=check, install_url=install_url,
    )


class _Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class ToolInstallHonestyTests(unittest.TestCase):
    def _run_recorder(self, *, installed_after_install: bool):
        """记录每条 shell 命令；只有 check 命令按需要返回成功/失败。"""
        commands = []
        tool_box = {}

        def fake_run(cmd, **kwargs):
            commands.append(cmd)
            if tool_box["tool"].check in str(cmd):
                # check 命令：安装之前一律失败，安装之后看参数
                if "npm" in " ".join(commands):
                    return _Result(0 if installed_after_install else 1)
                return _Result(1)
            return _Result(0)

        return commands, fake_run, tool_box

    def test_global_install_runs_the_command(self):
        """有 install_cmd 就必须真的执行它，不能被当成外部应用跳过。"""
        tool = _make_tool(install_cmd="npm install -g zz-fake-tool")
        registry = tr.DevToolRegistry([tool])
        commands, fake_run, box = self._run_recorder(installed_after_install=True)
        box["tool"] = tool

        with patch.object(tr.subprocess, "run", side_effect=fake_run):
            result = registry.install("zz-fake-tool")

        self.assertTrue(result["success"])
        install_calls = [c for c in commands if "npm install" in str(c)]
        self.assertEqual(len(install_calls), 1, f"安装命令应恰好执行一次，实际命令序列 {commands}")

    def test_command_not_making_it_installed_is_an_error(self):
        """命令执行了但检测不到可执行文件：必须报错，不能回「安装完成」。"""
        tool = _make_tool(install_cmd="npm install -g zz-fake-tool")
        registry = tr.DevToolRegistry([tool])
        commands, fake_run, box = self._run_recorder(installed_after_install=False)
        box["tool"] = tool

        with patch.object(tr.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(RuntimeError) as ctx:
                registry.install("zz-fake-tool")
        self.assertIn("安装未完成", str(ctx.exception))
        self.assertTrue(any("npm install" in str(c) for c in commands))

    def test_missing_command_is_an_error(self):
        registry = tr.DevToolRegistry([_make_tool(install_cmd="", check="")])
        with self.assertRaises(RuntimeError) as ctx:
            registry.install("zz-fake-tool")
        self.assertIn("安装命令", str(ctx.exception))

    def test_already_installed_short_circuits(self):
        registry = tr.DevToolRegistry([_make_tool(install_cmd="npm install -g zz-fake-tool", check="true")])
        result = registry.install("zz-fake-tool")
        self.assertTrue(result["already"])

    def test_external_app_without_command_still_returns_install_url(self):
        """真正的「外部应用」（无命令、只有下载页）保持原行为。"""
        registry = tr.DevToolRegistry([_make_tool(install_cmd="", check="", install_url="https://example.com/dl")])
        with patch.object(tr, "open_url") as open_url:
            result = registry.install("zz-fake-tool")
        self.assertTrue(result["success"])
        open_url.assert_called_once_with("https://example.com/dl")

    def test_devtools_agent_desktop_and_scrapling_registered_safely(self):
        """agent-desktop 与 scrapling-mcp 必须使用共享 devtools 隔离目录，且禁止下载额外浏览器。"""
        registry = tr.DevToolRegistry()
        ad = registry.get("agent-desktop")
        sc = registry.get("scrapling-mcp")
        self.assertIsNotNone(ad)
        self.assertIsNotNone(sc)
        self.assertEqual(ad.storage_root, "devtools")
        self.assertEqual(sc.storage_root, "devtools")
        self.assertEqual(sc.type, "mcp")

        ad_cmd = ad._render_cmd(ad.install_cmd) or ""
        sc_cmd = sc._render_cmd(sc.install_cmd) or ""
        self.assertIn("--prefix", ad_cmd)
        self.assertIn("agent-desktop", ad_cmd)
        self.assertIn("-m venv", sc_cmd)
        self.assertIn("scrapling[ai]", sc_cmd)
        self.assertNotIn("scrapling install", sc_cmd)

    def test_devtools_empty_directory_does_not_report_installed(self):
        """devtools 隔离目录若只有空目录（安装中途失败），绝不能误报已安装。"""
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"PRISM_RUNTIME_DATA_DIR": tmp}):
                tool = tr.DevToolRegistry().get("scrapling-mcp")
                target = tool.target_path()
                target.mkdir(parents=True, exist_ok=True)
                self.assertEqual(target, Path(tmp) / "components" / "devtools" / "scrapling-mcp")
                self.assertFalse(tool.is_installed())

                # 卸载仅清理该独立目录
                out = tr.DevToolRegistry().uninstall("scrapling-mcp")
                self.assertTrue(out["success"])
                self.assertTrue(out["removed"])
                self.assertFalse(target.exists())

    def test_devtools_install_runs_and_verifies_binary(self):
        """agent-desktop / scrapling-mcp 安装必须真实执行命令并由 check 复核。"""
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"PRISM_RUNTIME_DATA_DIR": tmp}):
                for tool_id, marker in (("agent-desktop", "npm install"), ("scrapling-mcp", "scrapling[ai]")):
                    registry = tr.DevToolRegistry()
                    calls = []

                    def fake_run(cmd, **kwargs):
                        s = str(cmd)
                        calls.append(s)
                        if marker in s:
                            return _Result(0)
                        installed = any(marker in c for c in calls)
                        return _Result(0 if installed else 1)

                    with patch.object(tr.subprocess, "run", side_effect=fake_run):
                        res = registry.install(tool_id)
                    self.assertTrue(res["success"])
                    self.assertFalse(res["already"])
                    self.assertEqual(sum(1 for c in calls if marker in c), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)