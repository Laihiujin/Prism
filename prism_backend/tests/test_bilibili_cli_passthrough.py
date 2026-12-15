"""B站 biliup CLI 透传 --tid-v2 / --extra-fields：只走 CLI，冲突与非法输入报错，不改变原有路由。全部用假子进程，不联网。"""
import asyncio
import json
from datetime import datetime, timedelta

import pytest
from PIL import Image

from fastapi_app.services import material_labels
from fastapi_app.services.publish_tools import bilibili


def _handler(name):
    return next(spec.handler for spec in bilibili.SPECS if spec.name == name)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(material_labels, "file_id_for_path", lambda path: None)
    monkeypatch.setenv("PRISM_RUNTIME_DATA_DIR", str(tmp_path / "runtime"))


@pytest.fixture
def cli(monkeypatch):
    commands = []

    class Done:
        returncode = 0
        stdout = stderr = ""

    import uploader.bilibili_uploader.runtime as runtime
    monkeypatch.setattr(runtime, "run_biliup_command", lambda command, interactive=False: commands.append(command) or Done())
    return commands


@pytest.fixture
def lib(monkeypatch):
    calls = []

    async def fake_upload(*args, **kwargs):
        calls.append(args)
        return {"success": True}

    monkeypatch.setattr(bilibili, "_run_python_upload", fake_upload)
    return calls


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "v.mp4"
    path.write_bytes(b"0")
    return str(path)


def _publish(**kwargs):
    base = {"account_file": "a.json", "title": "t"}
    base.update(kwargs)
    return asyncio.run(_handler("publish_video_to_bilibili")(**base))


def _arg(command, flag):
    return command[command.index(flag) + 1]


def test_cli_receives_tid_v2_extra_fields_and_schedule_together(video, cli, lib):
    when = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M")
    result = _publish(file_path=video, tid=95, tid_v2=2102, extra_fields={"watermark": {"state": 0}}, schedule=when)
    assert lib == [] and len(cli) == 1
    command = cli[0]
    assert _arg(command, "--tid") == "95"
    assert _arg(command, "--tid-v2") == "2102"
    assert json.loads(_arg(command, "--extra-fields")) == {"watermark": {"state": 0}}
    assert int(_arg(command, "--dtime")) == int(datetime.strptime(when, "%Y-%m-%d %H:%M").timestamp())
    assert result["routing"]["native_page"] is False
    assert result["cli_forwarded"] == {"tid_v2": 2102, "extra_fields_keys": ["watermark"]}
    assert "未验证" in result["unverified"]


def test_extra_fields_json_string_is_accepted(video, cli, lib):
    _publish(file_path=video, tid=95, extra_fields='{"a": 1}')
    assert json.loads(_arg(cli[0], "--extra-fields")) == {"a": 1}
    assert "--tid-v2" not in cli[0]


def test_plain_cli_upload_unchanged(video, cli, lib):
    result = _publish(file_path=video, tid=95)
    assert "--tid-v2" not in cli[0] and "--extra-fields" not in cli[0]
    assert "cli_forwarded" not in result


@pytest.mark.parametrize("value", ["abc", -1, 0, 4294967296, True, "1.5"])
def test_invalid_tid_v2_rejected(video, cli, lib, value):
    with pytest.raises(ValueError, match="tid_v2"):
        _publish(file_path=video, tid=95, tid_v2=value)
    assert cli == [] and lib == []


@pytest.mark.parametrize("value", ["[1]", "{bad", "3", [1, 2], '"x"'])
def test_invalid_extra_fields_rejected(video, cli, lib, value):
    with pytest.raises(ValueError, match="extra_fields"):
        _publish(file_path=video, tid=95, extra_fields=value)
    assert cli == [] and lib == []


@pytest.mark.parametrize("key", ["dtime", "title", "tid", "tid_v2", "is_only_self", "copyright", "cover", "porder", "Title"])
def test_extra_fields_cannot_override_managed_fields(video, cli, key):
    with pytest.raises(ValueError, match="管理的字段"):
        _publish(file_path=video, tid=95, extra_fields={key: 1})
    assert cli == []


@pytest.mark.parametrize("payload", [{"cookie": "x"}, {"nested": {"access_token": "x"}}, {"csrf": "x"},
                                     {"note": "SESSDATA=abc"}, {"list": [{"bili_jct": "x"}]}])
