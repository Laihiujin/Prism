"""Bilibili list responses omit interaction counts; require video detail stats."""
def detail_metrics(payload):
    if not isinstance(payload, dict) or payload.get("code") != 0:
        raise ValueError("B站作品详情读取失败，未将缺失互动数据写为0")
    stats = (payload.get("data") or {}).get("stat")
    fields = {"play_count": "view", "like_count": "like", "comment_count": "reply",
              "collect_count": "favorite", "share_count": "share"}
    if not isinstance(stats, dict) or any(stats.get(key) is None for key in fields.values()):
        raise ValueError("B站作品详情缺少互动字段，保留原有数据")
    return {name: max(0, int(stats[key])) for name, key in fields.items()}
