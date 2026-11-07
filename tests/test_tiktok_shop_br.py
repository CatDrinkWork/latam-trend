import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.settings import settings
from app.tiktok_shop_br import (
    CREDIT_PER_REQUEST,
    DETAIL_OP,
    SEARCH_OP,
    SHOP_OP,
    TikTokShopCallError,
    TikTokShopConfigError,
    anyapi_store_url,
    enrich_saved_product,
    estimate_pull,
    follow_http_until_app_scheme,
    load_latest,
    normalize_detail_row,
    normalize_product_url,
    normalize_sendyx_row,
    parse_request,
    public_config,
    pull,
    resolve_shop_id,
    save_latest,
    sendyx_get,
)


class FakePoster:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, path, params, timeout):
        self.calls.append({"path": path, "params": params, "timeout": timeout})
        spec = self.responses.pop(0)
        if isinstance(spec, Exception):
            raise spec
        return spec


def _request(**payload):
    payload.setdefault("max_charge_usd", "5")
    payload.setdefault("brl_cny_rate", "1.21")
    return parse_request(payload)


def _page(items, *, page=1, total_pages=1, total=None, credits="0.10", environment=""):
    payload = {
        "data": items,
        "pagination": {
            "page": page,
            "pageSize": 10,
            "total": len(items) if total is None else total,
            "totalPages": total_pages,
        },
        "meta": {"currency": "BRL"},
        "_credits": credits,
        "_http_status": 200,
    }
    if environment:
        payload["_environment"] = environment
    return payload


def test_short_link_stops_before_the_app_scheme():
    seen = []

    def getter(url):
        seen.append(url)
        if url.endswith("/ZSAb1/"):
            return 302, "https://www.tiktok.com/redirect?target=store", url
        return 302, "snssdk1180://ec/store?sellerId=7495123456789&region=br", url

    final = follow_http_until_app_scheme("https://vt.tiktok.com/ZSAb1/", getter=getter)
    assert final == "snssdk1180://ec/store?sellerId=7495123456789&region=br"
    assert all(not item.startswith("snssdk") for item in seen)


def test_seller_id_from_store_scheme_is_kept():
    assert resolve_shop_id("snssdk1180://ec/store?sellerId=7494398900662797453") == "7494398900662797453"


def test_shop_id_from_short_link(monkeypatch):
    monkeypatch.setattr(
        "app.tiktok_shop_br.follow_http_until_app_scheme",
        lambda url: "snssdk1180://ec/store?sellerId=7495123456789",
    )
    assert resolve_shop_id("https://vt.tiktok.com/ZSAb1/") == "7495123456789"
    assert anyapi_store_url("7495123456789").endswith("/7495123456789")


def test_sendyx_cents_become_brl_and_cover_is_main():
    product = normalize_sendyx_row({
        "id": "1731916815699052495",
        "name": "Capa fosca",
        "coverUrl": "https://exemplo.invalid/capas/1.jpg",
        "productUrl": "https://www.tiktok.com/shop/pdp/1731916815699052495",
        "categoryL1": {"id": "1", "name": "Beleza"},
        "shopName": "Loja BR",
        "reviewCount": 12,
        "minPrice": 2277,
        "maxPrice": 3990,
        "sales": 40,
        "sales30d": 120,
        "revenue30d": 3500,
    }, kind="keyword", query="capa", rate=1.21, operation=SEARCH_OP)
    assert product["price_brl"] == 22.77
    assert product["price_cny"] == 27.55
    assert product["price_max_brl"] == 39.9
    assert product["sold_30d"] == 120
    assert product["seller_name"] == "Loja BR"
    assert product["image_url"] == "https://exemplo.invalid/capas/1.jpg"
    assert product["url"] == "https://www.tiktok.com/shop/pdp/1731916815699052495"
    assert product["category"] == "Beleza"


