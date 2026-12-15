"""B站（bilibili）发布工具 —— 独立模块：改这里只影响B站，其他平台不受牵连。

说明：
- 单视频默认路径：biliup CLI（`run_biliup_command`），参数 --title/--desc/--tid/--tag/--cover/--dtime，
  另可显式透传本机 biliup-cli 1.2.11 支持的 --tid-v2（u32）与 --extra-fields（JSON 对象）。
  这两个只走 CLI：和原生投稿页 / python 库才有的字段同时出现时直接报错，不静默丢弃。
- 分P/多P发布与稿件级配置（copyright/source/cover_local/dynamic，以及
  no_reprint/is_only_self/dolby/lossless_music 等 biliup-rs 同名字段）：走
  python biliup 库（platforms/bilibili/upload.py 的 BilibiliUploader，
  支持 files 列表分P + 本地封面上传）。
- 登录：本地交互终端 biliup login；或走账号页统一扫码流程。短信/账密登录已移除。
"""

from __future__ import annotations

from typing import Any, Callable, Dict

from ._base import (
    ToolSpec, _common_video_params, check_cover_keys, check_params,
    clean_tags, display_name, image_aspect, login_params, parse_schedule, pick_alias,
    reject_unknown_params, require_video_args, resolve_declaration, unified_cover_params,
    unified_declaration_params,
)

NAME = "bilibili"
# 统一参数：cover_landscape / cover_portrait + declaration / auto_declaration / content_labels / file_id
UNIFIED_PROPS: Dict[str, Any] = {
    **unified_cover_params(
        "按图片比例自动放：约 16:9 → cover_16x9（个人空间/播放页横封面），约 4:3 → cover_4x3（首页推荐）；"
        "B站两张都要，只给一张时另一张由同一张图中心裁切派生（返回 warnings）",
        "B站没有竖版封面位：单独传会报错，和横版一起传时忽略并告警"),
    **unified_declaration_params("B站创作声明原文：内容无需标注 / 含AI生成内容 / 含虚构演绎内容 / 内容含营销信息 / "
                                 "个人观点，仅供参考 / 内容为转载（等同旧参数 creation_statement）"),
}
# 新版分区名 → human_type2（读回用；原生投稿页按分区名选）
BILIBILI_HUMAN_TYPE2 = {"科技数码": 1012}
DEFAULT_STATEMENT = "内容无需标注"

# ---- 只走 biliup CLI 的透传参数：--tid-v2 / --extra-fields ---------------------------
# 本机 biliup-cli 1.2.11 实测：--tid-v2 与 --dtime 都是 u32（0..=4294967295），--extra-fields 必须是 JSON 对象。
# tid_v2 与 human_type2（如 1012=科技数码）、category 分区名的对应关系未验证：不互相换算。
TID_V2_MAX = 4294967295
EXTRA_FIELDS_MAX_BYTES = 8192
# biliup Studio 的一等字段 + Prism 自己管理的字段：不许经 extra_fields 覆盖（定时、可见性、标题、身份等）
EXTRA_FIELDS_MANAGED = frozenset({
    "copyright", "source", "tid", "tid_v2", "cover", "title", "desc_format_id", "desc", "desc_v2", "dynamic",
    "subtitle", "tag", "videos", "dtime", "open_subtitle", "interactive", "mission_id", "dolby", "lossless_music",
    "hires", "no_reprint", "is_only_self", "charging_pay", "aid", "bvid", "cid", "mid", "uid",
    "up_selection_reply", "up_close_reply", "up_close_danmu", "extra_fields",
    # 商单只走已实测的原生投稿页（与仅自己可见互斥等校验在那里）
    "porder", "adorder_type", "commercial",
})
# 键名含这些片段（任意层级）直接拒绝：不允许把登录凭据塞进投稿请求或日志
EXTRA_FIELDS_SECRET_PARTS = ("cookie", "token", "csrf", "sessdata", "bili_jct", "access_key", "password", "passwd",
                             "secret", "authorization", "dedeuserid", "buvid", "refresh")
EXTRA_FIELDS_SECRET_VALUES = ("sessdata", "bili_jct", "dedeuserid", "access_key", "refresh_token")


def parse_tid_v2(value: Any) -> Any:
    """显式新版分区 ID（u32，>0）。None/空 → None。"""
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ValueError("tid_v2 必须是正整数（新版分区 ID）")
    text = str(value).strip()
    if not text.isdigit():
        raise ValueError("tid_v2 必须是正整数（新版分区 ID）")
    number = int(text)
    if not 1 <= number <= TID_V2_MAX:
        raise ValueError(f"tid_v2 超出范围：须在 1..{TID_V2_MAX}")
    return number


def _secret_keys(value: Any, path: str = "") -> list:
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            name = f"{path}.{key}" if path else str(key)
            if any(part in str(key).lower() for part in EXTRA_FIELDS_SECRET_PARTS):
                found.append(name)
            found.extend(_secret_keys(item, name))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_secret_keys(item, f"{path}[{index}]"))
    elif isinstance(value, str) and any(part in value.lower() for part in EXTRA_FIELDS_SECRET_VALUES):
        found.append(path or "<value>")
    return found


