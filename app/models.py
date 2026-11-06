from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

@dataclass
class TrendItem:
    id: str
    title: str
    summary: str
    url: str
    source_name: str
    source_type: str
    category: str
    title_zh: str = ""
    summary_zh: str = ""
    translation_status: str = "待翻译"
    translation_source: str = ""
    market: str = "MX"
    language: str = "es-MX"
    published_at: str = ""
    collected_at: str = field(default_factory=now_iso)
    keywords: list[str] = field(default_factory=list)
    raw_score: float = 0.0
    opportunity_score: float = 0.0
    risk_level: str = "低"
    risk_reasons: list[str] = field(default_factory=list)
    product_suggestions: list[str] = field(default_factory=list)
    spanish_keywords: list[str] = field(default_factory=list)
    design_direction: str = ""
    design_prompt_zh: str = ""
    design_prompt_pt: str = ""
    image_url: str = ""
    artwork_urls: list[str] = field(default_factory=list)
    artwork_png_urls: list[str] = field(default_factory=list)
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    saves: int | None = None
    engagement_rate: float | None = None
    search_interest: float | None = None
    product_heat: float | None = None
    marketplace: str = ""
    search_query: str = ""
    marketplace_rank: int | None = None
    price: float | None = None
    currency: str = ""
    rating: float | None = None
    review_count: int | None = None
    sold_count: int | None = None
    # 商品详情字段：类目页内嵌数据只到封面图，详情图/SKU/描述要靠插件深挖或后端再抓一次 PDP 才有。
    # 字段名与插件导出行保持一致（images_full/sku_detail/description_raw），下游批量上传模板可直接复用。
    shop_name: str = ""
    # 商家 TikTok 账号页：网页版没有店铺页（平台只给 aweme:// 的 App 深链），能拼出来的入口就这一个。
    store_url: str = ""
    # 整店在售款数（PDP 的 seller.product_count）：拿它算“已抓到多少 / 全店多少”的覆盖率。
    shop_product_count: int | None = None
    price_max: float | None = None
    images_full: list[str] = field(default_factory=list)
    sku_detail: list[dict[str, Any]] = field(default_factory=list)
    description_raw: str = ""
    detail_at: str = ""
    marketplace_signal_confidence: str = "未验证"
    metric_window: str = ""
    metric_source: str = ""
    metric_confidence: str = "未验证"
    data_source: str = ""
    data_notes: list[str] = field(default_factory=list)
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

@dataclass
class SourceStatus:
    id: str
    name: str
    group: str
    source_type: str
    status: str
    message: str = ""
    item_count: int = 0
    configured: bool = True
    mode: str = ""
    url: str = ""
    updated_at: str = field(default_factory=now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

@dataclass
class ResearchReport:
    id: str
    generated_at: str
    market: str
    title: str
    executive_summary: str
    items: list[TrendItem]
    source_count: int
    degraded_sources: list[str] = field(default_factory=list)
    opportunities: list[TrendItem] = field(default_factory=list)
    daily_digest: dict[str, Any] = field(default_factory=dict)
    source_status: list[SourceStatus] = field(default_factory=list)
    manual_imports: list[dict[str, Any]] = field(default_factory=list)
    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["items"] = [item.to_dict() for item in self.items]
        payload["opportunities"] = [item.to_dict() for item in self.opportunities]
        payload["source_status"] = [status.to_dict() for status in self.source_status]
        return payload
