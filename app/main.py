from contextlib import asynccontextmanager
from pathlib import Path
import json
import re
from urllib.parse import quote
from typing import Any
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from .ai_image import AIImageError, generate_directions, generate_image
from .analyzer import build_direction_prompts
from .models import TrendItem
from .research import run_research
from .scheduler import start_scheduler
from .settings import settings
from .sources import MARKET_DEFAULTS, load_manual_imports, load_source_config, normalize_market, public_marketplace_config, public_page_config, save_public_marketplace_config, save_public_page_config
from .storage import Storage
from .tiktok_shop_br import TikTokShopCallError, TikTokShopConfigError, account_usage, enrich_saved_product, estimate_pull, load_latest, parse_request, products_to_csv, public_config, pull as pull_tiktok_shop, save_latest

@asynccontextmanager
async def lifespan(_: FastAPI):
    scheduler = start_scheduler()
    yield
    scheduler.shutdown(wait=False)

app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.mount("/artwork", StaticFiles(directory=settings.artwork_dir), name="artwork")
app.mount("/artwork-png", StaticFiles(directory=settings.artwork_png_dir), name="artwork-png")
app.mount("/ai-artwork", StaticFiles(directory=settings.ai_artwork_dir), name="ai-artwork")
storage = Storage()
TK_CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"
TK_TEMPLATE = TK_CONFIG_DIR / "tk_bulk_template.xlsx"  # 旧版单文件（CLI 默认、兼容保留）
TK_TEMPLATE_DIR = TK_CONFIG_DIR / "tk_templates"        # 多模板目录：每个 xlsx 文件名(去扩展)即品类纵向标签
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _tk_template_items():
    """列出可用批量上传模板：优先 config/tk_templates/*.xlsx（文件名为纵向标签）；
    目录为空时回退旧版单文件 tk_bulk_template.xlsx。返回 [{label, file}]。"""
    items: list[dict[str, Any]] = []
    if TK_TEMPLATE_DIR.exists():
        for p in sorted(TK_TEMPLATE_DIR.glob("*.xlsx")):
            if p.name.startswith("~$"):  # 跳过 Excel 临时文件
                continue
            items.append({"label": p.stem, "file": p})
    if items:
        return items
    if TK_TEMPLATE.exists():
        items.append({"label": TK_TEMPLATE.stem, "file": TK_TEMPLATE})
    return items


def _tk_resolve_path(label: str):
    """按纵向标签解析模板文件路径（只匹配扫描到的白名单，防目录穿越）；
    label 为空取第一个模板；指定但不存在返回 None。"""
    items = _tk_template_items()
    if not items:
        return None
    label = str(label or "").strip()
    if not label:
        return items[0]["file"]
    for i in items:
        if i["label"] == label or i["file"].name == label or Path(label).stem == i["label"]:
            return i["file"]
    return None

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")

@app.get("/tiktok-shop", include_in_schema=False)
def tiktok_shop_page():
    return FileResponse(Path(__file__).parent / "static" / "tiktok-shop.html")

@app.get("/api/health")
def health():
    return {"status":"ok", "app":settings.app_name, "research_time":settings.research_time}

@app.get("/api/config")
def config(market: str = "MX"):
    market = normalize_market(market)
    language = "pt-BR" if market == "BR" else "es-MX"
    sources = load_source_config(market)
    return {"market": market, "language": language, "research_time": settings.research_time, "timezone": MARKET_DEFAULTS[market]["timezone"], "source_groups": {key: len(value) for key, value in sources.items()}, "public_pages": public_page_config(market), "ai_enabled": bool(settings.openai_base_url and settings.openai_api_key and settings.openai_model), "youtube_enabled": bool(settings.youtube_api_key), "youtube_lookback_hours": settings.youtube_lookback_hours}

@app.get("/api/public-pages")
def get_public_pages(market: str = "BR"):
    return {"market": normalize_market(market), "sources": public_page_config(market)}

