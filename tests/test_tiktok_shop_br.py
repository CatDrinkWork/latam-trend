import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from app.settings import settings
from app.tiktok_shop_br import (
    DETAIL_COST,
    DETAIL_OP,
    SEARCH_COST,
    SEARCH_OP,
    SHOP_OP,
    SHOP_PAGE_COST,
    TikTokShopCallError,
    TikTokShopConfigError,
    anyapi_post,
    anyapi_store_url,
    enrich_saved_product,
    estimate_pull,
    follow_http_until_app_scheme,
    load_latest,
    lookup_rate,
    normalize_detail_row,
    normalize_keyword_row,
    normalize_product_url,
    parse_request,
    products_to_csv,
    public_config,
    pull,
    resolve_shop_id,
    save_latest,
)


class FakePoster:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, path, body, timeout):
        self.calls.append({"path": path, "body": body, "timeout": timeout})
        spec = self.responses.pop(0)
        if isinstance(spec, Exception):
            raise spec
        return spec


def _live(data, *, found=True, cost=0.00095):
    """线上 AnyAPI 的信封：商品在 output.data 里，顶层 items 只是条数。"""
    rows = data.get("items") if isinstance(data.get("items"), list) else data.get("products")
    count = len(rows) if isinstance(rows, list) else 0
    return {
        "output": {"found": found, "data": data},
        "provider": "AnyAPI",
        "costUsd": cost,
        "items": count,
        "replayed": False,
        "resultId": "result-test",
    }


def _request(**payload):
    payload.setdefault("max_charge_usd", "1")
    payload.setdefault("brl_cny_rate", "1.21")
    return parse_request(payload)


def test_short_link_stops_before_the_app_scheme():
    seen = []

    def getter(url):
        seen.append(url)
        if url.endswith("/ZSAb1/"):
            return 302, "https://www.tiktok.com/redirect?target=store", url
        return 302, "snssdk1180://ec/store?sellerId=7495123456789&region=br", url

    final = follow_http_until_app_scheme("https://vt.tiktok.com/ZSAb1/", getter=getter)
    assert final == "snssdk1180://ec/store?sellerId=7495123456789&region=br"
    assert seen == ["https://vt.tiktok.com/ZSAb1/", "https://www.tiktok.com/redirect?target=store"]
    assert all(not item.startswith("snssdk") for item in seen)


def test_resolve_shop_id_from_id_link_and_short_link(monkeypatch):
    assert resolve_shop_id("7495123456789") == "7495123456789"
    assert resolve_shop_id("https://www.tiktok.com/shop/store/goli-nutrition/7495794203056835079") == "7495794203056835079"
    monkeypatch.setattr(
        "app.tiktok_shop_br.follow_http_until_app_scheme",
        lambda url: "snssdk1180://ec/store?sellerId=7495123456789",
    )
    assert resolve_shop_id("https://vt.tiktok.com/ZSAb1/") == "7495123456789"


def test_short_link_becomes_anyapi_store_url(monkeypatch):
    monkeypatch.setattr(
        "app.tiktok_shop_br.follow_http_until_app_scheme",
        lambda url: "snssdk1180://ec/store?sellerId=7495123456789",
    )
    assert anyapi_store_url("https://vt.tiktok.com/ZSAb1/") == "https://www.tiktok.com/shop/store/shop/7495123456789"
    assert anyapi_store_url("7495123456789") == "https://www.tiktok.com/shop/store/shop/7495123456789"
    assert anyapi_store_url("https://www.tiktok.com/shop/store/goli-nutrition/7495794203056835079") == "https://www.tiktok.com/shop/store/goli-nutrition/7495794203056835079"