def parse_extra_fields(value: Any) -> Any:
    """extra_fields → 校验过的 dict（JSON 对象）。None/空 → None。错误信息只给键名，不回显取值。"""
    import json
    if value in (None, "", {}):
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError("extra_fields 不是合法 JSON") from None
    if not isinstance(value, dict):
        raise ValueError("extra_fields 必须是 JSON 对象（{...}），不能是数组/字符串/数字")
    if not value:
        return None
    bad_keys = [key for key in value if not isinstance(key, str) or not key.strip()]
    if bad_keys:
        raise ValueError("extra_fields 的键必须是非空字符串")
    managed = sorted(key for key in value if key.strip().lower() in EXTRA_FIELDS_MANAGED)
    if managed:
        raise ValueError(f"extra_fields 不能覆盖 Prism/biliup 管理的字段 {managed}：请用对应的正式参数"
                         "（schedule、is_only_self、title、tid、tid_v2、commercial 等）")
    secrets = _secret_keys(value)
    if secrets:
        raise ValueError(f"extra_fields 里不允许出现登录凭据类字段 {sorted(set(secrets))}")
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > EXTRA_FIELDS_MAX_BYTES:
        raise ValueError(f"extra_fields 太大（> {EXTRA_FIELDS_MAX_BYTES} 字节）")
    return value