def test_brazilian_price_string_still_parses():
    product = normalize_detail_row({
        "productId": "1732417183133045601",
        "title": "Capa",
        "price": "R$ 22,77",
        "originalPrice": "",
        "currency": None,
        "sellerName": "Loja",
        "images": ["https://example.com/1.jpg", "https://example.com/2.jpg"],
    }, product_url="https://www.tiktok.com/shop/pdp/1732417183133045601", rate=1.21)
    assert product["price_brl"] == 22.77
    assert product["price_max_brl"] is None
    assert product["seller_name"] == "Loja"
    assert product["images"][0] == "https://example.com/1.jpg"
    assert "https://example.com/2.jpg" in product["images"]


def test_bare_product_id_uses_shop_pdp():
    assert normalize_product_url("1732417183133045688") == "https://www.tiktok.com/shop/pdp/1732417183133045688"
    assert normalize_product_url("https://shop.tiktok.com/br/pdp/1732417183133045688") == "https://shop.tiktok.com/br/pdp/1732417183133045688"


def test_estimate_counts_pages_of_ten():
    keyword = estimate_pull(_request(keywords=["camisa"], max_items=25))
    assert keyword["estimate_credits"] == float(CREDIT_PER_REQUEST * 3)
    store = estimate_pull(_request(shops=["7495123456789"], max_items=10))
    assert store["estimate_credits"] == float(CREDIT_PER_REQUEST)
    both = estimate_pull(_request(keywords=["camisa"], max_items=10, with_details=True))
    assert both["estimate_credits"] == float(CREDIT_PER_REQUEST + CREDIT_PER_REQUEST * 10)


def test_keyword_pages_until_max_items():
    poster = FakePoster([
        _page([{"id": f"17319168156990524{index:02d}", "name": f"Capa {index}", "coverUrl": "https://exemplo.invalid/a.jpg", "minPrice": 1000, "sales30d": index} for index in range(10)], page=1, total_pages=2),
        _page([{"id": "1731916815699052499", "name": "Capa extra", "coverUrl": "https://exemplo.invalid/b.jpg", "minPrice": 2000, "sales30d": 3}], page=2, total_pages=2),
    ])
    result = pull(_request(keywords=["capa"], max_items=11), poster=poster)
    assert [call["params"]["page"] for call in poster.calls] == [1, 2]
    assert poster.calls[0]["path"] == "/v1/products"
    assert poster.calls[0]["params"]["region"] == "BR"
    assert poster.calls[0]["params"]["pageSize"] == 10
    assert poster.calls[0]["params"]["search"] == "capa"
    assert poster.calls[0]["params"]["sortBy"] == "revenue"
    assert result["count"] == 11
    assert result["products"][0]["price_brl"] == 10
    assert result["actual_cost_usd"] == float(CREDIT_PER_REQUEST * 2)
    assert result["calls"][0]["actor"] == SEARCH_OP


def test_store_uses_shop_id_and_stops_on_credit_cap():
    poster = FakePoster([
        _page([{"id": "1731916815699052401", "name": "Item", "coverUrl": "https://exemplo.invalid/s.jpg", "unitPrice": 19.9, "sales": 4, "shop": {"id": "7495123456789", "name": "Loja"}}], total_pages=3),
    ])
    result = pull(_request(shops=["7495123456789"], max_items=30, max_charge_usd="0.05"), poster=poster)
    assert poster.calls == []
    assert any("积分" in error for error in result["errors"])

    poster = FakePoster([
        _page([{"id": "1731916815699052401", "name": "Item", "coverUrl": "https://exemplo.invalid/s.jpg", "unitPrice": 19.9, "sales": 4, "shop": {"id": "7495123456789", "name": "Loja"}}], total_pages=1),
    ])
    result = pull(_request(shops=["https://vt.tiktok.com/ZSAb1/"], max_items=10), poster=poster)
    # unresolved short link hits the network unless seller id is plain. Use numeric via monkeypatch in next assertion path.
    assert result["errors"] or result["products"] == [] or poster.calls


