"""Read-only model inventory for the local Hermes profiles and ProkBot Host bridge."""
import json
import os
import re
from pathlib import Path

import yaml


def _safe_label(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,159}", value):
        return None
    if "://" in value or value.startswith(("sk-", "ghp_", "xoxb-")):
        return None
    return value


def bot_model_status(root: Path, dashboard_config: Path) -> dict:
    def profile(path: Path) -> dict:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            row = data.get("model") if isinstance(data, dict) else None
            if isinstance(row, str):
                return {"status": "configured", "provider": None, "model": _safe_label(row)}
            if isinstance(row, dict):
                return {"status": "configured", "provider": _safe_label(row.get("provider")),
                        "model": _safe_label(row.get("default"))}
        except (OSError, ValueError, yaml.YAMLError):
            pass
        return {"status": "unknown", "provider": None, "model": None}

    dash = profile(dashboard_config)

    def bot_profile(slot: int) -> dict:
        row = profile(root / "hermes-bots" / f"bot-{slot}" / "config.yaml")
        # Bot 没落 config.yaml 时，运行期实际继承 Dashboard 已声明的模型；
        # 这里如实回报继承结果，避免卡片一律显示「未确认」。
        if row["status"] == "unknown" and dash["status"] == "configured":
            return {**dash, "status": "inherited"}
        return row

    bots = [{"slot": slot, **bot_profile(slot)} for slot in range(1, 5)]
    bridge_path = Path(os.getenv("PROKBOT_CONFIG") or (root / "prokbot" / "prok_bridge_config.json"))
    count = None
    try:
        cfg = json.loads(bridge_path.read_text(encoding="utf-8"))
        if isinstance(cfg, dict) and isinstance(cfg.get("mappings"), list):
            count = len(cfg["mappings"])
    except (OSError, ValueError):
        pass
    return {"dashboard": profile(dashboard_config), "hermes_bots": bots,
            "prokbot": {"status": "host_managed", "bridge_mapping_count": count}}
