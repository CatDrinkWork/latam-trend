import json
from pathlib import Path

import pytest

from app.analyzer import assess_risk, build_design_prompts, build_report, classify, enrich_item
from app.models import TrendItem
from app.sources import _effective_platform, _marketplace_request_url, fetch_public_page, offline_items
from app.print_artwork import make_print_svg
from app.artwork import save_direction_svgs
from app.print_png import save_direction_pngs

def test_offline_items_have_required_fields():
    items = offline_items()
    assert len(items) == 12
    assert all(item.title and item.url and item.category for item in items)

def test_classify_and_risk():
    item = TrendItem(id="test", title="Disney anime personaje oficial", summary="", url="https://example.com", source_name="test", source_type="fixture", category="综合趋势")
    assert classify(item) == "动漫与电影"
    level, reasons = assess_risk(item)
    assert level == "高"
    assert reasons

def test_enrichment_generates_product_and_keywords():
    item = enrich_item(offline_items()[0])
    assert item.product_suggestions
    assert item.spanish_keywords
    assert any("regalo para fan" in keyword for keyword in item.spanish_keywords)
    assert item.opportunity_score > 0

def test_report_keeps_dense_feed_and_selects_few_opportunities():
    report = build_report(offline_items(), [])
    assert len(report.items) == 12
    assert 1 <= len(report.opportunities) <= 3
    assert report.daily_digest["category_notes"]
    assert report.daily_digest["method_note"]


def test_report_adds_traceable_chinese_translation_fields():
    report = build_report(offline_items("BR"), [], market="BR")
    assert all(item.title_zh for item in report.items)
    assert all(item.summary_zh for item in report.items)
    assert all(item.translation_status for item in report.items)
    assert all(item.translation_source for item in report.items)


def test_report_generates_hotspot_specific_design_prompts_for_brazil():
    report = build_report(offline_items("BR"), [], market="BR")
    assert all(item.design_prompt_zh for item in report.items)
    assert all(item.design_prompt_pt for item in report.items)
    assert all("4096" in item.design_prompt_zh for item in report.items)
    assert all("mercado brasileiro" in item.design_prompt_pt for item in report.items)
    assert report.items[0].title_zh in report.items[0].design_prompt_zh
    assert report.items[0].title in report.items[0].design_prompt_pt


def test_design_prompt_keeps_authorized_asset_boundary():
    item = offline_items("BR")[0]
    chinese, portuguese = build_design_prompts(item)
    assert "已获得商业生产授权" in chinese
    assert "autorização comercial" in portuguese
    assert "原创抽象表达" in chinese


def test_brazil_offline_report_uses_portuguese_keywords():
    report = build_report(offline_items("BR"), [], market="BR")
    assert report.market == "BR"
    assert report.title == "巴西体育文娱趋势日报"
    assert report.items[0].language == "pt-BR"
    assert any("futebol" in keyword for keyword in report.items[0].spanish_keywords)