def cli_passthrough(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """读出只走 CLI 的 tid_v2 / extra_fields（已校验）。"""
    return {"tid_v2": parse_tid_v2(kwargs.get("tid_v2")), "extra_fields": parse_extra_fields(kwargs.get("extra_fields"))}


def reject_cli_passthrough(kwargs: Dict[str, Any], where: str) -> None:
    given = [name for name in ("tid_v2", "extra_fields") if kwargs.get(name) not in (None, "", {})]
    if given:
        raise ValueError(f"{where}不支持 {given}（只在 publish_video_to_bilibili 的 biliup CLI 通道透传）；不会静默丢弃")


def _ratio_slot(path: str) -> str:
    ratio = image_aspect(path)
    if ratio is None:
        raise ValueError(f"读不到封面图片尺寸：{path}")
    if abs(ratio - 16 / 9) / (16 / 9) <= 0.02:
        return "cover_16x9"
    if abs(ratio - 4 / 3) / (4 / 3) <= 0.02:
        return "cover_4x3"
    raise ValueError(f"B站横版封面需要 16:9 或 4:3（±2%），{path} 实际宽高比 {ratio:.3f}")


def bilibili_covers(kwargs: Dict[str, Any], allowed) -> Dict[str, Any]:
    """统一封面参数 → B站双封面。返回 {cover_4x3, cover_16x9, warnings}。"""
    check_cover_keys(kwargs, allowed, NAME)
    warnings: list = []
    cover_4x3 = str(kwargs.get("cover_4x3") or "").strip()
    cover_16x9 = str(kwargs.get("cover_16x9") or "").strip()
    landscape = str(kwargs.get("cover_landscape") or "").strip()
    portrait = str(kwargs.get("cover_portrait") or "").strip()
    if landscape:
        slot = _ratio_slot(landscape)
        current = cover_16x9 if slot == "cover_16x9" else cover_4x3
        if current and current != landscape:
            raise ValueError(f"cover_landscape 与 {slot} 取值冲突，只给一个即可")
        if slot == "cover_16x9":
            cover_16x9 = landscape
        else:
            cover_4x3 = landscape
    if portrait:
        if not (cover_4x3 or cover_16x9):
            raise ValueError("B站没有竖版封面位：请传 cover_landscape（16:9 或 4:3）")
        warnings.append("B站没有竖版封面位，已忽略 cover_portrait")
    if bool(cover_4x3) != bool(cover_16x9):
        from platforms.bilibili.upload import _derive_bilibili_covers
        derived = _derive_bilibili_covers(cover_4x3 or cover_16x9)
        if not derived:
            raise ValueError("B站需要 4:3 和 16:9 两张封面，只给了一张且无法派生另一张")
        if not cover_4x3:
            cover_4x3 = derived[0]
            warnings.append(f"未给 4:3 封面，已从 16:9 封面中心裁切派生：{derived[0]}")
        else:
            cover_16x9 = derived[1]
            warnings.append(f"未给 16:9 封面，已从 4:3 封面中心裁切派生：{derived[1]}")
    return {"cover_4x3": cover_4x3, "cover_16x9": cover_16x9, "warnings": warnings}


def bilibili_statement(kwargs: Dict[str, Any]) -> tuple:
    """统一声明 → B站创作声明。显式 declaration/creation_statement 优先；否则按素材标记；转载由 copyright=2 决定。"""
    explicit = pick_alias(kwargs, "declaration", "creation_statement")
    if int(kwargs.get("copyright") or 1) == 2:
        if explicit and explicit != "内容为转载":
            raise ValueError("转载稿件（copyright=2）的创作声明只能是「内容为转载」")
        return "内容为转载", {"source": "reprint", "declaration": "内容为转载"}
    statement, info = resolve_declaration(NAME, kwargs, explicit)
    return statement or "", info


def needs_native_page(kwargs: Dict[str, Any], covers: Dict[str, Any], statement_info: Dict[str, Any], statement: str) -> list:
    """哪些参数要求走浏览器原生投稿页（返回原因列表；空=不需要）。"""
    reasons = []
    if kwargs.get("commercial"):
        reasons.append("commercial")
    if kwargs.get("native_page"):
        reasons.append("native_page")
    if covers.get("cover_4x3") or covers.get("cover_16x9"):
        reasons.append("双封面")
    if str(kwargs.get("category") or "").strip():
        reasons.append("category 分区")
    if kwargs.get("hide_in_space"):
        reasons.append("hide_in_space")
    if statement_info.get("source") in ("explicit", "explicit_labels"):
        reasons.append("创作声明")
    elif statement and statement != DEFAULT_STATEMENT and statement_info.get("source") != "reprint":
        reasons.append(f"素材标记→{statement}")
    return reasons

# biliup-rs Studio 同名的稿件开关；任一开启时走 python biliup 库提交。
_STUDIO_FLAG_PARAMS: Dict[str, Any] = {
    "no_reprint": {"type": "integer", "description": "1=禁止转载（自制稿件）", "default": 0},
    "is_only_self": {"type": "integer", "description": "1=仅自己可见", "default": 0},
    "dolby": {"type": "integer", "description": "1=开启杜比音效", "default": 0},
    "lossless_music": {"type": "integer", "description": "1=开启 Hi-Res 无损音质", "default": 0},
    "up_selection_reply": {"type": "boolean", "description": "开启精选评论（未实测）", "default": False},
    "up_close_reply": {"type": "boolean", "description": "关闭评论", "default": False},
    "up_close_danmu": {"type": "boolean", "description": "关闭弹幕（未实测）", "default": False},
}


def _video_params() -> Dict[str, Any]:
    props = _common_video_params()
    props.update({
        "tid": {"type": "integer", "description": "旧分区 tid（与 category 至少给一个）；走原生投稿页时换算成分区名"},
        "tag": {"type": "string", "description": "独立标签（逗号分隔，可选）", "default": ""},
        "copyright": {"type": "integer", "description": "版权：1=自制 2=转载（走 python 库时生效）", "default": 1},
        "source": {"type": "string", "description": "转载来源（copyright=2 时建议填写）", "default": ""},
        "dynamic": {"type": "string", "description": "粉丝动态文案（可选）", "default": ""},
        "commercial": {"type": "boolean", "description": "通过原生投稿页勾选商业推广后公开投稿", "default": False},
        "native_page": {"type": "boolean", "description": "用浏览器原生投稿页发布（分区名/双封面/创作声明/更多设置），不带商业推广", "default": False},
        "commercial_tab": {"type": "string", "description": "商业推广类型，如 视频带货", "default": "视频带货"},
        "commercial_option": {"type": "string", "description": "带货方式，如 投稿后再添加商品", "default": "投稿后再添加商品"},
        "commercial_industry": {"type": "string", "description": "商业推广类型为其他时的行业", "default": ""},
        "commercial_brand": {"type": "string", "description": "商业推广类型为其他时的推广品牌", "default": ""},
        "commercial_form": {"type": "string", "description": "商业推广类型为其他时的推广形式，如 定制软广", "default": ""},
        "category": {"type": "string", "description": "新版分区名，如 科技数码（对应 human_type2=1012）；给了就自动走原生投稿页", "default": ""},
        "cover_4x3": {"type": "string", "description": "原生投稿页 4:3 封面路径", "default": ""},
        "cover_16x9": {"type": "string", "description": "原生投稿页 16:9 封面路径", "default": ""},
        "hide_in_space": {"type": "boolean", "description": "在个人空间投稿中隐藏", "default": False},
        "creation_statement": {"type": "string", "description": "创作声明，如 含AI生成内容", "default": ""},
        "cover": {"type": "string", "description": "单封面（旧参数）：http URL 走 biliup CLI，本地图片走 python 库 cover_up；"
                                                   "走原生页时从它中心裁切派生 4:3+16:9", "default": ""},
        "tid_v2": {"type": "integer", "minimum": 1, "maximum": TID_V2_MAX,
                   "description": "新版分区 ID，原样透传 biliup CLI --tid-v2（须同时给旧 tid）。只走 CLI 通道：与 category/双封面/声明/商单/"
                                  "本地封面/转载/稿件开关等同时给会报错。与 category、human_type2 的对应关系未验证，不做换算"},
        "extra_fields": {"type": "object",
                         "description": "追加到投稿请求的 JSON 对象，原样透传 biliup CLI --extra-fields（也接受 JSON 字符串）。只走 CLI 通道；"
                                        "不能覆盖 title/tid/tid_v2/dtime/is_only_self/copyright/cover 等管理字段，不能含 cookie/token/csrf 等凭据；"
                                        "B站是否接受这些字段未验证，发布后必须读回"},
        **_STUDIO_FLAG_PARAMS,
    })
    props.update(UNIFIED_PROPS)
    return {"type": "object", "properties": props, "required": ["account_file", "file_path", "title"]}


def _multipart_params() -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "account_file": {"type": "string", "description": "账号 cookie json 路径"},
            "files": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "分P视频本地绝对路径"},
                        "title": {"type": "string", "description": "该分P标题（可选，缺省用主标题+P序号）"},
                    },
                    "required": ["path"],
                },
                "description": "分P文件列表（顺序 = P1..Pn）",
            },
            "title": {"type": "string", "description": "稿件主标题"},
            "description": {"type": "string", "description": "稿件简介", "default": ""},
            "tags": {"type": "array", "items": {"type": "string"}, "description": "标签列表", "default": []},
            "tid": {"type": "integer", "description": "分区 ID（必填）"},
            "schedule": {"type": "string", "description": "定时发布时间 'YYYY-MM-DD HH:MM'（≥2h ≤15d）", "default": ""},
            "copyright": {"type": "integer", "description": "版权：1=自制 2=转载", "default": 1},
            "source": {"type": "string", "description": "转载来源", "default": ""},
            "cover": {"type": "string", "description": "封面 URL 或本地图片路径（可选）", "default": ""},
            "dynamic": {"type": "string", "description": "粉丝动态（可选）", "default": ""},
            **_STUDIO_FLAG_PARAMS,
        },
        "required": ["account_file", "files", "title", "tid"],
    }