@app.post("/api/public-pages")
def update_public_pages(payload: dict[str, Any], market: str = "BR"):
    try:
        saved = save_public_page_config(payload.get("sources", []), market)
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {"market": normalize_market(market), "sources": saved}

@app.get("/api/marketplace-public")
def get_public_marketplace(market: str = "BR"):
    # 面板要能看到已停用的源（带勾选框），否则用户保存一次就把停用条目整条删掉、再也勾不回来。
    return {"market": normalize_market(market), "sources": public_marketplace_config(market, include_hidden=True)}

@app.post("/api/marketplace-public")
def update_public_marketplace(payload: dict[str, Any], market: str = "BR"):
    try:
        saved = save_public_marketplace_config(payload.get("sources", []), market)
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {"market": normalize_market(market), "sources": saved}

@app.post("/api/imports/upload")
def upload_import_file(payload: dict[str, Any]):
    filename = str(payload.get("filename", "")).strip()
    content = payload.get("content")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".csv", ".json"}:
        raise HTTPException(status_code=400, detail="目前只支持 CSV 或 JSON 文件")
    if not isinstance(content, str) or not content.strip():
        raise HTTPException(status_code=400, detail="文件内容为空")
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name).strip("._") or f"import{suffix}"
    if Path(safe_name).suffix.lower() != suffix:
        safe_name = f"{Path(safe_name).stem}{suffix}"
    target = settings.inbox_dir / safe_name
    target.write_text(content, encoding="utf-8-sig" if suffix == ".csv" else "utf-8")
    return {"filename": safe_name, "status": "已保存", "message": "文件已保存到本地导入目录；点击立即研究后会校验并纳入报告"}

@app.get("/api/tk-bulk/templates")
def tk_bulk_templates():
    """列出可用的批量上传模板（品类纵向），供插件切换。
    每个 config/tk_templates/*.xlsx 为一个选项，文件名（去扩展）即标签。"""
    from .tk_bulk_upload import list_categories
    out = []
    for i in _tk_template_items():
        count = None
        try:
            count = len(list_categories(i["file"]))
        except Exception:
            count = None
        out.append({"label": i["label"], "category_count": count})
    return {"count": len(out), "templates": out}


@app.get("/api/tk-bulk/categories")
def tk_bulk_categories(template: str = ""):
    """返回指定纵向模板允许的类目（名称+ID），供插件下拉；template 空时取首个模板。"""
    from .tk_bulk_upload import list_categories
    path = _tk_resolve_path(template)
    if path is None:
        raise HTTPException(status_code=404, detail="未找到模板（config/tk_templates/ 下无 xlsx，或指定纵向不存在）")
    try:
        cats = [{"name": name, "id": cid} for name, cid in list_categories(path)]
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"读类目失败：{error}") from error
    return {"template": path.stem, "count": len(cats), "categories": cats}