def test_public_page_extracts_visible_metadata_and_metrics(monkeypatch):
    class FakeResponse:
        content = b'''<html><head>
        <title>Futebol brasileiro #futebol</title>
        <meta property="og:title" content="Futebol brasileiro em alta" />
        <meta property="og:description" content="Torcedores comentam a grande final" />
        <meta property="og:image" content="https://example.com/futebol.jpg" />
        <script type="application/ld+json">{"datePublished":"2026-10-07T08:00:00Z"}</script>
        </head><body><article>#futebol #torcida</article>
        <script>"viewCount":"12.5K","likeCount":"1.2K","commentCount":"85"</script>
        </body></html>'''

        def raise_for_status(self):
            return None

    class FakeHttp:
        @staticmethod
        def get(*args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr("app.sources.httpx", FakeHttp)
    items = fetch_public_page({
        "id": "public-test",
        "name": "公开测试页面",
        "url": "https://example.com/public",
        "category": "体育",
        "market": "BR",
        "language": "pt-BR",
    })
    assert len(items) == 1
    assert items[0].title == "Futebol brasileiro em alta"
    assert items[0].views == 12500
    assert items[0].likes == 1200
    assert items[0].comments == 85
    assert items[0].image_url == "https://example.com/futebol.jpg"
    assert "futebol" in items[0].keywords
    assert items[0].metric_confidence == "medium"


def test_public_metrics_change_opportunity_score():
    without_metrics = offline_items("BR")[0]
    with_metrics = offline_items("BR")[0]
    with_metrics.views = 500000
    with_metrics.likes = 50000
    without_metrics = enrich_item(without_metrics, position=0)
    with_metrics = enrich_item(with_metrics, position=0)
    assert with_metrics.opportunity_score > without_metrics.opportunity_score


def test_marketplace_entry_url_uses_query_for_known_portals():
    assert _marketplace_request_url({
        "platform": "mercado_livre",
        "url": "https://lista.mercadolivre.com.br/",
        "query": "camiseta futebol Brasil",
    }) == "https://lista.mercadolivre.com.br/camiseta%20futebol%20Brasil"
    assert _marketplace_request_url({
        "platform": "amazon",
        "url": "https://www.amazon.com.br/",
        "query": "moletom futebol Brasil",
    }) == "https://www.amazon.com.br/s?k=moletom+futebol+Brasil"
    assert _marketplace_request_url({
        "platform": "tiktok_shop",
        "url": "https://shop.tiktok.com/",
        "query": "camiseta futebol",
    }) == "https://shop.tiktok.com/"


def test_marketplace_platform_is_corrected_from_url_host():
    """配置面板默认选中 Mercado Livre，贴了 TikTok Shop / Amazon 链接忘记改平台时以网址为准。"""
    assert _effective_platform({"platform": "mercado_livre"}, "https://shop.tiktok.com/br/c/women-s-tops/842248") == "tiktok_shop"
    assert _effective_platform({"platform": "mercado_livre"}, "https://www.amazon.com.br/") == "amazon"
    assert _effective_platform({"platform": "amazon"}, "https://lista.mercadolivre.com.br/camiseta") == "mercado_livre"
    # 域名里认不出来时保留原来的平台标签，不拆散自定义入口。
    assert _effective_platform({"platform": "shopee"}, "https://shopee.com.br/search?keyword=camiseta") == "shopee"
    # 店铺页/橱窗挂在 www.tiktok.com/@账号 下，域名提示认不到，但这类路径就是电商入口。
    assert _effective_platform({"platform": "mercado_livre"}, "https://www.tiktok.com/@parakletos") == "tiktok_shop"
    assert _effective_platform({"platform": "mercado_livre"}, "https://www.tiktok.com/@parakletos/shop") == "tiktok_shop"
    # 普通短视频主页不带 @账号/店铺路径时不乱改平台，免得把内容页当成商品列表解析。
    assert _effective_platform({"platform": "instagram"}, "https://www.tiktok.com/foryou") == "instagram"


def test_marketplace_region_redirect_fails_instead_of_polluting_data(monkeypatch):
    """代理出口地区与页面地区不一致时，TikTok Shop 会跳到别区；宁可报错也不能把别国商品当巴西数据。"""
    import app.sources as sources

    calls = []

    class FakeResponse:
        status_code = 200
        content = (b"<html><body>" + b"x" * 5000 + b"</body></html>")
        url = "https://shop.tiktok.com/us?source=ecommerce_category&enter_method=region_not_match"

        def raise_for_status(self):
            return None

    def fake_get(url, **kwargs):
        calls.append(url)
        return FakeResponse()

    monkeypatch.setattr(sources, "_http_get", fake_get)
    source = {
        "id": "br-tk",
        "name": "巴西测试数据",
        "url": "https://shop.tiktok.com/br/c/women-s-tops/842248?source=ecommerce_category",
        "query": "",
        "platform": "tiktok_shop",
        "market": "BR",
        "language": "pt-BR",
    }
    with pytest.raises(sources.MarketplaceRegionMismatch, match="跳到了 US 区"):
        sources.fetch_public_marketplace_page(source)

    # 多个品类词共用同一个落地地址时，跳区应该第一次就抛出，不再逐词重复请求。
    calls.clear()
    with pytest.raises(sources.MarketplaceRegionMismatch):
        sources.fetch_public_marketplace_page({**source, "query": "Camisetas, roupas femininas"})
    assert len(calls) == 1

    # 地区匹配（无 region_not_match）时正常走解析流程，不被新拦截误伤。
    calls.clear()

    class SameRegionResponse(FakeResponse):
        url = "https://shop.tiktok.com/br/c/women-s-tops/842248"

    monkeypatch.setattr(sources, "_http_get", lambda url, **kwargs: (calls.append(url), SameRegionResponse())[1])
    items = sources.fetch_public_marketplace_page(source)
    # 页面里没有商品 JSON，只退化为整页单条观察；重点是没抛跳区错误。
    assert len(calls) == 1
    assert len(items) == 1
    assert items[0].source_type == "marketplace_public"


def test_marketplace_anti_bot_shell_page_is_rejected(monkeypatch):
    """巴西出口下 TikTok Shop 常返回安全校验壳页，整页没有商品，不能当成 1 条商品写进日报。"""
    import app.sources as sources

    class ShellResponse:
        status_code = 200
        content = (
            b'<html><head><title>Security Check</title>'
            b'<script src="https://sf16-website-login.neutral.ttwstatic.com/oec-ttweb-captcha/loader/index.js"></script>'
            b"</head><body>" + b"x" * 5000 + b"</body></html>"
        )
        url = "https://shop.tiktok.com/br/c/women-s-tops/842248"

        def raise_for_status(self):
            return None

    monkeypatch.setattr(sources, "_http_get", lambda url, **kwargs: ShellResponse())
    source = {
        "id": "br-tk",
        "name": "巴西测试数据",
        "url": "https://shop.tiktok.com/br/c/women-s-tops/842248",
        "query": "",
        "platform": "tiktok_shop",
        "market": "BR",
        "language": "pt-BR",
    }
    with pytest.raises(ValueError, match="安全校验"):
        sources.fetch_public_marketplace_page(source)

    # 商品名里带同样字样、或标题较长时不误杀；正常类目页标题也不误杀。
    assert sources._anti_bot_shell("<title>Blusa Feminina Estampa Security Check Rare 100% Algodao</title>") == ""
    assert sources._anti_bot_shell("<title>TikTok Shop | Frete gratis para roupas</title>") == ""
    assert sources._anti_bot_shell("<title>Access Denied</title>") == "Access Denied"


def test_hot_products_include_amazon_with_platform_labels():
    """热品列表要把后端抓的 Amazon 商品也列出来，并逐条标明平台是 TK 还是 Amazon。"""
    from app.main import _merge_hot_products

    class FakeInboxItem:
        data_source = "extension"
        marketplace = "tiktok_shop"
        source_name = "TikTok Shop 采集"

        def to_dict(self):
            return {"title": "TK 插件商品", "url": "https://shop.tiktok.com/br/pdp/1", "sold_count": 900, "source_type": "import"}

    stored = [
        {"source_type": "marketplace_public", "marketplace": "amazon", "title": f"Blusa {index}", "url": f"https://www.amazon.com.br/dp/{index}", "currency": "BRL", "price": 29.9}
        for index in range(5)
    ] + [
        {"source_type": "rss", "marketplace": "", "title": "新闻不该出现在热品里", "url": "https://example.com/news"}
    ]
    merged = _merge_hot_products([FakeInboxItem()], stored, limit=200)

    assert {row["platform_name"] for row in merged} == {"TikTok Shop", "Amazon"}
    assert all(row.get("source_type") != "rss" for row in merged)
    plugin = [row for row in merged if row["tk_source"] == "插件采集"]
    assert len(plugin) == 1 and plugin[0]["platform_name"] == "TikTok Shop"
    amazon = [row for row in merged if row["platform_name"] == "Amazon"]
    assert len(amazon) == 5 and all(row["tk_source"] == "后端抓取" for row in amazon)
    # Amazon 页面没有“已售”字段，整体按销量排序会被 TK 挤到 limit 之外；分平台轮转后开头就有两个平台。
    assert {row["platform_name"] for row in merged[:2]} == {"TikTok Shop", "Amazon"}


def test_disabled_marketplace_source_is_skipped_but_still_visible(tmp_path, monkeypatch):
    """停用的源不参与抓取，但配置面板要能看到并重新启用，否则保存一次就把停用条目整条抹掉。"""
    from dataclasses import replace

    import app.sources as sources

    monkeypatch.setattr(sources, "settings", replace(sources.settings, marketplace_pages_dir=tmp_path))
    sources.save_public_marketplace_config([
        {"platform": "amazon", "name": "Amazon BR", "url": "https://www.amazon.com.br/", "query": "blusinha feminina"},
        {"platform": "tiktok_shop", "name": "TK BR 女装", "url": "https://shop.tiktok.com/br/c/women-s-tops/842248", "hidden": True},
    ], "BR")

    active = [source["name"] for source in sources.public_marketplace_config("BR")]
    assert "Amazon BR" in active and "TK BR 女装" not in active
    panel = [source for source in sources.public_marketplace_config("BR", include_hidden=True) if source["name"] == "TK BR 女装"]
    assert panel and panel[0]["hidden"] is True
    # 面板带着勾选状态再保存一次，停用标记不能丢。
    sources.save_public_marketplace_config(sources.public_marketplace_config("BR", include_hidden=True), "BR")
    saved = [source for source in sources.public_marketplace_config("BR", include_hidden=True) if source["name"] == "TK BR 女装"]
    assert saved and saved[0]["hidden"] is True
    assert "TK BR 女装" not in [source["name"] for source in sources.public_marketplace_config("BR")]


def test_imported_search_and_marketplace_signals_raise_or_hold_score():
    baseline = TrendItem(
        id="baseline",
        title="Brazilian football fan design",
        summary="",
        url="https://example.com/baseline",
        source_name="test",
        source_type="import",
        category="体育",
        market="BR",
        language="pt-BR",
        raw_score=0.8,
    )
    imported = TrendItem(
        id="imported",
        title="Brazilian football fan design",
        summary="",
        url="https://example.com/imported",
        source_name="imported",
        source_type="import",
        category="体育",
        market="BR",
        language="pt-BR",
        raw_score=0.8,
        search_interest=85,
        product_heat=78,
        marketplace="mercado_livre",
        marketplace_rank=5,
        review_count=140,
        sold_count=60,
        data_source="imported",
    )
    baseline = enrich_item(baseline, position=0)
    imported = enrich_item(imported, position=0)
    assert imported.data_source == "imported"
    assert imported.opportunity_score >= baseline.opportunity_score
    assert imported.opportunity_score > baseline.opportunity_score


def test_report_reserves_space_for_public_marketplace_signals():
    feed = [
        TrendItem(
            id=f"feed-{index}", title=f"feed item {index}", summary="", url="https://example.com",
            source_name="feed", source_type="rss", category="体育", raw_score=0.9,
        )
        for index in range(50)
    ]
    marketplace = TrendItem(
        id="marketplace", title="公开商品观察 camiseta futebol", summary="", url="https://example.com/item",
        source_name="Mercado Livre", source_type="marketplace_public", category="体育", raw_score=0.2,
        data_source="public_observed", marketplace="mercado_livre",
    )
    report = build_report(feed + [marketplace], [])
    assert any(item.source_type == "marketplace_public" for item in report.items)


def test_preview_research_does_not_persist(monkeypatch):
    import app.research as research_module

    calls = []

    class FakeStorage:
        def save_items(self, items):
            calls.append("items")

        def save_report(self, report):
            calls.append("report")

    monkeypatch.setattr(research_module, "Storage", FakeStorage)
    monkeypatch.setattr(research_module, "save_direction_svgs", lambda item: ["", "", ""])
    report = research_module.run_research(offline=True, market="BR", persist=False)
    assert report.market == "BR"
    assert calls == []


def test_print_artwork_has_three_distinct_transparent_category_variants():
    for category in ("体育", "演唱会与明星", "动漫与电影"):
        item = TrendItem(
            id=f"art-{category}",
            title="热点设计方向",
            summary="",
            url="https://example.com",
            source_name="test",
            source_type="fixture",
            category=category,
            market="BR",
            language="pt-BR",
            keywords=["futebol", "show", "cinema"],
        )
        variants = [make_print_svg(item, index) for index in range(3)]
        assert all(svg.startswith("<svg") and svg.endswith("</svg>") for svg in variants)
        assert all('<rect width="1200"' not in svg for svg in variants)
        assert len(set(variants)) == 3

        if category == "体育":
            assert "体育" in variants[0]

    item = TrendItem(
        id="sports-art",
        title="Futebol brasileiro",
        summary="",
        url="https://example.com",
        source_name="test",
        source_type="fixture",
        category="体育",
        market="BR",
        language="pt-BR",
        keywords=["futebol"],
    )
    assert len(save_direction_svgs(item)) == 3


def test_print_png_exports_three_4k_transparent_files():
    pytest = __import__("pytest")
    # CairoSVG 的 Python 包可能在，但 Windows 上缺原生 cairo 动态库时 import 会抛 OSError；
    # 两者都视为“PNG 能力不可用”而跳过，与 print_png 的降级行为保持一致。
    try:
        __import__("cairosvg")
    except (ImportError, OSError):
        pytest.skip("CairoSVG 或其原生 cairo 库不可用，跳过 4096 PNG 导出测试")
    from PIL import Image
    from app.settings import settings

    item = TrendItem(
        id="png-art",
        title="Futebol brasileiro",
        summary="",
        url="https://example.com",
        source_name="test",
        source_type="fixture",
        category="体育",
        market="BR",
        language="pt-BR",
        keywords=["futebol"],
    )
    paths = save_direction_pngs(item)
    assert len(paths) == 3
    for url in paths:
        image = Image.open(settings.artwork_png_dir / url.rsplit("/", 1)[-1])
        assert image.size == (4096, 4096)
        assert image.mode == "RGBA"
        assert image.getchannel("A").getextrema()[0] == 0


def test_ai_image_reports_missing_configuration(monkeypatch):
    import app.ai_image as ai_image

    class FakeSettings:
        openai_base_url = ""
        openai_api_key = ""
        ai_image_model = "gpt-image-1"

    monkeypatch.setattr(ai_image, "settings", FakeSettings())
    with pytest.raises(ai_image.AIImageError, match="尚未配置 AI 图片接口"):
        ai_image.generate_image("原创巴西足球抽象印花")


def test_ai_image_saves_base64_png_to_configured_directory(monkeypatch):
    import base64
    import shutil
    import uuid
    import app.ai_image as ai_image

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"b64_json": base64.b64encode(b"fake-png").decode("ascii")}]}

    class FakeHttp:
        @staticmethod
        def post(*args, **kwargs):
            return FakeResponse()

    test_dir = Path(__file__).parents[1] / f".tmp-ai-image-test-{uuid.uuid4().hex}"
    test_dir.mkdir()

    class FakeSettings:
        openai_base_url = "image-test"
        openai_api_key = "test-key"
        ai_image_model = "test-image-model"
        ai_image_size = "1024x1024"
        ai_image_quality = "high"
        ai_image_background = "transparent"
        request_timeout_seconds = 5
        ai_artwork_dir = test_dir

    monkeypatch.setattr(ai_image, "httpx", FakeHttp)
    monkeypatch.setattr(ai_image, "settings", FakeSettings())
    try:
        result = ai_image.generate_image("原创巴西足球抽象印花")
        saved = test_dir / result["url"].rsplit("/", 1)[-1]
        assert result["url"].startswith("/ai-artwork/")
        assert saved.read_bytes() == b"fake-png"
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)