def _python_upload_kwargs(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """把工具入参整理成 platforms.bilibili uploader 能接收的 kwargs。"""
    from pathlib import Path
    out: Dict[str, Any] = {}
    extra: Dict[str, Any] = {}
    copyright_val = kwargs.get("copyright", 1)
    if copyright_val not in (None, "", 1):
        extra["copyright"] = int(copyright_val)
    if kwargs.get("source"):
        extra["source"] = str(kwargs["source"])
    if kwargs.get("dynamic"):
        extra["dynamic"] = str(kwargs["dynamic"])
    for name in _STUDIO_FLAG_PARAMS:
        if kwargs.get(name):
            extra[name] = kwargs[name]
    cover = str(kwargs.get("cover") or kwargs.get("thumbnail") or "")
    if cover:
        if cover.startswith("http"):
            extra["cover"] = cover
        elif Path(cover).is_file():
            extra["cover_local"] = cover
    out["platform_settings"] = {}
    if kwargs.get("commercial") or kwargs.get("native_page"):
        # native_page：只走浏览器原生投稿页，不勾商业推广；commercial 才勾并选类型/子项。
        # 商业推广的子项只有「视频带货」有「投稿后再添加商品」，「花火官方合作」等不能带子项。
        commercial_on = bool(kwargs.get("commercial"))
        commercial_tab = kwargs.get("commercial_tab") or "视频带货"
        commercial_option = kwargs.get("commercial_option") or (
            "投稿后再添加商品" if commercial_on and commercial_tab == "视频带货" else ""
        )
        out["platform_settings"] = {"native_page": not commercial_on, "commercial": commercial_on,
            "commercial_tab": commercial_tab, "commercial_option": commercial_option,
            "commercial_industry": kwargs.get("commercial_industry") or "",
            "commercial_brand": kwargs.get("commercial_brand") or "",
            "commercial_form": kwargs.get("commercial_form") or "",
            "category": kwargs.get("category") or "", "cover_4x3": kwargs.get("cover_4x3") or "",
            "cover_16x9": kwargs.get("cover_16x9") or "", "hide_in_space": bool(kwargs.get("hide_in_space")),
            "creation_statement": kwargs.get("creation_statement") or "", "is_only_self": int(kwargs.get("is_only_self") or 0)}
        if int(kwargs.get("copyright") or 1) == 2:
            out["platform_settings"].update({"copyright": 2, "source": str(kwargs.get("source") or "")})
        if kwargs.get("file_id") not in (None, ""):
            out["platform_settings"]["file_id"] = kwargs.get("file_id")
    for key, value in extra.items():
        out[key] = value
    return out


async def _run_python_upload(
    account_file: str, file_path: str, title: str, desc: str,
    tags: list, tid: Any, schedule, kwargs: Dict[str, Any],
    files=None, part_titles=None,
) -> Dict[str, Any]:
    """通过 python biliup 上传器发布（单文件或分P + 稿件级配置）。"""
    from platforms.bilibili.upload import BilibiliUpload
    import inspect

    upload_kwargs = _python_upload_kwargs(kwargs)
    uploader = BilibiliUpload()
    call_kwargs = {
        "account_file": account_file,
        "title": title,
        "file_path": file_path,
        "tags": tags or [],
        "publish_date": schedule or None,
        "category_id": int(tid) if str(tid).isdigit() else 160,
        "description": desc or "",
        "video_parts": files or None,
        "part_titles": part_titles or None,
        **upload_kwargs,
    }
    sig = inspect.signature(uploader.upload)
    allowed = {name for name in sig.parameters if name not in ("self", "kwargs")}
    call_kwargs = {k: v for k, v in call_kwargs.items() if k in allowed or k == "platform_settings" or v is not None}
    result = await uploader.upload(**call_kwargs)
    if not result or not result.get("success"):
        raise RuntimeError((result or {}).get("message") or "Bilibili upload failed")
    return {"success": True, "platform": NAME, "kind": "multipart" if files else "video",
            "message": result.get("message") or "B站发布成功", "verification": result}


def _video_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _video_params()["properties"], "publish_video_to_bilibili")
        account_file, file_path, title = require_video_args(kwargs)
        desc = str(kwargs.get("description") or "")
        tags = clean_tags(kwargs.get("tags") or kwargs.get("tag"))
        schedule = parse_schedule(kwargs.get("schedule"))
        tid = kwargs.get("tid") or 0
        thumbnail = str(kwargs.get("thumbnail") or "")
        cover = str(kwargs.get("cover") or thumbnail or "")
        # B站只接受叶子分区：面板常存父分区（科技=188），归一到叶子 tid
        from utils.constant import normalize_bilibili_tid
        tid = normalize_bilibili_tid(tid) if tid else tid
        passthrough = cli_passthrough(kwargs)
        tid_v2, extra_fields = passthrough["tid_v2"], passthrough["extra_fields"]
        cli_only = [name for name in ("tid_v2", "extra_fields") if passthrough[name] is not None]
        if tid_v2 is not None and str(kwargs.get("category") or "").strip():
            raise ValueError("category（原生投稿页的分区名）与 tid_v2（CLI 新版分区 ID）只能给一个：两者对应关系未验证，"
                             "且分别走不同通道，同时给会丢掉其中一个")
        if tid_v2 is not None and not tid:
            raise ValueError("给 tid_v2 时也要给旧分区 tid：biliup 总会提交 tid，只给 tid_v2 时B站是否接受未验证")
        if not tid and not str(kwargs.get("category") or "").strip():
            raise ValueError("B站分区必填：给 category（新版分区名，如 科技数码）或 tid")

        # 统一参数翻译 + 自动路由：双封面/分区/声明/商单/素材标记 → 浏览器原生投稿页，不再静默丢字段
        covers = bilibili_covers(kwargs, _video_params()["properties"])
        statement, statement_info = bilibili_statement(kwargs)
        reasons = needs_native_page(kwargs, covers, statement_info, statement)
        routing: Dict[str, Any] = {"native_page": bool(reasons), "reasons": reasons, "warnings": list(covers["warnings"])}
        if cli_only and reasons:
            hint = ("；创作声明目前只在原生投稿页设置，这个组合暂不支持，未提交。需要声明时请去掉 tid_v2/extra_fields 改走原生页"
                    if any(str(item).startswith(("素材标记", "创作声明")) for item in reasons) else "")
            raise ValueError(f"{cli_only} 只走 biliup CLI，但这些参数需要浏览器原生投稿页：{'、'.join(reasons)}。"
                             f"两者不能在同一次投稿里一起用（否则会丢字段）{hint}")
        if reasons:
            kwargs = dict(kwargs)
            kwargs.update({"cover_4x3": covers["cover_4x3"], "cover_16x9": covers["cover_16x9"],
                           "creation_statement": statement or DEFAULT_STATEMENT})
            if not kwargs.get("commercial"):
                kwargs["native_page"] = True
            if cover and not (covers["cover_4x3"] or covers["cover_16x9"]):
                from platforms.bilibili.upload import _derive_bilibili_covers
                derived = _derive_bilibili_covers(cover) if not cover.startswith("http") else None
                if derived:
                    kwargs.update({"cover_4x3": derived[0], "cover_16x9": derived[1]})
                    routing["warnings"].append(f"原生投稿页用 4:3 + 16:9 双封面，已从单封面 {cover} 中心裁切派生")
                else:
                    routing["warnings"].append(f"原生投稿页用不了单封面 {cover}（URL 或读不到），本次没有自定义封面")
            if kwargs.get("schedule"):
                raise ValueError(f"这些参数需要B站原生投稿页（{'、'.join(reasons)}），Prism 的原生页自动化还没实现定时"
                                 "（B站页面本身能否定时未验证），这个组合暂不支持，未提交")
            result = await _run_python_upload(account_file, file_path, title, desc, tags, tid, schedule, kwargs)
            result["routing"] = routing
            result["creation_statement_source"] = statement_info
            return result

        needs_python_lib = bool(
            cover and not cover.startswith("http")  # 本地封面图（走 cover_up）
            or kwargs.get("copyright") not in (None, "", 1)
            or kwargs.get("source")
            or kwargs.get("dynamic")
            or any(kwargs.get(name) for name in _STUDIO_FLAG_PARAMS)
        )
        if cli_only and needs_python_lib:
            lib_fields = [name for name in ("copyright", "source", "dynamic", *_STUDIO_FLAG_PARAMS)
                          if kwargs.get(name) not in (None, "", 0, False) and not (name == "copyright" and int(kwargs.get(name) or 1) == 1)]
            if cover and not cover.startswith("http"):
                lib_fields.insert(0, "本地封面 cover")
            raise ValueError(f"{cli_only} 只走 biliup CLI，但 {lib_fields} 目前走 python biliup 库（不支持 tid_v2/extra_fields）；"
                             "两者不能一起用（否则会丢字段）。封面请用 http URL，或去掉这些参数")
        if needs_python_lib:
            return await _run_python_upload(
                account_file, file_path, title, desc, tags, tid, schedule, kwargs,
            )

        # 默认路径：biliup CLI（参数保持与历史一致，避免旧版 CLI 报错）
        from uploader.bilibili_uploader.runtime import run_biliup_command
        command = ["-u", account_file, "upload", file_path, "--title", title, "--desc", desc,
                   "--tid", str(int(tid) if str(tid).isdigit() else 0)]
        if tags:
            command.extend(["--tag", ",".join(tags)])
        if cover and cover.startswith("http"):
            command.extend(["--cover", cover])
        elif cover and Path(cover).is_file():
            # CLI 需要 URL 封面；本地图降级用库上传
            return await _run_python_upload(account_file, file_path, title, desc, tags, tid, schedule, kwargs)
        if schedule:
            command.extend(["--dtime", str(int(schedule.timestamp()))])
        forwarded: Dict[str, Any] = {}
        if tid_v2 is not None:
            command.extend(["--tid-v2", str(tid_v2)])
            forwarded["tid_v2"] = tid_v2
        if extra_fields is not None:
            import json
            command.extend(["--extra-fields", json.dumps(extra_fields, ensure_ascii=False, separators=(",", ":"))])
            forwarded["extra_fields_keys"] = sorted(extra_fields)
        result = run_biliup_command(command)
        if result.returncode:
            raise RuntimeError((result.stderr or result.stdout or "Bilibili upload failed").strip())
        out = {"success": True, "platform": NAME, "kind": "video", "message": "B站视频发布成功",
               "routing": routing, "creation_statement_source": statement_info}
        if forwarded:
            out["cli_forwarded"] = forwarded
            out["unverified"] = "tid_v2/extra_fields 已原样交给 biliup CLI；B站是否采纳未验证，必须用 bilibili_fetch_video_detail 或稿件管理读回"
        return out

    return handler


