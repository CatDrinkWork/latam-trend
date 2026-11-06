"""把插件深度抓取导出的商品，转成 TikTok 商家后台「批量上传」可用的 Excel。

流程：读取导出 JSON → 每个商品的 TikTok 图片下载后重传到自有对象存储（阿里云 OSS）→
用 OSS 公网链接填进官方模板 Template 表（数据从第 7 行开始）。类目/品牌/价格/库存/重量
等店铺侧必填项由整批统一默认值提供（抓取数据里没有这些）。

模板列（1 基）：
  1 category, 2 brand, 3 product_name, 4 product_description,
  5 main_image, 6..13 image_2..image_9, 16 property_name_1, 17 property_value_1,
  18 property_1_image, 19 property_name_2, 20 property_value_2,
  21 parcel_weight, 22 length, 23 width, 24 height, 25 delivery,
  26 price, 27 quantity, 28 seller_sku, 29 min, 30 max, 31 cumulative, 32 size_chart
"""
from __future__ import annotations

import io
import json
import re
import mimetypes
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from openpyxl import load_workbook

from .settings import settings

DATA_START_ROW = 7
MAX_TITLE_LEN = 300
IMAGE_TIMEOUT_SECONDS = 15   # 单图下载硬超时：代理/网络差时快速失败，避免整批卡死（原来 30s 串行极易拖成几分钟）
IMAGE_MAX_WORKERS = 6        # 每个商品图片的并发重传度
# 包裹尺寸/尺码表留空时的默认（与插件 popup.js TK_DEFAULTS 保持一致）。
DEFAULT_PARCEL_LENGTH = 30.0
DEFAULT_PARCEL_WIDTH = 20.0
DEFAULT_PARCEL_HEIGHT = 2.0
DEFAULT_SIZE_CHART = "https://img-agentos.oss-ap-southeast-1.aliyuncs.com/agentos/shared/size-charts/mens-tshirt-size-chart.png"
_DOWNLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    "Referer": "https://shop.tiktok.com/",
}
_EXT_BY_MIME = {
    "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png",
    "image/webp": ".webp", "image/gif": ".gif", "image/avif": ".avif",
}


@dataclass
class BulkDefaults:
    category: str
    price: float
    quantity: int
    parcel_weight: float
    brand: str = "无品牌"
    parcel_length: float | None = DEFAULT_PARCEL_LENGTH
    parcel_width: float | None = DEFAULT_PARCEL_WIDTH
    parcel_height: float | None = DEFAULT_PARCEL_HEIGHT
    delivery: str = ""
    seller_sku_prefix: str = ""
    property_name_1: str = ""
    property_value_1: str = ""
    property_name_2: str = ""
    property_value_2: str = ""
    min_order: int | None = None
    max_order: int | None = None
    size_chart: str = DEFAULT_SIZE_CHART
    max_images: int = 9


@dataclass
class ProductInput:
    title: str
    description: str
    image_urls: list[str]
    product_id: str = ""
    url: str = ""
    price: float | None = None

    @property
    def sku(self) -> str:
        return self.product_id or re.sub(r"\D", "", self.url)[-16:] or ""


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _clean_multiline(value: Any) -> str:
    """保留换行的清洗：统一换行符、去每行首尾空白、合并多余空行（TikTok 描述支持多段落卖点）。"""
    s = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    prev_blank = False
    for line in s.split("\n"):
        ln = re.sub(r"[ \t\u3000]+", " ", line).strip()
        if ln == "":
            if prev_blank:
                continue
            prev_blank = True
        else:
            prev_blank = False
        out.append(ln)
    return "\n".join(out).strip()