@app.post("/api/tk-bulk/build")
def tk_bulk_build(payload: dict[str, Any]):
    """接收插件选中的商品行 + 整批默认值，用官方模板生成可直接上传的 xlsx（图重传 OSS）并回传文件。
    dry_run=true 时不下图不上传（用原链接），用于无 OSS 配置时快速验证列映射。"""
    from datetime import datetime
    from .tk_bulk_upload import normalize_products, build_bulk_upload, BulkDefaults, DEFAULT_PARCEL_LENGTH, DEFAULT_PARCEL_WIDTH, DEFAULT_PARCEL_HEIGHT, DEFAULT_SIZE_CHART
    rows = payload.get("products") or payload.get("rows") or payload.get("items") or []
    products = normalize_products(rows)
    if not products:
        raise HTTPException(status_code=400, detail="没有可用商品（需含标题或图片）")
    tpl = _tk_resolve_path(str(payload.get("template") or ""))
    if tpl is None:
        raise HTTPException(status_code=400, detail="未找到模板（config/tk_templates/ 下无 xlsx，或指定纵向不存在）")
    d = payload.get("defaults") or {}
    category = str(d.get("category") or "").strip()
    quantity = d.get("quantity")
    weight = d.get("weight")
    missing = [n for n, v in (("类目", category), ("数量", quantity), ("重量", weight)) if v in (None, "")]
    if missing:
        raise HTTPException(status_code=400, detail="整批必填缺失：" + "、".join(missing))

    def _f(key, cast=float):
        v = d.get(key)
        if v in (None, ""):
            return None
        try:
            return cast(v)
        except (TypeError, ValueError):
            return None

    def _f_or(key, fallback):
        v = _f(key)
        return fallback if v is None else v

    defaults = BulkDefaults(
        category=category, price=_f("price") or 0.0, quantity=int(quantity), parcel_weight=float(weight),
        brand=str(d.get("brand") or "无品牌"),
        # 包裹长/宽/高与尺码表：面板留空时回退默认（30/20/2 + 默认尺码表 URL）。
        parcel_length=_f_or("length", DEFAULT_PARCEL_LENGTH), parcel_width=_f_or("width", DEFAULT_PARCEL_WIDTH),
        parcel_height=_f_or("height", DEFAULT_PARCEL_HEIGHT),
        size_chart=str(d.get("size_chart") or "").strip() or DEFAULT_SIZE_CHART,
        delivery=str(d.get("delivery") or ""), seller_sku_prefix=str(d.get("sku_prefix") or ""),
        max_images=int(d.get("max_images") or 9),
    )
    dry = bool(payload.get("dry_run"))
    oss_client = None
    if not dry:
        from .object_storage import ObjectStorageClient, ObjectStorageConfig
        try:
            oss_client = ObjectStorageClient(ObjectStorageConfig.load(payload.get("oss_config")))
        except Exception as error:
            raise HTTPException(status_code=400, detail=f"对象存储未配置/加载失败：{error}（可先在插件回退前端导出）") from error
    batch = str(payload.get("batch") or datetime.now().strftime("%Y%m%d-%H%M%S"))
    prefix = str(payload.get("prefix") or "tk-listing")
    convert_png = bool(payload.get("convert_png", True))
    out_dir = settings.inbox_dir / "bulk"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"tiktok_batch_{batch}.xlsx"
    try:
        stats = build_bulk_upload(products, defaults, tpl, out_path, oss_client=oss_client, batch=batch, prefix=prefix, dry_run=dry, convert_png=convert_png)
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"生成失败：{error}") from error
    data = out_path.read_bytes()
    try:
        out_path.unlink()
    except OSError:
        pass
    filename = f"tiktok-batch-{batch}.xlsx"
    slim = {k: stats.get(k) for k in ("written", "skipped_no_image", "skipped_no_title")}
    slim["image_failures"] = len(stats.get("image_failures") or [])
    return Response(content=data, media_type=XLSX_MIME, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Bulk-Stats": quote(json.dumps(slim, ensure_ascii=False)),
    })


@app.get("/api/trends")
def trends(limit: int = 50):
    return {"items":storage.list_items(max(1, min(limit, 200)))}

# 热品列表里要一眼看出平台：库里 marketplace 存的是内部标签，展示用可读名。
_PLATFORM_LABELS = {
    "tiktok_shop": "TikTok Shop",
    "tiktok-shop": "TikTok Shop",
    "ttshop": "TikTok Shop",
    "amazon": "Amazon",
    "mercado_livre": "Mercado Livre",
    "mercadolibre": "Mercado Livre",
    "mercadolivre": "Mercado Livre",
}


def _platform_label(value: Any) -> str:
    key = str(value or "").strip().lower()
    return _PLATFORM_LABELS.get(key) or str(value or "").strip() or "其它平台"