def _multipart_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _multipart_params()["properties"], "publish_multipart_to_bilibili")
        from pathlib import Path
        account_file = str(kwargs.get("account_file") or "").strip()
        title = str(kwargs.get("title") or "").strip()
        tid = kwargs.get("tid") or 0
        from utils.constant import normalize_bilibili_tid
        tid = normalize_bilibili_tid(tid) if tid else tid
        raw_files = kwargs.get("files") or []
        if not account_file or not title or not raw_files:
            raise ValueError("account_file / title / files 均为必填")
        check_cover_keys(kwargs, _multipart_params()["properties"], NAME)
        native_only = [name for name in ("commercial", "native_page", "category", "declaration", "creation_statement",
                                         "content_labels", "hide_in_space") if kwargs.get(name)]
        if native_only:
            raise ValueError(f"分P稿件走 biliup 库，不支持 {native_only}（这些只在原生投稿页可用）；不会静默丢弃")
        reject_cli_passthrough(kwargs, "分P稿件走 python biliup 库，")
        paths: list = []
        part_titles: list = []
        for entry in raw_files:
            if isinstance(entry, dict):
                p = str(entry.get("path") or "")
                paths.append(p)
                part_titles.append(str(entry.get("title") or ""))
            else:
                paths.append(str(entry))
                part_titles.append("")
        for p in paths:
            if not Path(p).is_file():
                raise FileNotFoundError(p)
        desc = str(kwargs.get("description") or "")
        tags = clean_tags(kwargs.get("tags") or [])
        schedule = parse_schedule(kwargs.get("schedule"))
        return await _run_python_upload(
            account_file, paths[0], title, desc, tags, tid, schedule, kwargs,
            files=paths[1:],
            part_titles=[t for t in part_titles[1:] if t] or None,
        )

    return handler