def test_detail_cover_stays_the_main_image_ahead_of_gallery_and_desc():
    product = normalize_detail_row({
        "product_id": "1732417183133045601",
        "product_name": "Capinha",
        "real_price": 10,
        "currency": "BRL",
        "cover_url": "https://example.com/main.jpg",
        "images": ["https://example.com/gallery-1.jpg", "https://example.com/main.jpg"],
        "product_desc": [
            {"type": "image", "image": {"url_list": ["https://example.com/desc.jpg"]}},
            {"text": "Capa rígida"},
        ],
    }, product_url="https://www.tiktok.com/view/product/1732417183133045601", rate=1.21)
    assert product["image_url"] == "https://example.com/gallery-1.jpg"
    assert product["images"] == [
        "https://example.com/gallery-1.jpg",
        "https://example.com/main.jpg",
        "https://example.com/desc.jpg",
    ]
    assert product["description"] == "Capa rígida"


def test_keyword_cover_url_becomes_the_product_image():
    product = normalize_keyword_row({
        "product_id": "1732417183133045601",
        "product_title": "Capinha MagSafe",
        "real_price": "19.90",
        "currency": "BRL",
        "cover_url": "https://p16-oec-va.ibyteimg.com/tos-maliva-i-o3syd03w52-us/capinha.jpeg",
        "seller": {"cover_url": "https://example.com/shop-avatar.jpg", "seller_id": "7495000000000000001", "seller_name": "Loja"},
    }, keyword="capinha", rate=1.21)
    assert product["image_url"] == "https://p16-oec-va.ibyteimg.com/tos-maliva-i-o3syd03w52-us/capinha.jpeg"
    assert "shop-avatar" not in product["image_url"]


def test_anyapi_search_item_maps_price_sales_and_image():
    product = normalize_keyword_row({
        "productId": "1732417183133045601",
        "title": "Capa fosca",
        "price": 29.9,
        "originalPrice": 39.9,
        "currency": "BRL",
        "rating": 4.8,
        "soldCount": 120,
        "shopName": "Loja BR",
        "sellerId": "7495123456789",
        "reviewCount": 15,
        "image": "https://example.com/cover.jpg",
    }, keyword="capa", rate=1.21)
    assert product["price_brl"] == 29.9
    assert product["price_cny"] == 36.18
    assert product["price_max_brl"] == 39.9
    assert product["sold_count"] == 120
    assert product["seller_name"] == "Loja BR"
    assert product["image_url"] == "https://example.com/cover.jpg"
    assert product["source_actor"] == SEARCH_OP


def test_product_links_prefer_shop_pdp_over_view_product():
    assert normalize_product_url("https://shop.tiktok.com/br/pdp/1732417183133045688") == "https://shop.tiktok.com/br/pdp/1732417183133045688"
    assert normalize_product_url("1732417183133045688") == "https://www.tiktok.com/shop/pdp/1732417183133045688"
    with pytest.raises(ValueError, match="商品 ID"):
        normalize_product_url("https://shop.tiktok.com/br")


def test_estimate_uses_anyapi_per_request_prices():
    keyword = estimate_pull(_request(keywords=["camisa"], max_items=15))
    assert keyword["estimate_usd"] == float(SEARCH_COST)
    store = estimate_pull(_request(shops=["7495123456789"], max_items=25))
    assert store["estimate_usd"] == float(SHOP_PAGE_COST * 2)
    detail = estimate_pull(_request(products=["1732417183133045688"]))
    assert detail["estimate_usd"] == float(DETAIL_COST)
    both = estimate_pull(_request(keywords=["camisa"], max_items=10, with_details=True))
    assert both["estimate_usd"] == float(SEARCH_COST + DETAIL_COST * 10)
    assert any("详情补充" in line["label"] for line in both["lines"])


def test_keyword_search_posts_anyapi_and_keeps_brl(monkeypatch):
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, anyapi_key=""))
    poster = FakePoster([_live({"items": [
            {
                "productId": "1732417183133045601",
                "title": "Camisa Brasil",
                "price": 39.9,
                "currency": "BRL",
                "rating": 4.8,
                "reviewCount": 12,
                "soldCount": 100,
                "shopName": "Loja BR",
                "sellerId": "7495000000000000001",
                "image": "https://example.com/camisa.jpg",
            },
            {
                "productId": "1732417183133045602",
                "title": "Fone bluetooth",
                "price": 10,
                "currency": "BRL",
                "image": "https://example.com/fone.jpg",
            },
        ]}, cost=0.00095)])
    result = pull(_request(keywords=["camisa"], max_items=10, title_contains="camisa"), poster=poster)
    assert poster.calls[0]["path"] == "/v1/run/tiktok_shop.search"
    assert poster.calls[0]["body"] == {"query": "camisa", "country": "BR", "limit": 10}
    assert result["count"] == 1
    product = result["products"][0]
    assert product["title"] == "Camisa Brasil"
    assert product["price_brl"] == 39.9
    assert product["price_cny"] == 48.28
    assert product["image_url"] == "https://example.com/camisa.jpg"
    assert result["actual_cost_usd"] == float(SEARCH_COST)
    assert result["calls"][0]["actor"] == SEARCH_OP