def test_extra_fields_rejects_credentials_without_echoing_values(video, cli, payload):
    with pytest.raises(ValueError, match="凭据") as info:
        _publish(file_path=video, tid=95, extra_fields=payload)
    assert "abc" not in str(info.value) and cli == []


def test_tid_v2_and_category_conflict(video, cli, lib):
    with pytest.raises(ValueError, match="只能给一个"):
        _publish(file_path=video, tid=95, tid_v2=2102, category="科技数码")
    assert cli == [] and lib == []


def test_tid_v2_requires_legacy_tid(video, cli, lib):
    with pytest.raises(ValueError, match="旧分区 tid"):
        _publish(file_path=video, tid_v2=2102)


def test_tid_v2_with_ai_label_errors_instead_of_dropping(video, cli, lib):
    with pytest.raises(ValueError, match="原生投稿页") as info:
        _publish(file_path=video, tid=95, tid_v2=2102, content_labels=["ai_generated"])
    assert "暂不支持" in str(info.value) and "auto_declaration" not in str(info.value)
    assert cli == [] and lib == []


def test_tid_v2_without_labels_stays_on_cli(video, cli, lib):
    _publish(file_path=video, tid=95, tid_v2=2102)
    assert lib == [] and _arg(cli[0], "--tid-v2") == "2102"


@pytest.mark.parametrize("extra", [{"commercial": True, "commercial_tab": "其他", "commercial_industry": "x",
                                    "commercial_brand": "y", "commercial_form": "z"},
                                   {"native_page": True}, {"declaration": "含AI生成内容"}, {"hide_in_space": True}])
def test_passthrough_with_native_fields_errors(video, cli, lib, extra):
    with pytest.raises(ValueError, match="只走 biliup CLI"):
        _publish(file_path=video, tid=95, extra_fields={"a": 1}, **extra)
    assert cli == [] and lib == []


def test_passthrough_with_dual_covers_errors(video, cli, lib, tmp_path):
    wide = tmp_path / "w.png"
    Image.new("RGB", (1920, 1080)).save(wide)
    with pytest.raises(ValueError, match="只走 biliup CLI"):
        _publish(file_path=video, tid=95, tid_v2=2102, cover_landscape=str(wide))


@pytest.mark.parametrize("extra", [{"is_only_self": 1}, {"copyright": 2, "source": "s"}, {"dynamic": "d"}, {"no_reprint": 1}])
def test_passthrough_with_python_lib_fields_errors(video, cli, lib, extra):
    with pytest.raises(ValueError, match="python biliup 库"):
        _publish(file_path=video, tid=95, tid_v2=2102, **extra)
    assert cli == [] and lib == []


def test_passthrough_with_local_cover_errors(video, cli, lib, tmp_path):
    img = tmp_path / "c.png"
    Image.new("RGB", (1600, 1000)).save(img)
    with pytest.raises(ValueError, match="本地封面"):
        _publish(file_path=video, tid=95, tid_v2=2102, cover=str(img))


def test_http_cover_still_forwarded_with_passthrough(video, cli, lib):
    _publish(file_path=video, tid=95, tid_v2=2102, cover="https://i0.hdslb.com/x.jpg")
    assert _arg(cli[0], "--cover") == "https://i0.hdslb.com/x.jpg" and _arg(cli[0], "--tid-v2") == "2102"


def test_native_routes_unchanged_without_passthrough(video, cli, lib):
    _publish(file_path=video, category="科技数码", auto_declaration=False)
    _publish(file_path=video, tid=95, content_labels=["ai_generated"])
    assert cli == [] and len(lib) == 2


def test_multipart_and_draft_reject_passthrough(video):
    with pytest.raises(ValueError, match="tid_v2"):
        asyncio.run(_handler("publish_multipart_to_bilibili")(
            account_file="a.json", title="t", tid=95, files=[{"path": video}], tid_v2=2102))
    with pytest.raises(ValueError, match="extra_fields"):
        asyncio.run(_handler("save_draft_to_bilibili")(
            account_file="a.json", file_path=video, title="t", category="科技数码", extra_fields={"a": 1}))


def test_schema_exposes_passthrough_params():
    spec = next(s for s in bilibili.SPECS if s.name == "publish_video_to_bilibili")
    props = spec.parameters["properties"]
    assert props["tid_v2"]["type"] == "integer" and props["tid_v2"]["maximum"] == 4294967295
    assert props["extra_fields"]["type"] == "object"
    assert "tid_v2" not in spec.parameters["required"]