def _draft_params() -> Dict[str, Any]:
    text = lambda description: {"type": "string", "description": description, "default": ""}
    flag = lambda description: {"type": "boolean", "description": description}
    return {
        "type": "object",
        "properties": {
            "account_file": {"type": "string", "description": "账号 cookie json 路径"},
            "file_path": {"type": "string", "description": "本地视频路径"},
            "file_id": {"type": "integer", "description": "素材 ID（可选）；不给时按 file_path 在素材库里查。用于读取素材内容标记"},
            "title": {"type": "string", "description": "稿件标题（最多 80 字）"},
            "description": text("简介"),
            "tags": {"type": "array", "items": {"type": "string"}, "description": "标签，保存后与此完全一致", "default": []},
            "cover_4x3": text("首页推荐封面（4:3）本地路径；须与 cover_16x9 同时提供"),
            "cover_16x9": text("个人空间封面（16:9）本地路径"),
            "matrix_covers": {
                "type": "array",
                "items": {"type": "object", "properties": {"cover_4x3": {"type": "string"}, "cover_16x9": {"type": "string"}}, "required": ["cover_4x3", "cover_16x9"]},
                "description": "封面矩阵，最多 5 组，每组 4:3 和 16:9 各一张；账号页面没有矩阵位时报错",
                "default": [],
            },
            "creation_statement": text("创作声明选项原文：内容无需标注 / 含AI生成内容 / 含虚构演绎内容 / 内容含营销信息 / 个人观点，仅供参考 / 内容为转载。留空或 auto=按素材内容标记自动选（ai_generated→含AI生成内容；无标记→内容无需标注）"),
            "category": text("分区名（新版分区，如 科技数码、家装房产）；与 tid 至少给一个，必填"),
            "tid": {"type": "integer", "description": "旧分区 tid（父或叶子，如 188/95），无 category 时换算成分区名"},
            "copyright": {"type": "integer", "enum": [1, 2], "description": "1=自制 2=转载；不传=不改页面默认。转载会自动选创作声明「内容为转载」"},
            "source": text("转载来源（copyright=2 时必填）"),
            "no_reprint": flag("自制稿件附加「内容为自制：未经作者允许，禁止转载」"),
            "only_self": {"type": "boolean", "description": "仅自己可见；与商业推广互斥", "default": False},
            "commercial": {"type": "boolean", "description": "增加商业推广信息", "default": False},
            "commercial_tab": text("商业推广类型，因账号权限而异：视频带货（默认）/ 花火官方合作 / 其他"),
            "commercial_option": text("视频带货子项，默认 投稿后再添加商品；另一项为 添加商品投稿"),
            "commercial_industry": text("类型为其他时的行业"),
            "commercial_brand": text("类型为其他时的推广品牌（须是B站可搜到的已备案品牌，如 示例品牌）"),
            "commercial_form": text("类型为其他时的推广形式：定制软广 / 其它 / 口播 / 贴片 / 字幕推广 / TVC植入 / Logo / 二维码 / 节目赞助 / Slogan"),
            "watermark": flag("添加水印"),
            "hide_in_space": flag("在个人空间-投稿中隐藏"),
            "dolby": flag("杜比音效"),
            "lossless_music": flag("Hi-Res 无损音质"),
            "close_danmu": flag("关闭弹幕"),
            "close_reply": flag("关闭评论"),
            "selection_reply": flag("开启精选评论"),
            "dynamic": text("粉丝动态"),
            "headless": {"type": "boolean", "default": True},
            **UNIFIED_PROPS,
        },
        "required": ["account_file", "file_path", "title"],
    }