def test_store_pages_until_the_limit_and_stops_on_budget():
    def page(cursor, ids):
        return _live({
                "shopName": "Loja",
                "hasMore": True,
                "nextCursor": "cursor-2" if cursor == "" else "",
                "products": [{
                    "productId": product_id,
                    "title": f"Item {product_id}",
                    "price": 10,
                    "currency": "BRL",
                    "soldCount": 3,
                    "image": "https://example.com/p.jpg",
                } for product_id in ids],
        }, cost=0.0012)

    poster = FakePoster([
        page("", ["1732417183133045701", "1732417183133045702"]),
        page("cursor-2", ["1732417183133045703"]),
    ])
    result = pull(_request(shops=["7495123456789"], max_items=3, max_charge_usd="0.003"), poster=poster)
    assert [call["body"]["cursor"] for call in poster.calls] == ["", "cursor-2"]
    assert poster.calls[0]["body"]["url"] == "https://www.tiktok.com/shop/store/shop/7495123456789"
    assert poster.calls[0]["body"]["region"] == "BR"
    assert result["count"] == 3
    assert result["products"][0]["seller_name"] == "Loja"
    assert result["actual_cost_usd"] == float(SHOP_PAGE_COST * 2)
    assert result["calls"][0]["actor"] == SHOP_OP

    poor = FakePoster([page("", ["1732417183133045701"])])
    stopped = pull(_request(shops=["7495123456789"], max_items=30, max_charge_usd="0.001"), poster=poor)
    assert poor.calls == []
    assert any("不够" in error for error in stopped["errors"])


def test_detail_checkbox_requests_product_endpoint():
    poster = FakePoster([
        _live({"items": [{
            "productId": "1732417183133045601",
            "title": "Capinha",
            "price": 19.9,
            "currency": "BRL",
            "image": "https://example.com/cover.jpg",
        }]}),
        _live({"product": {
            "productId": "1732417183133045601",
            "title": "Capinha MagSafe",
            "price": 19.9,
            "currency": None,
            "image": "https://example.com/cover.jpg",
            "images": ["https://example.com/2.jpg"],
            "description": "Capa rígida azul",
        }}, cost=0.00095),
    ])
    result = pull(_request(keywords=["capinha"], max_items=10, with_details=True), poster=poster)
    assert [call["path"] for call in poster.calls] == ["/v1/run/tiktok_shop.search", "/v1/run/tiktok_shop.product"]
    assert poster.calls[1]["body"]["url"] == "https://www.tiktok.com/shop/pdp/1732417183133045601"
    assert poster.calls[1]["body"]["region"] == "BR"
    product = result["products"][0]
    assert product["source_kind"] == "keyword"
    assert product["image_url"] == "https://example.com/2.jpg"
    assert product["images"][0] == "https://example.com/2.jpg"
    assert "https://example.com/cover.jpg" in product["images"]
    assert product["description"] == "Capa rígida azul"
    assert result["calls"][1]["actor"] == DETAIL_OP


def test_invalid_inputs_do_not_call_anyapi():
    poster = FakePoster([])
    result = pull(_request(
        shops=["https://shop.tiktok.com/br/pdp/1732417183133045688"],
        products=["不是商品"],
    ), poster=poster)
    assert poster.calls == []
    assert result["empty"] is True
    assert any("单个商品" in error for error in result["errors"])
    assert any("商品 ID" in error for error in result["errors"])


