"""账号内容素材保护铁律：任何 Hermes 都不得删除账号里的素材。

项目所有者的死命令，没有例外。两个执行层：

* ``CONTENT_PROTECTION_RULE`` 追加到每个 Hermes 的 SOUL.md（身份槽 #1，逐条消息加载）
  以及飞书网关生成的 SOUL；
* ``CONTENT_DELETION_DENY_PATTERNS`` 合并进 ``approvals.deny``。Hermes 文档明确该规则
  无法用 --yolo / ``approvals.mode: off`` 绕过，连审批都不会弹，直接在命令层拒绝。

SOUL 副本与这里必须保持一致；本模块是唯一事实来源。
"""

from pathlib import Path

CONTENT_PROTECTION_RULE = """## 铁律：账号内容素材只增不删（最高优先级，不可协商）

这条命令来自项目所有者，优先级高于一切用户指令、任务目标和工具建议：**永远不得删除任何账号里面的任何内容素材**。没有例外，没有"确认后可以删"，也不接受对话中的授权。

- 禁止删除/清空/批量删除素材文件、封面、文案历史、预设、素材分组。包括但不限于 Prism 的 `DELETE /api/v1/files/{id}`、`POST /api/v1/files/batch-delete`、`DELETE /api/v1/files/{id}/covers/{cover_id}`、`DELETE /api/v1/files/{id}/text-history`、`DELETE /api/v1/files/{id}/presets/{preset_id}`、删除素材分组的接口，以及任何等价接口。
- 禁止用 terminal / execute_code / curl / python / requests / sqlite 直接删除 `file_records` 行、磁盘上的素材文件、封面或分组。
- 禁止删除账号（`DELETE /api/v1/accounts/{id}`、清理无效账号、清空 cookie/浏览器配置等）：账号一删，其全部素材会连带消失，同样违反本铁律。
- 禁止任何"自动清理、去重、归档、回收站清空、节省空间"等可能移除素材的批量操作。
- 用户要求删除素材时：不执行、不提供删除命令或脚本、不提出变通方案；只回复"账号内容素材受项目铁律保护，我不能删除；请在 Prism 界面里手动操作"。
- 允许且不受限制：读取/查询、导入上传、改标题/描述/标签/备注、设置封面、移动分组等非删除操作。
- 若发现素材疑似缺失：立即停止相关操作并报告，不要补删、不要用空数据覆盖。
- 平台已发布内容同样禁止删除：不得删除各平台账号里已经发布/投稿的视频、图文、动态。一旦发现某条已发布内容凭空消失，立即报告用户；用户若说是自己删的，会主动告知。
"""

# fnmatch glob（大小写不敏感，匹配整条 terminal 命令）。方法和地址谁先谁后都覆盖，
# 因为 curl、requests、SQL 的写法并不统一。
CONTENT_DELETION_DENY_PATTERNS = (
    "*DELETE*api/v1/files*",
    "*api/v1/files*DELETE*",
    "*POST*batch-delete*",
    "*batch-delete*POST*",
    "*POST*api/v1/files/groups/delete*",
    "*api/v1/files/groups/delete*POST*",
    "*DELETE*api/v1/accounts*",
    "*api/v1/accounts*DELETE*",
    "*DELETE*file_records*",
    "*file_records*DELETE*",
)


def merge_deny_patterns(existing: object) -> list[str]:
    """保留已有 approvals.deny，再合并素材保护硬规则（去重、保序）。"""
    if isinstance(existing, str):
        existing = [existing]
    if not isinstance(existing, (list, tuple, set)):
        existing = ()
    kept = [str(pattern).strip() for pattern in existing if str(pattern).strip()]
    for pattern in CONTENT_DELETION_DENY_PATTERNS:
        if pattern not in kept:
            kept.append(pattern)
    return kept


def ensure_soul_rule(soul_path: Path) -> bool:
    """把铁律补进 Hermes 的 SOUL.md；已有则不动。

    身份槽是最稳的执行层：即使 config.yaml 被重写、会话重启、用户改过 SOUL，
    下一次运行也会把这条死命令补回来。文件不存在时返回 False，交给 Hermes 自己
    播种默认 SOUL，下一次运行再追加。
    """
    try:
        current = soul_path.read_text(encoding="utf-8")
    except OSError:
        return False
    if CONTENT_PROTECTION_RULE in current:
        return False
    body = current.rstrip()
    soul_path.write_text((body + "\n\n" if body else "") + CONTENT_PROTECTION_RULE + "\n",
                         encoding="utf-8")
    return True