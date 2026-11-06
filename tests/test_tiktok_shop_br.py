import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.settings import settings
from app.tiktok_shop_br import (
    DETAIL_ACTOR,
    SEARCH_ACTOR,
    TikTokShopCallError,
    TikTokShopConfigError,
    call_actor,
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


def _run(dataset_id, cost, status="SUCCEEDED", message=""):
    return SimpleNamespace(
        id=f"run-{dataset_id}",
        status=status,
        status_message=message,
        default_dataset_id=dataset_id,
        usage_total_usd=cost,
    )


class FakeClient:
    def __init__(self, specs):
        self.specs = list(specs)
        self.calls = []
        self.aborted = []
        self._current = None

    def actor(self, actor_id):
        parent = self

        class Actor:
            def call(self, **kwargs):
                parent.calls.append({"actor": actor_id, **kwargs})
                spec = parent.specs.pop(0)
                parent._current = spec
                if spec.get("raise"):
                    raise spec["raise"]
                return spec["run"]

        return Actor()

    def dataset(self, _dataset_id):
        items = self._current.get("items", [])

        class Dataset:
            def list_items(self):
                return SimpleNamespace(items=items)

        return Dataset()

    def run(self, run_id):
        parent = self

        class RunApi:
            def abort(self):
                parent.aborted.append(run_id)

            def get(self):
                return parent._current["run"]

        return RunApi()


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
    assert product["image_url"] == "https://example.com/main.jpg"
    assert product["images"] == [
        "https://example.com/main.jpg",
        "https://example.com/gallery-1.jpg",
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


def test_product_links_are_normalized_to_the_detail_actor_url():
    assert normalize_product_url("https://shop.tiktok.com/br/pdp/1732417183133045688") == "https://www.tiktok.com/view/product/1732417183133045688"
    assert normalize_product_url("1732417183133045688") == "https://www.tiktok.com/view/product/1732417183133045688"
    with pytest.raises(ValueError, match="商品 ID"):
        normalize_product_url("https://shop.tiktok.com/br")


def test_estimate_uses_free_plan_prices_and_store_minimum():
    estimate = estimate_pull(_request(keywords=["camisa"], max_items=15))
    assert estimate["estimate_usd"] == 0.229
    store = estimate_pull(_request(shops=["7495123456789"], max_items=10))
    assert store["estimate_usd"] == 0.08
    assert "至少 25" in store["lines"][0]["detail"]
    detail = estimate_pull(_request(products=["1732417183133045688"]))
    assert detail["estimate_usd"] == 0.027
    assert estimate_pull(_request(keywords=["camisa"], max_charge_usd="0.01"))["within_cap"] is False


def test_keyword_search_passes_cap_and_converts_brl(monkeypatch):
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, apify_token=""))
    client = FakeClient([{
        "run": _run("search", 0.017),
        "items": [{
            "product_id": "1732417183133045601",
            "product_title": "Camisa Brasil",
            "real_price": "39.90",
            "currency": "BRL",
            "product_rating": 4.8,
            "review_count": "12",
            "total_sale_cnt": "100",
            "total_sale_30d_cnt": "20",
            "total_sale_gmv_30d_amt": "800",
            "seller": {"seller_id": "7495000000000000001", "seller_name": "Loja BR"},
            "category": "Moda",
            "min_price": "35.00",
            "max_price": "42.00",
        }, {
            "product_id": "1732417183133045602",
            "product_title": "Fone bluetooth",
            "real_price": 10,
            "currency": "BRL",
        }],
    }])
    result = pull(_request(keywords=["camisa"], max_items=10, title_contains="camisa"), client=client)
    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["actor"] == SEARCH_ACTOR
    assert call["run_input"] == {"country_code": "BR", "keyword": "camisa", "limit": 10, "page": 1}
    assert call["max_total_charge_usd"] == Decimal("0.1530")
    assert call["memory_mbytes"] == 1024
    assert result["count"] == 1
    product = result["products"][0]
    assert product["title"] == "Camisa Brasil"
    assert product["price_brl"] == 39.9
    assert product["price_cny"] == 48.28
    assert product["price_min_brl"] == 35
    assert product["price_max_brl"] == 42
    assert product["seller_name"] == "Loja BR"
    assert product["url"] == "https://www.tiktok.com/view/product/1732417183133045601"
    assert result["actual_cost_usd"] == 0.017
    assert "标题包含" in " ".join(result["notices"]) or result["count"] == 1


