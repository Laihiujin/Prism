"""Native creator forms; platform permissions remain authoritative."""
PUBLISH_URLS = {
    "bilibili": "https://member.bilibili.com/platform/upload/video/frame",
    "douyin": "https://creator.douyin.com/creator-micro/content/upload",
}


def creator_publish_url(platform: str) -> str:
    if platform not in PUBLISH_URLS:
        raise ValueError("原生投稿模块仅支持抖音与B站")
    return PUBLISH_URLS[platform]


async def open_creator_publish_page(account_id: str) -> dict:
    """Open selected-account form only. Never submit or enable account permissions."""
    from fastapi_app.api.v1.accounts.router import open_creator_center
    result = await open_creator_center(account_id, view="publish")
    return result.model_dump()
