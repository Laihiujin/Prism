"""sync_project_skills：扁平布局副本（<skills 根>/<skill>/SKILL.md）也要同步并纳入校验。"""
import asyncio
from pathlib import Path

from fastapi_app.agent import hermes_config
from utils import skill_sync_tools


def _setup(monkeypatch, tmp_path: Path):
    source_dir = tmp_path / "docs" / "hermes-skills" / "prism-publish-demo"
    source_dir.mkdir(parents=True)
    (source_dir / "SKILL.md").write_text("new skill\n", encoding="utf-8")
    skills = ({"name": "prism-publish-demo",
               "source_rel": Path("docs") / "hermes-skills" / "prism-publish-demo" / "SKILL.md",
               "category": "software-development"},)
    active = tmp_path / "active-home"
    monkeypatch.setattr(hermes_config, "_PROJECT_SKILLS", skills)
    monkeypatch.setattr(hermes_config, "_PROJECT_SKILL_ROOTS", (Path("tools") / "hermes-home" / "skills",))
    monkeypatch.setattr(hermes_config, "get_repo_root", lambda: tmp_path)
    monkeypatch.setattr(hermes_config, "get_source_repo_root", lambda: tmp_path)
    monkeypatch.setattr(hermes_config, "get_hermes_home_path", lambda: active)
    return tmp_path / "runtime-data" / "feishu" / "hermes-home"


def _run():
    return asyncio.run(skill_sync_tools.sync_project_skills())


def test_flat_copies_are_updated_and_checked(monkeypatch, tmp_path):
    feishu = _setup(monkeypatch, tmp_path)
    flat_targets = [feishu / "skills" / "prism-publish-demo" / "SKILL.md",
                    feishu / "profiles" / "login" / "skills" / "prism-publish-demo" / "SKILL.md"]
    for target in flat_targets:
        target.parent.mkdir(parents=True)
        target.write_text("stale\n", encoding="utf-8")

    result = _run()

    assert result["mismatched"] == []
    for target in flat_targets:
        assert target.read_text(encoding="utf-8") == "new skill\n"
    # 分类布局行为不变：飞书根下仍会生成/更新 <category>/<skill>
    assert (feishu / "skills" / "software-development" / "prism-publish-demo" / "SKILL.md").read_text(encoding="utf-8") == "new skill\n"
    assert (tmp_path / "tools" / "hermes-home" / "skills" / "software-development" / "prism-publish-demo" / "SKILL.md").is_file()


def test_flat_dirs_are_not_created(monkeypatch, tmp_path):
    feishu = _setup(monkeypatch, tmp_path)
    (feishu / "skills").mkdir(parents=True)

    result = _run()

    assert result["mismatched"] == []
    assert not (feishu / "skills" / "prism-publish-demo").exists()
    assert not (tmp_path / "tools" / "hermes-home" / "skills" / "prism-publish-demo").exists()


def test_flat_mismatch_is_reported(monkeypatch, tmp_path):
    feishu = _setup(monkeypatch, tmp_path)
    flat = feishu / "skills" / "prism-publish-demo" / "SKILL.md"
    flat.parent.mkdir(parents=True)
    flat.write_text("stale\n", encoding="utf-8")
    # 模拟写入失败：同步后副本仍旧，校验必须报出扁平路径
    original = hermes_config._sync_project_skill_file
    monkeypatch.setattr(hermes_config, "_sync_project_skill_file",
                        lambda source, target: False if Path(target) == flat else original(source, target))

    result = _run()

    assert str(flat) in result["mismatched"]
    assert result["success"] is False


def _use_production_roots(monkeypatch):
    monkeypatch.setattr(hermes_config, "_PROJECT_SKILL_ROOTS", (
        Path("tools") / "hermes-home" / "skills",
        Path("runtime-data") / "app" / "hermes-home" / "skills",
        Path("runtime-data") / "hermes-home" / "skills",
    ))


def test_pm2_home_is_a_sync_root_even_when_active_home_is_legacy(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    _use_production_roots(monkeypatch)
    monkeypatch.setattr(hermes_config, "get_hermes_home_path", lambda: tmp_path / "tools" / "hermes-home")

    result = _run()

    norms = {Path(item).as_posix() for item in result["targets"]}
    assert any(item.endswith("runtime-data/hermes-home/skills") for item in norms)
    copied = tmp_path / "runtime-data" / "hermes-home" / "skills" / "software-development" / "prism-publish-demo" / "SKILL.md"
    assert copied.read_bytes() == b"new skill\n"
    assert result["mismatched"] == []
    assert result["success"] is True


def test_crlf_copy_is_rewritten_to_source_bytes(monkeypatch, tmp_path):
    feishu = _setup(monkeypatch, tmp_path)
    target = feishu / "skills" / "software-development" / "prism-publish-demo" / "SKILL.md"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"new skill\r\n")

    result = _run()

    assert result["mismatched"] == []
    assert target.read_bytes() == b"new skill\n"


def test_failed_write_and_stale_reference_are_mismatched(monkeypatch, tmp_path):
    source_note = tmp_path / "docs" / "hermes-skills" / "prism-publish-demo" / "references" / "note.md"
    _setup(monkeypatch, tmp_path)
    _use_production_roots(monkeypatch)
    source_note.parent.mkdir(parents=True)
    source_note.write_bytes(b"current\n")
    first = _run()
    assert first["success"] is True
    copied = (tmp_path / "runtime-data" / "hermes-home" / "skills" / "software-development"
              / "prism-publish-demo" / "references" / "note.md")
    copied.write_bytes(b"stale\n")
    monkeypatch.setattr(hermes_config, "_sync_project_skill_file", lambda source, target: True)

    result = _run()

    assert str(copied) in result["mismatched"]
    assert result["success"] is False