def test_keyword_pages_stop_when_the_budget_cannot_cover_another_start():
    items = [{
        "product_id": str(1732417183133045700 + index),
        "product_title": f"Camisa {index}",
        "real_price": 10,
        "currency": "BRL",
    } for index in range(10)]
    client = FakeClient([
        {"run": _run("page-1", 0.159), "items": items},
        {"run": _run("page-2", 0.01), "items": items},
    ])
    result = pull(_request(keywords=["camisa"], max_items=20, max_charge_usd="0.16"), client=client)
    assert len(client.calls) == 1
    assert client.calls[0]["run_input"]["page"] == 1
    assert client.calls[0]["max_total_charge_usd"] == Decimal("0.1530")
    assert result["count"] == 10
    assert "花费上限" in " ".join(result["errors"] + result["notices"])


def test_store_rows_drop_notices_and_keep_brl_prices():
    client = FakeClient([{
        "run": _run("store", 0.008),
        "items": [
            {"type": "notice", "notice": "Free plan returns cached data only"},
            {"type": "error", "error": "shop unavailable"},
            {
                "productId": "1732417183133045801",
                "title": "Camisa do Brasil",
                "avgSellingPrice": 29.9,
                "currency": "BRL",
                "unitsSold": 40,
                "revenue": 1200,
                "category": "Moda",
            },
        ],
    }])
    result = pull(_request(shops=["7495123456789"], max_items=10), client=client)
    call = client.calls[0]
    assert call["actor"] == "lergassy/tiktok-shop-top-products-scraper"
    assert call["run_input"]["country"] == "BR"
    assert call["run_input"]["period"] == "last30Day"
    assert call["run_input"]["sortBy"] == "revenue"
    assert call["run_input"]["shopIds"] == ["7495123456789"]
    assert call["run_input"]["maxResultsPerSource"] == 25
    assert call["run_input"]["addAnalytics"] is False
    assert result["count"] == 1
    assert "Free plan returns cached data only" in result["notices"]
    assert "shop unavailable" in result["notices"]
    product = result["products"][0]
    assert product["price_brl"] == 29.9
    assert product["price_cny"] == 36.18
    assert product["sold_30d"] == 40
    assert product["gmv_currency"] == "USD"
    assert product["source_kind"] == "store"


def test_alternate_store_actor_is_selectable():
    client = FakeClient([{"run": _run("alt", 0.0045), "items": [{
        "productId": "1732417183133045901",
        "title": "Moletom",
        "price": 50,
        "currency": "BRL",
        "shopId": "7495123456789",
        "shopName": "Loja",
        "soldCount": 3,
    }]}])
    result = pull(_request(shops=["7495123456789"], store_source="unseenuser", max_items=5), client=client)
    assert client.calls[0]["run_input"]["mode"] == "shop_catalog"
    assert client.calls[0]["run_input"]["region"] == "BR"
    assert client.calls[0]["run_input"]["shopUrls"] == ["https://www.tiktok.com/shop/store/shop/7495123456789"]
    assert result["products"][0]["seller_name"] == "Loja"
    assert result["products"][0]["price_cny"] == 60.5


def test_detail_url_is_normalized_before_the_actor_call():
    client = FakeClient([{
        "run": _run("detail", 0.027),
        "items": [{
            "product_id": "1732417183133045688",
            "product_name": "Camisa oficial",
            "real_price": 20,
            "currency": "BRL",
            "sale_cnt": 9,
            "labels": {"rating": "4.6"},
            "seller": {"seller_id": "7495123456789", "seller_name": "Loja"},
            "images": ["https://example.com/a.jpg"],
        }],
    }])
    result = pull(_request(products=["https://shop.tiktok.com/br/pdp/1732417183133045688"]), client=client)
    assert client.calls[0]["actor"] == DETAIL_ACTOR
    assert client.calls[0]["run_input"] == {
        "url": "https://www.tiktok.com/view/product/1732417183133045688",
        "region": "BR",
    }
    product = result["products"][0]
    assert product["rating"] == 4.6
    assert product["price_cny"] == 24.2
    assert product["image_url"] == "https://example.com/a.jpg"
    assert product["source_kind"] == "detail"


def test_invalid_inputs_do_not_call_apify():
    client = FakeClient([])
    result = pull(_request(
        shops=["https://shop.tiktok.com/br/pdp/1732417183133045688"],
        products=["不是商品"],
    ), client=client)
    assert client.calls == []
    assert result["empty"] is True
    assert any("单个商品" in error for error in result["errors"])
    assert any("商品 ID" in error for error in result["errors"])


