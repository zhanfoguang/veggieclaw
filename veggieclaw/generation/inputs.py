"""Input dataclasses for the three promo types defined in the product spec.

See sections 13.1 (DishPromoInput), 13.2 (StorePromoInput), 13.3 (CampaignPromoInput).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class DishPromoInput:
    """菜品宣发输入素材包 (Section 13.1)."""

    dish_name: str
    dish_subtitle: str = ""
    ingredients: str = ""
    taste_profile: str = ""
    cooking_method: str = ""
    plating_points: str = ""
    target_people: str = ""
    launch_context: str = ""
    seasonal_context: str = ""
    tcm_food_nature: str = ""
    tcm_keywords: str = ""
    price_info: str = ""
    image_assets: str = ""
    owner_notes: str = ""
    taboo_or_notes: str = ""
    # Generation hints
    platform: str = "both"        # "wechat" | "xiaohongshu" | "both"
    promo_angle: str = ""         # override auto-detected angle
    brand_voice: str = "温和自然，有生活感，不说教，不过度夸张"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_prompt_text(self) -> str:
        lines = [
            f"菜名：{self.dish_name}",
            f"一句话卖点：{self.dish_subtitle}" if self.dish_subtitle else "",
            f"主要食材：{self.ingredients}" if self.ingredients else "",
            f"口感描述：{self.taste_profile}" if self.taste_profile else "",
            f"做法特点：{self.cooking_method}" if self.cooking_method else "",
            f"摆盘视觉亮点：{self.plating_points}" if self.plating_points else "",
            f"适合人群：{self.target_people}" if self.target_people else "",
            f"上新背景：{self.launch_context}" if self.launch_context else "",
            f"对应季节/节气：{self.seasonal_context}" if self.seasonal_context else "",
            f"食性描述：{self.tcm_food_nature}" if self.tcm_food_nature else "",
            f"食养方向关键词：{self.tcm_keywords}" if self.tcm_keywords else "",
            f"价格信息：{self.price_info}" if self.price_info else "",
            f"图片说明：{self.image_assets}" if self.image_assets else "",
            f"店主补充说明：{self.owner_notes}" if self.owner_notes else "",
            f"注意事项：{self.taboo_or_notes}" if self.taboo_or_notes else "",
            f"品牌语气：{self.brand_voice}",
        ]
        return "\n".join(l for l in lines if l)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DishPromoInput":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})

    @classmethod
    def from_json(cls, json_str: str) -> "DishPromoInput":
        return cls.from_dict(json.loads(json_str))


@dataclass
class StorePromoInput:
    """店铺综合宣发输入素材包 (Section 13.2)."""

    store_name: str
    store_tagline: str = ""
    brand_story: str = ""
    value_keywords: str = ""
    environment_photos: str = ""
    atmosphere_keywords: str = ""
    signature_dishes: str = ""
    user_feedback: str = ""
    location_info: str = ""
    business_hours: str = ""
    ideal_customers: str = ""
    owner_notes: str = ""
    seasonal_theme: str = ""
    tcm_lifestyle_keywords: str = ""
    # Generation hints
    platform: str = "both"
    promo_angle: str = ""
    brand_voice: str = "温和自然，有生活感，不说教，不过度夸张"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_prompt_text(self) -> str:
        lines = [
            f"店名：{self.store_name}",
            f"品牌描述：{self.store_tagline}" if self.store_tagline else "",
            f"品牌故事：{self.brand_story}" if self.brand_story else "",
            f"品牌关键词：{self.value_keywords}" if self.value_keywords else "",
            f"空间氛围描述：{self.atmosphere_keywords}" if self.atmosphere_keywords else "",
            f"环境图片说明：{self.environment_photos}" if self.environment_photos else "",
            f"招牌菜：{self.signature_dishes}" if self.signature_dishes else "",
            f"顾客评价/体验反馈：{self.user_feedback}" if self.user_feedback else "",
            f"地址与交通：{self.location_info}" if self.location_info else "",
            f"营业信息：{self.business_hours}" if self.business_hours else "",
            f"理想顾客画像：{self.ideal_customers}" if self.ideal_customers else "",
            f"店主补充说明：{self.owner_notes}" if self.owner_notes else "",
            f"当季主题：{self.seasonal_theme}" if self.seasonal_theme else "",
            f"食养生活方式关键词：{self.tcm_lifestyle_keywords}" if self.tcm_lifestyle_keywords else "",
            f"品牌语气：{self.brand_voice}",
        ]
        return "\n".join(l for l in lines if l)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StorePromoInput":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})

    @classmethod
    def from_json(cls, json_str: str) -> "StorePromoInput":
        return cls.from_dict(json.loads(json_str))


@dataclass
class CampaignPromoInput:
    """活动/其他宣发输入素材包 (Section 13.3)."""

    campaign_name: str
    campaign_type: str = ""
    start_end_time: str = ""
    target_audience: str = ""
    offer_details: str = ""
    emotional_hook: str = ""
    campaign_assets: str = ""
    owner_notes: str = ""
    seasonal_context: str = ""
    tcm_angle: str = ""
    # Generation hints
    platform: str = "both"
    promo_angle: str = ""
    brand_voice: str = "温和自然，有生活感，不说教，不过度夸张"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_prompt_text(self) -> str:
        lines = [
            f"活动/主题名称：{self.campaign_name}",
            f"活动类型：{self.campaign_type}" if self.campaign_type else "",
            f"起止时间：{self.start_end_time}" if self.start_end_time else "",
            f"目标客群：{self.target_audience}" if self.target_audience else "",
            f"优惠/权益信息：{self.offer_details}" if self.offer_details else "",
            f"情绪点：{self.emotional_hook}" if self.emotional_hook else "",
            f"素材说明：{self.campaign_assets}" if self.campaign_assets else "",
            f"补充说明：{self.owner_notes}" if self.owner_notes else "",
            f"季节/节气背景：{self.seasonal_context}" if self.seasonal_context else "",
            f"中医食养方向：{self.tcm_angle}" if self.tcm_angle else "",
            f"品牌语气：{self.brand_voice}",
        ]
        return "\n".join(l for l in lines if l)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CampaignPromoInput":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})

    @classmethod
    def from_json(cls, json_str: str) -> "CampaignPromoInput":
        return cls.from_dict(json.loads(json_str))


from typing import Union
PromoInput = Union[DishPromoInput, StorePromoInput, CampaignPromoInput]
