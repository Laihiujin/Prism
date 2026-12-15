"""
视频号上传模块 - 平台层统一入口
"""

import logging
from datetime import datetime
from typing import Any, Dict, Optional

from ..base import BasePlatform
from ..path_utils import resolve_cookie_file, resolve_image_file, resolve_video_file

logger = logging.getLogger(__name__)


def _image_slot_by_aspect(path: str) -> str:
    """按图片宽高判断它是 3:4 还是 4:3 封面（±1%）；判断不了返回 ""。"""
    try:
        from PIL import Image
        with Image.open(path) as img:
            w, h = img.size
        r = w / h
        if abs(r - 3 / 4) / (3 / 4) <= 0.01:
            return "cover_3x4"
        if abs(r - 4 / 3) / (4 / 3) <= 0.01:
            return "cover_4x3"
    except Exception:
        pass
    return ""


class TencentUpload(BasePlatform):
    """视频号上传处理类（平台层入口）。"""

    def __init__(self):
        super().__init__(platform_code=2, platform_name="视频号")

    async def login(self, account_id: str, **kwargs) -> Dict[str, Any]:
        raise NotImplementedError("请使用 FastAPI auth V2 登录服务")

    async def upload(
        self,
        account_file: str,
        title: str,
        file_path: str,
        tags: list,
        publish_date: Optional[Any] = None,
        thumbnail_path: Optional[str] = None,
        category: Optional[int] = None,
        description: str = "",
        **kwargs,
    ) -> Dict[str, Any]:
        """
        上传并发布视频号视频（目前复用旧 uploader 实现）。
        article_url（公众号文章挂载链接）从 platform_settings.channels.articleUrl 透传。
        """
        from uploader.tencent_uploader.main import TencentVideo
        from utils.constant import TencentZoneTypes

        account_file = resolve_cookie_file(account_file)
        file_path = resolve_video_file(file_path)

        # 公众号文章挂载链接：platform_settings.channels.articleUrl / article_url
        ps = kwargs.get("platform_settings") or {}
        if not isinstance(ps, dict):
            ps = {}
        article_url = (
            (kwargs.get("article_url") or "")
            or (ps.get("articleUrl") if isinstance(ps.get("articleUrl"), str) else "")
            or (ps.get("article_url") if isinstance(ps.get("article_url"), str) else "")
        )
        # 小程序（短剧）挂载搜索词：platform_settings.channels.miniProgramName
        # （面板采集名称；发布页「关联 → 小程序短剧」弹窗按此搜索点选）
        mini_program = (
            (kwargs.get("mini_program") or "")
            or (ps.get("miniProgramName") if isinstance(ps.get("miniProgramName"), str) else "")
            or (ps.get("miniProgram") if isinstance(ps.get("miniProgram"), dict) else None)
        )
        if isinstance(mini_program, dict):
            mini_program = str(mini_program.get("name") or mini_program.get("title") or "").strip()
        elif mini_program is None:
            mini_program = ""

        publish_value: Any = 0
        if publish_date:
            if isinstance(publish_date, datetime):
                publish_value = publish_date
            elif isinstance(publish_date, (int, float)):
                publish_value = datetime.fromtimestamp(publish_date)
            elif isinstance(publish_date, str):
                s = publish_date.strip().replace("T", " ").replace("Z", "")
                try:
                    publish_value = datetime.fromisoformat(s)
                except Exception:
                    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                        try:
                            publish_value = datetime.strptime(s, fmt)
                            break
                        except Exception:
                            continue
            else:
                publish_value = publish_date

        action = ps.get("action") or ("draft" if ps.get("save_as_draft") else "publish")
        if action not in ("draft", "preview", "publish"):
            raise ValueError(f"不支持的视频号任务动作: {action}")
        # 封面：ps.cover_3x4/cover_4x3 优先；批量发布只带一个 thumbnail_path（素材库封面，
        # 可能是相对路径 covers/xxx.png），按 3:4 个人主页卡片处理 —— 视频号现在只有这一张卡片。
        cover_3x4 = str(ps.get("cover_3x4") or "")
        cover_4x3 = str(ps.get("cover_4x3") or "")
        cover_3x4 = resolve_image_file(cover_3x4) if cover_3x4 else ""
        cover_4x3 = resolve_image_file(cover_4x3) if cover_4x3 else ""
        # 单张 thumbnail_path（素材/预设封面）按实际比例补进空着的槽位；
        # 比例都不符时仍放 3:4 槽，由上传器在开浏览器前报比例错误，不会静默传错封面。
        if thumbnail_path:
            thumb = resolve_image_file(str(thumbnail_path))
            slot = _image_slot_by_aspect(thumb)
            if slot == "cover_4x3":
                cover_4x3 = cover_4x3 or thumb
            elif not cover_3x4:
                cover_3x4 = thumb
        # 定稿描述：description 是显式参数，不在 kwargs 里（以前取 kwargs 永远是空）
        final_description = str(description or ps.get("description") or "")
        short_title = str(
            kwargs.get("short_title") or ps.get("short_title") or ps.get("shortTitle") or ""
        ).strip()
        if action in ("draft", "preview"):
            draft = TencentVideo(
                title, file_path, tags or [], 0, account_file,
                description=final_description,
                short_title=short_title,
                cover_3x4=cover_3x4,
                cover_4x3=cover_4x3,
                article_url=article_url,
                mini_program=mini_program,
                marketing_mark=bool(ps.get("marketing_mark")),
                video_mark=str(ps.get("video_mark") or ""),
                declare_original=bool(ps.get("declare_original")),
                save_draft=action == "draft",
                preview_only=action == "preview",
            )
            await draft.main()
            result = draft.draft_result or {"success": False, "message": "视频号任务未确认完成"}
            if result.get("success") and action == "draft":
                result["message"] = "已存入视频号草稿箱，未发表"
            elif result.get("success"):
                result["message"] = "已点击手机预览，未发表"
            return result

        uploader = TencentVideo(
            title=title,
            file_path=file_path,
            tags=tags or [],
            publish_date=publish_value,
            account_file=account_file,
            category=category or TencentZoneTypes.LIFESTYLE.value,
            thumbnail_path=thumbnail_path,
            description=final_description,
            short_title=short_title,
            cover_3x4=cover_3x4,
            cover_4x3=cover_4x3,
            article_url=article_url,
            mini_program=mini_program,
            marketing_mark=bool(ps.get("marketing_mark")),
            video_mark=str(ps.get("video_mark") or ""),
            declare_original=bool(ps.get("declare_original")),
        )

        # 旧实现内部使用 async_playwright；这里直接 await
        await uploader.main()

        # 只按 click_publish 的明确结果报告；没有结果 / 未确认都不算成功
        outcome = getattr(uploader, "publish_result", None)
        data = {"title": title, "file_path": file_path, "description": final_description, "short_title": short_title}
        if not isinstance(outcome, dict):
            return {"success": False, "status": "unknown", "needs_verification": True,
                    "message": "视频号发表流程没有返回明确结果，请到视频号助手核实，不要直接重试", "data": data}
        result = dict(outcome)
        result["data"] = data
        if result.get("success") is True and result.get("status") == "submitted":
            result["message"] = "视频号已提交发表（页面已跳转作品列表；平台作品状态未回读）"
        else:
            result["success"] = False
        return result


tencent_upload = TencentUpload()