def _merge_hot_products(inbox_items: list[Any], stored_rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """合并插件采集与后端抓取的商品，按平台轮转取满 limit 条。

    Amazon / Mercado Livre 页面没有“已售”字段，整体按销量排序会让它们全排在 TK 后面、
    被 limit 截掉；先按平台分桶再轮转，保证每个平台都有商品露出来。"""
    collected: list[dict[str, Any]] = []
    # 1) 插件 inbox 采集：目前只有 TikTok Shop 一条路。
    for item in inbox_items:
        if (
            item.data_source == "extension"
            or "tiktok" in (item.marketplace or "").lower()
            or "tiktok" in (item.source_name or "").lower()
        ):
            row = item.to_dict()
            row["tk_source"] = "插件采集"
            row["platform_name"] = "TikTok Shop"
            collected.append(row)
    # 2) 库里已入库的商品：后端“立即研究”抓的公开页（全平台），以及插件采集落库的行。
    #    插件行只读 inbox 文件会在文件被清掉后丢历史，所以库里 data_source=extension 的行也要进列表（同 URL 去重）。
    for stored in stored_rows:
        is_public = stored.get("source_type") == "marketplace_public"
        is_extension = stored.get("data_source") == "extension"
        if not (is_public or is_extension):
            continue
        row = dict(stored)
        row["tk_source"] = "后端抓取" if is_public else "插件采集"
        row["platform_name"] = _platform_label(row.get("marketplace"))
        collected.append(row)

    collected.sort(key=lambda row: (row.get("sold_count") or 0, row.get("review_count") or 0), reverse=True)
    buckets: dict[str, list[dict[str, Any]]] = {}
    seen: set[str] = set()
    for row in collected:
        key = (row.get("url") or row.get("title") or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        buckets.setdefault(row["platform_name"], []).append(row)

    budget = max(1, min(limit, 500))
    order = sorted(buckets, key=lambda name: -len(buckets[name]))
    merged: list[dict[str, Any]] = []
    for index in range(max((len(rows) for rows in buckets.values()), default=0)):
        for name in order:
            rows = buckets[name]
            if index < len(rows):
                merged.append(rows[index])
                if len(merged) >= budget:
                    return merged
    return merged


@app.get("/api/tk-hot")
def tk_hot(market: str = "BR", limit: int = 200):
    """商品热品：合并两路公开商品—
    1) 浏览器插件上传到 inbox 的 TikTok Shop 采集数据（实时）；
    2) 后端“立即研究”抓取入库的 Amazon / Mercado Livre / TikTok Shop 商品页数据。
    每条带 platform_name（TikTok Shop / Amazon / Mercado Livre）供前端标注与筛选；不受日报 50 条上限影响。"""
    market = normalize_market(market)
    inbox_items, _ = load_manual_imports(market)
    items = _merge_hot_products(inbox_items, storage.list_items(500), limit)
    return {"market": market, "count": len(items), "items": items}


@app.post("/api/tk-hot/clear")
def tk_hot_clear():
    """清空“商品热品”列表的数据（彻底删除、不可恢复）：
    1) inbox 里插件上传的 tiktok-shop-*.json/csv 采集文件；
    2) 库里后端抓取的公开商品页记录（Amazon / Mercado Livre / TikTok Shop 全平台）；
    3) 插件采集入库的商品行（data_source=extension）。
    早期版本只删来源名含 tiktok 的记录，源一旦改成 Amazon 或改名，旧数据就删不掉，看上去像“点了没效果”。
    不动 RSS / YouTube / 手工视频数据，也不动其它手动导入文件。
    注意：下一次“立即研究”会重抓配置里启用的商品页，列表会再次被填上。"""
    cleared_files = 0
    for path in sorted(settings.inbox_dir.glob("*")):
        if path.suffix.lower() not in {".json", ".csv"}:
            continue
        name = path.name.lower()
        if name.startswith("tiktok-shop-") or "tiktok" in name:
            try:
                path.unlink()
                cleared_files += 1
            except OSError:
                pass
    result = storage.delete_hot_items()
    return {
        "ok": True,
        "cleared_files": cleared_files,
        "cleared_items": result["deleted"],
        "by_platform": result["by_platform"],
        "extension_rows": result["extension"],
    }

@app.post("/api/ai/generate-image")
def generate_ai_image(payload: dict[str, Any]):
    try:
        result = generate_image(payload.get("prompt", ""))
    except AIImageError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {**result, "message": "AI 生成预览已保存到本机"}

@app.post("/api/ai/generate-directions")
def generate_ai_directions(payload: dict[str, Any]):
    """按需为一条精选热点生成 3 张主题化原创二创预览，本机缓存后复用。"""
    item_id = str(payload.get("item_id", "")).strip()
    if not item_id:
        raise HTTPException(status_code=400, detail="缺少 item_id")
    stored = storage.get_item(item_id)
    if not stored:
        raise HTTPException(status_code=400, detail="该热点尚未入库；请先用“立即研究”生成正式日报后再生成二创图（离线演示预览不落库）。")
    fields = TrendItem.__dataclass_fields__
    try:
        item = TrendItem(**{key: value for key, value in stored.items() if key in fields})
        prompts = build_direction_prompts(item)
        result = generate_directions(prompts, item_id)
    except AIImageError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=500, detail=f"二创提示词构建失败：{error}") from error
    completed = int(result.get("generated", 0)) + int(result.get("cached", 0))
    failed = int(result.get("failed", 0))
    first_error = result["errors"][0]["message"] if result.get("errors") else "生成失败"
    if failed and completed:
        message = f"已完成 {completed} 张，{failed} 张失败（{first_error}），可再次点击补齐失败项。"
    elif failed:
        message = f"3 张二创预览均未成功：{first_error}"
    else:
        message = f"已完成 {completed} 张原创二创预览。"
    return {**result, "message": message}

@app.get("/api/briefs/latest")
def latest_report():
    report = storage.latest_report()
    if not report:
        raise HTTPException(status_code=404, detail="还没有日报，请先运行一次研究任务")
    return report

@app.post("/api/research/run")
def run_now(offline: bool = False, market: str = "MX"):
    return run_research(offline=offline, market=normalize_market(market), persist=not offline).to_dict()

@app.get("/api/tiktok-shop/usage")
def tiktok_shop_usage():
    try:
        return account_usage()
    except TikTokShopConfigError:
        return {"configured": False, "credits_remaining": None, "environment": ""}
    except TikTokShopCallError as error:
        return {"configured": True, "credits_remaining": None, "environment": "", "error": str(error)}

@app.get("/api/tiktok-shop/config")
def tiktok_shop_config(live_rate: bool = False):
    return public_config(live_rate=live_rate)

@app.get("/api/tiktok-shop/latest")
def tiktok_shop_latest():
    latest = load_latest()
    if not latest:
        raise HTTPException(status_code=404, detail="还没有拉取结果")
    return latest

@app.post("/api/tiktok-shop/estimate")
def tiktok_shop_estimate(payload: dict[str, Any]):
    try:
        return estimate_pull(parse_request(payload))
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

@app.post("/api/tiktok-shop/pull")
def tiktok_shop_pull(payload: dict[str, Any]):
    try:
        result = pull_tiktok_shop(parse_request(payload))
    except TikTokShopConfigError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"拉取失败：{error.__class__.__name__}: {str(error)[:240]}") from error
    try:
        save_latest(result)
    except OSError as error:
        result.setdefault("notices", []).append(f"结果已返回，但没能写到本机：{error}")
    return result

@app.post("/api/tiktok-shop/detail")
def tiktok_shop_detail(payload: dict[str, Any]):
    try:
        return enrich_saved_product(payload)
    except TikTokShopConfigError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except TikTokShopCallError as error:
        status = 402 if ("402" in str(error) or "余额不足" in str(error)) else 400
        raise HTTPException(status_code=status, detail=str(error)) from error
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"拉取详情失败：{error.__class__.__name__}: {str(error)[:240]}") from error

@app.get("/api/tiktok-shop/export.csv")
def tiktok_shop_export():
    latest = load_latest()
    if not latest:
        raise HTTPException(status_code=404, detail="还没有拉取结果")
    return Response(
        content=products_to_csv(latest.get("products") or []),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="tiktok-shop-br.csv"'},
    )