def _preview_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _draft_params()["properties"], "preview_bilibili")
        from dataclasses import fields

        from uploader.bilibili_uploader.browser_draft import BilibiliDraftRequest, preview_bilibili_video
        require_video_args(kwargs)
        reject_cli_passthrough(kwargs, "预览走浏览器原生投稿页，")
        allowed = {item.name for item in fields(BilibiliDraftRequest)}
        values = {key: value for key, value in kwargs.items() if key in allowed}
        values["cookie_file"] = str(kwargs.get("account_file") or "")
        values["tags"] = clean_tags(kwargs.get("tags"))
        covers = bilibili_covers(kwargs, _draft_params()["properties"])
        values["cover_4x3"], values["cover_16x9"] = covers["cover_4x3"], covers["cover_16x9"]
        statement, statement_info = bilibili_statement(kwargs)
        if int(values.get("copyright") or 0) == 2:
            values["creation_statement"] = ""
        else:
            values["creation_statement"] = statement or DEFAULT_STATEMENT
        result = await preview_bilibili_video(BilibiliDraftRequest(**values))
        result["creation_statement_source"] = statement_info
        if covers["warnings"]:
            result.setdefault("warnings", []).extend(covers["warnings"])
        return result

    return handler


def _draft_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _draft_params()["properties"], "save_draft_to_bilibili")
        from dataclasses import fields

        from uploader.bilibili_uploader.browser_draft import BilibiliDraftRequest, save_bilibili_draft
        require_video_args(kwargs)
        reject_cli_passthrough(kwargs, "存草稿走浏览器原生投稿页，")
        allowed = {item.name for item in fields(BilibiliDraftRequest)}
        values = {key: value for key, value in kwargs.items() if key in allowed}
        values["cookie_file"] = str(kwargs.get("account_file") or "")
        values["tags"] = clean_tags(kwargs.get("tags"))
        covers = bilibili_covers(kwargs, _draft_params()["properties"])
        values["cover_4x3"], values["cover_16x9"] = covers["cover_4x3"], covers["cover_16x9"]
        statement, statement_info = bilibili_statement(kwargs)
        if int(values.get("copyright") or 0) == 2:
            values["creation_statement"] = ""  # 转载：validate_request 会自动选「内容为转载」
        else:
            values["creation_statement"] = statement or DEFAULT_STATEMENT
        result = await save_bilibili_draft(BilibiliDraftRequest(**values))
        result["creation_statement_source"] = statement_info
        if covers["warnings"]:
            result.setdefault("warnings", []).extend(covers["warnings"])
        return result

    return handler


def _article_params() -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "account_file": {"type": "string", "description": "B站账号 cookie json 路径"},
            "title": {"type": "string", "description": "图文/专栏标题（最多 40 字）"},
            "note": {"type": "string", "description": "图文/专栏正文内容", "default": ""},
            "images": {"type": "array", "items": {"type": "string"}, "description": "本地图片路径列表（可选）", "default": []},
            "tags": {"type": "array", "items": {"type": "string"}, "description": "话题标签（可选）", "default": []},
            "headless": {"type": "boolean", "description": "无头浏览器（默认 true）", "default": True},
        },
        "required": ["account_file", "title"],
    }


def _build_article_request(kwargs: Dict[str, Any], *, tool_name: str):
    reject_unknown_params(kwargs, _article_params()["properties"], tool_name)
    account_file = str(kwargs.get("account_file") or "").strip()
    title = str(kwargs.get("title") or "").strip()
    if not account_file:
        raise ValueError("account_file 必填")
    if not title:
        raise ValueError("title 必填")
    images = [str(p).strip() for p in (kwargs.get("images") or []) if str(p).strip()]
    from uploader.bilibili_uploader.article_draft import BilibiliArticleRequest
    return BilibiliArticleRequest(
        cookie_file=account_file,
        title=title,
        content=str(kwargs.get("note") or ""),
        images=images,
        tags=clean_tags(kwargs.get("tags")),
        headless=bool(kwargs.get("headless", True)),
    )