def test_anyapi_http_error_is_reported_without_the_key():
    poster = FakePoster([TikTokShopCallError("AnyAPI 密钥无效或未授权。请检查 .env 里的 ANYAPI_KEY，不要把密钥提交到仓库。")])
    result = pull(_request(keywords=["camisa"]), poster=poster)
    assert result["products"] == []
    assert "ANYAPI_KEY" in result["errors"][0]
    assert "secret-value" not in result["errors"][0]


def test_pull_requires_anyapi_key(monkeypatch):
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, anyapi_key="super-secret-key"))
    config = public_config()
    assert config["token_configured"] is True
    assert config["provider"] == "anyapi"
    assert "super-secret-key" not in json.dumps(config)
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, anyapi_key=""))
    with pytest.raises(TikTokShopConfigError, match="ANYAPI_KEY"):
        pull(_request(keywords=["camisa"]))


def test_live_rate_falls_back_to_the_configured_value(monkeypatch):
    def boom():
        raise RuntimeError("offline")

    monkeypatch.setattr("app.tiktok_shop_br._fetch_live_brl_cny", boom)
    fx = lookup_rate(live=True)
    assert fx["rate"] == settings.brl_cny_rate
    assert fx["source"] == "配置值 BRL_CNY_RATE"
    assert "实时汇率" in fx["live_error"]


def test_csv_and_latest_file_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, tiktok_shop_dir=tmp_path, anyapi_key=""))
    poster = FakePoster([_live({"items": [{
            "productId": "1732417183133045601",
            "title": "Camisa Brasil",
            "price": 39.9,
            "currency": None,
            "image": "https://example.com/camisa.jpg",
        }]}, cost=0.00095)])
    result = pull(_request(keywords=["camisa"]), poster=poster)
    save_latest(result)
    loaded = load_latest()
    assert loaded["products"][0]["price_cny"] == 48.28
    text = products_to_csv(loaded["products"]).decode("utf-8-sig")
    assert "价格人民币" in text
    assert "48.28" in text
    assert "Camisa Brasil" in text
    assert "https://example.com/camisa.jpg" in text


def test_detail_enrich_uses_search_url_and_parses_brl_gallery():
    images = [f"https://example.com/gallery-{index}.jpg" for index in range(7)]
    poster = FakePoster([
        _live({"items": [{
            "productId": "1732417183133045688",
            "title": "Capa fosca",
            "price": 10,
            "currency": "BRL",
            "image": "https://example.com/search-cover.jpg",
            "url": "https://www.tiktok.com/shop/pdp/1732417183133045688",
        }]}),
        _live({
            "productId": "1732417183133045688",
            "title": "Capa fosca iPhone",
            "price": "R$ 22,77",
            "originalPrice": "",
            "currency": "BRL",
            "rating": 4.7,
            "reviewCount": 33,
            "soldCount": 210,
            "sellerId": "7495123456789",
            "sellerName": "Loja da Capa",
            "sellerLocation": "São Paulo",
            "category": "Capas",
            "specifications": [{"name": "Cor", "value": "Azul"}],
            "url": "https://www.tiktok.com/shop/pdp/1732417183133045688",
            "images": images,
        }, cost=0.00095),
    ])
    result = pull(_request(keywords=["capa"], max_items=10, with_details=True), poster=poster)
    assert poster.calls[1]["body"]["url"] == "https://www.tiktok.com/shop/pdp/1732417183133045688"
    assert poster.calls[1]["body"]["region"] == "BR"
    product = result["products"][0]
    assert product["price_brl"] == 22.77
    assert product["price_cny"] == 27.55
    assert product["price_max_brl"] is None
    assert product["seller_name"] == "Loja da Capa"
    assert product["rating"] == 4.7
    assert product["sold_count"] == 210
    assert product["image_url"] == images[0]
    assert product["images"][:7] == images
    assert "https://example.com/search-cover.jpg" in product["images"]
    assert product["specifications"] == "Cor: Azul"
    assert product["description"] == ""