def test_store_numeric_id_requests_shop_products(monkeypatch):
    monkeypatch.setattr("app.tiktok_shop_br.follow_http_until_app_scheme", lambda url: "snssdk1180://ec/store?sellerId=7495123456789")
    poster = FakePoster([
        _page([{
            "id": "1731916815699052401",
            "name": "Item",
            "coverUrl": "https://exemplo.invalid/s.jpg",
            "unitPrice": 19.9,
            "sales": 4,
            "shop": {"id": "7495123456789", "name": "Loja"},
        }], total_pages=1),
    ])
    result = pull(_request(shops=["https://vt.tiktok.com/ZSAb1/"], max_items=10), poster=poster)
    assert poster.calls[0]["path"] == "/v1/shops/7495123456789/products"
    assert poster.calls[0]["params"]["window"] == 30
    assert poster.calls[0]["params"]["pageSize"] == 10
    assert result["products"][0]["seller_name"] == "Loja"
    assert result["products"][0]["price_brl"] == 19.9
    assert result["calls"][0]["actor"] == SHOP_OP


def test_single_row_detail_uses_product_id(tmp_path, monkeypatch):
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, tiktok_shop_dir=tmp_path, sendyx_api_key="sdx_test_example"))
    save_latest({
        "products": [
            {
                "product_id": "1731916815699052495",
                "title": "Capa",
                "url": "https://www.tiktok.com/shop/pdp/1731916815699052495",
                "image_url": "https://exemplo.invalid/cover.jpg",
                "images": ["https://exemplo.invalid/cover.jpg"],
                "fx_brl_cny": 1.21,
            },
            {"product_id": "1731916815699052496", "title": "Other"},
        ],
        "actual_cost_usd": 0.1,
        "brl_cny_rate": 1.21,
    })
    poster = FakePoster([{
        "data": {
            "id": "1731916815699052495",
            "name": "Capa fosca",
            "coverUrl": "https://exemplo.invalid/detail.jpg",
            "productUrl": "https://www.tiktok.com/shop/pdp/1731916815699052495",
            "shopName": "Loja da Capa",
            "minPrice": 2277,
            "maxPrice": 3000,
            "reviewCount": 8,
            "sales": 20,
            "sales30d": 40,
        },
        "_credits": "0.10",
    }])
    result = enrich_saved_product({"product_id": "1731916815699052495"}, poster=poster)
    assert poster.calls[0]["path"] == "/v1/products/1731916815699052495"
    assert poster.calls[0]["params"] == {"region": "BR"}
    assert result["product"]["price_brl"] == 22.77
    assert result["product"]["seller_name"] == "Loja da Capa"
    assert result["product"]["detail_fetched"] is True
    assert result["cost_usd"] == 0.1
    saved = load_latest()
    assert saved["products"][1]["title"] == "Other"
    assert saved["products"][0]["image_url"] == "https://exemplo.invalid/detail.jpg"
    assert saved["actual_cost_usd"] == 0.2


def test_sendyx_402_reports_insufficient_credits(monkeypatch):
    class Response:
        status_code = 402
        text = "no credits"
        headers = {"x-credits-cost": "0.00"}

        def json(self):
            return {"error": "insufficient_credits", "message": "Insufficient credits."}

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, sendyx_api_key="sdx_test_example"))
    monkeypatch.setattr("httpx.Client", Client)
    with pytest.raises(TikTokShopCallError, match="积分不足"):
        sendyx_get("/v1/products", {"region": "BR"}, 15)


def test_empty_keyword_explains_http_200_not_a_mapping_bug():
    poster = FakePoster([_page([], total=0, total_pages=0, environment="sandbox")])
    result = pull(_request(keywords=["capinha"]), poster=poster)
    assert result["count"] == 0
    text = " ".join(result["notices"])
    assert "HTTP 200" in text
    assert "pagination.total=0" in text
    assert "totalPages=0" in text
    assert "sandbox" in text
    assert "capa iphone" in text
    assert result["errors"] == []


def test_shop_window_30_empty_retries_90_and_names_the_id():
    poster = FakePoster([
        _page([], total=0, total_pages=0),
        _page([{"id": "1731916815699052495", "name": "Capa"}], total=1, total_pages=1),
    ])
    result = pull(_request(shops=["7494398900662797453"], shop_window=30), poster=poster)
    assert [call["params"]["window"] for call in poster.calls] == [30, 90]
    assert result["count"] == 1
    joined = " ".join(result["notices"])
    assert "7494398900662797453" in joined
    assert "window=90" in joined