def _extract_images(row: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()

    def add(u: Any) -> None:
        s = _clean(u)
        if s.startswith("http") and s not in seen:
            seen.add(s)
            urls.append(s)

    full = row.get("images_full")
    if isinstance(full, list):
        for u in full:
            add(u)
    imgs = row.get("images")
    if isinstance(imgs, list):
        for u in imgs:
            add(u)
    elif isinstance(imgs, str):
        for u in imgs.split("|"):
            add(u)
    if not urls:
        add(row.get("image_url") or row.get("main_image"))
    return urls


def normalize_products(payload: Any) -> list[ProductInput]:
    if isinstance(payload, dict):
        payload = payload.get("items") or payload.get("products") or payload.get("rows") or []
    products: list[ProductInput] = []
    for row in payload or []:
        if not isinstance(row, dict):
            continue
        title = _clean(row.get("title") or row.get("product_name"))
        images = _extract_images(row)
        if not title and not images:
            continue
        raw_desc = row.get("description_raw")
        if raw_desc is not None and str(raw_desc).strip():
            description = _clean_multiline(raw_desc)
        else:
            description = _clean(row.get("description") or row.get("product_description") or row.get("summary"))
        products.append(ProductInput(
            title=title,
            description=description,
            image_urls=images,
            product_id=_clean(row.get("product_id")),
            url=_clean(row.get("url")),
            price=row.get("price") if isinstance(row.get("price"), (int, float)) else None,
        ))
    return products


def load_products_file(path: str | Path) -> list[ProductInput]:
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return normalize_products(raw)


def list_categories(template_path: str | Path) -> list[tuple[str, str]]:
    # Category 表的 <dimension> 标签不完整，read_only 模式会误判只有 1 行，故用普通加载。
    wb = load_workbook(template_path, data_only=True)
    cat = wb["Category"]
    pairs = [(_clean(cell[0].value), _clean(cell[1].value)) for cell in cat.iter_rows(min_row=1, max_row=cat.max_row, max_col=2)]
    wb.close()
    return [(name, cid) for name, cid in pairs if name]


def validate_category(template_path: str | Path, category: str) -> str:
    """校验类目是否为模板允许的下拉值（大小写/空格宽松）；返回规范化后的原始文本，失败抛错。"""
    valid = list_categories(template_path)
    target = _clean(category)
    for name, _ in valid:
        if name == target:
            return name
    raise ValueError(
        f"类目「{category}」不在模板允许的下拉列表里。可用类目（共 {len(valid)} 个）示例：" +
        "、".join(name for name, _ in valid[:8]) + "……（用 --list-categories 查看全部）"
    )


def _guess_ext(mime: str, url: str) -> str:
    m = re.split(r"[?;]", mime)[0].strip().lower()
    if m in _EXT_BY_MIME:
        return _EXT_BY_MIME[m]
    tail = re.sub(r"[?#].*$", "", url).lower()
    for e in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"):
        if tail.endswith(e):
            return ".jpg" if e == ".jpeg" else e
    return ".jpg"


def _make_download_client() -> httpx.Client:
    """构造图片下载客户端：配了 OUTBOUND_PROXY 就走代理（TikTok CDN 直连常被墙/很慢）；
    代理不可用时单图会快速失败而非挂死（由 rehost_images 收集到 image_failures，不阻断整批）。"""
    kwargs: dict[str, Any] = {
        "headers": _DOWNLOAD_HEADERS,
        "timeout": httpx.Timeout(IMAGE_TIMEOUT_SECONDS, connect=8.0),
    }
    proxy = settings.outbound_proxy
    if proxy:
        kwargs["proxy"] = proxy
        if settings.allow_insecure_proxy_tls:
            kwargs["verify"] = False
    else:
        # 未配专用代理：仅在明确开启系统代理时让 httpx 读环境变量，否则纯直连。
        kwargs["trust_env"] = bool(settings.use_system_proxy)
    return httpx.Client(**kwargs)


def download_image(client: httpx.Client, url: str) -> tuple[bytes, str, str]:
    resp = client.get(url, timeout=IMAGE_TIMEOUT_SECONDS, follow_redirects=True)
    resp.raise_for_status()
    content = resp.content
    if not content:
        raise ValueError("空响应")
    mime = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    if not mime.startswith("image/"):
        mime = mimetypes.guess_type(url)[0] or "image/jpeg"
    return content, mime, _guess_ext(mime, url)


def to_png(content: bytes) -> bytes:
    """把 webp/jpeg 等统一转成 PNG（TikTok 批量上传对 webp 可能拒收）。
    保留透明通道；动图取首帧。Pillow 不可用或解码失败时返回原字节（由调用方回退）。"""
    try:
        from PIL import Image
    except Exception:
        return content
    try:
        im = Image.open(io.BytesIO(content))
        try:
            im.seek(0)
        except (EOFError, ValueError):
            pass
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        im = im.convert("RGBA" if has_alpha else "RGB")
        out = io.BytesIO()
        im.save(out, "PNG")
        data = out.getvalue()
        return data or content
    except Exception:
        return content


def rehost_images(
    oss_client, http_client: httpx.Client, product: ProductInput, batch: str, prefix: str, max_images: int,
    convert_png: bool = True,
) -> tuple[list[str], list[str]]:
    """并发下载商品图片并上传到自有 OSS，返回 (公网URL列表按原序, 失败URL列表)。
    convert_png=True 时把图统一转成 PNG 再上传。单图失败不影响其它图。"""
    failed: list[str] = []
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", product.sku or "prod")[:24] or "prod"
    targets = list(enumerate(product.image_urls[:max_images], start=1))
    if not targets:
        return [], []

    def one(index: int, image_url: str) -> str:
        content, mime, ext = download_image(http_client, image_url)
        if convert_png and mime != "image/png":
            png = to_png(content)
            if png != content or mime in ("image/webp", "image/avif", "image/gif"):
                content, mime, ext = png, "image/png", ".png"
        key = f"{prefix.strip('/')}/{batch}/{safe_id}/{index:02d}{ext}"
        return oss_client.put(key, content, mime)

    by_index: dict[int, str] = {}
    workers = max(1, min(IMAGE_MAX_WORKERS, len(targets)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(one, idx, u): (idx, u) for idx, u in targets}
        for fut in as_completed(futures):
            idx, image_url = futures[fut]
            try:
                by_index[idx] = fut.result()
            except Exception as error:  # 单图失败不影响其它图
                failed.append(f"{image_url} -> {type(error).__name__}: {str(error)[:80]}")
    urls = [by_index[i] for i in sorted(by_index)]
    return urls, failed


def build_bulk_upload(
    products: list[ProductInput],
    defaults: BulkDefaults,
    template_path: str | Path,
    out_path: str | Path,
    oss_client=None,
    batch: str | None = None,
    prefix: str = "tk-listing",
    dry_run: bool = False,
    convert_png: bool = True,
) -> dict[str, Any]:
    category = validate_category(template_path, defaults.category)
    batch = batch or datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    wb = load_workbook(template_path)
    ws = wb["Template"]
    # 保留第 1~5 行表头/内部元数据/中文标签/必填标记/说明（TikTok 解析依赖这个固定结构），
    # 清空第 6 行的示例商品（否则可能被当成一条真实商品上传），真实数据从第 7 行起（与校验区 A7:AF5000 对齐）。
    for col in range(1, 33):
        ws.cell(row=6, column=col).value = None

    stats = {"written": 0, "skipped_no_image": 0, "skipped_no_title": 0, "image_failures": []}
    http_client = _make_download_client()
    try:
        row_index = DATA_START_ROW - 1  # 首条写完后自增落到第 7 行
        for product in products:
            if not product.title:
                stats["skipped_no_title"] += 1
                continue
            if dry_run or oss_client is None:
                public_images = product.image_urls[:defaults.max_images]
                failed: list[str] = []
            else:
                public_images, failed = rehost_images(oss_client, http_client, product, batch, prefix, defaults.max_images, convert_png=convert_png)
            for f in failed:
                stats["image_failures"].append(f)
            if not public_images:
                stats["skipped_no_image"] += 1
                continue

            row_index += 1
            _set(ws, row_index, 1, category)
            _set(ws, row_index, 2, defaults.brand)
            _set(ws, row_index, 3, product.title[:MAX_TITLE_LEN])
            _set(ws, row_index, 4, product.description or product.title)
            _set(ws, row_index, 5, public_images[0])
            for i in range(1, min(len(public_images), 9)):  # image_2..image_9
                _set(ws, row_index, 5 + i, public_images[i])
            _set(ws, row_index, 16, defaults.property_name_1)
            _set(ws, row_index, 17, defaults.property_value_1)
            _set(ws, row_index, 19, defaults.property_name_2)
            _set(ws, row_index, 20, defaults.property_value_2)
            _set(ws, row_index, 21, defaults.parcel_weight)
            _set(ws, row_index, 22, defaults.parcel_length)
            _set(ws, row_index, 23, defaults.parcel_width)
            _set(ws, row_index, 24, defaults.parcel_height)
            _set(ws, row_index, 25, defaults.delivery)
            # 零售价：面板价优先（插件留空时已回退为默认 59.9）；仅当面板未提供价格时才用抓取价。
            _set(ws, row_index, 26, defaults.price if defaults.price else product.price)
            _set(ws, row_index, 27, defaults.quantity)
            _set(ws, row_index, 28, (defaults.seller_sku_prefix + product.sku) if product.sku else defaults.seller_sku_prefix)
            _set(ws, row_index, 29, defaults.min_order)
            _set(ws, row_index, 30, defaults.max_order)
            _set(ws, row_index, 32, defaults.size_chart)
            stats["written"] += 1
    finally:
        http_client.close()

    wb.save(out_path)
    wb.close()
    stats.update({"out_path": str(out_path), "batch": batch, "dry_run": dry_run, "convert_png": convert_png})
    return stats


def _set(ws, row: int, col: int, value: Any) -> None:
    if value is None or value == "":
        return
    ws.cell(row=row, column=col, value=value)
