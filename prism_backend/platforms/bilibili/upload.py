"""
B站上传模块 - 平台层统一入口

说明：
- 当前复用 `uploader/bilibili_uploader/main.py` 的 biliup 实现（同步），在协程中通过线程执行。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from ..base import BasePlatform
from ..path_utils import resolve_cookie_file, resolve_image_file, resolve_video_file
from utils.constant import bilibili_zone_name, normalize_bilibili_tid

logger = logging.getLogger(__name__)


def _derive_bilibili_covers(source: str) -> tuple[str, str] | None:
    """把一张封面中心裁成 B站草稿通道要求的 4:3 与 16:9 两份。

    写入 runtime-data/derived-covers/（不污染素材库）。失败返回 None，由调用方回退。
    """
    import os
    from PIL import Image, ImageOps

    src = resolve_image_file(source)
    if not src or not Path(src).is_file():
        return None
    root = Path(os.getenv("PRISM_RUNTIME_DATA_DIR") or Path(__file__).resolve().parents[3] / "runtime-data")
    out_dir = root / "derived-covers"
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    try:
        with Image.open(src) as picture:
            image = picture.convert("RGB")
            for name, size in (("4x3", (1146, 860)), ("16x9", (1920, 1080))):
                out = out_dir / f"{Path(src).stem}_{name}.png"
                ImageOps.fit(image, size, method=Image.Resampling.LANCZOS).save(out, format="PNG")
                paths.append(str(out))
    except Exception:
        return None
    return (paths[0], paths[1])


class BilibiliUpload(BasePlatform):
    def __init__(self):
        super().__init__(platform_code=5, platform_name="B站")

    async def login(self, account_id: str, **kwargs) -> Dict[str, Any]:
        raise NotImplementedError("请使用 FastAPI auth V2 登录服务")

    async def upload(
        self,
        account_file: str,
        title: str,
        file_path: str,
        tags: list,
        publish_date: Optional[Any] = None,
        category_id: int = 160,
        description: str = "",
        **kwargs,
    ) -> Dict[str, Any]:
        from uploader.bilibili_uploader.main import (
            BilibiliUploader,
            read_cookie_json_file,
            extract_keys_from_json,
        )

        account_file = resolve_cookie_file(account_file)
        file_path = resolve_video_file(file_path)

        # 分P：video_parts = 其余 P2..Pn 的本地路径（可选），P1 = file_path
        video_parts: list = kwargs.get("video_parts") or []
        if isinstance(video_parts, (list, tuple)):
            video_parts = [resolve_video_file(p) for p in video_parts]
        part_titles: list = kwargs.get("part_titles") or []

        # 稿件级配置：从 platform_settings.bilibili 解包（面板字段见 skill）
        ps = kwargs.get("platform_settings") or {}
        if not isinstance(ps, dict):
            ps = {}
        # B站投稿只接受“叶子分区”：面板/预设里常存父分区（科技=188），直接提交会被记为
        # 未分区。这里统一归一到叶子 tid；草稿通道按名称选分区，同样用叶子名称兜底。
        category_id = normalize_bilibili_tid(category_id)
        if not ps.get("category"):
            # 草稿/原生投稿页按分区名选。默认 160→「日常」在新版分区列表里已不存在，
            # 所以只用预设/请求里显式给的 tid；都没有时由 browser_draft 报「分区必填」。
            from uploader.bilibili_uploader.browser_draft import resolve_category
            explicit_tid = ps.get("tid") or (category_id if category_id not in (None, 0, 21, 160) else None)
            zone_name = resolve_category("", explicit_tid)
            if zone_name:
                ps = dict(ps)
                ps["category"] = zone_name
        # 批量发布只带一张封面（thumbnail_path）时，草稿通道要求 4:3 + 16:9 两张，
        # 用同一张图中心裁切派生两份（不改动素材库原图）。
        legacy_cover = str(kwargs.get("thumbnail_path") or "")
        if legacy_cover and not (ps.get("cover_4x3") and ps.get("cover_16x9")):
            derived = _derive_bilibili_covers(legacy_cover)
            if derived:
                ps = dict(ps)
                ps.setdefault("cover_4x3", derived[0])
                ps.setdefault("cover_16x9", derived[1])
                logger.info("[B站] 未配置 4:3/16:9 封面，已从 %s 派生 %s / %s",
                            legacy_cover, derived[0], derived[1])
        if ps.get("save_as_draft"):
            if video_parts:
                raise ValueError("分P稿件暂不支持存草稿，未提交")
            return await self._save_draft(account_file, title, file_path, tags, description, ps)
        if ps.get("commercial") or ps.get("native_page"):
            if video_parts:
                raise ValueError("分P稿件暂不支持浏览器原生投稿，未提交")
            if publish_date:
                raise ValueError("浏览器原生投稿暂不支持定时发布")
            return await self._publish_commercial(account_file, title, file_path, tags, description, ps)
        copyright = int(kwargs.get("copyright") or ps.get("copyright") or 1)
        if copyright not in (1, 2):
            raise ValueError("B站版权类型必须为自制或转载")
        source = str(kwargs.get("source") or ps.get("source") or "").strip()
        if copyright == 2 and not source:
            raise ValueError("B站转载稿件必须填写转载来源")
        if ps.get("tags"):
            raw_tags = ps["tags"]
            if isinstance(raw_tags, str):
                import re
                raw_tags = re.split(r"[#\s,，]+", raw_tags)
            tags = list(dict.fromkeys(str(tag).strip() for tag in raw_tags if str(tag).strip()))
        extra = {
            "_execution_task_id": ps.get("_execution_task_id"),
            "copyright": copyright,
            "source": source,
            "cover": kwargs.get("cover") or ps.get("cover"),
            "dynamic": kwargs.get("dynamic") or ps.get("dynamic"),
            "open_subtitle": kwargs.get("open_subtitle", ps.get("open_subtitle", False)),
        }
        from uploader.bilibili_uploader.main import STUDIO_FLAG_FIELDS
        for name in STUDIO_FLAG_FIELDS:
            value = kwargs.get(name, ps.get(name))
            if value not in (None, ""):
                extra[name] = value
        # cover_local：本地封面文件路径（优先于 URL）
        cover_local = kwargs.get("cover_local") or ps.get("cover_local")
        cover = str(extra.get("cover") or "")
        if cover and not cover.startswith(("http://", "https://")):
            cover_local = resolve_video_file(cover)
            extra.pop("cover", None)
        if not cover_local and not cover:
            cover_local = kwargs.get("thumbnail_path")
        if cover_local:
            cover_local = resolve_video_file(str(cover_local))
            if not Path(str(cover_local)).is_file():
                raise FileNotFoundError("B站封面图片不存在，请重新选择封面")
            extra["cover_local"] = str(cover_local)
        extra = {k: v for k, v in extra.items() if v not in (None, "", False)}

        dtime: Optional[int] = None
        if publish_date:
            if isinstance(publish_date, datetime):
                dtime = int(publish_date.timestamp())
            elif isinstance(publish_date, (int, float)):
                # Assume seconds timestamp
                dtime = int(publish_date)
            elif isinstance(publish_date, str):
                s = publish_date.strip().replace("T", " ").replace("Z", "")
                try:
                    dtime = int(datetime.fromisoformat(s).timestamp())
                except Exception:
                    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                        try:
                            dtime = int(datetime.strptime(s, fmt).timestamp())
                            break
                        except Exception:
                            continue

            if not dtime:
                raise ValueError("B站定时发布时间格式无效")
            # B站要求：定时发布时间必须距离当前时间至少2小时，不超过15天
            if dtime:
                now = datetime.now().timestamp()
                min_delay = 2 * 3600  # 2小时（秒）
                max_delay = 15 * 24 * 3600  # 15天（秒）

                if dtime - now < min_delay:
                    return {
                        "success": False,
                        "message": f"B站要求定时发布时间必须在2小时后，当前距离: {int((dtime - now) / 60)}分钟"
                    }
                if dtime - now > max_delay:
                    return {
                        "success": False,
                        "message": f"B站要求定时发布时间不能超过15天，当前距离: {int((dtime - now) / 86400)}天"
                    }

        desc = str(ps.get("description") or description or title)

        cookie_raw = read_cookie_json_file(Path(account_file))
        cookie_data = extract_keys_from_json(cookie_raw)

        uploader = BilibiliUploader(
            cookie_data=cookie_data,
            file=Path(file_path),
            title=title,
            desc=desc,
            tid=category_id,
            tags=tags or [],
            dtime=dtime,
            files=[Path(p) for p in video_parts] or None,
            part_titles=part_titles,
            extra=extra or None,
        )

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, uploader.upload)
        parts_desc = f"（含 {1 + len(video_parts)} 个分P）" if video_parts else ""
        return {"success": True, "message": f"上传成功{parts_desc}"}

    async def _save_draft(self, account_file, title, file_path, tags, description, ps, *, publish: bool = False) -> Dict[str, Any]:
        from uploader.bilibili_uploader.browser_draft import BilibiliDraftRequest, save_bilibili_draft, publish_bilibili_commercial

        raw_tags = ps.get("tags") or tags or []
        if isinstance(raw_tags, str):
            import re
            raw_tags = [item for item in re.split(r"[#\s,，]+", raw_tags) if item]
        copyright_raw = ps.get("copyright")
        copyright_val = int(copyright_raw) if copyright_raw not in (None, "") else None
        statement = str(ps.get("creation_statement") or "").strip()
        statement_info: Dict[str, Any] = {"source": "explicit"}
        if statement in ("", "auto") and copyright_val != 2:
            # 预设里 creation_statement 留空或写 auto：按素材管理里的内容标记选（含AI → 含AI生成内容）
            from fastapi_app.services.material_labels import resolve_bilibili_statement
            statement_info = resolve_bilibili_statement(file_id=ps.get("file_id"), file_path=str(file_path))
            statement = statement_info["statement"]
        elif statement == "auto":
            statement = ""
        cover_4x3 = str(ps.get("cover_4x3") or "")
        cover_16x9 = str(ps.get("cover_16x9") or "")
        # 预设里常存素材库相对文件名（如 V3-4-3 横封面.jpg），按素材目录解析成绝对路径
        cover_4x3 = resolve_image_file(cover_4x3) if cover_4x3 else ""
        cover_16x9 = resolve_image_file(cover_16x9) if cover_16x9 else ""
        request = BilibiliDraftRequest(
            cookie_file=account_file,
            file_path=file_path,
            title=title,
            description=str(ps.get("description") or description or ""),
            tags=list(raw_tags),
            cover_4x3=cover_4x3,
            cover_16x9=cover_16x9,
            matrix_covers=(
                [{"cover_4x3": cover_4x3, "cover_16x9": cover_16x9}]
                if ps.get("matrix_same_as_main") and cover_4x3 and cover_16x9 else []
            ),
            only_self=bool(ps.get("is_only_self")),
            creation_statement=statement,
            category=str(ps.get("category") or ""),
            tid=ps.get("tid"),
            copyright=copyright_val,
            source=str(ps.get("source") or ""),
            no_reprint=(bool(ps.get("no_reprint")) if ps.get("no_reprint") not in (None, "") else None),
            commercial=bool(ps.get("commercial")),
            commercial_tab=str(ps.get("commercial_tab") or ""),
            commercial_option=str(ps.get("commercial_option") or ""),
            commercial_industry=str(ps.get("commercial_industry") or ""),
            commercial_brand=str(ps.get("commercial_brand") or ""),
            commercial_form=str(ps.get("commercial_form") or ""),
            hide_in_space=True if ps.get("hide_in_space") else None,
            watermark=ps.get("watermark"),
            dolby=True if ps.get("dolby") else None,
            lossless_music=True if ps.get("lossless_music") else None,
            close_danmu=True if ps.get("up_close_danmu") else None,
            close_reply=True if ps.get("up_close_reply") else None,
            selection_reply=True if ps.get("up_selection_reply") else None,
            dynamic=str(ps.get("dynamic") or ""),
        )
        result = await (publish_bilibili_commercial(request) if publish else save_bilibili_draft(request))
        ok_text = ("B站已确认投稿" if ps.get("commercial") else "B站已通过原生投稿页发布") if publish else "已存入B站草稿箱，未发布"
        fail_text = ("B站商业投稿未确认" if ps.get("commercial") else "B站投稿未确认") if publish else f"草稿字段未全部生效：{result.get('mismatches')}"
        result["message"] = ok_text if result.get("success") else fail_text
        result["creation_statement_source"] = statement_info
        return result

    async def _publish_commercial(self, account_file, title, file_path, tags, description, ps) -> Dict[str, Any]:
        return await self._save_draft(account_file, title, file_path, tags, description, ps, publish=True)


bilibili_upload = BilibiliUpload()