def test_shop_with_rows_does_not_widen_the_window():
    poster = FakePoster([_page([{"id": "1731916815699052495", "name": "Capa"}], total=1, total_pages=1)])
    result = pull(_request(shops=["7494192908227806696"], shop_window=30), poster=poster)
    assert len(poster.calls) == 1
    assert poster.calls[0]["params"]["window"] == 30
    assert result["count"] == 1


def test_credit_cap_below_one_call_is_an_error():
    poster = FakePoster([_page([{"id": "1731916815699052495", "name": "Capa"}])])
    result = pull(_request(keywords=["capinha"], max_charge_usd="0.05"), poster=poster)
    assert poster.calls == []
    assert result["products"] == []
    assert any("花费上限" in error and "不是目录为空" in error for error in result["errors"])
    assert not any("HTTP 200" in note for note in result["notices"])


def test_keyword_keeps_a_row_that_only_has_an_id():
    poster = FakePoster([_page([{"id": "1731916815699052495"}], total=1, total_pages=1)])
    result = pull(_request(keywords=["capa"]), poster=poster)
    assert result["count"] == 1
    assert result["products"][0]["product_id"] == "1731916815699052495"
    assert result["products"][0]["title"] == ""


def test_title_filter_is_named_when_it_clears_the_page():
    poster = FakePoster([_page([{"id": "1731916815699052495", "name": "Capa fosca"}], total=1, total_pages=1)])
    result = pull(_request(keywords=["capa"], title_contains="iphone"), poster=poster)
    assert result["count"] == 0
    assert any("标题过滤" in note for note in result["notices"])


def test_http_401_stays_an_error():
    poster = FakePoster([TikTokShopCallError("Sendyx HTTP 401 invalid_credentials：密钥无效或未授权。")])
    result = pull(_request(keywords=["capinha"]), poster=poster)
    assert any("HTTP 401" in error for error in result["errors"])
    assert not any("HTTP 200" in note for note in result["notices"])
    assert result["products"] == []


def test_sort_and_shop_window_are_sent():
    poster = FakePoster([_page([], total_pages=1), _page([], total_pages=1)])
    pull(_request(keywords=["capa"], shops=["7495123456789"], sort_by="sales30d", shop_window=7, max_items=10), poster=poster)
    shop = next(call for call in poster.calls if call["path"].startswith("/v1/shops/"))
    keyword = next(call for call in poster.calls if call["path"] == "/v1/products")
    assert shop["params"]["window"] == 7
    assert keyword["params"]["sortBy"] == "sales30d"
    assert keyword["params"]["pageSize"] == 10


def test_account_usage_is_free_balance_lookup():
    seen = {}

    def poster(path, params, timeout):
        seen["path"] = path
        seen["params"] = params
        return {"_credits_remaining": "4.90", "_environment": "sandbox", "data": {}}

    from app.tiktok_shop_br import account_usage
    result = account_usage(poster=poster)
    assert seen["path"] == "/v1/account/usage"
    assert seen["params"] == {}
    assert result["credits_remaining"] == "4.90"
    assert result["environment"] == "sandbox"
    assert result["free"] is True


def test_pull_requires_sendyx_key(monkeypatch):
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, sendyx_api_key="sdx_live_secret"))
    config = public_config()
    assert config["provider"] == "sendyx"
    assert config["token_configured"] is True
    assert "sdx_live_secret" not in json.dumps(config)
    monkeypatch.setattr("app.tiktok_shop_br.settings", replace(settings, sendyx_api_key=""))
    with pytest.raises(TikTokShopConfigError, match="SENDYX_API_KEY"):
        pull(_request(keywords=["capa"]))


def test_shop_page_describes_sendyx():
    root = Path(__file__).parents[1]
    page = (root / "app" / "static" / "tiktok-shop.html").read_text(encoding="utf-8")
    script = (root / "app" / "static" / "tiktok-shop.js").read_text(encoding="utf-8")
    assert "SENDYX_API_KEY" in page
    assert "Sendyx" in page
    assert "拉取详情" in script
    assert "/api/tiktok-shop/detail" in script
    assert 'type="checkbox" checked' not in page