def test_docs_envelope_without_output_still_parses():
    poster = FakePoster([{
        "found": True,
        "data": {"items": [{
            "productId": "1732417183133045609",
            "title": "Capa iphone",
            "price": 12,
            "currency": "BRL",
            "image": "https://example.com/docs.jpg",
        }]},
        "items": 99,
    }])
    result = pull(_request(keywords=["capa iphone"], max_items=10), poster=poster)
    assert result["count"] == 1
    assert result["products"][0]["title"] == "Capa iphone"
    assert result["products"][0]["price_currency"] == "BRL"


def test_single_row_detail_merges_and_keeps_other_rows(tmp_path, monkeypatch):
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, tiktok_shop_dir=tmp_path, anyapi_key="test-key"))
    save_latest({
        "market": "BR",
        "brl_cny_rate": 1.21,
        "actual_cost_usd": 0.00095,
        "products": [
            {
                "product_id": "1732417183133045601",
                "title": "Capa",
                "price_brl": 10,
                "price_currency": "BRL",
                "fx_brl_cny": 1.21,
                "image_url": "https://example.com/cover.jpg",
                "images": ["https://example.com/cover.jpg"],
                "url": "https://www.tiktok.com/shop/pdp/1732417183133045601",
            },
            {
                "product_id": "1732417183133045602",
                "title": "Other",
                "image_url": "https://example.com/other.jpg",
                "images": ["https://example.com/other.jpg"],
            },
        ],
    })
    images = [f"https://example.com/g{index}.jpg" for index in range(4)]
    poster = FakePoster([_live({
        "productId": "1732417183133045601",
        "title": "Capa fosca",
        "price": "R$ 22,77",
        "originalPrice": "",
        "currency": "BRL",
        "sellerName": "Loja da Capa",
        "sellerId": "7495123456789",
        "rating": 4.6,
        "soldCount": 8,
        "images": images,
        "specifications": [],
    }, cost=0.00095)])
    result = enrich_saved_product({"product_id": "1732417183133045601"}, poster=poster)
    assert len(poster.calls) == 1
    assert poster.calls[0]["path"] == "/v1/run/tiktok_shop.product"
    assert poster.calls[0]["body"]["url"] == "https://www.tiktok.com/shop/pdp/1732417183133045601"
    assert result["cost_usd"] == 0.00095
    assert result["product"]["price_brl"] == 22.77
    assert result["product"]["seller_name"] == "Loja da Capa"
    assert result["product"]["images"][:4] == images
    assert result["product"]["detail_fetched"] is True
    saved = load_latest()
    assert [item["product_id"] for item in saved["products"]] == ["1732417183133045601", "1732417183133045602"]
    assert saved["products"][1]["title"] == "Other"
    assert saved["products"][0]["image_url"] == images[0]
    assert saved["actual_cost_usd"] == 0.0019


def test_anyapi_402_reports_insufficient_balance(monkeypatch):
    class Response:
        status_code = 402
        text = "payment required"

        def json(self):
            return {"message": "insufficient balance"}

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, anyapi_key="test-key"))
    monkeypatch.setattr("httpx.Client", Client)
    with pytest.raises(TikTokShopCallError, match="余额不足"):
        anyapi_post("/v1/run/tiktok_shop.product", {"url": "https://www.tiktok.com/shop/pdp/1", "region": "BR"}, 15)


def test_shop_page_describes_anyapi():
    root = Path(__file__).parents[1]
    index = (root / "app" / "static" / "index.html").read_text(encoding="utf-8")
    page = (root / "app" / "static" / "tiktok-shop.html").read_text(encoding="utf-8")
    script = (root / "app" / "static" / "tiktok-shop.js").read_text(encoding="utf-8")
    assert 'href="/tiktok-shop"' in index
    assert "巴西店品" in index
    assert "立即研究" in index
    assert "导出 CSV" in page
    assert "ANYAPI_KEY" in page
    assert "AnyAPI" in page
    assert "/api/tiktok-shop/pull" in script
    assert "/api/tiktok-shop/export.csv" in script
    assert "anyapi" in script
    assert "拉取详情" in script
    assert "/api/tiktok-shop/detail" in script
    assert 'type="checkbox" checked' not in page
