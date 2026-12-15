"""
平台特定元数据适配器 - Python版本
用于后端根据不同平台格式化元数据
"""
from typing import Dict, List, Optional, Any
from dataclasses import dataclass
from enum import Enum


class PlatformLayout(Enum):
    """平台布局类型"""
    SEPARATE = "separate"  # 分离字段 (B站)
    TITLE_DESCRIPTION = "title_description"  # 标题+描述 (抖音、小红书)
    COMBINED = "combined"  # 合并字段 (快手)
    TITLE_COMBINED = "title_combined"  # 描述合并 (视频号)


@dataclass
class PlatformFieldConfig:
    """平台字段配置"""
    name: str
    code: int
    layout: PlatformLayout
    title_enabled: bool = False
    title_max_length: Optional[int] = None
    description_enabled: bool = False
    description_max_length: Optional[int] = None
    description_supports_hashtags: bool = False
    tags_enabled: bool = False
    tags_max_count: Optional[int] = None
    combined_enabled: bool = False


# 平台配置字典
PLATFORM_CONFIGS: Dict[int, PlatformFieldConfig] = {
    # 抖音：标题 + 简介（简介支持话题标签）
    3: PlatformFieldConfig(
        name="抖音",
        code=3,
        layout=PlatformLayout.TITLE_DESCRIPTION,
        title_enabled=True,
        title_max_length=30,
        description_enabled=True,
        description_max_length=2000,
        description_supports_hashtags=True,
        tags_enabled=False
    ),

    # 快手：单一输入框（包含标题+描述+标签）
    4: PlatformFieldConfig(
        name="快手",
        code=4,
        layout=PlatformLayout.COMBINED,
        combined_enabled=True
    ),

    # 小红书：标题 + 描述（描述支持换行和话题）
    1: PlatformFieldConfig(
        name="小红书",
        code=1,
        layout=PlatformLayout.TITLE_DESCRIPTION,
        title_enabled=True,
        title_max_length=20,
        description_enabled=True,
        description_max_length=1000,
        description_supports_hashtags=True,
        tags_enabled=False
    ),

    # B站：标题 + 简介 + 独立标签
    5: PlatformFieldConfig(
        name="B站",
        code=5,
        layout=PlatformLayout.SEPARATE,
        title_enabled=True,
        title_max_length=80,
        description_enabled=True,
        description_max_length=2000,
        description_supports_hashtags=False,
        tags_enabled=True,
        tags_max_count=12
    ),

    # 视频号：单一描述框（描述+标签）
    2: PlatformFieldConfig(
        name="视频号",
        code=2,
        layout=PlatformLayout.TITLE_COMBINED,
        description_enabled=True,
        description_supports_hashtags=True
    ),

    6: PlatformFieldConfig(
        name="TikTok",
        code=6,
        layout=PlatformLayout.TITLE_COMBINED,
        description_enabled=True,
        description_max_length=2200,
        description_supports_hashtags=True
    ),

    7: PlatformFieldConfig(
        name="YouTube",
        code=7,
        layout=PlatformLayout.SEPARATE,
        title_enabled=True,
        title_max_length=100,
        description_enabled=True,
        description_max_length=5000,
        description_supports_hashtags=True,
        tags_enabled=True,
        tags_max_count=15
    )
}