def test_frontend_has_clickable_hotspot_images_and_ai_creation_entry():
    script = (Path(__file__).parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "feed-image-link" in script
    assert "target=\"_blank\"" in script
    assert "generate-ai-image" in script
    assert "/api/ai/generate-image" in script


def test_build_direction_prompts_makes_three_non_infringing_variants():
    from app.analyzer import build_design_prompts, build_direction_prompts

    item = enrich_item(offline_items("BR")[0])
    item.design_prompt_zh, item.design_prompt_pt = build_design_prompts(item)
    prompts = build_direction_prompts(item)
    assert len(prompts) == 3
    # 三个构图角度应彼此不同，且都带非侵权约束。
    assert len(set(prompts)) == 3
    for prompt in prompts:
        assert "no copies ni imites logos reales" in prompt
        assert "retratos de personas" in prompt


def test_generate_directions_caches_by_item_id(monkeypatch):
    import base64
    import shutil
    import uuid
    import app.ai_image as ai_image

    png_bytes = base64.b64decode(base64.b64encode(b"fake-png").decode("ascii"))

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"b64_json": base64.b64encode(png_bytes).decode("ascii")}]}

    calls = []

    class FakeHttp:
        @staticmethod
        def post(*args, **kwargs):
            calls.append(kwargs.get("json", {}).get("prompt", ""))
            return FakeResponse()

    test_dir = Path(__file__).parents[1] / f".tmp-directions-test-{uuid.uuid4().hex}"
    test_dir.mkdir()

    class FakeSettings:
        openai_base_url = "directions-test"
        openai_api_key = "test-key"
        ai_image_model = "test-image-model"
        ai_image_size = "1024x1024"
        ai_image_quality = "high"
        ai_image_background = "transparent"
        request_timeout_seconds = 5
        ai_artwork_dir = test_dir

    monkeypatch.setattr(ai_image, "httpx", FakeHttp)
    monkeypatch.setattr(ai_image, "settings", FakeSettings())
    prompts = ["p1", "p2", "p3"]
    try:
        first = ai_image.generate_directions(prompts, "art-item")
        assert first["urls"] == [f"/ai-artwork/art-item-dir-{n}.png" for n in (1, 2, 3)]
        assert first["generated"] == 3 and first["cached"] == 0
        assert len(calls) == 3
        second = ai_image.generate_directions(prompts, "art-item")
        assert second["generated"] == 0 and second["cached"] == 3
        # 命中缓存后不应再调接口。
        assert len(calls) == 3
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)