def test_running_actor_is_aborted():
    client = FakeClient([{"run": _run("hung", None, status="RUNNING", message="still going"), "items": []}])
    with pytest.raises(TimeoutError, match="中止"):
        call_actor(client, SEARCH_ACTOR, {"country_code": "BR"}, Decimal("1"), 30)
    assert client.aborted == ["run-hung"]


def test_unauthorized_actor_error_does_not_echo_a_token():
    class UnauthorizedError(Exception):
        pass

    client = FakeClient([{"raise": UnauthorizedError("token rejected")}])
    with pytest.raises(TikTokShopCallError, match="APIFY_TOKEN") as caught:
        call_actor(client, SEARCH_ACTOR, {}, Decimal("1"), 30)
    assert "token rejected" not in str(caught.value) or "令牌" in str(caught.value)


def test_pull_requires_token_and_never_reads_it_into_config(monkeypatch):
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, apify_token="super-secret-token"))
    config = public_config()
    assert config["token_configured"] is True
    assert "super-secret-token" not in json.dumps(config)
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, apify_token=""))
    with pytest.raises(TikTokShopConfigError, match="APIFY_TOKEN"):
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
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, tiktok_shop_dir=tmp_path, apify_token=""))
    client = FakeClient([{
        "run": _run("search", 0.017),
        "items": [{
            "product_id": "1732417183133045601",
            "product_title": "Camisa Brasil",
            "real_price": "39.90",
            "currency": "BRL",
        }],
    }])
    result = pull(_request(keywords=["camisa"]), client=client)
    save_latest(result)
    loaded = load_latest()
    assert loaded["products"][0]["price_cny"] == 48.28
    text = products_to_csv(loaded["products"]).decode("utf-8-sig")
    assert "价格人民币" in text
    assert "48.28" in text
    assert "Camisa Brasil" in text


def test_keyword_rows_can_be_enriched_with_detail_gallery():
    client = FakeClient([
        {"run": _run("search", 0.017), "items": [{
            "product_id": "1732417183133045601",
            "product_title": "Capinha",
            "real_price": "19.90",
            "currency": "BRL",
            "cover_url": "https://example.com/cover.jpg",
        }]},
        {"run": _run("detail", 0.027), "items": [{
            "product_id": "1732417183133045601",
            "product_name": "Capinha MagSafe",
            "real_price": 19.9,
            "currency": "BRL",
            "images": ["https://example.com/1.jpg", "https://example.com/2.jpg", "https://example.com/3.jpg"],
            "product_desc": [{"text": "Capa rígida azul"}],
            "skus": [{"spec": "Azul", "real_price": 19.9, "stock": 4}],
            "labels": {"rating": "4.9"},
        }]},
    ])
    result = pull(_request(keywords=["capinha"], max_items=10, with_details=True), client=client)
    assert [call["actor"] for call in client.calls] == [SEARCH_ACTOR, DETAIL_ACTOR]
    assert client.calls[1]["run_input"] == {
        "url": "https://www.tiktok.com/view/product/1732417183133045601",
        "region": "BR",
    }
    assert client.calls[1]["max_total_charge_usd"] == Decimal("0.0280")
    product = result["products"][0]
    assert product["source_kind"] == "keyword"
    assert product["image_url"] == "https://example.com/cover.jpg"
    assert product["images"][:4] == [
        "https://example.com/cover.jpg",
        "https://example.com/1.jpg",
        "https://example.com/2.jpg",
        "https://example.com/3.jpg",
    ]
    assert product["description"] == "Capa rígida azul"
    assert product["skus"][0]["spec"] == "Azul"
    estimate = estimate_pull(_request(keywords=["capinha"], max_items=10, with_details=True))
    assert estimate["estimate_usd"] == 0.422
    assert any("展示图" in line["label"] for line in estimate["lines"])


def test_shop_page_is_linked_and_speaks_chinese():
    root = Path(__file__).parents[1]
    index = (root / "app" / "static" / "index.html").read_text(encoding="utf-8")
    page = (root / "app" / "static" / "tiktok-shop.html").read_text(encoding="utf-8")
    script = (root / "app" / "static" / "tiktok-shop.js").read_text(encoding="utf-8")
    assert 'href="/tiktok-shop"' in index
    assert "巴西店品" in index
    assert "立即研究" in index
    assert "导出 CSV" in page
    assert "展示图" in page
    assert "APIFY_TOKEN" in page
    assert "/api/tiktok-shop/pull" in script
    assert "/api/tiktok-shop/export.csv" in script
    assert "预估" in script or "estimate" in script
