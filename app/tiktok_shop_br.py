"""巴西 TikTok Shop 商品拉取。

通过 Sendyx Data API 拉商品，并收成同一套字段，供页面表格和 CSV 使用：

- 关键词：GET /v1/products?region=BR&search=…&page=1..50&pageSize=10
- 店铺：GET /v1/shops/{id}/products?region=BR（数字店铺 ID；短链先解析 sellerId）
- 详情：GET /v1/products/{id}?region=BR

每次列表或详情 0.10 积分。密钥只读 SENDYX_API_KEY。
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

from .settings import settings
from .sources import _clean_text, _parse_compact_number, _parse_decimal

PROVIDER = "sendyx"
SEARCH_OP = "GET /v1/products"
SHOP_OP = "GET /v1/shops/{id}/products"
DETAIL_OP = "GET /v1/products/{id}"
# 文档：每次列表或详情 0.10 积分，1 积分 = 10 次请求。页大小固定 10，page 最大 50。
CREDIT_PER_REQUEST = Decimal("0.10")
PAGE_SIZE = 10
MAX_PAGE = 50
CANONICAL_PRODUCT_URL = "https://www.tiktok.com/view/product/{product_id}"
SHOP_PDP_URL = "https://www.tiktok.com/shop/pdp/{product_id}"
ANYAPI_STORE_URL = "https://www.tiktok.com/shop/store/{slug}/{seller_id}"
FX_URL = "https://api.frankfurter.app/latest?from=BRL&to=CNY"

_SELLER_QUERY_RE = re.compile(r"(?:sellerId|seller_id|shop_id|shopId)[=:](\d{5,})", re.I)
_STORE_PATH_RE = re.compile(r"/(?:store|shop)/[^?#]*?(\d{8,})(?:[/?#]|$)")
_PRODUCT_RE = re.compile(r"(?:view/product/|product/|pdp/)(?:[^/?#]*?/)?(\d{6,})")
_PRODUCT_QUERY_RE = re.compile(r"(?:product_id|productId)[=:](\d{6,})", re.I)
_PRODUCT_PAGE_RE = re.compile(r"/product/|/pdp/", re.I)

CSV_HEADERS = [
    "商品ID", "标题", "链接", "价格BRL", "最低价BRL", "最高价BRL", "价格人民币", "汇率",
    "标价币种", "标价原值", "评分", "评论数", "销量", "近30天销量", "近30天GMV", "GMV币种",
    "店铺ID", "店铺名", "类目", "主图", "展示图", "描述", "规格", "SKU", "来源", "Actor", "查询词",
]


class TikTokShopConfigError(Exception):
    """令牌或依赖没配好，调用方应直接告诉用户，不要发请求。"""


class TikTokShopCallError(Exception):
    """单次 Actor 调用失败。整次拉取会记下这条并继续其它查询。"""


# 页面上的数据源下拉。目前巴西店品只走 Sendyx。
STORE_SOURCES: dict[str, dict[str, str]] = {
    "sendyx": {
        "id": "sendyx",
        "label": "Sendyx 店铺商品",
        "note": "GET /v1/shops/{店铺ID}/products，region=BR。每页固定 10 条、0.10 积分，最多 50 页。请填数字店铺 ID 或能解析出 sellerId 的短链。只返回该时间窗内有销量的商品，不是整店全部在售。",
        "operation": SHOP_OP,
    },
}


@dataclass(frozen=True)
class PullRequest:
    shops: list[str]
    keywords: list[str]
    products: list[str]
    max_items: int
    store_source: str
    title_contains: str
    brl_cny_rate: float
    rate_source: str
    max_charge_usd: Decimal
    timeout_seconds: int
    with_details: bool = False
    sort_by: str = "revenue"
    shop_window: int = 30


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _lines(value: Any) -> list[str]:
    if isinstance(value, list):
        parts = value
    else:
        parts = re.split(r"[\n\r,;，；]+", str(value or ""))
    rows: list[str] = []
    seen: set[str] = set()
    for part in parts:
        text = _clean_text(part)
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            rows.append(text)
    return rows


def _decimal(value: Any, default: Decimal | None = None) -> Decimal:
    if value in (None, ""):
        if default is None:
            raise ValueError("缺少数字")
        return default
    try:
        return Decimal(str(value).strip())
    except Exception as error:
        raise ValueError("数字格式不正确") from error


def _usd(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP))


def _money(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, dict):
        for key in ("price_val", "sale_price", "real_price", "price", "min_sku_price", "max_sku_price", "amount", "price_str"):
            if key in value:
                parsed = _money(value.get(key))
                if parsed is not None:
                    return parsed
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return _parse_decimal(value)


def _count(value: Any) -> int | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return _parse_compact_number(str(value))


def _category_text(value: Any) -> str:
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, dict):
        return _clean_text(value.get("name") or value.get("category_name") or value.get("title") or "")
    if isinstance(value, list):
        parts = [_category_text(item) for item in value]
        return " / ".join(part for part in parts if part)
    return ""


# 主图是封面 cover_url，不在 images 里。images 是轮播展示图，product_desc 里的是详情图。
# seller.cover_url 是店铺头像，不能当成商品主图。
_MAIN_IMAGE_KEYS = ("cover_url", "cover", "main_image", "primaryImage", "productImage", "image_url", "thumbnail")


def _ordered_images(main: str, *groups: list[str]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    if main:
        ordered.append(main)
        seen.add(main)
    for group in groups:
        for url in group or []:
            if url and url not in seen:
                seen.add(url)
                ordered.append(url)
    return ordered


def _main_image(item: dict[str, Any]) -> str:
    for key in _MAIN_IMAGE_KEYS:
        urls = _urls_from(item.get(key))
        if urls:
            return urls[0]
    image = item.get("image")
    if isinstance(image, str):
        urls = _urls_from(image)
        if urls:
            return urls[0]
    return ""


def _desc_images(value: Any, depth: int = 0) -> list[str]:
    """详情描述块里的图。和轮播展示图、封面主图不是同一组。"""
    if depth > 6 or value is None:
        return []
    found: list[str] = []
    if isinstance(value, list):
        for entry in value:
            found.extend(_desc_images(entry, depth + 1))
        return found
    if not isinstance(value, dict):
        return []
    kind = str(value.get("type") or value.get("block_type") or "").lower()
    if kind in {"image", "img", "pic"} or any(key in value for key in ("url_list", "image", "img")):
        for key in ("image", "img", "url_list", "url", "src"):
            if key in value:
                found.extend(_urls_from(value.get(key)))
    for entry in value.values():
        if isinstance(entry, (dict, list)):
            found.extend(_desc_images(entry, depth + 1))
    return found


def _specifications_text(value: Any) -> str:
    if value in (None, "", []):
        return ""
    if isinstance(value, str):
        return _clean_text(value)
    parts: list[str] = []
    entries = value if isinstance(value, list) else [value]
    for entry in entries:
        if isinstance(entry, str):
            text = _clean_text(entry)
            if text:
                parts.append(text)
        elif isinstance(entry, dict):
            name = _clean_text(entry.get("name") or entry.get("key") or entry.get("label") or "")
            spec_value = _clean_text(entry.get("value") or entry.get("val") or "")
            text = f"{name}: {spec_value}".strip(": ") if name or spec_value else ""
            if text:
                parts.append(text)
    return "；".join(parts)


def _product_images(item: dict[str, Any]) -> list[str]:
    gallery = _urls_from(item.get("images"))
    image = item.get("image")
    if isinstance(image, list):
        gallery.extend(_urls_from(image))
    details = _desc_images(item.get("product_desc"))
    details.extend(_desc_images(item.get("desc_blocks")))
    details.extend(_desc_images(item.get("desc_info")))
    # 详情若带 images[]，第一张当主图，后面的展示图保留。
    if gallery:
        cover = _main_image(item)
        return _ordered_images(gallery[0], gallery[1:], [cover] if cover else [], details)
    return _ordered_images(_main_image(item), details)


def _description_text(value: Any, depth: int = 0) -> str:
    """详情接口的 product_desc 可能是字符串，也可能是图文块数组。"""
    if depth > 5 or value is None:
        return ""
    if isinstance(value, str):
        text = _clean_text(value)
        if text.startswith("http") or text.startswith("//"):
            return ""
        return text[:2000]
    parts: list[str] = []
    if isinstance(value, list):
        for entry in value:
            text = _description_text(entry, depth + 1)
            if text:
                parts.append(text)
    elif isinstance(value, dict):
        for key in ("text", "content", "description", "plain_text", "desc"):
            if isinstance(value.get(key), str):
                text = _clean_text(value[key])
                if text:
                    parts.append(text)
        for key, entry in value.items():
            if key in {"text", "content", "description", "plain_text", "desc"}:
                continue
            if isinstance(entry, (dict, list)):
                text = _description_text(entry, depth + 1)
                if text:
                    parts.append(text)
    unique: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if part not in seen:
            seen.add(part)
            unique.append(part)
    return "\n".join(unique)[:2000]


def _urls_from(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("//"):
            text = "https:" + text
        if text.startswith("http"):
            found.append(text)
    elif isinstance(value, dict):
        for key in ("url", "url_list", "image", "src", "origin_url"):
            found.extend(_urls_from(value.get(key)))
    elif isinstance(value, list):
        for entry in value:
            found.extend(_urls_from(entry))
    unique: list[str] = []
    seen: set[str] = set()
    for url in found:
        if url not in seen:
            seen.add(url)
            unique.append(url)
    return unique


def _normalize_skus(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        entries = [item for item in value.values() if isinstance(item, dict)]
    elif isinstance(value, list):
        entries = [item for item in value if isinstance(item, dict)]
    else:
        entries = []
    rows: list[dict[str, Any]] = []
    for sku in entries[:60]:
        specs: list[str] = []
        for spec in sku.get("sku_sale_props") or sku.get("spec_details") or sku.get("specs") or []:
            if not isinstance(spec, dict):
                continue
            name = _clean_text(spec.get("prop_name") or spec.get("name") or spec.get("spec_name") or "")
            prop_value = _clean_text(spec.get("prop_value") or spec.get("value") or spec.get("spec_value_name") or "")
            if prop_value:
                specs.append(f"{name}: {prop_value}" if name else prop_value)
        spec_text = " / ".join(specs) or _clean_text(sku.get("sku_name") or sku.get("spec") or sku.get("name") or "")
        stock = sku.get("stock") if isinstance(sku.get("stock"), int) else _count(sku.get("stock"))
        rows.append({
            "spec": spec_text,
            "price": _money(sku.get("real_price") if "real_price" in sku else sku.get("price") or sku.get("sale_price")),
            "stock": stock,
        })
    return rows


def _sku_brief(skus: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for sku in skus[:20]:
        spec = _clean_text(sku.get("spec") or "")
        price = sku.get("price")
        if spec and price is not None:
            parts.append(f"{spec}@{price}")
        elif spec:
            parts.append(spec)
    return " | ".join(parts)


def _blank_product() -> dict[str, Any]:
    return {
        "product_id": "",
        "title": "",
        "url": "",
        "price": None,
        "price_currency": "",
        "price_brl": None,
        "price_min_brl": None,
        "price_max_brl": None,
        "price_cny": None,
        "rating": None,
        "review_count": None,
        "sold_count": None,
        "sold_30d": None,
        "gmv_30d": None,
        "gmv_currency": "",
        "seller_id": "",
        "seller_name": "",
        "category": "",
        "image_url": "",
        "images": [],
        "description": "",
        "specifications": "",
        "skus": [],
        "source_kind": "",
        "source_actor": "",
        "source_query": "",
        "fx_brl_cny": None,
    }


def _seller(item: dict[str, Any]) -> dict[str, Any]:
    seller = item.get("seller")
    return seller if isinstance(seller, dict) else {}


def _is_tiktok_product_link(url: str) -> bool:
    text = _clean_text(url)
    parts = urlsplit(text)
    if parts.scheme.lower() not in {"http", "https"} or "tiktok.com" not in (parts.netloc or "").lower():
        return False
    return bool(re.search(r"/(?:pdp|view/product|product)(?:/|$)", parts.path or "", re.I))


def detail_request_url(product: dict[str, Any]) -> str:
    """详情接口优先用搜索/店铺结果里已有的 TikTok 商品链接，否则用 shop/pdp/<id>。"""
    current = _clean_text(product.get("url") or "")
    if _is_tiktok_product_link(current):
        return current
    product_id = str(product.get("product_id") or "")
    if re.fullmatch(r"\d{6,}", product_id):
        return SHOP_PDP_URL.format(product_id=product_id)
    if current:
        return current
    return CANONICAL_PRODUCT_URL.format(product_id=product_id)


def _apply_identity(product: dict[str, Any]) -> None:
    product_id = _clean_text(product.get("product_id") or "")
    current = _clean_text(product.get("url") or "")
    if re.fullmatch(r"\d{6,}", product_id) and not _is_tiktok_product_link(current):
        product["url"] = SHOP_PDP_URL.format(product_id=product_id)
    product["product_id"] = product_id


def apply_fx(product: dict[str, Any], rate: float, *, price_min: float | None = None, price_max: float | None = None) -> dict[str, Any]:
    currency = _clean_text(product.get("price_currency") or "").upper()
    price = product.get("price")
    product["fx_brl_cny"] = rate
    if price is None:
        return product
    if currency in {"", "BRL"}:
        product["price_currency"] = "BRL"
        product["price_brl"] = float(Decimal(str(price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        product["price_cny"] = float((Decimal(str(price)) * Decimal(str(rate))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        if price_min is not None:
            product["price_min_brl"] = float(Decimal(str(price_min)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        if price_max is not None:
            product["price_max_brl"] = float(Decimal(str(price_max)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return product


def normalize_keyword_row(item: dict[str, Any], *, keyword: str, rate: float) -> dict[str, Any]:
    seller = _seller(item)
    product = _blank_product()
    product["product_id"] = str(item.get("product_id") or item.get("productId") or "")
    product["title"] = _clean_text(item.get("product_title") or item.get("title") or item.get("product_name") or "")
    product["price"] = _money(item.get("real_price") if item.get("real_price") not in (None, "") else item.get("price"))
    product["price_currency"] = _clean_text(item.get("currency") or "BRL").upper() or "BRL"
    price_min = _money(item.get("min_price") if item.get("min_price") not in (None, "") else item.get("min_sku_price"))
    price_max = _money(item.get("max_price") if item.get("max_price") not in (None, "") else item.get("max_sku_price") or item.get("originalPrice"))
    product["rating"] = _money(item.get("product_rating") if item.get("product_rating") not in (None, "") else item.get("rating"))
    product["review_count"] = _count(item.get("review_count") if item.get("review_count") not in (None, "") else item.get("reviewCount"))
    product["sold_count"] = _count(item.get("total_sale_cnt") if item.get("total_sale_cnt") not in (None, "") else item.get("soldCount"))
    product["sold_30d"] = _count(item.get("total_sale_30d_cnt"))
    product["gmv_30d"] = _money(item.get("total_sale_gmv_30d_amt"))
    product["gmv_currency"] = product["price_currency"] if product["gmv_30d"] is not None else ""
    product["seller_id"] = str(seller.get("seller_id") or item.get("sellerId") or item.get("seller_id") or "")
    product["seller_name"] = _clean_text(seller.get("seller_name") or item.get("shopName") or item.get("seller_name") or "")
    product["category"] = _category_text(item.get("category"))
    images = _product_images(item)
    product["images"] = images
    product["image_url"] = images[0] if images else ""
    product["skus"] = _normalize_skus(item.get("skus"))
    product["source_kind"] = "keyword"
    product["source_actor"] = SEARCH_OP
    product["source_query"] = keyword
    _apply_identity(product)
    return apply_fx(product, rate, price_min=price_min, price_max=price_max)


def normalize_detail_row(item: dict[str, Any], *, product_url: str, rate: float) -> dict[str, Any]:
    seller = _seller(item)
    labels = item.get("labels") if isinstance(item.get("labels"), dict) else {}
    product = _blank_product()
    product["product_id"] = str(item.get("product_id") or item.get("productId") or "")
    if not product["product_id"]:
        try:
            product["product_id"] = extract_product_id(product_url)
        except ValueError:
            product["product_id"] = ""
    product["title"] = _clean_text(item.get("product_name") or item.get("title") or item.get("product_title") or "")
    product["price"] = _money(item.get("real_price") if item.get("real_price") not in (None, "") else item.get("price"))
    product["price_currency"] = _clean_text(item.get("currency") or "BRL").upper() or "BRL"
    product["rating"] = _money(labels.get("rating") if labels.get("rating") not in (None, "") else item.get("product_rating") or item.get("rating"))
    product["review_count"] = _count(item.get("review_count") if item.get("review_count") not in (None, "") else item.get("reviewCount"))
    product["sold_count"] = _count(item.get("sale_cnt") if item.get("sale_cnt") not in (None, "") else item.get("soldCount") or seller.get("total_sale_cnt"))
    product["sold_30d"] = _count(item.get("sale_30d_cnt"))
    product["gmv_30d"] = _money(item.get("gmv_30d_amt"))
    product["gmv_currency"] = product["price_currency"] if product["gmv_30d"] is not None else ""
    product["seller_id"] = str(seller.get("seller_id") or item.get("sellerId") or "")
    product["seller_name"] = _clean_text(seller.get("seller_name") or item.get("sellerName") or item.get("shopName") or item.get("seller_name") or "")
    product["category"] = _category_text(item.get("category"))
    images = _product_images(item)
    product["images"] = images
    product["image_url"] = images[0] if images else ""
    product["description"] = _description_text(item.get("product_desc") if item.get("product_desc") not in (None, "") else item.get("description") or item.get("desc"))
    product["specifications"] = _specifications_text(item.get("specifications"))
    product["skus"] = _normalize_skus(item.get("skus"))
    price_max = None if item.get("originalPrice") in (None, "") else _money(item.get("originalPrice"))
    product["detail_fetched"] = True
    product["source_kind"] = "detail"
    product["source_actor"] = DETAIL_OP
    product["source_query"] = product_url
    product["url"] = product_url
    _apply_identity(product)
    return apply_fx(product, rate, price_max=price_max)


def normalize_store_row(item: dict[str, Any], *, source_id: str, shop_id: str, rate: float, shop_name: str = "") -> dict[str, Any]:
    product = _blank_product()
    product["source_kind"] = "store"
    product["source_actor"] = SHOP_OP
    product["source_query"] = shop_id
    product["product_id"] = str(item.get("productId") or item.get("product_id") or "")
    product["title"] = _clean_text(item.get("title") or item.get("product_title") or item.get("productTitle") or "")
    product["price"] = _money(item.get("price") if item.get("price") not in (None, "") else item.get("real_price") or item.get("avgSellingPrice"))
    product["price_currency"] = _clean_text(item.get("currency") or "BRL").upper() or "BRL"
    product["rating"] = _money(item.get("rating"))
    product["review_count"] = _count(item.get("reviewCount") if item.get("reviewCount") not in (None, "") else item.get("review_count"))
    product["sold_count"] = _count(item.get("soldCount") if item.get("soldCount") not in (None, "") else item.get("unitsSold"))
    product["seller_id"] = str(item.get("sellerId") or item.get("shopId") or shop_id)
    product["seller_name"] = _clean_text(item.get("shopName") or shop_name or item.get("seller_name") or "")
    product["category"] = _category_text(item.get("category"))
    product["url"] = _clean_text(item.get("url") or item.get("productUrl") or "")
    images = _product_images(item)
    product["images"] = images
    product["image_url"] = images[0] if images else ""
    price_max = _money(item.get("originalPrice"))
    _apply_identity(product)
    return apply_fx(product, rate, price_max=price_max)


def _cents_to_brl(value: Any) -> float | None:
    """Sendyx 的 minPrice/maxPrice 是分。空字符串不当成 0。"""
    if value in (None, ""):
        return None
    number = _money(value)
    if number is None:
        return None
    return float((Decimal(str(number)) / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _sendyx_category(item: dict[str, Any]) -> str:
    names = []
    for key in ("categoryL1", "categoryL2", "categoryL3"):
        node = item.get(key)
        if isinstance(node, dict) and _clean_text(node.get("name") or ""):
            names.append(_clean_text(node.get("name") or ""))
    return " / ".join(names)


def normalize_sendyx_row(item: dict[str, Any], *, kind: str, query: str, rate: float, operation: str) -> dict[str, Any]:
    shop = item.get("shop") if isinstance(item.get("shop"), dict) else {}
    links = item.get("productLinks") if isinstance(item.get("productLinks"), dict) else {}
    product = _blank_product()
    product["product_id"] = str(item.get("id") or item.get("productId") or item.get("product_id") or "")
    product["title"] = _clean_text(item.get("name") or item.get("title") or "")
    product["url"] = _clean_text(item.get("productUrl") or links.get("web") or item.get("url") or "")
    cover = _clean_text(item.get("coverUrl") or item.get("image") or "")
    images = _urls_from(item.get("images"))
    if cover:
        images = _ordered_images(cover, images)
    elif images:
        images = _ordered_images(images[0], images[1:])
    product["images"] = images
    product["image_url"] = images[0] if images else ""
    price = _cents_to_brl(item.get("minPrice"))
    if price is None:
        price = _money(item.get("unitPrice") if item.get("unitPrice") not in (None, "") else item.get("price"))
    product["price"] = price
    product["price_currency"] = "BRL"
    price_max = _cents_to_brl(item.get("maxPrice"))
    product["rating"] = _money(item.get("rating"))
    product["review_count"] = _count(item.get("reviewCount"))
    product["sold_count"] = _count(item.get("sales"))
    product["sold_30d"] = _count(item.get("sales30d"))
    product["gmv_30d"] = _money(item.get("revenue30d") if item.get("revenue30d") not in (None, "") else item.get("revenue"))
    product["gmv_currency"] = "BRL" if product["gmv_30d"] is not None else ""
    product["seller_id"] = str(shop.get("id") or item.get("sellerId") or "")
    product["seller_name"] = _clean_text(shop.get("name") or item.get("shopName") or item.get("sellerName") or "")
    product["category"] = _sendyx_category(item)
    product["source_kind"] = kind
    product["source_actor"] = operation
    product["source_query"] = query
    if kind == "detail":
        product["detail_fetched"] = True
    _apply_identity(product)
    return apply_fx(product, rate, price_max=price_max)


def title_matches(title: str, needle: str) -> bool:
    wanted = _clean_text(needle).casefold()
    if not wanted:
        return True
    return wanted in _clean_text(title).casefold()


def split_notice_rows(items: list[Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """免费计划的店铺 Actor 会混入 type=notice。这些行不进表，原文留给页面提示。"""
    products: list[dict[str, Any]] = []
    notices: list[str] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or "").strip().lower()
        if kind in {"notice", "error"}:
            text = item.get("notice") or item.get("message") or item.get("error") or item.get("text") or item.get("title")
            notices.append(_clean_text(text) or ("数据源返回了一条说明" if kind == "notice" else "数据源返回了一条错误"))
            continue
        products.append(item)
    return products, notices


def follow_http_until_app_scheme(url: str, getter: Callable[[str], tuple[int, str, str]] | None = None) -> str:
    """顺着 HTTP 跳转走，下一步若是 snssdk / 其它 App scheme 就停下来，把该地址返回。

    vt.tiktok.com 短链会 302 到 snssdk1180://ec/store?...sellerId=<id>。
    不能让 HTTP 客户端再去请求这个 scheme。
    """
    fetch = getter or _redirect_get
    current = url
    if urlsplit(current).scheme.lower() not in {"http", "https"}:
        return current
    for _ in range(6):
        status, location, final_url = fetch(current)
        if status in {301, 302, 303, 307, 308} and location:
            nxt = urljoin(current, location.strip())
            if urlsplit(nxt).scheme.lower() not in {"http", "https"}:
                return nxt
            current = nxt
            continue
        return final_url or current
    return current


def _redirect_get(url: str) -> tuple[int, str, str]:
    import httpx

    client_kwargs: dict[str, Any] = {
        "trust_env": settings.use_system_proxy,
        "follow_redirects": False,
        "timeout": settings.request_timeout_seconds,
    }
    if settings.outbound_proxy:
        client_kwargs["proxy"] = settings.outbound_proxy
    headers = {"User-Agent": "LatamTrendAssistant/0.3 public-research"}
    with httpx.Client(**client_kwargs) as client:
        response = client.get(url, headers=headers)
    return response.status_code, response.headers.get("location", ""), str(response.url)


def resolve_shop_id(value: str) -> str:
    """从纯数字店铺 ID、店铺链接或 vt.tiktok.com 短链里取出 sellerId。"""
    text = _clean_text(value)
    if not text:
        raise ValueError("店铺输入为空。")
    if _PRODUCT_PAGE_RE.search(text):
        raise ValueError(f"「{text}」是商品链接，请填到「单个商品」，不要填到店铺。")
    if re.fullmatch(r"\d{5,24}", text):
        return text
    found = _SELLER_QUERY_RE.search(text) or _STORE_PATH_RE.search(text)
    if found:
        return found.group(1)
    if urlsplit(text).scheme.lower() in {"http", "https"}:
        try:
            final = follow_http_until_app_scheme(text)
        except Exception as error:
            raise ValueError(f"无法打开店铺链接「{text}」：{error.__class__.__name__}") from error
        found = _SELLER_QUERY_RE.search(final) or _STORE_PATH_RE.search(final)
        if found:
            return found.group(1)
        raise ValueError(f"打开「{text}」后没有解析到 sellerId。短链应跳到 snssdk1180://ec/store?sellerId=店铺ID。")
    raise ValueError(f"无法识别店铺「{text}」。请填数字店铺 ID、TikTok 店铺链接，或 vt.tiktok.com 短链。")


def anyapi_store_url(value: str) -> str:
    """把短链或纯 ID 收成带数字 ID 的店铺页。Sendyx 店铺接口用的是这个 ID。

    已经是 /store/<slug>/<id> 的链接原样使用。短链和纯 ID 先解析 sellerId，
    再拼成 https://www.tiktok.com/shop/store/shop/<sellerId>。
    """
    text = _clean_text(value)
    parts = urlsplit(text)
    if parts.scheme.lower() in {"http", "https"} and "tiktok.com" in parts.netloc.lower() and not _PRODUCT_PAGE_RE.search(text):
        match = re.search(r"/store/([^/?#]+)/(\d{5,})", parts.path)
        if match:
            return f"https://www.tiktok.com/shop/store/{match.group(1)}/{match.group(2)}"
    seller_id = resolve_shop_id(text)
    return ANYAPI_STORE_URL.format(slug="shop", seller_id=seller_id)


def resolve_shops(values: list[str]) -> tuple[list[str], list[str]]:
    shop_ids: list[str] = []
    errors: list[str] = []
    seen: set[str] = set()
    for value in values:
        try:
            shop_id = resolve_shop_id(value)
        except ValueError as error:
            errors.append(str(error))
            continue
        if shop_id in seen:
            continue
        seen.add(shop_id)
        shop_ids.append(shop_id)
    return shop_ids, errors


def extract_product_id(value: str) -> str:
    text = _clean_text(value)
    if re.fullmatch(r"\d{6,24}", text):
        return text
    match = _PRODUCT_RE.search(text) or _PRODUCT_QUERY_RE.search(text)
    if not match:
        raise ValueError(
            f"无法从「{text}」提取商品 ID。详情接口只接受 https://www.tiktok.com/view/product/<数字ID>，"
            "shop.tiktok.com 链接会先抽出数字 ID 再转换。"
        )
    return match.group(1)


def normalize_product_url(value: str) -> str:
    text = _clean_text(value)
    if _is_tiktok_product_link(text):
        return text
    return SHOP_PDP_URL.format(product_id=extract_product_id(text))


def normalize_product_urls(values: list[str]) -> tuple[list[str], list[str]]:
    urls: list[str] = []
    errors: list[str] = []
    seen: set[str] = set()
    for value in values:
        try:
            url = normalize_product_url(value)
        except ValueError as error:
            errors.append(str(error))
            continue
        if url in seen:
            continue
        seen.add(url)
        urls.append(url)
    return urls, errors


def parse_request(payload: dict[str, Any] | None) -> PullRequest:
    payload = payload or {}
    shops = _lines(payload.get("shops", payload.get("shop_ids", "")))
    keywords = _lines(payload.get("keywords", ""))
    products = _lines(payload.get("products", payload.get("product_urls", "")))
    if not shops and not keywords and not products:
        raise ValueError("请至少填写一个店铺、一个关键词，或一个商品链接 / 商品 ID。")
    try:
        max_items = int(payload.get("max_items") or 10)
    except (TypeError, ValueError) as error:
        raise ValueError("最多条数必须是整数。") from error
    if max_items < 1 or max_items > 500:
        raise ValueError("最多条数需在 1 到 500 之间。Sendyx 每页 10 条，最多 50 页。")
    store_source = _clean_text(payload.get("store_source") or "sendyx") or "sendyx"
    if store_source not in STORE_SOURCES:
        store_source = "sendyx"
    raw_rate = payload.get("brl_cny_rate", None)
    if raw_rate in (None, ""):
        rate = float(settings.brl_cny_rate)
        rate_source = "配置值 BRL_CNY_RATE"
    else:
        try:
            rate = float(raw_rate)
        except (TypeError, ValueError) as error:
            raise ValueError("BRL→人民币汇率必须是数字。") from error
        rate_source = "本次输入"
    if not (0 < rate <= 100):
        raise ValueError("BRL→人民币汇率需要是大于 0 且不超过 100 的数字。")
    cap = _decimal(payload.get("max_charge_usd"), Decimal(str(settings.tiktok_shop_max_credits)))
    if cap <= 0 or cap > Decimal("100"):
        raise ValueError("花费上限需大于 0 且不超过 100 积分。")
    sort_by = _clean_text(payload.get("sort_by") or "revenue") or "revenue"
    if sort_by not in {"revenue", "sales", "revenue30d", "sales30d", "acceleration", "revenuePerCreator", "commission"}:
        sort_by = "revenue"
    try:
        shop_window = int(payload.get("shop_window") or 30)
    except (TypeError, ValueError):
        shop_window = 30
    if shop_window not in {7, 30, 90}:
        shop_window = 30
    timeout = max(15, int(settings.tiktok_shop_timeout_seconds))
    return PullRequest(
        shops=shops,
        keywords=keywords,
        products=products,
        max_items=max_items,
        store_source=store_source,
        title_contains=_clean_text(payload.get("title_contains") or ""),
        brl_cny_rate=rate,
        rate_source=rate_source,
        max_charge_usd=cap.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP),
        timeout_seconds=timeout,
        with_details=_flag(payload.get("with_details")),
        sort_by=sort_by,
        shop_window=shop_window,
    )


def _fetch_live_brl_cny() -> tuple[float, str]:
    import httpx

    response = httpx.get(FX_URL, timeout=5, follow_redirects=True, trust_env=settings.use_system_proxy)
    response.raise_for_status()
    payload = response.json()
    rate = float(payload["rates"]["CNY"])
    if rate <= 0:
        raise ValueError("汇率无效")
    return rate, str(payload.get("date") or "")


def lookup_rate(*, live: bool) -> dict[str, Any]:
    configured = float(settings.brl_cny_rate)
    if not live:
        return {"rate": configured, "source": "配置值 BRL_CNY_RATE"}
    try:
        rate, as_of = _fetch_live_brl_cny()
        return {"rate": round(rate, 4), "source": "实时汇率", "as_of": as_of}
    except Exception:
        return {
            "rate": configured,
            "source": "配置值 BRL_CNY_RATE",
            "live_error": "实时汇率暂时不可用，已改用配置值。",
        }


def public_config(*, live_rate: bool = False) -> dict[str, Any]:
    fx = lookup_rate(live=live_rate)
    return {
        "market": "BR",
        "provider": PROVIDER,
        "cost_unit": "credits",
        "credit_brl": settings.sendyx_credit_brl,
        "token_configured": bool(settings.sendyx_api_key),
        "brl_cny_rate": fx["rate"],
        "rate_source": fx["source"],
        "rate_as_of": fx.get("as_of") or "",
        "rate_note": fx.get("live_error") or "",
        "max_charge_usd": settings.tiktok_shop_max_credits,
        "timeout_seconds": max(15, int(settings.tiktok_shop_timeout_seconds)),
        "store_sources": [
            {"id": spec["id"], "label": spec["label"], "note": spec["note"], "actor": spec["operation"]}
            for spec in STORE_SOURCES.values()
        ],
        "pricing": {
            "credits_per_request": float(CREDIT_PER_REQUEST),
            "page_size": PAGE_SIZE,
            "max_page": MAX_PAGE,
            "credit_brl": settings.sendyx_credit_brl,
        },
        "pricing_note": "这是 Sendyx 商品目录，数据大约比 TikTok 站内晚一天，不是站内实时搜索。每次列表或详情 0.10 积分（1 积分 = 10 次）。套餐不同，页面按 1 积分约 R$0.60 估算，约 R$0.06/次。页大小固定 10，最多 50 页。测试密钥 sdx_test_ 不扣积分。",
    }


def _pages_for(max_items: int) -> int:
    if max_items <= 0:
        return 0
    return min(MAX_PAGE, (max_items + PAGE_SIZE - 1) // PAGE_SIZE)


def estimate_pull(request: PullRequest) -> dict[str, Any]:
    lines: list[dict[str, Any]] = []
    total = Decimal("0")
    pages = _pages_for(request.max_items)
    if request.shops:
        usd = CREDIT_PER_REQUEST * pages * len(request.shops)
        total += usd
        lines.append({
            "label": f"店铺 · Sendyx × {len(request.shops)}",
            "usd": _usd(usd),
            "detail": f"每个店铺最多 {pages} 页 × 0.10 积分（每页 {PAGE_SIZE} 条，最多 {MAX_PAGE} 页）",
        })
    if request.keywords:
        usd = CREDIT_PER_REQUEST * pages * len(request.keywords)
        total += usd
        detail = f"每个关键词最多 {pages} 页 × 0.10 积分。pageSize 固定 {PAGE_SIZE}，按页计费不是按条"
        if request.title_contains:
            detail += "。标题过滤在本地，滤掉的行也算在已请求的页里"
        lines.append({"label": f"关键词 · {len(request.keywords)} 个", "usd": _usd(usd), "detail": detail})
    if request.products:
        usd = CREDIT_PER_REQUEST * len(request.products)
        total += usd
        lines.append({
            "label": f"商品详情 · {len(request.products)} 个",
            "usd": _usd(usd),
            "detail": "每个商品 1 次 × 0.10 积分",
        })
    if request.with_details and (request.keywords or request.shops):
        usd = CREDIT_PER_REQUEST * request.max_items
        total += usd
        lines.append({
            "label": f"整表详情 · 最多 {request.max_items} 个",
            "usd": _usd(usd),
            "detail": "每个再请求一次详情，0.10 积分。列表已有封面和销量；详情补价格区间和评价。想省积分就关掉，改用每行的「拉取详情」。",
        })
    note = "费用是积分。约合人民币按 1 积分 R$0.60 估算，实际以 Sendyx 套餐为准。校验失败的请求不扣积分。"
    if total > request.max_charge_usd:
        note = "预估超过本次积分上限。到顶后停止翻页，结果可能不完整。" + note
    return {
        "estimate_usd": _usd(total),
        "estimate_credits": _usd(total),
        "cap_usd": _usd(request.max_charge_usd),
        "within_cap": total <= request.max_charge_usd,
        "lines": lines,
        "note": note,
        "brl_cny_rate": request.brl_cny_rate,
        "rate_source": request.rate_source,
    }


class _Budget:
    def __init__(self, cap: Decimal):
        self.cap = cap
        self.spent = Decimal("0")
        self.known = Decimal("0")
        self.complete = True

    @property
    def remaining(self) -> Decimal:
        left = self.cap - self.spent
        return left if left > 0 else Decimal("0")

    def add(self, amount: Any) -> None:
        if amount is None:
            return
        value = Decimal(str(amount))
        self.spent += value
        self.known += value


def _configured_environment() -> str:
    key = settings.sendyx_api_key.strip()
    if key.startswith("sdx_test_"):
        return "sandbox"
    if key.startswith("sdx_live_"):
        return "live"
    return ""


def _environment_name(header: str) -> str:
    raw = _clean_text(header).lower()
    if raw in {"sandbox", "test"}:
        return "sandbox"
    if raw in {"live", "production", "prod"}:
        return "live"
    return _configured_environment()


def _afford(budget: _Budget, cost: Decimal, label: str) -> str | None:
    if budget.remaining + Decimal("0.0000001") >= cost:
        return None
    if budget.spent == 0:
        return (
            f"{label}：花费上限是 {_usd(budget.cap)} 积分，低于单次 0.10 积分，所以没有发出请求。"
            "请把「花费上限（积分）」调到至少 0.10。这个上限按积分算，不是美元。这不是目录为空。"
        )
    return (
        f"{label}：已用 {_usd(budget.spent)} 积分，剩余 {_usd(budget.remaining)} 积分，不够再请求一次（0.10 积分）。"
        "已停止翻页。这不是目录为空。"
    )


def sendyx_get(path: str, params: dict[str, Any], timeout_seconds: int) -> dict[str, Any]:
    """GET Sendyx。密钥放在 Authorization 头，不写进异常。"""
    import httpx

    key = settings.sendyx_api_key.strip()
    if not key:
        raise TikTokShopConfigError("未配置 SENDYX_API_KEY。请在项目根目录的 .env 里填写后重启服务。不要把密钥写进代码或提交到仓库。")
    client_kwargs: dict[str, Any] = {
        "trust_env": settings.use_system_proxy,
        "timeout": max(15, int(timeout_seconds)),
    }
    if settings.outbound_proxy:
        client_kwargs["proxy"] = settings.outbound_proxy
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    url = settings.sendyx_base_url.rstrip("/") + path
    try:
        with httpx.Client(**client_kwargs) as client:
            response = client.get(url, params=params, headers=headers)
    except Exception as error:
        raise TikTokShopCallError(f"Sendyx 请求失败：{error.__class__.__name__}") from error
    credits_header = response.headers.get("x-credits-cost")
    environment = response.headers.get("x-sendyx-environment") or ""
    if response.status_code >= 400:
        raise _sendyx_http_error(response, environment)
    try:
        payload = response.json()
    except Exception as error:
        raise TikTokShopCallError("Sendyx 返回的不是 JSON。") from error
    if not isinstance(payload, dict):
        raise TikTokShopCallError("Sendyx 返回格式无法识别。")
    extra = {"_http_status": response.status_code}
    if credits_header not in (None, ""):
        extra["_credits"] = credits_header
    remaining = response.headers.get("x-credits-remaining")
    if remaining not in (None, ""):
        extra["_credits_remaining"] = remaining
    named = _environment_name(environment)
    if named:
        extra["_environment"] = named
    return {**payload, **extra}


def _sendyx_http_error(response, environment: str) -> TikTokShopCallError:
    status = response.status_code
    code = ""
    message = ""
    try:
        payload = response.json()
        if isinstance(payload, dict):
            code = _clean_text(payload.get("error") or "")
            message = _clean_text(payload.get("message") or "")
    except Exception:
        message = _clean_text(getattr(response, "text", "")[:180])
    env = f" 环境 {environment}。" if environment else ""
    if status in {401, 403}:
        text = (
            f"Sendyx HTTP {status} {code or 'invalid_credentials'}：密钥无效或未授权。"
            f"请检查 .env 里的 SENDYX_API_KEY，不要把密钥提交到仓库。{env}"
        )
    elif status == 402:
        text = (
            f"Sendyx HTTP 402 {code or 'insufficient_credits'}：积分不足。{message}{env}"
            "请到控制台购买积分后再试。这不是目录为空。"
        )
    else:
        text = f"Sendyx HTTP {status} {code}：{message or '请求被拒绝'}。{env}"
    return TikTokShopCallError(" ".join(text.split()))


def _credits_of(payload: dict[str, Any]) -> Decimal:
    raw = payload.get("_credits")
    if raw in (None, ""):
        return CREDIT_PER_REQUEST
    try:
        return Decimal(str(raw))
    except Exception:
        return CREDIT_PER_REQUEST


def _list_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = payload.get("data")
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _pagination(payload: dict[str, Any]) -> dict[str, Any]:
    page = payload.get("pagination")
    return page if isinstance(page, dict) else {}


def _merge(rows: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> None:
    index = {row.get("product_id"): pos for pos, row in enumerate(rows) if row.get("product_id")}
    for product in incoming:
        product_id = product.get("product_id")
        if product_id and product_id in index:
            current = rows[index[product_id]]
            for key, value in product.items():
                if value not in (None, "", [], {}):
                    if key in {"source_kind", "source_actor", "source_query"} and current.get("source_kind") not in {"", "detail"} and product.get("source_kind") == "detail":
                        continue
                    if key == "images":
                        if product.get("source_kind") == "detail" and value:
                            extras = [url for url in (current.get("images") or []) if url not in value]
                            current["images"] = list(value) + extras
                        else:
                            main = str(current.get("image_url") or product.get("image_url") or "")
                            current["images"] = _ordered_images(main, current.get("images") or [], value)
                        if current["images"]:
                            current["image_url"] = current["images"][0]
                        continue
                    if key == "image_url" and current.get("image_url"):
                        continue
                    current[key] = value
            continue
        rows.append(product)
        if product_id:
            index[product_id] = len(rows) - 1


def _count_or_unknown(value: Any) -> str:
    if isinstance(value, bool) or value in (None, ""):
        return "未知"
    try:
        return str(int(value))
    except (TypeError, ValueError):
        return "未知"


def _empty_catalog_note(label: str, *, kind: str, total: Any, total_pages: Any, environment: str) -> str:
    pages = _count_or_unknown(total_pages)
    count = _count_or_unknown(total)
    if environment == "sandbox":
        env = " 环境是 sandbox（X-Sendyx-Environment 或测试密钥）。测试目录只有 24 个虚构商品，真实关键词和真实店铺 ID 对不上。"
    elif environment == "live":
        env = " 环境是 live。"
    else:
        env = " 响应没有带 X-Sendyx-Environment，无法从这次结果区分 live 和测试密钥。"
    if kind == "keyword":
        hint = " search 只匹配目录商品名里的一段文字，大约比 TikTok 站内晚一天，不是站内实时搜索。可换更宽的词，例如 capa 或 capa iphone。"
    else:
        hint = " 店铺接口只返回该时间窗里卖出过的商品，空列表不是字段没映射上。短链里的 sellerId 和商品详情里的 shop.id 可能不是同一个数。"
    return f"{label}：HTTP 200，data 为空，pagination.total={count}，totalPages={pages}。{hint}{env}"


def _pull_pages(poster, path: str, params: dict[str, Any], request: PullRequest, budget: _Budget, label: str) -> dict[str, Any]:
    collected: list[dict[str, Any]] = []
    notices: list[str] = []
    errors: list[str] = []
    calls: list[dict[str, Any]] = []
    http_status = None
    total = None
    total_pages = None
    environment = _configured_environment()
    for page in range(1, _pages_for(request.max_items) + 1):
        if len(collected) >= request.max_items:
            break
        blocked = _afford(budget, CREDIT_PER_REQUEST, label)
        if blocked:
            errors.append(blocked)
            break
        query = {**params, "region": "BR", "page": page, "pageSize": PAGE_SIZE}
        try:
            payload = poster(path, query, request.timeout_seconds)
        except TikTokShopCallError as error:
            errors.append(f"{label} 第 {page} 页：{error}")
            break
        if not isinstance(payload, dict):
            errors.append(f"{label} 第 {page} 页：Sendyx 返回格式无法识别。")
            break
        charged = _credits_of(payload)
        budget.add(charged)
        http_status = payload.get("_http_status") or 200
        if payload.get("_environment"):
            environment = str(payload.get("_environment"))
        info = _pagination(payload)
        if page == 1:
            total = info.get("total")
            total_pages = info.get("totalPages")
        calls.append({
            "actor": path,
            "status": "SUCCEEDED",
            "http_status": http_status,
            "cost_usd": float(charged),
            "summary": f"page={page} total={_count_or_unknown(info.get('total'))}",
            "environment": environment,
            "capped": False,
        })
        data = payload.get("data")
        if data is not None and not isinstance(data, list):
            keys = ", ".join(sorted(str(key) for key in payload.keys() if not str(key).startswith("_")))
            errors.append(f"{label} 第 {page} 页：HTTP {http_status} 的 data 不是数组（响应字段：{keys}）。")
            break
        rows = _list_rows(payload)
        collected.extend(rows)
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        if page == 1 and meta.get("dataUpTo"):
            notices.append(f"Sendyx 目录数据截至 {meta.get('dataUpTo')}，大约比 TikTok 站内晚一天，不是实时搜索页。")
        page_count = info.get("totalPages")
        has_more = info.get("hasMore")
        if isinstance(page_count, int) and page >= page_count:
            break
        if has_more is False:
            break
        if len(rows) < PAGE_SIZE:
            break
    return {
        "rows": collected[: request.max_items],
        "notices": notices,
        "errors": errors,
        "calls": calls,
        "http_status": http_status,
        "total": total,
        "total_pages": total_pages,
        "environment": environment,
    }


def _products_from_rows(rows: list[dict[str, Any]], *, kind: str, query: str, request: PullRequest, operation: str, shop_id: str = "") -> tuple[list[dict[str, Any]], int]:
    products = []
    dropped = 0
    for item in rows:
        product = normalize_sendyx_row(item, kind=kind, query=query, rate=request.brl_cny_rate, operation=operation)
        if shop_id and not product["seller_id"]:
            product["seller_id"] = shop_id
        if not product["product_id"] and not product["title"]:
            dropped += 1
            continue
        if kind == "keyword" and not title_matches(product["title"], request.title_contains):
            continue
        products.append(product)
        if len(products) >= request.max_items:
            break
    return products, dropped


def _pull_keyword(poster, keyword: str, request: PullRequest, budget: _Budget):
    label = f"关键词「{keyword}」"
    batch = _pull_pages(
        poster, "/v1/products", {"search": keyword, "sortBy": request.sort_by}, request, budget, label,
    )
    products, dropped = _products_from_rows(batch["rows"], kind="keyword", query=keyword, request=request, operation=SEARCH_OP)
    notices = list(batch["notices"])
    errors = list(batch["errors"])
    scanned = sum(1 for item in batch["rows"] if str(item.get("id") or item.get("productId") or item.get("name") or item.get("title") or ""))
    if request.title_contains and scanned and not products and not dropped:
        notices.append(f"关键词「{keyword}」返回了 {scanned} 条，但没有标题包含「{request.title_contains}」的商品。是标题过滤把结果清掉了，不是接口 0 条。")
    elif dropped and not products:
        errors.append(f"关键词「{keyword}」返回了 {dropped} 条，但没有 id 也没有标题，没法放进表格。")
    elif not products and not errors and batch["calls"]:
        notices.append(_empty_catalog_note(
            label, kind="keyword", total=batch["total"], total_pages=batch["total_pages"], environment=batch["environment"],
        ))
    for call in batch["calls"]:
        call["actor"] = SEARCH_OP
    return products, notices, errors, batch["calls"]


def _shop_id_note(shop_input: str, shop_id: str) -> str:
    if _clean_text(shop_input) == shop_id:
        return f"店铺实际请求的 ID 是 {shop_id}。"
    return f"店铺实际请求的 ID 是 {shop_id}（由「{shop_input}」解析出的 sellerId）。"


def _pull_store(poster, shop_input: str, request: PullRequest, budget: _Budget):
    try:
        shop_id = resolve_shop_id(shop_input)
    except ValueError as error:
        return [], [], [str(error)], []
    label = f"店铺 {shop_id}"
    notices = [_shop_id_note(shop_input, shop_id)]
    batch = _pull_pages(
        poster, f"/v1/shops/{shop_id}/products", {"window": request.shop_window}, request, budget, label,
    )
    products, dropped = _products_from_rows(
        batch["rows"], kind="store", query=shop_id, request=request, operation=SHOP_OP, shop_id=shop_id,
    )
    notices.extend(batch["notices"])
    errors = list(batch["errors"])
    calls = list(batch["calls"])
    if dropped and not products:
        errors.append(f"店铺 {shop_id} 返回了 {dropped} 条，但没有 id 也没有标题，没法放进表格。")
    elif not products and not errors and batch["calls"] and request.shop_window == 30:
        notices.append(
            f"店铺 {shop_id} 在 window=30 没有销量商品（HTTP 200，pagination.total={_count_or_unknown(batch['total'])}，totalPages={_count_or_unknown(batch['total_pages'])}）。"
            "已自动再用 window=90 查一次。这个接口只含该时间窗里卖出过的商品，空列表不是解析错误。"
        )
        wider = _pull_pages(
            poster, f"/v1/shops/{shop_id}/products", {"window": 90}, request, budget, f"店铺 {shop_id}（90 天）",
        )
        products, dropped = _products_from_rows(
            wider["rows"], kind="store", query=shop_id, request=request, operation=SHOP_OP, shop_id=shop_id,
        )
        notices.extend(wider["notices"])
        errors.extend(wider["errors"])
        calls.extend(wider["calls"])
        if products:
            notices.append(f"window=90 返回了 {len(products)} 条。近 30 天窗口里没有销量。")
        elif not errors:
            notices.append(_empty_catalog_note(
                f"店铺 {shop_id}（window=90）", kind="store", total=wider["total"], total_pages=wider["total_pages"], environment=wider["environment"] or batch["environment"],
            ))
    elif not products and not errors and batch["calls"]:
        notices.append(_empty_catalog_note(
            f"{label}（window={request.shop_window}）", kind="store", total=batch["total"], total_pages=batch["total_pages"], environment=batch["environment"],
        ))
    for call in calls:
        call["actor"] = SHOP_OP
    return products, notices, errors, calls


def _pull_detail(poster, product_url: str, request: PullRequest, budget: _Budget):
    blocked = _afford(budget, CREDIT_PER_REQUEST, "商品详情")
    if blocked:
        return [], [], [f"{product_url}：{blocked}"], []
    try:
        product_id = product_url if re.fullmatch(r"\d{6,}", product_url) else extract_product_id(product_url)
    except ValueError as error:
        return [], [], [str(error)], []
    path = f"/v1/products/{product_id}"
    try:
        payload = poster(path, {"region": "BR"}, request.timeout_seconds)
    except TikTokShopCallError as error:
        return [], [], [f"商品详情 {product_id}：{error}"], []
    charged = _credits_of(payload)
    budget.add(charged)
    calls = [{"actor": DETAIL_OP, "status": "SUCCEEDED", "cost_usd": float(charged), "summary": product_id, "capped": False}]
    data = payload.get("data")
    item = data if isinstance(data, dict) else {}
    if not item:
        return [], [f"商品 {product_id} 没有返回详情。"], [], calls
    product = normalize_sendyx_row(item, kind="detail", query=product_url, rate=request.brl_cny_rate, operation=DETAIL_OP)
    if not product["title"] and not product["product_id"]:
        return [], [f"商品 {product_id} 没有返回可用字段。"], [], calls
    return [product], [], [], calls


def _enrich_with_details(poster, products, request, budget, already_urls):
    already_ids: set[str] = set()
    for url in already_urls:
        try:
            already_ids.add(extract_product_id(url))
        except ValueError:
            continue
    targets = []
    seen: set[str] = set()
    for product in products:
        product_id = str(product.get("product_id") or "")
        if not re.fullmatch(r"\d{6,}", product_id) or product_id in seen or product_id in already_ids:
            continue
        seen.add(product_id)
        targets.append(product)
        if len(targets) >= request.max_items:
            break
    notices: list[str] = []
    errors: list[str] = []
    calls: list[dict[str, Any]] = []
    enriched = 0
    for target in targets:
        rows, notes, fails, made = _pull_detail(poster, detail_request_url(target), request, budget)
        _merge(products, rows)
        notices.extend(notes)
        errors.extend(fails)
        calls.extend(made)
        if rows:
            enriched += 1
        if any("积分" in fail or "402" in fail or "余额" in fail for fail in fails):
            break
    if targets:
        notices.append(f"已为 {enriched}/{len(targets)} 个商品请求详情。Sendyx 详情通常补价格区间和评价，封面多半仍是一张。")
    return notices, errors, calls


def pull(request: PullRequest, *, client: Any = None, poster: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    del client
    send = poster or sendyx_get
    if poster is None and not settings.sendyx_api_key.strip():
        raise TikTokShopConfigError("未配置 SENDYX_API_KEY。请在项目根目录的 .env 里填写后重启服务。不要把密钥写进代码或提交到仓库。")
    product_urls, product_errors = normalize_product_urls(request.products)
    estimate = estimate_pull(replace(request, products=product_urls))
    budget = _Budget(request.max_charge_usd)
    products: list[dict[str, Any]] = []
    notices: list[str] = []
    errors = list(product_errors)
    calls: list[dict[str, Any]] = []
    for shop in request.shops:
        rows, notes, fails, made = _pull_store(send, shop, request, budget)
        _merge(products, rows)
        notices.extend(notes)
        errors.extend(fails)
        calls.extend(made)
    for keyword in request.keywords:
        rows, notes, fails, made = _pull_keyword(send, keyword, request, budget)
        _merge(products, rows)
        notices.extend(notes)
        errors.extend(fails)
        calls.extend(made)
    for product_url in product_urls:
        rows, notes, fails, made = _pull_detail(send, product_url, request, budget)
        _merge(products, rows)
        notices.extend(notes)
        errors.extend(fails)
        calls.extend(made)
    if request.with_details:
        notes, fails, made = _enrich_with_details(send, products, request, budget, set(product_urls))
        notices.extend(notes)
        errors.extend(fails)
        calls.extend(made)
    environments = {str(call.get("environment") or "") for call in calls}
    if _configured_environment() == "sandbox" or "sandbox" in environments:
        notices.insert(0, "这次走的是 Sendyx 测试环境（sandbox）。测试目录只有 24 个虚构商品，像 capinha 这样的真实词和真实店铺 ID 都会是 0 条。查巴西站目录请换 sdx_live_ 密钥。")
    return {
        "ok": not errors or bool(products),
        "market": "BR",
        "provider": PROVIDER,
        "products": products,
        "count": len(products),
        "empty": not products,
        "notices": list(dict.fromkeys(note for note in notices if note)),
        "errors": errors,
        "estimate_usd": estimate["estimate_usd"],
        "estimate_credits": estimate["estimate_credits"],
        "estimate": estimate,
        "actual_cost_usd": _usd(budget.known) if calls else None,
        "cost_complete": budget.complete,
        "cap_usd": _usd(request.max_charge_usd),
        "brl_cny_rate": request.brl_cny_rate,
        "rate_source": request.rate_source,
        "store_source": request.store_source,
        "store_actor": STORE_SOURCES.get(request.store_source, STORE_SOURCES["sendyx"])["operation"],
        "calls": calls,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


def account_usage(*, poster: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """GET /v1/account/usage，文档写明免费，用来看剩余积分。"""
    if poster is None and not settings.sendyx_api_key.strip():
        return {"configured": False, "credits_remaining": None, "environment": ""}
    send = poster or sendyx_get
    payload = send("/v1/account/usage", {}, max(15, int(settings.tiktok_shop_timeout_seconds)))
    remaining = payload.get("_credits_remaining")
    body = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if remaining in (None, "") and isinstance(body, dict):
        remaining = body.get("creditsRemaining") or body.get("remaining") or body.get("balance")
    return {
        "configured": True,
        "credits_remaining": remaining,
        "environment": payload.get("_environment") or "",
        "free": True,
    }


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def products_to_csv(products: list[dict[str, Any]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_HEADERS)
    kind_labels = {"keyword": "关键词", "store": "店铺", "detail": "商品详情"}
    for product in products:
        writer.writerow([
            _csv_cell(product.get("product_id")),
            _csv_cell(product.get("title")),
            _csv_cell(product.get("url")),
            _csv_cell(product.get("price_brl")),
            _csv_cell(product.get("price_min_brl")),
            _csv_cell(product.get("price_max_brl")),
            _csv_cell(product.get("price_cny")),
            _csv_cell(product.get("fx_brl_cny")),
            _csv_cell(product.get("price_currency")),
            _csv_cell(product.get("price") if product.get("price_currency") not in {"", "BRL"} else ""),
            _csv_cell(product.get("rating")),
            _csv_cell(product.get("review_count")),
            _csv_cell(product.get("sold_count")),
            _csv_cell(product.get("sold_30d")),
            _csv_cell(product.get("gmv_30d")),
            _csv_cell(product.get("gmv_currency")),
            _csv_cell(product.get("seller_id")),
            _csv_cell(product.get("seller_name")),
            _csv_cell(product.get("category")),
            _csv_cell(product.get("image_url")),
            " | ".join(product.get("images") or []),
            _csv_cell(product.get("description")),
            _csv_cell(product.get("specifications")),
            _sku_brief(product.get("skus") or []),
            kind_labels.get(product.get("source_kind") or "", product.get("source_kind") or ""),
            _csv_cell(product.get("source_actor")),
            _csv_cell(product.get("source_query")),
        ])
    return buffer.getvalue().encode("utf-8-sig")


def enrich_saved_product(payload: dict[str, Any] | None, *, poster: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """只为表格里的一条商品再请求一次详情，并写回 latest.json。"""
    payload = payload or {}
    product_id = _clean_text(payload.get("product_id") or "")
    url = _clean_text(payload.get("url") or "")
    if not product_id and url:
        try:
            product_id = extract_product_id(url)
        except ValueError:
            product_id = ""
    if not re.fullmatch(r"\d{6,}", product_id) and not _is_tiktok_product_link(url):
        raise ValueError("这条没有可用的商品 ID 或商品链接，无法拉详情。")
    if poster is None and not settings.sendyx_api_key.strip():
        raise TikTokShopConfigError("未配置 SENDYX_API_KEY。请在项目根目录的 .env 里填写后重启服务。不要把密钥写进代码或提交到仓库。")
    latest = load_latest() or {
        "market": "BR",
        "products": [],
        "brl_cny_rate": settings.brl_cny_rate,
        "notices": [],
        "errors": [],
        "calls": [],
    }
    products = list(latest.get("products") or [])
    row = None
    for item in products:
        if product_id and str(item.get("product_id") or "") == product_id:
            row = item
            break
    if row is None and url:
        for item in products:
            if _clean_text(item.get("url") or "") == url:
                row = item
                break
    if row is None:
        row = {"product_id": product_id, "url": url}
        products.append(row)
    if url and not _is_tiktok_product_link(_clean_text(row.get("url") or "")) and _is_tiktok_product_link(url):
        row["url"] = url
    if product_id and not row.get("product_id"):
        row["product_id"] = product_id
    raw_rate = payload.get("brl_cny_rate", None)
    if raw_rate in (None, ""):
        rate = float(row.get("fx_brl_cny") or latest.get("brl_cny_rate") or settings.brl_cny_rate)
        rate_source = "已保存结果"
    else:
        rate = float(raw_rate)
        rate_source = "本次输入"
    request = PullRequest(
        shops=[],
        keywords=[],
        products=[],
        max_items=1,
        store_source="sendyx",
        title_contains="",
        brl_cny_rate=rate,
        rate_source=rate_source,
        max_charge_usd=max(Decimal(str(settings.tiktok_shop_max_credits)), CREDIT_PER_REQUEST),
        timeout_seconds=max(15, int(settings.tiktok_shop_timeout_seconds)),
        with_details=False,
    )
    send = poster or sendyx_get
    budget = _Budget(request.max_charge_usd)
    rows, notes, fails, calls = _pull_detail(send, detail_request_url(row), request, budget)
    if fails and not rows:
        raise TikTokShopCallError(fails[0])
    _merge(products, rows)
    updated_id = str((rows[0].get("product_id") if rows else "") or product_id)
    updated = next((item for item in products if str(item.get("product_id") or "") == updated_id), rows[0] if rows else row)
    latest["products"] = products
    spent = budget.known
    previous = latest.get("actual_cost_usd")
    latest["actual_cost_usd"] = _usd((Decimal(str(previous)) if previous not in (None, "") else Decimal("0")) + spent)
    latest.setdefault("calls", [])
    if isinstance(latest["calls"], list):
        latest["calls"].extend(calls)
    if notes:
        latest.setdefault("notices", [])
        if isinstance(latest["notices"], list):
            latest["notices"].extend(notes)
    try:
        save_latest(latest)
    except OSError as error:
        notes.append(f"详情已返回，但没能写到本机：{error}")
    cost = _usd(spent)
    return {
        "ok": True,
        "product": updated,
        "cost_usd": cost,
        "actual_cost_usd": latest.get("actual_cost_usd"),
        "message": f"已拉取这一条详情，本次 US$ {cost:.5f}。",
    }


def save_latest(result: dict[str, Any]) -> None:
    settings.tiktok_shop_dir.mkdir(parents=True, exist_ok=True)
    path = settings.tiktok_shop_dir / "latest.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


def load_latest() -> dict[str, Any] | None:
    path = settings.tiktok_shop_dir / "latest.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
