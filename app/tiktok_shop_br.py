"""巴西 TikTok Shop 商品拉取。

通过 Apify Actor 拉三类数据，并收成同一套商品字段，供页面表格和 CSV 使用：

- 关键词：pratikdani/tiktok-shop-search-scraper（每页最多 10 条，用 page 翻页）
- 商品详情：pratikdani/tiktok-shop-scraper（只接受 www.tiktok.com/view/product/<id>）
- 店铺商品：默认为 lergassy/tiktok-shop-top-products-scraper

店铺数据源是可替换的。要换 Actor，在 STORE_ACTORS 里加一项：
填 actor id、免费档单价，以及 build_input(shop_ids, max_items) -> (输入, 计费条数)。
页面下拉会自动出现。备选 unseenuser/TikTok-Shop-Scraper 的 shop_catalog 已经按这个形状接好。

令牌只读 APIFY_TOKEN，不会写进代码、日志或拉取结果。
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

SEARCH_ACTOR = "pratikdani/tiktok-shop-search-scraper"
DETAIL_ACTOR = "pratikdani/tiktok-shop-scraper"
SEARCH_PAGE_LIMIT = 10
KEYWORD_START = Decimal("0.002")
KEYWORD_PER = Decimal("0.015")
DETAIL_START = Decimal("0.002")
DETAIL_PER = Decimal("0.025")
TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "TIMED-OUT", "ABORTED"}
CANONICAL_PRODUCT_URL = "https://www.tiktok.com/view/product/{product_id}"
FX_URL = "https://api.frankfurter.app/latest?from=BRL&to=CNY"

_SELLER_QUERY_RE = re.compile(r"(?:sellerId|seller_id|shop_id|shopId)[=:](\d{5,})", re.I)
_STORE_PATH_RE = re.compile(r"/(?:store|shop)/[^?#]*?(\d{8,})(?:[/?#]|$)")
_PRODUCT_RE = re.compile(r"(?:view/product/|product/|pdp/)(?:[^/?#]*?/)?(\d{6,})")
_PRODUCT_QUERY_RE = re.compile(r"(?:product_id|productId)[=:](\d{6,})", re.I)
_PRODUCT_PAGE_RE = re.compile(r"/product/|/pdp/", re.I)

CSV_HEADERS = [
    "商品ID", "标题", "链接", "价格BRL", "最低价BRL", "最高价BRL", "价格人民币", "汇率",
    "标价币种", "标价原值", "评分", "评论数", "销量", "近30天销量", "近30天GMV", "GMV币种",
    "店铺ID", "店铺名", "类目", "主图", "展示图", "描述", "SKU", "来源", "Actor", "查询词",
]


class TikTokShopConfigError(Exception):
    """令牌或依赖没配好，调用方应直接告诉用户，不要发请求。"""


class TikTokShopCallError(Exception):
    """单次 Actor 调用失败。整次拉取会记下这条并继续其它查询。"""


def _lergassy_input(shop_ids: list[str], max_items: int) -> tuple[dict[str, Any], int]:
    per_shop = max(25, int(max_items))
    payload = {
        "shopIds": list(shop_ids),
        "country": "BR",
        "period": "last30Day",
        "sortBy": "revenue",
        "maxResultsPerSource": per_shop,
        "addAnalytics": False,
    }
    return payload, len(shop_ids) * per_shop


def _unseenuser_input(shop_ids: list[str], max_items: int) -> tuple[dict[str, Any], int]:
    per_shop = max(1, int(max_items))
    payload = {
        "mode": "shop_catalog",
        "shopUrls": [f"https://www.tiktok.com/shop/store/shop/{shop_id}" for shop_id in shop_ids],
        "region": "BR",
        "sortBy": "top",
        "maxResults": per_shop,
    }
    return payload, len(shop_ids) * per_shop


# 店铺源注册表。新增来源只加这一项，不要在拉取流程里写死 Actor 名字。
STORE_ACTORS: dict[str, dict[str, Any]] = {
    "lergassy": {
        "actor": "lergassy/tiktok-shop-top-products-scraper",
        "label": "店铺热销（lergassy）",
        "note": "近 30 天按销售额排序。免费计划只返回缓存，并会夹带 type=notice 的说明（不进表格）。付费计划才是该店的完整数据。每个店铺至少 25 条。",
        "start": Decimal("0.005"),
        "per": Decimal("0.003"),
        "min_per_source": 25,
        "build_input": _lergassy_input,
    },
    "unseenuser": {
        "actor": "unseenuser/TikTok-Shop-Scraper",
        "label": "店铺目录（unseenuser · shop_catalog）",
        "note": "备选。输入为 shopUrls + region=BR。该 Actor 标明巴西不是完整支持的市场，结果可能缺字段或为空。约 $0.0045/条。",
        "start": Decimal("0"),
        "per": Decimal("0.0045"),
        "min_per_source": 1,
        "build_input": _unseenuser_input,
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
    return float(value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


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


def _product_images(item: dict[str, Any]) -> list[str]:
    gallery = _urls_from(item.get("images"))
    image = item.get("image")
    if isinstance(image, list):
        gallery.extend(_urls_from(image))
    details = _desc_images(item.get("product_desc"))
    details.extend(_desc_images(item.get("desc_blocks")))
    details.extend(_desc_images(item.get("desc_info")))
    return _ordered_images(_main_image(item), gallery, details)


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
        "skus": [],
        "source_kind": "",
        "source_actor": "",
        "source_query": "",
        "fx_brl_cny": None,
    }


def _seller(item: dict[str, Any]) -> dict[str, Any]:
    seller = item.get("seller")
    return seller if isinstance(seller, dict) else {}


def _apply_identity(product: dict[str, Any]) -> None:
    product_id = _clean_text(product.get("product_id") or "")
    if re.fullmatch(r"\d{6,}", product_id):
        product["url"] = CANONICAL_PRODUCT_URL.format(product_id=product_id)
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
    product["price"] = _money(item.get("real_price"))
    product["price_currency"] = _clean_text(item.get("currency") or "BRL").upper() or "BRL"
    price_min = _money(item.get("min_price") if item.get("min_price") not in (None, "") else item.get("min_sku_price"))
    price_max = _money(item.get("max_price") if item.get("max_price") not in (None, "") else item.get("max_sku_price"))
    product["rating"] = _money(item.get("product_rating") if item.get("product_rating") not in (None, "") else item.get("rating"))
    product["review_count"] = _count(item.get("review_count"))
    product["sold_count"] = _count(item.get("total_sale_cnt"))
    product["sold_30d"] = _count(item.get("total_sale_30d_cnt"))
    product["gmv_30d"] = _money(item.get("total_sale_gmv_30d_amt"))
    product["gmv_currency"] = product["price_currency"]
    product["seller_id"] = str(seller.get("seller_id") or item.get("seller_id") or "")
    product["seller_name"] = _clean_text(seller.get("seller_name") or item.get("seller_name") or "")
    product["category"] = _category_text(item.get("category"))
    images = _product_images(item)
    product["images"] = images
    product["image_url"] = images[0] if images else ""
    product["skus"] = _normalize_skus(item.get("skus"))
    product["source_kind"] = "keyword"
    product["source_actor"] = SEARCH_ACTOR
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
    product["price"] = _money(item.get("real_price"))
    product["price_currency"] = _clean_text(item.get("currency") or "BRL").upper() or "BRL"
    product["rating"] = _money(labels.get("rating") if labels.get("rating") not in (None, "") else item.get("product_rating") or item.get("rating"))
    product["review_count"] = _count(item.get("review_count"))
    product["sold_count"] = _count(item.get("sale_cnt") if item.get("sale_cnt") not in (None, "") else seller.get("total_sale_cnt"))
    product["sold_30d"] = _count(item.get("sale_30d_cnt"))
    product["gmv_30d"] = _money(item.get("gmv_30d_amt"))
    product["gmv_currency"] = product["price_currency"]
    product["seller_id"] = str(seller.get("seller_id") or "")
    product["seller_name"] = _clean_text(seller.get("seller_name") or "")
    product["category"] = _category_text(item.get("category"))
    images = _product_images(item)
    product["images"] = images
    product["image_url"] = images[0] if images else ""
    product["description"] = _description_text(item.get("product_desc") if item.get("product_desc") not in (None, "") else item.get("description") or item.get("desc"))
    product["skus"] = _normalize_skus(item.get("skus"))
    product["source_kind"] = "detail"
    product["source_actor"] = DETAIL_ACTOR
    product["source_query"] = product_url
    product["url"] = product_url
    _apply_identity(product)
    return apply_fx(product, rate)


def normalize_store_row(item: dict[str, Any], *, source_id: str, shop_id: str, rate: float) -> dict[str, Any]:
    spec = STORE_ACTORS[source_id]
    product = _blank_product()
    product["source_kind"] = "store"
    product["source_actor"] = spec["actor"]
    product["source_query"] = shop_id
    if source_id == "unseenuser":
        product["product_id"] = str(item.get("productId") or item.get("product_id") or "")
        product["title"] = _clean_text(item.get("title") or item.get("productTitle") or "")
        product["price"] = _money(item.get("price") if item.get("price") not in (None, "") else item.get("productPrice"))
        product["price_currency"] = _clean_text(item.get("currency") or item.get("productCurrency") or "BRL").upper() or "BRL"
        product["rating"] = _money(item.get("rating"))
        product["review_count"] = _count(item.get("reviewCount"))
        product["sold_count"] = _count(item.get("soldCount"))
        product["seller_id"] = str(item.get("shopId") or shop_id)
        product["seller_name"] = _clean_text(item.get("shopName") or "")
        product["url"] = _clean_text(item.get("productUrl") or "")
        images = _urls_from(item.get("images"))
        primary = _clean_text(item.get("primaryImage") or item.get("productImage") or "")
        if primary:
            images = _urls_from([primary, *images])
        product["images"] = images
        product["image_url"] = images[0] if images else ""
    else:
        # lergassy 以及以后按同一列结构接入的店铺榜单。
        product["product_id"] = str(item.get("productId") or item.get("product_id") or "")
        product["title"] = _clean_text(item.get("title") or item.get("product_title") or "")
        product["price"] = _money(item.get("avgSellingPrice") if item.get("avgSellingPrice") not in (None, "") else item.get("real_price") or item.get("price"))
        product["price_currency"] = _clean_text(item.get("currency") or "BRL").upper() or "BRL"
        product["sold_30d"] = _count(item.get("unitsSold"))
        product["gmv_30d"] = _money(item.get("revenue"))
        # 该 Actor 说明各市场的 revenue 都是美元，标价币种另看 currency。
        product["gmv_currency"] = "USD" if product["gmv_30d"] is not None else ""
        product["seller_id"] = str(item.get("shopId") or item.get("sourceInput") or shop_id)
        product["seller_name"] = _clean_text(item.get("shopName") or item.get("seller_name") or "")
        product["category"] = _category_text(item.get("category"))
        product["url"] = _clean_text(item.get("url") or "")
        images = _product_images(item)
        product["images"] = images
        product["image_url"] = images[0] if images else ""
        product["rating"] = _money(item.get("rating"))
        product["review_count"] = _count(item.get("reviewCount") or item.get("review_count"))
    _apply_identity(product)
    return apply_fx(product, rate)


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
    return CANONICAL_PRODUCT_URL.format(product_id=extract_product_id(value))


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
    if max_items < 1 or max_items > 100:
        raise ValueError("最多条数需在 1 到 100 之间。")
    store_source = _clean_text(payload.get("store_source") or "lergassy") or "lergassy"
    if store_source not in STORE_ACTORS:
        raise ValueError("不支持的店铺数据源。")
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
    cap = _decimal(payload.get("max_charge_usd"), Decimal(str(settings.apify_max_charge_usd)))
    if cap <= 0 or cap > Decimal("100"):
        raise ValueError("花费上限需大于 0 且不超过 100 美元。")
    timeout = max(30, int(settings.apify_run_timeout_seconds))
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
        "token_configured": bool(settings.apify_token),
        "brl_cny_rate": fx["rate"],
        "rate_source": fx["source"],
        "rate_as_of": fx.get("as_of") or "",
        "rate_note": fx.get("live_error") or "",
        "max_charge_usd": settings.apify_max_charge_usd,
        "timeout_seconds": max(30, int(settings.apify_run_timeout_seconds)),
        "store_sources": [
            {
                "id": key,
                "label": spec["label"],
                "note": spec["note"],
                "actor": spec["actor"],
                "start_usd": float(spec["start"]),
                "per_result_usd": float(spec["per"]),
                "min_per_source": spec["min_per_source"],
            }
            for key, spec in STORE_ACTORS.items()
        ],
        "pricing": {
            "keyword_start_usd": float(KEYWORD_START),
            "keyword_per_result_usd": float(KEYWORD_PER),
            "keyword_page_limit": SEARCH_PAGE_LIMIT,
            "detail_start_usd": float(DETAIL_START),
            "detail_per_result_usd": float(DETAIL_PER),
        },
        "pricing_note": "预估按 Apify 免费档标价、1GB 内存（启动费按 1 次计）。付费档更便宜。实际扣费以运行结束后的 usageTotalUsd 为准。",
    }


def estimate_pull(request: PullRequest) -> dict[str, Any]:
    lines: list[dict[str, Any]] = []
    total = Decimal("0")
    if request.shops:
        spec = STORE_ACTORS[request.store_source]
        per_shop = max(int(spec["min_per_source"]), request.max_items)
        units = len(request.shops) * per_shop
        usd = spec["start"] + spec["per"] * units
        total += usd
        detail = f"1 次调用 · {len(request.shops)} 个店铺 × {per_shop} 条"
        if int(spec["min_per_source"]) > request.max_items:
            detail += f"（该源每个店铺至少 {spec['min_per_source']} 条）"
        lines.append({"label": f"店铺 · {spec['label']}", "usd": _usd(usd), "detail": detail})
    if request.keywords:
        pages = (request.max_items + SEARCH_PAGE_LIMIT - 1) // SEARCH_PAGE_LIMIT
        units = request.max_items
        per_keyword = KEYWORD_START * pages + KEYWORD_PER * units
        usd = per_keyword * len(request.keywords)
        total += usd
        detail = f"每个关键词 {pages} 次调用 · 最多 {units} 条（单次最多 {SEARCH_PAGE_LIMIT} 条）"
        if request.title_contains:
            detail += "。标题过滤仍会为未命中的结果付费，页数可能比这里多，花费上限会拦住超出的部分"
        lines.append({"label": f"关键词 · {len(request.keywords)} 个", "usd": _usd(usd), "detail": detail})
    if request.with_details and (request.keywords or request.shops):
        usd = (DETAIL_START + DETAIL_PER) * request.max_items
        total += usd
        lines.append({
            "label": f"详情和展示图 · 最多 {request.max_items} 个",
            "usd": _usd(usd),
            "detail": "列表里的商品再各调一次详情接口，补多张展示图、描述和 SKU。按实际拉到的数量计费，每个约 $0.027，单次花费另有封顶。",
        })
    if request.products:
        usd = (DETAIL_START + DETAIL_PER) * len(request.products)
        total += usd
        lines.append({
            "label": f"商品详情 · {len(request.products)} 个",
            "usd": _usd(usd),
            "detail": "每个商品 1 次调用",
        })
    note = "按填写条数估算。解析失败的店铺或商品不会真正扣费。店铺免费计划可能只返回缓存。"
    if total > request.max_charge_usd:
        note = "预估超过本次花费上限。运行时会在达到上限后停止，结果可能不完整。" + note
    return {
        "estimate_usd": _usd(total),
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

    def add(self, actual: Any, fallback: Decimal) -> None:
        if actual is None:
            self.complete = False
            self.spent += fallback
            return
        amount = Decimal(str(actual))
        self.spent += amount
        self.known += amount


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        if name in obj:
            return obj[name]
        camel = "".join(part.capitalize() if index else part for index, part in enumerate(name.split("_")))
        return obj.get(camel, default)
    return getattr(obj, name, default)


def _explain_apify_error(error: Exception) -> str:
    name = error.__class__.__name__
    text = str(error).strip()
    if name == "UnauthorizedError" or "401" in text:
        return "Apify 令牌无效或未授权。请检查 .env 里的 APIFY_TOKEN，不要把令牌提交到仓库。"
    if name == "NotFoundError" or "404" in text:
        return f"找不到 Apify Actor：{text[:240]}"
    if name == "InvalidRequestError" or "400" in text:
        return f"Apify 拒绝了本次输入：{text[:240]}"
    return f"Apify 请求失败：{name}: {text[:240]}"


def make_client():
    token = settings.apify_token.strip()
    if not token:
        raise TikTokShopConfigError("未配置 APIFY_TOKEN。请在项目根目录的 .env 里填写后重启服务。不要把令牌写进代码或提交到仓库。")
    try:
        from apify_client import ApifyClient
    except ImportError as error:
        raise TikTokShopConfigError("未安装 apify-client。请先执行 pip install -r requirements.txt。") from error
    return ApifyClient(token)


def call_actor(client: Any, actor_id: str, run_input: dict[str, Any], cap: Decimal, timeout_seconds: int) -> dict[str, Any]:
    """跑完一个 Actor。非终态会中止运行再抛超时。失败的终态仍返回已有数据集。"""
    wait = max(30, int(timeout_seconds))
    try:
        run = client.actor(actor_id).call(
            run_input=run_input,
            max_total_charge_usd=cap,
            run_timeout=timedelta(seconds=wait),
            wait_duration=timedelta(seconds=wait + 20),
            memory_mbytes=1024,
            logger=None,
        )
    except Exception as error:
        raise TikTokShopCallError(_explain_apify_error(error)) from error
    status = str(_attr(run, "status") or "")
    if run is None or status not in TERMINAL_STATUSES:
        run_id = _attr(run, "id")
        if run_id:
            try:
                client.run(run_id).abort()
            except Exception:
                pass
        raise TimeoutError("Apify 运行超时或仍未结束，已尝试中止。可稍后重试，或在 .env 里加大 APIFY_RUN_TIMEOUT_SECONDS。")
    dataset_id = _attr(run, "default_dataset_id")
    items: list[Any] = []
    if dataset_id:
        page = client.dataset(dataset_id).list_items()
        raw_items = page if isinstance(page, list) else _attr(page, "items", [])
        items = list(raw_items or [])
    cost = _attr(run, "usage_total_usd")
    if cost is None and _attr(run, "id"):
        try:
            fresh = client.run(_attr(run, "id")).get()
            cost = _attr(fresh, "usage_total_usd")
        except Exception:
            cost = None
    capped = False
    if cost is not None:
        try:
            capped = Decimal(str(cost)) + Decimal("0.0001") >= cap
        except Exception:
            capped = False
    return {
        "items": items,
        "cost": None if cost is None else float(cost),
        "status": status,
        "message": _clean_text(_attr(run, "status_message") or ""),
        "run_id": _attr(run, "id") or "",
        "capped": capped and status == "SUCCEEDED",
    }


def _call_summary(actor_id: str, run_input: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    if "keyword" in run_input:
        summary = f"keyword={run_input.get('keyword')} page={run_input.get('page')}"
    elif run_input.get("shopIds"):
        summary = "shops=" + ",".join(str(item) for item in run_input.get("shopIds") or [])
    elif run_input.get("shopUrls"):
        summary = f"shop_catalog {len(run_input.get('shopUrls') or [])} 个店铺"
    else:
        summary = str(run_input.get("url") or run_input.get("mode") or "")
    return {
        "actor": actor_id,
        "status": result.get("status"),
        "cost_usd": result.get("cost"),
        "summary": summary[:240],
        "capped": bool(result.get("capped")),
    }


def _call_cap(budget: _Budget, estimate: Decimal) -> Decimal:
    """这一次调用只允许花掉它自己的预估，不能动用整笔花费上限。

    关键词 Actor 按实际写入数据集的条数收费。limit 设成 10 时，如果把 maxTotalChargeUsd
    设成 1 美元，它会忽略条数、一直写到大约 66 条（(1 - 0.002) / 0.015）。
    """
    buffered = (estimate + Decimal("0.001")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return min(budget.remaining, buffered)


def _guard_budget(budget: _Budget, start_fee: Decimal, label: str) -> str | None:
    floor = start_fee if start_fee > 0 else Decimal("0.0001")
    if budget.remaining < floor:
        if start_fee > 0:
            return f"{label}：剩余花费上限 {_usd(budget.remaining)} 美元不够再发起一次调用（启动费约 {_usd(start_fee)} 美元）。"
        return f"{label}：花费上限已用完，停止继续拉取。"
    return None


def _merge(rows: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> None:
    index = {row.get("product_id"): pos for pos, row in enumerate(rows) if row.get("product_id")}
    for product in incoming:
        product_id = product.get("product_id")
        if product_id and product_id in index:
            current = rows[index[product_id]]
            for key, value in product.items():
                if value not in (None, "", [], {}):
                    if key == "source_kind" and current.get("source_kind") == "detail" and value != "detail":
                        continue
                    # 详情是补在列表行上的，保留原来的关键词/店铺来源，方便看出这条是从哪次搜索来的。
                    if key in {"source_kind", "source_actor", "source_query"} and current.get("source_kind") not in {"", "detail"} and product.get("source_kind") == "detail":
                        continue
                    if key == "images":
                        # 列表行上的封面是主图。详情回来的 images 多半是展示图，不能把主图挤掉。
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


def _pull_store(client: Any, shop_ids: list[str], request: PullRequest, budget: _Budget) -> tuple[list[dict[str, Any]], list[str], list[str], list[dict[str, Any]]]:
    spec = STORE_ACTORS[request.store_source]
    run_input, units = spec["build_input"](shop_ids, request.max_items)
    estimate = spec["start"] + spec["per"] * units
    blocked = _guard_budget(budget, spec["start"], "店铺")
    if blocked:
        return [], [], [blocked], []
    try:
        result = call_actor(client, spec["actor"], run_input, _call_cap(budget, estimate), request.timeout_seconds)
    except (TikTokShopCallError, TimeoutError) as error:
        return [], [], [f"店铺拉取失败：{error}"], []
    budget.add(result["cost"], estimate)
    calls = [_call_summary(spec["actor"], run_input, result)]
    raw_rows, notices = split_notice_rows(result["items"])
    errors: list[str] = []
    if result["status"] != "SUCCEEDED":
        errors.append(f"店铺 Actor 状态 {result['status']}：{result['message'] or '无进一步说明'}")
    if result.get("capped"):
        notices.append("店铺拉取已触及本次花费上限，结果可能不完整。")
    products: list[dict[str, Any]] = []
    # 多个店铺放在同一次调用里。行上没有店铺 ID 时，只有一个店铺才回填。
    fallback_shop = shop_ids[0] if len(shop_ids) == 1 else ""
    for row in raw_rows:
        product = normalize_store_row(row, source_id=request.store_source, shop_id=str(row.get("shopId") or row.get("sourceInput") or fallback_shop), rate=request.brl_cny_rate)
        if not product["title"] and not product["product_id"]:
            continue
        products.append(product)
    if not products and not errors:
        notices.append("店铺没有返回商品。免费计划通常只有缓存；付费计划才会拉该店的完整在售商品。")
    return products, notices, errors, calls


def _pull_keyword(client: Any, keyword: str, request: PullRequest, budget: _Budget) -> tuple[list[dict[str, Any]], list[str], list[str], list[dict[str, Any]]]:
    collected: list[dict[str, Any]] = []
    notices: list[str] = []
    errors: list[str] = []
    calls: list[dict[str, Any]] = []
    scanned = 0
    pages = (request.max_items + SEARCH_PAGE_LIMIT - 1) // SEARCH_PAGE_LIMIT
    page = 1
    while page <= pages and page <= 15 and len(collected) < request.max_items:
        limit = SEARCH_PAGE_LIMIT if request.title_contains else min(SEARCH_PAGE_LIMIT, request.max_items - len(collected))
        estimate = KEYWORD_START + KEYWORD_PER * limit
        blocked = _guard_budget(budget, KEYWORD_START, f"关键词「{keyword}」")
        if blocked:
            errors.append(blocked)
            break
        run_input = {"country_code": "BR", "keyword": keyword, "limit": limit, "page": page}
        try:
            result = call_actor(client, SEARCH_ACTOR, run_input, _call_cap(budget, estimate), request.timeout_seconds)
        except (TikTokShopCallError, TimeoutError) as error:
            errors.append(f"关键词「{keyword}」第 {page} 页：{error}")
            break
        budget.add(result["cost"], estimate)
        calls.append(_call_summary(SEARCH_ACTOR, run_input, result))
        raw_rows, page_notices = split_notice_rows(result["items"])
        notices.extend(page_notices)
        if result["status"] != "SUCCEEDED":
            errors.append(f"关键词「{keyword}」第 {page} 页状态 {result['status']}：{result['message'] or '无进一步说明'}")
        if result.get("capped"):
            notices.append(f"关键词「{keyword}」已触及花费上限，后面的页没有继续拉。")
        for row in raw_rows:
            product = normalize_keyword_row(row, keyword=keyword, rate=request.brl_cny_rate)
            if not product["title"] and not product["product_id"]:
                continue
            scanned += 1
            if not title_matches(product["title"], request.title_contains):
                continue
            collected.append(product)
            if len(collected) >= request.max_items:
                break
        if result["status"] != "SUCCEEDED" or result.get("capped") or len(raw_rows) < limit:
            break
        if request.title_contains and len(collected) < request.max_items and page == pages and page < 15:
            pages += 1
        page += 1
    if request.title_contains and scanned and not collected:
        notices.append(f"关键词「{keyword}」返回了 {scanned} 条，但没有标题包含「{request.title_contains}」的商品。这个搜索经常夹带不相关热销，可以放宽过滤词。")
    elif not collected and not errors:
        notices.append(f"关键词「{keyword}」没有返回商品。")
    return collected, notices, errors, calls


def _pull_detail(client: Any, product_url: str, request: PullRequest, budget: _Budget) -> tuple[list[dict[str, Any]], list[str], list[str], list[dict[str, Any]]]:
    estimate = DETAIL_START + DETAIL_PER
    blocked = _guard_budget(budget, DETAIL_START, "商品详情")
    if blocked:
        return [], [], [f"{product_url}：{blocked}"], []
    run_input = {"url": product_url, "region": "BR"}
    try:
        result = call_actor(client, DETAIL_ACTOR, run_input, _call_cap(budget, estimate), request.timeout_seconds)
    except (TikTokShopCallError, TimeoutError) as error:
        return [], [], [f"商品详情 {product_url}：{error}"], []
    budget.add(result["cost"], estimate)
    calls = [_call_summary(DETAIL_ACTOR, run_input, result)]
    raw_rows, notices = split_notice_rows(result["items"])
    errors: list[str] = []
    if result["status"] != "SUCCEEDED":
        errors.append(f"商品详情状态 {result['status']}：{result['message'] or '无进一步说明'}")
    if result.get("capped"):
        notices.append(f"{product_url} 已触及花费上限。")
    products = [normalize_detail_row(row, product_url=product_url, rate=request.brl_cny_rate) for row in raw_rows if isinstance(row, dict)]
    products = [item for item in products if item["title"] or item["product_id"]]
    if not products and not errors:
        notices.append(f"商品 {product_url} 没有返回详情。")
    return products, notices, errors, calls


def _enrich_with_details(client: Any, products: list[dict[str, Any]], request: PullRequest, budget: _Budget, already_urls: set[str]) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    """列表接口只有封面。再按商品 ID 调详情，补展示图、描述和 SKU，最多 max_items 个。"""
    already_ids = set()
    for url in already_urls:
        try:
            already_ids.add(extract_product_id(url))
        except ValueError:
            continue
    targets: list[str] = []
    seen: set[str] = set()
    for product in products:
        product_id = str(product.get("product_id") or "")
        if not re.fullmatch(r"\d{6,}", product_id) or product_id in seen or product_id in already_ids:
            continue
        seen.add(product_id)
        targets.append(product_id)
        if len(targets) >= request.max_items:
            break
    notices: list[str] = []
    errors: list[str] = []
    calls: list[dict[str, Any]] = []
    enriched = 0
    for product_id in targets:
        rows, notes, fails, made = _pull_detail(client, CANONICAL_PRODUCT_URL.format(product_id=product_id), request, budget)
        _merge(products, rows)
        notices.extend(notes)
        errors.extend(fails)
        calls.extend(made)
        if rows and (rows[0].get("images") or rows[0].get("description")):
            enriched += 1
        if fails and any("花费上限" in fail or "不够" in fail for fail in fails):
            break
    if targets:
        notices.append(f"已为 {enriched}/{len(targets)} 个商品请求详情和展示图。关键词/店铺列表本身通常只有封面。")
    return notices, errors, calls


def pull(request: PullRequest, *, client: Any = None) -> dict[str, Any]:
    shop_ids, shop_errors = resolve_shops(request.shops)
    product_urls, product_errors = normalize_product_urls(request.products)
    planned = replace(request, shops=shop_ids, products=product_urls)
    estimate = estimate_pull(planned)
    if client is None:
        client = make_client()
    budget = _Budget(request.max_charge_usd)
    products: list[dict[str, Any]] = []
    notices: list[str] = []
    errors = [*shop_errors, *product_errors]
    calls: list[dict[str, Any]] = []
    if shop_ids:
        rows, notes, fails, made = _pull_store(client, shop_ids, request, budget)
        _merge(products, rows)
        notices.extend(notes)
        errors.extend(fails)
        calls.extend(made)
    for keyword in request.keywords:
        rows, notes, fails, made = _pull_keyword(client, keyword, request, budget)
        _merge(products, rows)
        notices.extend(notes)
        errors.extend(fails)
        calls.extend(made)
    for product_url in product_urls:
        rows, notes, fails, made = _pull_detail(client, product_url, request, budget)
        _merge(products, rows)
        notices.extend(notes)
        errors.extend(fails)
        calls.extend(made)
    if request.with_details:
        notes, fails, made = _enrich_with_details(client, products, request, budget, set(product_urls))
        notices.extend(notes)
        errors.extend(fails)
        calls.extend(made)
    actual = _usd(budget.known) if calls else 0.0
    return {
        "ok": not errors or bool(products),
        "market": "BR",
        "products": products,
        "count": len(products),
        "empty": not products,
        "notices": list(dict.fromkeys(notices)),
        "errors": errors,
        "estimate_usd": estimate["estimate_usd"],
        "estimate": estimate,
        "actual_cost_usd": actual if budget.complete or budget.known > 0 else None,
        "cost_complete": budget.complete,
        "cap_usd": _usd(request.max_charge_usd),
        "brl_cny_rate": request.brl_cny_rate,
        "rate_source": request.rate_source,
        "store_source": request.store_source,
        "store_actor": STORE_ACTORS[request.store_source]["actor"],
        "calls": calls,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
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
            _sku_brief(product.get("skus") or []),
            kind_labels.get(product.get("source_kind") or "", product.get("source_kind") or ""),
            _csv_cell(product.get("source_actor")),
            _csv_cell(product.get("source_query")),
        ])
    return buffer.getvalue().encode("utf-8-sig")


def save_latest(result: dict[str, Any]) -> None:
    settings.tiktok_shop_dir.mkdir(parents=True, exist_ok=True)
    path = settings.tiktok_shop_dir / "latest.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


def load_latest() -> dict[str, Any] | None:
    path = settings.tiktok_shop_dir / "latest.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