def _preview_note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        req = _build_article_request(kwargs, tool_name="preview_note_bilibili")
        from uploader.bilibili_uploader.article_draft import preview_bilibili_article
        return await preview_bilibili_article(req)

    return handler


def _draft_note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        req = _build_article_request(kwargs, tool_name="save_draft_note_to_bilibili")
        from uploader.bilibili_uploader.article_draft import save_bilibili_article_draft
        return await save_bilibili_article_draft(req)

    return handler


def _login_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        import sys
        from uploader.bilibili_uploader.runtime import run_biliup_command
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            return {"success": False, "account_file": account_file,
                    "message": "Bilibili 登录需要本地交互终端（biliup）；或走账号页扫码登录"}
        ok = run_biliup_command(["-u", str(account_file), "login"], interactive=True).returncode == 0
        return {"success": bool(ok), "account_file": account_file}

    return handler


def _check_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        from pathlib import Path
        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        if not Path(account_file).is_file():
            return {"success": False, "account_file": account_file, "message": "cookie 文件不存在"}
        from uploader.bilibili_uploader.runtime import run_biliup_command
        valid = run_biliup_command(["-u", str(account_file), "renew"]).returncode == 0
        return {"success": bool(valid), "account_file": account_file}

    return handler


SPECS = [
    ToolSpec(name="preview_bilibili",
             description="B站视频「预览模式」：上传视频并填写标题/简介/标签/分区/双封面/创作声明/商业推广等字段后停在提交前，截图并回读页面；不存草稿、不投稿，投稿与草稿写接口在网络层被拦截。",
             parameters=_draft_params(), handler=_preview_handler(), category="bilibili_publish",
             output_summary="返回B站视频预览截图与页面回读；published 恒为 False"),
    ToolSpec(name="save_draft_to_bilibili",
             description="把视频存入B站草稿箱（点「存草稿」，绝不投稿，投稿接口被拦截）。分区必填（category 或 tid）；支持自制/转载+来源、创作声明、4:3 与 16:9 双封面、商业推广、仅自己可见、水印、个人空间隐藏、杜比、无损、弹幕与评论开关；存草稿前截图，保存后回读草稿（接口+草稿页）核对标题/简介/标签/封面/分区/版权/声明。",
             parameters=_draft_params(), handler=_draft_handler(), category="bilibili_publish",
             output_summary="保存B站草稿；published 恒为 False，mismatches 列出未生效字段"),
    ToolSpec(name="preview_note_bilibili",
             description="B站图文/专栏「预览模式」：在专栏编辑页填写标题/正文/话题/图片后停在提交前，截图并回读页面；不存草稿、不发布，发布与草稿写接口在网络层被拦截。",
             parameters=_article_params(), handler=_preview_note_handler(), category="bilibili_publish",
             output_summary="返回B站图文/专栏预览截图与回读；published 恒为 False"),
    ToolSpec(name="save_draft_note_to_bilibili",
             description="B站图文/专栏「存草稿」：在专栏编辑页填写标题/正文/话题/图片后点「存草稿」存入专栏草稿箱；绝不发布，发布接口在网络层被拦截。",
             parameters=_article_params(), handler=_draft_note_handler(), category="bilibili_publish",
             output_summary="保存B站图文/专栏草稿并返回截图与草稿箱链接；published 恒为 False"),
    ToolSpec(name="publish_video_to_bilibili",
             description="发布视频到B站。分区给 category（如 科技数码）或 tid；封面用统一参数 cover_landscape（16:9/4:3 按比例自动放，缺的一张自动派生）。"
                         "传了双封面/分区名/声明/商单/hide_in_space，或素材标记要求声明（如含AI）时，自动走浏览器原生投稿页（Prism 尚未实现原生页定时），返回 routing 说明；"
                         "否则走 biliup（cover 可传 http URL 或本地图）。tid_v2（新版分区 ID，需同时给 tid）和 extra_fields（JSON 对象）"
                         "只透传给 biliup CLI，与原生页/python 库字段同时给会报错；B站是否采纳未验证，需读回。",
             parameters=_video_params(), handler=_video_handler(), category="bilibili_publish",
             output_summary="向B站发布单个视频；成功返回 success=True"),
    ToolSpec(name="publish_multipart_to_bilibili",
             description="分P（多P）发布到B站：一个稿件包含多个视频（P1..Pn）。files 数组顺序即分P顺序；tid 分区必填；走 python biliup 库。",
             parameters=_multipart_params(), handler=_multipart_handler(), category="bilibili_publish",
             output_summary="向B站发布分P稿件；成功返回 success=True"),
    ToolSpec(name="login_to_bilibili",
             description="登录B站账号（biliup）。必须在本机交互终端执行；非交互环境返回失败并提示改用账号页扫码。",
             parameters=login_params(), handler=_login_handler(), category="bilibili_login",
             output_summary="登录B站账号；成功返回 success=True"),
    ToolSpec(name="check_account_bilibili",
             description="校验B站账号登录态（biliup renew）。",
             parameters=check_params(), handler=_check_handler(), category="bilibili_login",
             output_summary="返回 B站 账号登录态是否有效"),
]