class PlatformMetadataAdapter:
    """平台元数据适配器"""

    @staticmethod
    def format(
        platform_code: int,
        title: Optional[str] = None,
        description: Optional[str] = None,
        tags: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """按平台校验元数据长度，但不改写定稿。

        始终返回 title / description / tags 三个字段。
        标题（以及已配置上限的描述、标签数量）超出平台上限时抛出 ValueError，绝不静默截断。
        描述保持传入的定稿原文，不再把标签拼进去。
        """
        title = title or ""
        description = description or ""
        tags = list(tags or [])

        config = PLATFORM_CONFIGS.get(platform_code)
        if not config:
            return {
                "title": title,
                "description": description,
                "tags": tags,
            }

        PlatformMetadataAdapter._reject_over_limit(
            title, config.title_max_length, "标题", config.name
        )
        PlatformMetadataAdapter._reject_over_limit(
            description, config.description_max_length, "描述", config.name
        )
        if config.tags_max_count and len(tags) > config.tags_max_count:
            raise ValueError(
                f"{config.name}标签 {len(tags)} 个，超过上限 {config.tags_max_count} 个，不会自动截断：{tags}"
            )

        return {
            "title": title,
            "description": description,
            "tags": tags,
        }

    @staticmethod
    def _reject_over_limit(
        text: str, max_length: Optional[int], field: str, platform_name: str
    ) -> None:
        if max_length and len(text) > max_length:
            raise ValueError(
                f"{platform_name}{field}共 {len(text)} 字，超过上限 {max_length} 字，不会自动截断。"
            )

    @staticmethod
    def _merge_description_and_tags(description: str, tags: List[str]) -> str:
        """合并描述和标签（format() 不再调用；保留给仍显式拼接的调用方）。已有 #标签 不会重复追加。"""
        result = description.strip()

        if tags:
            # 逐个检查：描述里已经出现的 #标签 不再追加（以前只比较整串，换行写的标签会被重复追加）
            import re as _re
            missing = []
            for tag in tags:
                t = str(tag or '').strip().lstrip('#').strip()
                if not t or ('#' + t) in missing:
                    continue
                if _re.search('#' + _re.escape(t) + r'(?=$|[\s#,，、。!！?？])', result):
                    continue
                missing.append('#' + t)
            hashtags_text = ' '.join(missing)

            if not hashtags_text:
                pass
            elif not result:
                result = hashtags_text
            else:
                result = f"{result}\n\n{hashtags_text}"

        return result

    @staticmethod
    def _combine_all(title: str, description: str, tags: List[str]) -> str:
        """合并标题、描述和标签为单一字段（快手用）"""
        parts = []

        if title and title.strip():
            parts.append(title.strip())

        if description and description.strip():
            parts.append(description.strip())

        if tags:
            hashtags_text = ' '.join([
                tag if tag.startswith('#') else f'#{tag}'
                for tag in tags
            ])
            parts.append(hashtags_text)

        return '\n\n'.join(parts)

    @staticmethod
    def _truncate(text: str, max_length: Optional[int]) -> str:
        """截断文本到指定长度"""
        if not max_length or len(text) <= max_length:
            return text
        return text[:max_length]


def format_metadata_for_platform(
    platform_code: int,
    metadata: Dict[str, Any]
) -> Dict[str, Any]:
    """
    便捷函数：格式化元数据字典

    Args:
        platform_code: 平台代码
        metadata: 包含 title, description, topics 的字典

    Returns:
        格式化后的元数据
    """
    return PlatformMetadataAdapter.format(
        platform_code=platform_code,
        title=metadata.get('title'),
        description=metadata.get('description'),
        tags=metadata.get('topics') or metadata.get('tags')
    )


# 使用示例
if __name__ == "__main__":
    # 测试数据
    test_metadata = {
        "title": "精彩瞬间｜这才是生活该有的样子",
        "description": "分享日常生活的美好瞬间",
        "tags": ["生活记录", "vlog", "日常分享"]
    }

    print("=" * 60)
    print("原始元数据:")
    print(test_metadata)
    print("\n" + "=" * 60)

    # 测试各平台
    platforms = [
        (3, "抖音"),
        (4, "快手"),
        (1, "小红书"),
        (5, "B站"),
        (2, "视频号")
    ]

    for code, name in platforms:
        formatted = format_metadata_for_platform(code, test_metadata)
        print(f"\n{name} (代码: {code}):")
        print("-" * 60)
        for key, value in formatted.items():
            if isinstance(value, list):
                print(f"  {key}: {value}")
            else:
                print(f"  {key}:")
                for line in str(value).split('\n'):
                    print(f"    {line}")
        print()