def test_frontend_has_direction_generation_entry():
    script = (Path(__file__).parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "generate-directions" in script
    assert "/api/ai/generate-directions" in script
    assert "directionCache" in script


def test_clear_hot_items_covers_every_platform_and_extension_rows(tmp_path):
    """清除必须覆盖列表里能看到的整批商品：只删来源名含 tiktok 的旧规则，
    在源改成 Amazon / 改名后就删不掉了，前端表现为“点清除没反应”。"""
    from app.storage import Storage

    storage = Storage(tmp_path / "clear.db")
    storage.save_items([
        TrendItem(id="amz", title="Blusa Feminina", summary="", url="https://a/1",
                  source_name="巴西亚马逊数据", source_type="marketplace_public", category="综合趋势",
                  data_source="public_observed", marketplace="amazon"),
        TrendItem(id="tk-junk", title="Aquecedor", summary="", url="https://a/2",
                  source_name="TKShop", source_type="marketplace_public", category="综合趋势",
                  data_source="public_observed", marketplace="mercado_livre"),
        TrendItem(id="ext", title="Kit 5 Camisetas", summary="", url="https://a/3",
                  source_name="TikTok Shop 浏览器采集", source_type="manual", category="综合趋势",
                  data_source="extension", marketplace="TikTok Shop"),
        TrendItem(id="rss", title="feed item", summary="", url="https://a/4",
                  source_name="feed", source_type="rss", category="体育"),
    ])

    result = storage.delete_hot_items()
    assert result["deleted"] == 3
    assert result["by_platform"] == {"amazon": 1, "mercado_livre": 1}
    assert result["extension"] == 1
    assert [row["id"] for row in storage.list_items(50)] == ["rss"]


def test_hot_products_list_shows_extension_rows_from_database():
    from app.main import _merge_hot_products

    stored_rows = [
        {"id": "amz", "source_type": "marketplace_public", "marketplace": "amazon", "url": "https://a/1", "title": "Blusa"},
        {"id": "ext", "source_type": "manual", "data_source": "extension", "marketplace": "TikTok Shop", "url": "https://a/2", "title": "Kit"},
        {"id": "rss", "source_type": "rss", "marketplace": "", "url": "https://a/3", "title": "feed"},
    ]
    merged = _merge_hot_products([], stored_rows, 200)
    by_id = {row["id"]: row for row in merged}
    assert set(by_id) == {"amz", "ext"}
    assert by_id["ext"]["tk_source"] == "插件采集"
    assert by_id["ext"]["platform_name"] == "TikTok Shop"
    assert by_id["amz"]["platform_name"] == "Amazon"


# 类目页内嵌数据只到封面图，详情图/SKU/描述必须再逐个进详情页抓；以下两个用例锁住这条链路。
_TT_CATEGORY_PRODUCT_IDS = ("1730000000000000001", "1730000000000000002")


def _tt_category_html() -> str:
    payload = {"loaderData": {"category": {"products": [{
        "product_id": pid,
        "title": f"Camiseta Feminina {pid}",
        "product_price_info": {"sale_price_format": "R$ 39,90", "currency_name": "BRL", "sale_price_decimal": "39.90"},
        "sold_info": {"sold_count": "1200"},
        "rate_info": {"score": 4.6, "review_count": "88"},
        "image": {"uri": f"tos-cn-i-test/{pid}/cover.jpeg", "url_list": [f"https://p16-oec-sg.ibyteimg.com/tos-cn-i-test/{pid}/cover.jpeg"]},
    } for pid in _TT_CATEGORY_PRODUCT_IDS]}}}
    return (
        '<html><head><title>TikTok Shop | Moda feminina</title></head><body>'
        f'<script type="application/json" id="__MODERN_ROUTER_DATA__">{json.dumps(payload)}</script>'
        + "x" * 3000 + "</body></html>"
    )


def _tt_pdp_html(product_id: str) -> str:
    payload = {"loaderData": {"pdp": {"component_data": {"product_info": {
        "product_id": product_id,
        "title": f"Camiseta Feminina {product_id} algodo",
        "price": {"min_sku_price": "39.90", "max_sku_price": "45.50", "currency_name": "BRL"},
        "images": [{"url_list": [f"https://p16-oec-sg.ibyteimg.com/tos-cn-i-test/{product_id}/img-{index}.jpeg" for index in range(1, 7)]}],
        "skus": [
            {"sku_id": "9001", "spec_details": [{"name": "Cor", "value": "Preta"}], "sku_price": {"sale_price_decimal": "39.90"}, "stock": 30},
            {"sku_id": "9002", "spec_details": [{"name": "Cor", "value": "Branca"}], "sku_price": {"sale_price_decimal": "45.50"}, "stock": 12},
        ],
        "desc_blocks": [{"text": "Tecido 100% algodao\nPadragem premium"}, {"text": "Lavagem a maquina"}],
        "review": {"score": 4.7, "review_count": "2511"},
        "seller": {"shop_name": "Loja Teste BR"},
        "sold_count": "31640",
        "padding": "x" * 2600,
    }}}}}
    return (
        '<html><head><title>Camiseta Feminina</title></head><body>'
        f'<script type="application/json" id="__MODERN_ROUTER_DATA__">{json.dumps(payload)}</script>'
        "</body></html>"
    )


def _tt_marketplace_source() -> dict:
    return {
        "id": "br-tk-cat",
        "name": "TK BR 女装类目",
        "url": "https://shop.tiktok.com/br/c/women-s-tops/842248",
        "query": "",
        "platform": "tiktok_shop",
        "market": "BR",
        "language": "pt-BR",
    }


def test_tiktok_shop_category_items_are_enriched_with_pdp_details(monkeypatch):
    """类目页结果要自动补上详情页的图集/SKU/描述/店铺，且列表页已有的价、评分不能被覆盖。"""
    from dataclasses import replace

    import app.sources as sources

    calls: list[str] = []

    class FakeResponse:
        status_code = 200

        def __init__(self, content: bytes, url: str):
            self.content = content
            self.url = url

        def raise_for_status(self):
            return None

    def fake_get(url, **kwargs):
        calls.append(url)
        if "/pdp/" in url:
            product_id = url.rsplit("/", 1)[-1]
            html = _tt_pdp_html(product_id)
        else:
            html = _tt_category_html()
        return FakeResponse(html.encode("utf-8"), url)

    monkeypatch.setattr(sources, "_http_get", fake_get)
    monkeypatch.setattr(sources, "settings", replace(sources.settings, tiktok_pdp_detail_limit=20, tiktok_pdp_detail_delay=0.3))
    items = sources.fetch_public_marketplace_page(_tt_marketplace_source())

    assert len(items) == 2
    # 1 个类目页 + 2 个详情页
    assert len(calls) == 3
    first = items[0]
    assert first.title.startswith("Camiseta Feminina 1730000000000000001")
    assert len(first.images_full) == 6
    assert first.images_full[0].endswith("img-1.jpeg")
    assert "\n" in first.description_raw and "algodao" in first.description_raw
    assert first.shop_name == "Loja Teste BR"
    assert first.price_max == 45.5
    assert len(first.sku_detail) == 2 and first.sku_detail[0]["stock"] == 30
    assert "详情图 6 张" in first.summary and "Loja Teste BR" in first.summary
    assert first.metric_source == "公开商品页面 + 详情页"
    # 列表页已经给到的价/评分/销量以列表页为准，详情页只补空字段
    assert first.rating == 4.6 and first.review_count == 88 and first.sold_count == 1200
    assert any("二次抓取" in note for note in first.data_notes)


def test_tiktok_shop_pdp_enrichment_can_be_disabled(monkeypatch):
    """TIKTOK_PDP_DETAIL_LIMIT=0 时必须退回旧的“只抓类目页”行为，不额外发请求。"""
    from dataclasses import replace

    import app.sources as sources

    calls: list[str] = []

    class FakeResponse:
        status_code = 200
        url = "https://shop.tiktok.com/br/c/women-s-tops/842248"
        content = _tt_category_html().encode("utf-8")

        def raise_for_status(self):
            return None

    def fake_get(url, **kwargs):
        calls.append(url)
        return FakeResponse()

    monkeypatch.setattr(sources, "_http_get", fake_get)
    monkeypatch.setattr(sources, "settings", replace(sources.settings, tiktok_pdp_detail_limit=0))
    items = sources.fetch_public_marketplace_page(_tt_marketplace_source())

    assert len(calls) == 1
    assert len(items) == 2
    assert all(not item.images_full for item in items)


def test_pdp_detail_parse_tolerates_unusable_pages():
    """详情页没有可用内嵌结构时（风控壳页/改版）只能返回空，不能抛异常阻断整批。"""
    from app.sources import _parse_tiktok_shop_detail

    assert _parse_tiktok_shop_detail("<html><body>captcha</body></html>") == {}
    # 足够长、但是不含商品结构的 JSON 块：能解析也不能报错。
    assert _parse_tiktok_shop_detail('<script type="application/json">' + '{"padding": "' + "x" * 2500 + '"}' + "</script>") == {}
    assert _parse_tiktok_shop_detail(_tt_pdp_html("1730000000000000003"))["images"][-1].endswith("img-6.jpeg")


def test_plugin_upload_detail_fields_are_ingested(tmp_path, monkeypatch):
    """插件深挖的详情字段必须入库：新版是数组，老版是 "url | url" 与 "价 @ 存" 拼接串，两种都不能只留封面。"""
    from dataclasses import replace

    import app.sources as sources

    new_row = {
        "title": "Camiseta DTF",
        "url": "https://shop.tiktok.com/br/pdp/1737153495576053671",
        "marketplace": "tiktok_shop",
        "images_full": ["https://p16-oec-sg.ibyteimg.com/new-1.webp", "https://p19-oec-sg.ibyteimg.com/new-2.webp"],
        "sku_detail": [{"spec": "Cor: Preta / M", "price": 25.94, "stock": 1539}],
        "description_raw": "SEJAM BEM VINDAS\n100% Algodão",
        "shop_name": "PARAKLETOS",
        "store_url": "https://www.tiktok.com/@parakletos",
        "shop_product_count": 78,
        "detail_at": "2026-11-05T10:00:00Z",
    }
    legacy_row = {
        "title": "Blusa Feminina",
        "url": "https://shop.tiktok.com/br/pdp/1730000000000000009",
        "marketplace": "tiktok_shop",
        "images": " | ".join(f"https://p16-oec-sg.ibyteimg.com/legacy-{index}.webp" for index in range(18)),
        "skus": "价25.94 @ 存1539 ; G/Bege @ 价27.50 @ 存88",
        "description": "vista sua fé",
        "shop_name": "Loja Legada",
        "images_count": 18,
        "detail_at": "2026-09-01T10:00:00Z",
    }
    (tmp_path / "tiktok-shop-detail.json").write_text(
        json.dumps([new_row, legacy_row], ensure_ascii=False), encoding="utf-8"
    )
    monkeypatch.setattr(sources, "settings", replace(sources.settings, inbox_dir=tmp_path))
    items, statuses = sources.load_manual_imports("BR")

    assert len(items) == 2
    assert statuses[0]["accepted"] == 2
    modern, legacy = items
    assert len(modern.images_full) == 2
    assert modern.sku_detail[0]["spec"] == "Cor: Preta / M" and modern.sku_detail[0]["price"] == 25.94
    assert "\n" in modern.description_raw
    assert legacy.detail_at == "2026-09-01T10:00:00Z"
    # 拼接串必须拆成 18 条直链，而不是当成 1 个超长地址
    assert len(legacy.images_full) == 18
    assert all("|" not in url and url.startswith("https://") for url in legacy.images_full)
    assert len(legacy.sku_detail) == 2
    assert legacy.sku_detail[0] == {"spec": "", "price": 25.94, "stock": 1539}
    assert legacy.sku_detail[1]["spec"] == "G/Bege" and legacy.sku_detail[1]["price"] == 27.5
    assert legacy.description_raw == "vista sua fé" and legacy.shop_name == "Loja Legada"
    # 插件拼不出账号页时不会入库 store_url，看板必须退回纯文字，不能挂个坏链
    assert modern.store_url == "https://www.tiktok.com/@parakletos"
    assert modern.shop_product_count == 78
    assert legacy.store_url == ""
    assert legacy.shop_product_count is None


def test_store_url_is_only_built_from_handle_like_shop_names():
    """网页版没有店铺页（seller.shop_link 只是 aweme:// 的 App 深链），只能拿形似账号名的店铺名拼账号页，其余一律留空。"""
    from app.sources import _parse_tiktok_shop_detail, _store_url_from_name

    assert _store_url_from_name("casora.br") == "https://www.tiktok.com/@casora.br"
    assert _store_url_from_name("MODA AUREA") == ""
    assert _store_url_from_name("7494192908227806696") == ""
    assert _store_url_from_name("女装旗舰店") == ""
    assert _store_url_from_name("") == ""
    payload = {"loaderData": {"pdp": {"component_data": {"product_info": {
        "product_id": "1736914672353314280",
        "title": "Capinha Fosca TPU Flexivel",
        "images": [{"url_list": ["https://p16-oec-sg.ibyteimg.com/tos-cn-i-test/a.jpeg"]}],
        "seller": {
            "name": "casora.br",
            "seller_id": "7494192908227806696",
            "product_count": "78",
            "shop_link": "aweme://ec/store?sellerId=7494192908227806696&store_page_version=3",
        },
        "padding": "x" * 2600,
    }}}}}
    html = f'<script type="application/json" id="__MODERN_ROUTER_DATA__">{json.dumps(payload)}</script>'
    detail = _parse_tiktok_shop_detail(html)
    assert detail["shop_name"] == "casora.br"
    assert detail["store_url"] == "https://www.tiktok.com/@casora.br"
    # 整店在售款数是唯一能算出“全店覆盖了多少”的指标，必须是数字而不是 "78" 字符串
    assert detail["shop_product_count"] == 78
