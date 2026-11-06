import csv
import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
import ssl

try:
    import feedparser
except ImportError:
    feedparser = None

try:
    import httpx
except ImportError:
    import urllib.request

    class _Response:
        def __init__(self, response):
            self.content = response.read()
            self._status = response.status
            self.url = response.geturl()

        def raise_for_status(self):
            if self._status >= 400:
                raise RuntimeError(f"HTTP {self._status}")

        def json(self):
            return json.loads(self.content.decode("utf-8"))

    class _Httpx:
        @staticmethod
        def get(url, timeout=20, follow_redirects=True, headers=None, **_ignored):
            request_headers = {"User-Agent": "LatamTrendAssistant/0.3 public-research"}
            request_headers.update(headers or {})
            request = urllib.request.Request(url, headers=request_headers)
            if settings.use_system_proxy and not settings.outbound_proxy:
                context = ssl._create_unverified_context() if settings.allow_insecure_proxy_tls else ssl.create_default_context()
                response = urllib.request.urlopen(request, timeout=timeout, context=context)
            else:
                proxy_map = {}
                if settings.outbound_proxy:
                    proxy_map = {"http": settings.outbound_proxy, "https": settings.outbound_proxy}
                context = ssl._create_unverified_context() if settings.allow_insecure_proxy_tls and settings.outbound_proxy else ssl.create_default_context()
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler(proxy_map),
                    urllib.request.HTTPSHandler(context=context),
                )
                response = opener.open(request, timeout=timeout)
            return _Response(response)

    httpx = _Httpx()

from .models import SourceStatus, TrendItem
from .settings import settings


class SourceCollection:
    def __init__(self, items: list[TrendItem], degraded: list[str], statuses: list[SourceStatus], manual_imports: list[dict[str, Any]]):
        self.items = items
        self.degraded = degraded
        self.statuses = statuses
        self.manual_imports = manual_imports


def _stable_id(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:16]


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


MARKET_DEFAULTS = {
    "MX": {"language": "es-MX", "youtube_language": "es", "timezone": "America/Mexico_City"},
    "BR": {"language": "pt-BR", "youtube_language": "pt", "timezone": "America/Sao_Paulo"},
}


def normalize_market(market: str | None) -> str:
    value = str(market or "MX").upper()
    return value if value in MARKET_DEFAULTS else "MX"


def load_source_config(market: str = "MX") -> dict[str, list[dict[str, Any]]]:
    market = normalize_market(market)
    market_path = settings.source_config.with_name(f"sources-{market.lower()}.json")
    path = market_path if market_path.exists() else settings.source_config
    config = json.loads(path.read_text(encoding="utf-8"))
    runtime_path = settings.public_pages_dir / f"public-pages-{market.lower()}.json"
    if runtime_path.exists():
        payload = json.loads(runtime_path.read_text(encoding="utf-8"))
        config["public_pages"] = payload if isinstance(payload, list) else payload.get("sources", [])
    marketplace_path = settings.marketplace_pages_dir / f"marketplace-public-{market.lower()}.json"
    if marketplace_path.exists():
        payload = json.loads(marketplace_path.read_text(encoding="utf-8"))
        public_sources = payload if isinstance(payload, list) else payload.get("sources", [])
        config["commerce"] = [source for source in config.get("commerce", []) if source.get("mode") != "public_observed"] + public_sources
    return config


def public_page_config(market: str = "MX") -> list[dict[str, Any]]:
    config = load_source_config(market)
    return config.get("public_pages", [])


def save_public_page_config(entries: Any, market: str = "MX") -> list[dict[str, Any]]:
    market = normalize_market(market)
    if not isinstance(entries, list):
        raise ValueError("sources 必须是数组")
    cleaned: list[dict[str, Any]] = []
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"第 {index} 个公开页面配置不是对象")
        url = _clean_text(entry.get("url", ""))
        if not url:
            continue
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError(f"第 {index} 个 URL 必须是完整的 http 或 https 地址")
        if parts.username or parts.password:
            raise ValueError(f"第 {index} 个 URL 不允许包含用户名或密码")
        cleaned.append({
            "id": _clean_text(entry.get("id", "")) or _stable_id(f"public-page|{market}|{url}"),
            "name": _clean_text(entry.get("name", "")) or parts.netloc,
            "url": url,
            "category": _clean_text(entry.get("category", "综合趋势")) or "综合趋势",
            "market": market,
            "language": MARKET_DEFAULTS[market]["language"],
            "weight": float(entry.get("weight", 0.65) or 0.65),
            "metric_window": _clean_text(entry.get("metric_window", "页面当前可见值")) or "页面当前可见值",
            "enabled": bool(entry.get("enabled", True)),
            "source_type": "public_page",
        })
    path = settings.public_pages_dir / f"public-pages-{market.lower()}.json"
    path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
    return cleaned


def public_marketplace_config(market: str = "MX", include_hidden: bool = False) -> list[dict[str, Any]]:
    """公开商品来源列表。采集时只取未停用的；配置面板要带出已停用的，否则下次保存会把它们整条抹掉。"""
    sources = [source for source in load_source_config(market).get("commerce", []) if source.get("mode") == "public_observed"]
    if include_hidden:
        return sources
    return [source for source in sources if not source.get("hidden")]


def save_public_marketplace_config(entries: Any, market: str = "MX") -> list[dict[str, Any]]:
    market = normalize_market(market)
    if not isinstance(entries, list):
        raise ValueError("marketplace_sources 必须是数组")
    cleaned: list[dict[str, Any]] = []
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"第 {index} 个公开商品页面配置不是对象")
        platform = _clean_text(entry.get("platform", "")) or "marketplace"
        url = _clean_text(entry.get("url", ""))
        if not url:
            continue
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError(f"第 {index} 个商品页面 URL 必须是完整的 http 或 https 地址")
        if parts.username or parts.password:
            raise ValueError(f"第 {index} 个商品页面 URL 不允许包含用户名或密码")
        row = {
            "id": _clean_text(entry.get("id", "")) or _stable_id(f"marketplace-public|{market}|{platform}|{url}"),
            "name": _clean_text(entry.get("name", "")) or f"{platform} 公开商品页面",
            "url": url,
            "query": _clean_text(entry.get("query", "")),
            "platform": platform,
            "mode": "public_observed",
            "source_type": "marketplace_public",
            "category": _clean_text(entry.get("category", "综合趋势")) or "综合趋势",
            "market": market,
            "language": MARKET_DEFAULTS[market]["language"],
            "weight": float(entry.get("weight", 0.55) or 0.55),
            "enabled": bool(entry.get("enabled", True)),
        }
        # “停用”只在这个开关被勾上时才写键，避免把每条源都刷成一堆 false 字段。
        if entry.get("hidden"):
            row["hidden"] = True
        cleaned.append(row)
    path = settings.marketplace_pages_dir / f"marketplace-public-{market.lower()}.json"
    path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
    return cleaned


def _entry_date(entry: Any) -> str:
    return _clean_text(entry.get("published", "") or entry.get("updated", ""))


def _entry_image_url(entry: Any) -> str:
    for key in ("media_thumbnail", "media_content", "enclosures"):
        values = entry.get(key, []) if hasattr(entry, "get") else []
        if isinstance(values, dict):
            values = [values]
        if not isinstance(values, list):
            continue
        for value in values:
            if isinstance(value, dict):
                candidate = value.get("url") or value.get("href")
                if candidate:
                    return _clean_text(candidate)
    return _clean_text(entry.get("image", "") if hasattr(entry, "get") else "")


def _normalize_http_url(url: str) -> str:
    parts = urlsplit(url)
    if not parts.query:
        return url
    query = urlencode(parse_qsl(parts.query, keep_blank_values=True), doseq=True)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def _marketplace_request_url(source: dict[str, Any]) -> str:
    """把已知平台入口页和查询词转换为公开搜索页。"""
    url = _normalize_http_url(_clean_text(source.get("url", "")))
    query = _clean_text(source.get("query", ""))
    if not query:
        return url
    platform = _clean_text(source.get("platform", "")).lower()
    parts = urlsplit(url)
    if parts.path.rstrip("/") or parts.query:
        return url
    if platform == "mercado_livre" and any(
        domain in parts.netloc for domain in ("mercadolivre.com.br", "mercadolibre.com.mx")
    ):
        return urlunsplit((parts.scheme, parts.netloc, f"/{quote(query)}", "", ""))
    if platform == "amazon" and parts.netloc in {"www.amazon.com.br", "www.amazon.com.mx"}:
        return urlunsplit((parts.scheme, parts.netloc, "/s", urlencode({"k": query}), ""))
    return url


def _http_get(url: str, **kwargs):
    """统一控制外网请求是否继承系统代理，避免错误代理污染采集结果。"""
    if hasattr(httpx, "Client"):
        kwargs["trust_env"] = settings.use_system_proxy
        if settings.outbound_proxy:
            kwargs["proxy"] = settings.outbound_proxy
    return httpx.get(url, **kwargs)


def fetch_feed(source: dict[str, Any]) -> list[TrendItem]:
    response = _http_get(_normalize_http_url(source["url"]), timeout=settings.request_timeout_seconds, follow_redirects=True)
    response.raise_for_status()
    if feedparser is not None:
        entries = feedparser.parse(response.content).entries[:30]
    else:
        import xml.etree.ElementTree as ET

        root = ET.fromstring(response.content)
        entries = []
        for node in root.findall(".//item"):
            entries.append({
                "title": node.findtext("title", ""),
                "summary": node.findtext("description", ""),
                "link": node.findtext("link", ""),
                "published": node.findtext("pubDate", ""),
            })
    items: list[TrendItem] = []
    for entry in entries:
        title = _clean_text(entry.get("title", ""))
        if not title:
            continue
        summary = _clean_text(entry.get("summary", ""))
        # Google Trends RSS 的 item.link 指回 feed 自身（打开会显示 XML），
        # 真实文章链接在命名空间字段 ht_news_item_url 里，优先使用它。
        url = _clean_text(entry.get("link", "")) or source["url"]
        news_url = _clean_text(entry.get("ht_news_item_url", "") or entry.get("news_item_url", ""))
        if news_url:
            url = news_url
        if not summary:
            snippet = _clean_text(entry.get("ht_news_item_snippet", "") or entry.get("news_item_snippet", ""))
            news_title = _clean_text(entry.get("ht_news_item_title", "") or entry.get("news_item_title", ""))
            news_source = _clean_text(entry.get("ht_news_item_source", "") or entry.get("news_item_source", ""))
            summary = snippet or (f"{news_title}（来源：{news_source}）" if news_title else "")
        image_url = _entry_image_url(entry) or _clean_text(
            entry.get("ht_news_item_picture", "") or entry.get("ht_picture", "")
        )
        items.append(TrendItem(
            id=_stable_id(f"{source['id']}|{url}|{title}"),
            title=title,
            summary=summary[:600],
            url=url,
            source_name=source["name"],
            source_type=source.get("source_type", "rss"),
            category=source["category"],
            market=source.get("market", "MX"),
            language=source.get("language", "es-MX"),
            published_at=_entry_date(entry),
            image_url=image_url,
            raw_score=float(source.get("weight", 0.5)),
        ))
    return items


def fetch_youtube(source: dict[str, Any]) -> list[TrendItem]:
    if not settings.youtube_api_key:
        return []
    lookback = datetime.now(timezone.utc) - timedelta(hours=settings.youtube_lookback_hours)
    params = {
        "part": "snippet",
        "q": source.get("query", "Mexico tendencias"),
        "regionCode": source.get("region_code", "MX"),
        "relevanceLanguage": source.get("youtube_language", source.get("language", "es").split("-")[0]),
        "type": "video",
        "maxResults": str(min(int(source.get("max_results", 25)), 50)),
        "publishedAfter": lookback.isoformat().replace("+00:00", "Z"),
        "key": settings.youtube_api_key,
    }
    response = _http_get("https://www.googleapis.com/youtube/v3/search?" + urlencode(params), timeout=settings.request_timeout_seconds)
    response.raise_for_status()
    items: list[TrendItem] = []
    for entry in response.json().get("items", []):
        snippet = entry.get("snippet", {})
        video_id = entry.get("id", {}).get("videoId", "")
        title = _clean_text(snippet.get("title", ""))
        if not title or not video_id:
            continue
        items.append(TrendItem(
            id=_stable_id(f"youtube|{video_id}"),
            title=title,
            summary=_clean_text(snippet.get("description", ""))[:600],
            url=f"https://www.youtube.com/watch?v={video_id}",
            source_name=snippet.get("channelTitle", "YouTube"),
            source_type="youtube",
            category=source.get("category", "综合趋势"),
            market=source.get("market", "MX"),
            language=source.get("language", "es-MX"),
            published_at=snippet.get("publishedAt", ""),
            image_url=f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            raw_score=float(source.get("weight", 0.75)),
        ))
    return items



class _PublicPageParser(HTMLParser):
    """提取公开页面中的元数据、可见文本和JSON-LD，不执行脚本。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.jsonld_parts: list[str] = []
        self._in_title = False
        self._in_jsonld = False
        self._in_visible_text = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value or "" for key, value in attrs}
        tag = tag.lower()
        if tag == "meta":
            key = values.get("property") or values.get("name") or values.get("itemprop")
            content = values.get("content", "")
            if key and content:
                self.meta[key.lower()] = unescape(content.strip())
        elif tag == "title":
            self._in_title = True
        elif tag == "script" and values.get("type", "").lower() == "application/ld+json":
            self._in_jsonld = True
        elif tag in {"body", "article", "main", "h1", "h2", "h3", "p", "time"}:
            self._in_visible_text = True

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        elif tag == "script":
            self._in_jsonld = False
        elif tag in {"body", "article", "main", "h1", "h2", "h3", "p", "time"}:
            self._in_visible_text = False

    def handle_data(self, data: str) -> None:
        value = _clean_text(data)
        if not value:
            return
        if self._in_title:
            self.title_parts.append(value)
        if self._in_jsonld:
            self.jsonld_parts.append(data)
        if self._in_visible_text:
            self.text_parts.append(value)


def _parse_compact_number(value: str) -> int | None:
    text = _clean_text(value).lower().replace(" ", "")
    if not text:
        return None
    multiplier = 1
    if text[-1:] in {"k", "m", "b"}:
        multiplier = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}[text[-1]]
        text = text[:-1]
    elif text.endswith("mil"):
        multiplier = 1_000
        text = text[:-3]
    elif text.endswith("mi"):
        multiplier = 1_000_000
        text = text[:-2]
    text = re.sub(r"[^0-9.,]", "", text)
    if not text:
        return None
    if multiplier != 1:
        text = text.replace(",", ".")
        try:
            return round(float(text) * multiplier)
        except ValueError:
            return None
    # 无单位时，巴西/葡萄牙语页面常用点号分组千位；保留纯数字更稳妥。
    digits = re.sub(r"\D", "", text)
    return int(digits) if digits else None


def _find_metric(raw: str, labels: list[str]) -> int | None:
    label_pattern = "|".join(re.escape(label) for label in labels)
    pattern = rf"(?:{label_pattern})\s*[\"'=:： ]{{1,4}}\s*[\"']?([0-9][0-9., ]*(?:k|m|b|mil|mi)?)"
    match = re.search(pattern, raw, flags=re.IGNORECASE)
    return _parse_compact_number(match.group(1)) if match else None


def _parse_decimal(value: Any) -> float | None:
    text = _clean_text(value)
    if not text:
        return None
    text = re.sub(r"[^0-9,.-]", "", text)
    if not text:
        return None
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _find_decimal(raw: str, labels: list[str]) -> float | None:
    label_pattern = "|".join(re.escape(label) for label in labels)
    pattern = rf"(?:{label_pattern})\s*[\"'=:： ]{{1,4}}\s*[\"']?([0-9][0-9.,]*)"
    match = re.search(pattern, raw, flags=re.IGNORECASE)
    return _parse_decimal(match.group(1)) if match else None


def _jsonld_text(parts: list[str]) -> dict[str, Any]:
    for raw in parts:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            return payload
        if isinstance(payload, list):
            for entry in payload:
                if isinstance(entry, dict):
                    return entry
    return {}


def _jsonld_image(payload: dict[str, Any]) -> str:
    image = payload.get("image", "") if isinstance(payload, dict) else ""
    if isinstance(image, str):
        return _clean_text(image)
    if isinstance(image, dict):
        return _clean_text(image.get("url", "") or image.get("contentUrl", ""))
    if isinstance(image, list):
        for value in image:
            if isinstance(value, str) and value.strip():
                return _clean_text(value)
            if isinstance(value, dict):
                candidate = value.get("url", "") or value.get("contentUrl", "")
                if candidate:
                    return _clean_text(candidate)
    return ""


def _page_image_url(parser: _PublicPageParser, jsonld: dict[str, Any]) -> str:
    return _clean_text(
        parser.meta.get("og:image")
        or parser.meta.get("twitter:image")
        or parser.meta.get("twitter:image:src")
        or parser.meta.get("image")
        or _jsonld_image(jsonld)
    )


def _public_page_keywords(parser: _PublicPageParser, title: str, summary: str) -> list[str]:
    values = re.findall(r"#[\wáéíóúñüãõç-]+", " ".join(parser.text_parts) + " " + parser.meta.get("keywords", ""), flags=re.IGNORECASE)
    values.extend(word.strip() for word in parser.meta.get("keywords", "").split(","))
    values.extend(re.findall(r"[a-záéíóúñüãõç][a-záéíóúñüãõç-]{4,}", f"{title} {summary}", flags=re.IGNORECASE))
    return list(dict.fromkeys(value.lower().lstrip("#") for value in values if value.strip()))[:12]


def fetch_public_page(source: dict[str, Any]) -> list[TrendItem]:
    """读取无需登录的公开页面；不发送账号、密码、Cookie或令牌。"""
    url = _clean_text(source.get("url", ""))
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ValueError("公开页面 URL 必须是完整的 http 或 https 地址")
    response = _http_get(
        url,
        timeout=settings.public_page_timeout_seconds,
        follow_redirects=True,
        headers={"User-Agent": settings.public_page_user_agent, "Accept-Language": source.get("language", "pt-BR")},
    )
    response.raise_for_status()
    raw = response.content.decode("utf-8", errors="replace")
    final_url = str(getattr(response, "url", url) or url).lower()
    # 普通媒体或社交主页的脚本中可能包含 captcha 字样，不能仅凭正文关键词判失败。
    public_page_challenge_paths = ("/captcha/", "/challenge", "/blocked")
    if any(marker in final_url for marker in public_page_challenge_paths):
        raise ValueError("公开页面被验证码、访问拒绝或服务不可用页面拦截，未获得可用内容")
    parser = _PublicPageParser()
    parser.feed(raw[:2_000_000])
    jsonld = _jsonld_text(parser.jsonld_parts)
    image_url = _page_image_url(parser, jsonld)
    title = parser.meta.get("og:title") or jsonld.get("headline") or " ".join(parser.title_parts) or source.get("name", "公开页面")
    summary = parser.meta.get("og:description") or parser.meta.get("description") or jsonld.get("description") or " ".join(parser.text_parts[:8])
    title = _clean_text(title)[:240]
    summary = _clean_text(summary)[:600]
    if not title:
        raise ValueError("公开页面未返回可识别标题，可能需要动态渲染或页面拒绝访问")
    published_at = (
        parser.meta.get("article:published_time")
        or parser.meta.get("datepublished")
        or parser.meta.get("date")
        or str(jsonld.get("datePublished", ""))
    )
    views = _find_metric(raw, ["viewCount", "view_count", "views", "visualizações", "visualizacoes", "reproducciones", "playCount", "play_count"])
    likes = _find_metric(raw, ["likeCount", "like_count", "likes", "curtidas", "reactions", "diggCount"])
    comments = _find_metric(raw, ["commentCount", "comment_count", "comments", "comentários", "comentarios"])
    shares = _find_metric(raw, ["shareCount", "share_count", "shares", "compartilhamentos", "compartidos"])
    saves = _find_metric(raw, ["saveCount", "save_count", "saves", "salvos"])
    metric_values = [value for value in (views, likes, comments, shares, saves) if value is not None]
    metric_confidence = "medium" if metric_values else "low"
    notes = ["公开页面采集，不代表平台后台或官方授权数据"]
    if not metric_values:
        notes.append("页面未暴露可解析的互动指标；缺失字段不按 0 计")
    return [TrendItem(
        id=_stable_id(f"public-page|{source.get('id', source.get('name', 'page'))}|{url}|{title}"),
        title=title,
        summary=summary,
        url=url,
        source_name=source.get("name", parts.netloc),
        source_type="public_page",
        category=source.get("category", "综合趋势"),
        market=source.get("market", "MX"),
        language=source.get("language", "es-MX"),
        published_at=_clean_text(published_at),
        image_url=_clean_text(image_url),
        keywords=_public_page_keywords(parser, title, summary),
        raw_score=float(source.get("weight", 0.65)),
        views=views,
        likes=likes,
        comments=comments,
        shares=shares,
        saves=saves,
        metric_window=source.get("metric_window", "页面当前可见值"),
        metric_source="公开页面可见字段",
        metric_confidence=metric_confidence,
        data_source="public_page",
        data_notes=notes,
    )]


# 真实浏览器 UA：Amazon / Mercado Livre 列表页对机器人 UA 会直接返回验证码壳页。
_MARKETPLACE_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


class MarketplaceRegionMismatch(ValueError):
    """平台按代理出口 IP 所在地区把页面强制跳到其它国家（TikTok Shop 的 region_not_match）。
    跳区后页面里是别国商品，逐词重试也不会变好，必须抛出让该来源显示明确失败原因，
    否则美国节点会把 USD 美国货当成巴西商品写进日报。"""


def _region_mismatch(request_url: str, final_url: str) -> str | None:
    """检测是否被跳到其它地区，返回可直接给运营看的中文原因；未跳区返回 None。"""
    if "region_not_match" not in final_url:
        return None
    # 跳转后的落地地址可能没有尾部斜杠（https://shop.tiktok.com/us?…），两种写法都要能取到地区。
    requested = re.search(r"shop\.tiktok\.com/([a-z]{2})(?:[/?]|$)", request_url, re.I)
    landed = re.search(r"shop\.tiktok\.com/([a-z]{2})(?:[/?]|$)", final_url, re.I)
    want = requested.group(1).upper() if requested else "目标"
    got = landed.group(1).upper() if landed else "其它"
    return (
        f"TikTok Shop 按代理出口 IP 地区把 {want} 区页面跳到了 {got} 区（region_not_match），"
        f"页面里是 {got} 区商品，不能当成 {want} 区数据用。"
        f"请把 .env 的 OUTBOUND_PROXY 换成 {want} 区节点的代理后重跑，"
        f"或改用 TikTok 采集插件在浏览器里采集（登录态和地区都是对的）。"
    )


def _marketplace_blocked(final_url: str, raw: str) -> bool:
    """只在最终跳转到验证码/登录壳页或页面异常短时判定为被拦截，避免整页正文里出现 captcha 字样就误杀。"""
    url_markers = ("/captcha", "/challenge", "/error", "robot check", "sign-in", "/signin", "/login", "access denied")
    if any(marker in final_url for marker in url_markers):
        return True
    return len(raw) < 2_000


def _iter_jsonld_payloads(raw: str):
    for match in re.finditer(r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", raw, re.S | re.I):
        blob = match.group(1).strip()
        if not blob:
            continue
        try:
            data = json.loads(blob)
        except ValueError:
            continue
        stack = [data]
        while stack:
            current = stack.pop()
            if isinstance(current, list):
                stack.extend(current)
            elif isinstance(current, dict):
                yield current
                graph = current.get("@graph")
                if isinstance(graph, list):
                    stack.extend(graph)


def _jsonld_types(payload: dict[str, Any]) -> list[str]:
    ptype = payload.get("@type", "")
    return ptype if isinstance(ptype, list) else [ptype]


def _is_jsonld_product(payload: dict[str, Any]) -> bool:
    types = [str(t) for t in _jsonld_types(payload)]
    return any("Product" in t for t in types) or ("offers" in payload and "name" in payload)


def _extract_jsonld_products(raw: str) -> list[dict[str, Any]]:
    """从页面的 JSON-LD 中提取商品，兼容单品 Product 与 ItemList / SearchResultsPage 列表。"""
    products: list[dict[str, Any]] = []
    for payload in _iter_jsonld_payloads(raw):
        types = [str(t) for t in _jsonld_types(payload)]
        if any(t in {"ItemList", "SearchResultsPage", "CollectionPage", "BrowserPage"} for t in types):
            for element in payload.get("itemListElement", []) or []:
                item = element.get("item", element) if isinstance(element, dict) else element
                if isinstance(item, dict) and _is_jsonld_product(item):
                    products.append(item)
        elif _is_jsonld_product(payload):
            products.append(payload)
    unique: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for product in products:
        name = _clean_text(product.get("name", ""))
        link = _clean_text(product.get("url", ""))
        key = (name, link)
        if not name or key in seen:
            continue
        seen.add(key)
        unique.append(product)
    return unique


def _marketplace_item(source: dict[str, Any], *, product_url: str, title: str, image_url: str = "", summary: str = "", price: float | None = None, currency: str = "", rating: float | None = None, review_count: int | None = None, sold_count: int | None = None, rank: int | None = None) -> TrendItem:
    """构造一条商品观察记录；缺失字段保持 None，不按 0 计。"""
    observed = any(value is not None for value in (price, rating, review_count, sold_count))
    notes = ["公开商品列表观察，仅代表页面当前可见的商品卡片，不等于平台后台、全平台搜索量或真实总销量"]
    if not observed:
        notes.append("该商品卡片未暴露可解析的价格/评分/评论；缺失字段不按 0 计")
    return TrendItem(
        id=_stable_id(f"marketplace-public|{source.get('id', source.get('name', 'marketplace'))}|{product_url or title}"),
        title=_clean_text(title)[:240],
        summary=_clean_text(summary)[:600],
        url=product_url or _marketplace_request_url(source),
        source_name=source.get("name", "公开商品观察"),
        source_type="marketplace_public",
        category=source.get("category", "综合趋势"),
        market=source.get("market", "MX"),
        language=source.get("language", "es-MX"),
        image_url=_clean_text(image_url),
        raw_score=float(source.get("weight", 0.55)),
        marketplace=source.get("platform", ""),
        search_query=_clean_text(source.get("query", "")),
        marketplace_rank=rank,
        price=price,
        currency=currency,
        rating=rating,
        review_count=review_count,
        sold_count=sold_count,
        marketplace_signal_confidence="medium" if observed else "low",
        metric_window="页面当前可见值",
        metric_source="公开商品页面可见字段",
        metric_confidence="medium" if observed else "low",
        data_source="public_observed",
        data_notes=notes,
    )


def _items_from_jsonld_products(products: list[dict[str, Any]], source: dict[str, Any], base_url: str) -> list[TrendItem]:
    items: list[TrendItem] = []
    for rank, product in enumerate(products, start=1):
        offers = product.get("offers", {})
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        aggregate = product.get("aggregateRating") if isinstance(product.get("aggregateRating"), dict) else {}
        items.append(_marketplace_item(
            source,
            product_url=_clean_text(product.get("url", "")) or base_url,
            title=_clean_text(product.get("name", "")),
            image_url=_jsonld_image(product),
            summary=_clean_text(product.get("description", "")),
            price=_parse_decimal(offers.get("price")) if isinstance(offers, dict) else None,
            currency=_clean_text(offers.get("priceCurrency", "")) if isinstance(offers, dict) else "",
            rating=_parse_decimal(aggregate.get("ratingValue")) if aggregate else None,
            review_count=_parse_compact_number(str(aggregate.get("reviewCount", ""))) if aggregate and aggregate.get("reviewCount") is not None else None,
            rank=rank,
        ))
    return items


def _parse_amazon_list(raw: str, base_url: str, source: dict[str, Any]) -> list[TrendItem]:
    """解析 Amazon 搜索/榜单页里的多个 data-asin 商品卡片。"""
    parts = urlsplit(base_url)
    netloc = parts.netloc or "www.amazon.com.br"
    scheme = parts.scheme or "https"
    items: list[TrendItem] = []
    blocks = re.split(r'data-asin="([A-Z0-9]{10})"', raw)
    seen: set[str] = set()
    rank = 0
    for index in range(1, len(blocks) - 1, 2):
        asin = blocks[index]
        body = blocks[index + 1]
        if len(body) < 400 or asin in seen:
            continue
        title_match = (
            re.search(r'<h2[^>]*aria-label="([^"]{8,200})"', body)
            or re.search(r'data-cy="title-recipe"[^>]*>.*?<a[^>]*aria-label="([^"]{8,200})"', body, re.S)
            or re.search(r'data-cy="title-recipe".*?<span[^>]*>([^<]{8,200})</span>', body, re.S)
        )
        if not title_match:
            continue
        title_text = unescape(title_match.group(1)).strip()
        # 去掉赞助位的 "Anúncio patrocinado – " 前缀，只留真实商品名
        title_text = re.sub(r"^(?:an[úu]ncio patrocinado|sponsored ad|patrocinado|publicidade)\s*[–\-:]\s*", "", title_text, flags=re.I).strip()
        # 过滤广告/榜单标签，避免把 "Patrocinado" 等当成商品名
        if len(title_text) < 8 or title_text.lower() in {"patrocinado", "sponsored", "mais vendido", "mais vendidos"}:
            continue
        seen.add(asin)
        rank += 1
        price_match = re.search(r"a-offscreen[^>]*>\s*(?:R\$\s*|US\$\s*|\$\s*)?([\d.,]+)", body)
        rating_match = re.search(r"([\d.,]+)\s*(?:de 5 estrelas|out of 5 stars|estrelas)", body) or re.search(r'aria-label="([\d.,]+)\s*(?:de|out of)\s*5', body)
        review_match = re.search(r"([\d.,]+\s*[KM]?)\s*(?:avalia[çc][õo]es|ratings?|coment[áa]rios)", body, re.I) or re.search(r'aria-label="([\d.,]+\s*[KM]?)\s*(?:avalia|ratings)', body, re.I) or re.search(r's-underline-text[^>]*>\s*([\d.,]+[KM]?)\s*<', body)
        sold_match = re.search(r"([\d.,]+\s*[KM]?)\s*(?:compras?\s+no\s+[uú]ltimo\s+m[êe]s|comprad\w*|sold)", body, re.I)
        image_match = re.search(r'<img[^>]*class="[^"]*s-image[^"]*"[^>]*src="([^"]+)"', body) or re.search(r'data-src="(https://[^"]+)"', body)
        items.append(_marketplace_item(
            source,
            product_url=f"{scheme}://{netloc}/dp/{asin}",
            title=title_text,
            image_url=image_match.group(1) if image_match else "",
            price=_parse_decimal(price_match.group(1)) if price_match else None,
            currency="BRL" if "amazon.com.br" in netloc else "",
            rating=_parse_decimal(rating_match.group(1)) if rating_match else None,
            review_count=_parse_compact_number(review_match.group(1)) if review_match else None,
            sold_count=_parse_compact_number(sold_match.group(1)) if sold_match else None,
            rank=rank,
        ))
    return items


def _parse_mercado_livre_cards(raw: str, base_url: str, source: dict[str, Any]) -> list[TrendItem]:
    """JSON-LD 不可用时，回退到解析 ML 搜索结果卡片 HTML（poly-component / andes-money-amount）。"""
    items: list[TrendItem] = []
    blocks = re.split(r'class="[^"]*ui-search-layout__item', raw)
    rank = 0
    for body in blocks[1:]:
        title_match = re.search(r"poly-component__title[^>]*>([^<]{5,200})<", body) or re.search(r"ui-search-result__title[^>]*>\s*<span[^>]*>([^<]{5,200})<", body)
        if not title_match:
            continue
        rank += 1
        link_match = re.search(r'href="(https://[^"]*mercadolivre\.com\.br/[^"]*(?:p/|ML)[^"]*)"', body)
        fraction = re.search(r"andes-money-amount__fraction[^>]*>([\d.]+)<", body)
        cents = re.search(r"andes-money-amount__cents[^>]*>(\d+)<", body)
        rating_match = re.search(r"poly-reviews__rating[^>]*>([\d,]+)<", body)
        reviews_match = re.search(r"poly-reviews__total[^>]*>\s*([\d.]+[KMk]?)", body)
        sold_match = re.search(r"([\d.]+[KMk]?)\s*(?:vendidos|comprado)", body, re.I)
        image_match = re.search(r'<img[^>]*src="(https://[^"]+\.(?:jpg|jpeg|png|webp)[^"]*)"', body)
        price = _parse_decimal(fraction.group(1) + (f",{cents.group(1)}" if cents else "")) if fraction else None
        items.append(_marketplace_item(
            source,
            product_url=link_match.group(1) if link_match else base_url,
            title=unescape(title_match.group(1)),
            image_url=image_match.group(1) if image_match else "",
            price=price,
            currency="BRL",
            rating=_parse_decimal(rating_match.group(1)) if rating_match else None,
            review_count=_parse_compact_number(reviews_match.group(1)) if reviews_match else None,
            sold_count=_parse_compact_number(sold_match.group(1)) if sold_match else None,
            rank=rank,
        ))
    return items


def _parse_tiktok_shop_page(raw: str, base_url: str, source: dict[str, Any]) -> list[TrendItem]:
    """解析 TikTok Shop 商品详情页内嵌的 SSR JSON（product_info / price / review 块）。
    仅用于单个 PDP；类目/搜索列表页请优先走 _parse_tiktok_shop_list。"""
    def _scalar(pattern: str) -> str:
        match = re.search(pattern, raw)
        return match.group(1) if match else ""

    title = ""
    info_at = raw.find('"product_info"')
    if info_at >= 0:
        title_match = re.search(r'"title":"((?:[^"\\]|\\.)*)"', raw[info_at:info_at + 4000])
        if title_match:
            try:
                title = json.loads(f'"{title_match.group(1)}"')
            except ValueError:
                title = title_match.group(1)
    parser = _PublicPageParser()
    parser.feed(raw[:2_000_000])
    jsonld = _jsonld_text(parser.jsonld_parts)
    if not title:
        title = parser.meta.get("og:title") or parser.meta.get("twitter:title") or ""
    title = _clean_text(title)[:240]
    if not title:
        return []
    min_price = _parse_decimal(_scalar(r'"min_sku_price":"([\d.,]+)"'))
    max_price = _parse_decimal(_scalar(r'"max_sku_price":"([\d.,]+)"'))
    currency = _clean_text(_scalar(r'"currency":"([A-Za-z]{3})"'))
    sold_count = _parse_compact_number(_scalar(r'"sold_count":"([\d.,]+)"'))
    rating = _parse_decimal(_scalar(r'"product_rating":([\d.]+)'))
    review_count = _parse_compact_number(_scalar(r'"review_count":"(\d+)"'))
    summary_bits: list[str] = []
    if min_price is not None:
        price_text = f"{currency} {min_price}" if currency else f"{min_price}"
        if max_price is not None and max_price != min_price:
            price_text += f" 起（最高 {max_price}）"
        summary_bits.append(f"页面标价 {price_text}")
    if sold_count is not None:
        summary_bits.append(f"已售 {sold_count}")
    if rating is not None:
        summary_bits.append(f"评分 {rating}" + (f"（{review_count} 条评价）" if review_count is not None else ""))
    return [_marketplace_item(
        source,
        product_url=base_url,
        title=title,
        image_url=_page_image_url(parser, jsonld),
        summary=" · ".join(summary_bits),
        price=min_price,
        currency=currency,
        rating=rating,
        review_count=review_count,
        sold_count=sold_count,
        rank=1,
    )]


def _parse_tiktok_shop_list(raw: str, base_url: str, source: dict[str, Any]) -> list[TrendItem]:
    """解析 TikTok Shop 类目/列表页内嵌的 __MODERN_ROUTER_DATA__ JSON，一次拿到首屏多个商品。
    该页面为 SSR，商品数据（标题/价/已售/评分/图）都在页面里，无需浏览器渲染。"""
    match = re.search(r'<script[^>]*id="__MODERN_ROUTER_DATA__"[^>]*>(.*?)</script>', raw, re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return []
    region_match = re.search(r"shop\.tiktok\.com/([a-z]{2})/", base_url, re.I)
    region = region_match.group(1).lower() if region_match else "us"
    products: list[dict[str, Any]] = []
    seen: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            pid = node.get("product_id")
            title = node.get("title")
            if pid and title and str(pid) not in seen:
                seen.add(str(pid))
                products.append(node)
                return  # 命中商品对象后不再深入其 sku 子结构
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    items: list[TrendItem] = []
    for rank, product in enumerate(products, start=1):
        title = _clean_text(str(product.get("title", "")))[:240]
        if not title:
            continue
        price_info = product.get("product_price_info") or {}
        price = _parse_decimal(str(price_info.get("sale_price_format") or price_info.get("sale_price_decimal") or ""))
        currency = _clean_text(str(price_info.get("currency_name", "")))
        sold_count = _parse_compact_number(str((product.get("sold_info") or {}).get("sold_count", "")))
        rate_info = product.get("rate_info") or {}
        score = rate_info.get("score")
        rating = _parse_decimal(str(score)) if score not in (None, "", 0, "0") else None
        review_count = _parse_compact_number(str(rate_info.get("review_count", "")))
        image = ""
        url_list = (product.get("image") or {}).get("url_list")
        if isinstance(url_list, list) and url_list:
            image = _clean_text(str(url_list[0]))
        shop_name = _clean_text(str((product.get("seller_info") or {}).get("shop_name", "")))
        summary_bits: list[str] = []
        if price is not None:
            summary_bits.append(f"页面标价 {currency} {price}".strip())
        if sold_count is not None:
            summary_bits.append(f"已售 {sold_count}")
        if rating is not None:
            summary_bits.append(f"评分 {rating}" + (f"（{review_count} 条评价）" if review_count is not None else ""))
        if shop_name:
            summary_bits.append(f"店铺 {shop_name}")
        items.append(_marketplace_item(
            source,
            product_url=f"https://shop.tiktok.com/{region}/pdp/{product.get('product_id')}",
            title=title,
            image_url=image,
            summary=" · ".join(summary_bits),
            price=price,
            currency=currency,
            rating=rating,
            review_count=review_count,
            sold_count=sold_count,
            rank=rank,
        ))
    return items


# ---- TikTok Shop 详情页（PDP）二次拓取：类目页只给封面图，详情图/SKU/描述只在详情页里 ----
_TT_SCRIPT_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.S | re.I)
# 图床域名 + 常见图片后缀；没命中的一律不当详情图，避免把埋点/配置里的 URL 当成图。
_TT_IMAGE_HINT_RE = re.compile(r"(ibyteimg\.com|tiktokcdn|bytetcdn|byteimg|p\d{2}-|\.webp|\.jpg|\.jpeg|\.png)", re.I)
# 角标 / 占位 / 水印 / 头像不是商品图。
_TT_BADGE_IMAGE_RE = re.compile(
    r"flash[_-]?sale|bolt|lightning|_icon\.|[-/]icon[./-]|badge|placeholder|default[-_]?img|no[-_]?image|live[-_]?icon|watermark|avatar|sprite",
    re.I,
)
_TT_DETAIL_KEYS = ("images", "product_images", "skus", "sku_info", "desc_blocks", "description", "price", "product_price_info")


def _tt_embedded_jsons(raw: str) -> list[Any]:
    """把页面里的 JSON <script> 块（兼容 window.__X__ = {…} 赋值形式）解成 Python 对象。"""
    blocks: list[Any] = []
    for body in _TT_SCRIPT_RE.findall(raw):
        blob = body.strip()
        # 商品对象所在的块都是几十 KB 以上的路由数据，先按长度粗筛免得把一堆小脚本送去 JSON 解析。
        if len(blob) < 2000:
            continue
        parsed: Any = None
        if blob[0] in "{[":
            try:
                parsed = json.loads(blob)
            except ValueError:
                parsed = None
        if parsed is None:
            eq, start, end = blob.find("="), blob.find("{"), blob.rfind("}")
            if 0 < eq < 80 and start > 0 and end > start:
                try:
                    parsed = json.loads(blob[start:end + 1])
                except ValueError:
                    parsed = None
        if parsed is not None:
            blocks.append(parsed)
    return blocks


def _tt_find_detail_products(node: Any, sink: list[dict[str, Any]], depth: int = 0) -> None:
    """递归找 PDP 主商品对象（product_id + title 且带 images/skus/desc_blocks/price 之一）。
    TikTok 常把商品 JSON 二次转义成字符串，遇字符串再 parse 一层。"""
    if depth > 16 or node is None:
        return
    if isinstance(node, str):
        text = node.strip()
        if len(text) > 200 and text[0] in "{[" and "product_id" in text:
            try:
                _tt_find_detail_products(json.loads(text), sink, depth + 1)
            except ValueError:
                pass
        return
    if isinstance(node, list):
        for value in node:
            _tt_find_detail_products(value, sink, depth + 1)
        return
    if isinstance(node, dict):
        pid = node.get("product_id") or node.get("main_product_id")
        title = node.get("title")
        if pid and title and any(key in node for key in _TT_DETAIL_KEYS):
            sink.append(node)
            return  # 命中商品对象后不再深入其子结构
        for value in node.values():
            if isinstance(value, (dict, list, str)):
                _tt_find_detail_products(value, sink, depth + 1)


def _tt_collect_images(node: Any, out: list[str], seen: set[str], depth: int = 0) -> None:
    """按图集→描述图的顺序收集商品图直链，去重、剔角标。"""
    if depth > 14 or node is None:
        return
    if isinstance(node, str):
        url = node if node.startswith("//") is False else f"https:{node}"
        if url.startswith("http") and _TT_IMAGE_HINT_RE.search(url) and not _TT_BADGE_IMAGE_RE.search(url) and url not in seen:
            seen.add(url)
            out.append(url)
        return
    if isinstance(node, list):
        for value in node:
            _tt_collect_images(value, out, seen, depth + 1)
        return
    if isinstance(node, dict):
        for value in node.values():
            _tt_collect_images(value, out, seen, depth + 1)


def _tt_collect_desc_text(node: Any, out: list[str], depth: int = 0) -> None:
    """从 desc_blocks 等块结构里取纯文本（只认 text/description/content/plain_text，避免埋点噪声）。"""
    if depth > 8 or node is None:
        return
    if isinstance(node, list):
        for value in node:
            _tt_collect_desc_text(value, out, depth + 1)
        return
    if isinstance(node, dict):
        for key, value in node.items():
            if key in {"text", "description", "content", "plain_text"} and isinstance(value, str) and value.strip():
                out.append(value.strip())
            elif isinstance(value, (dict, list)):
                _tt_collect_desc_text(value, out, depth + 1)


def _parse_tiktok_shop_detail(raw: str) -> dict[str, Any]:
    """从单个 PDP HTML 抽详情图/SKU/描述/店铺/评价；解析不到返回空 dict（调用方当未富化处理）。"""
    candidates: list[dict[str, Any]] = []
    for block in _tt_embedded_jsons(raw):
        _tt_find_detail_products(block, candidates)
    if not candidates:
        return {}
    # 信息量最大的那条就是 PDP 主商品对象（推荐位/列表卡片那种只带几个字段）。
    product = max(candidates, key=lambda item: len(json.dumps(item, ensure_ascii=False)))
    price_info = product.get("product_price_info") or product.get("price") or {}
    if not isinstance(price_info, dict):
        price_info = {}
    images: list[str] = []
    seen: set[str] = set()
    for key in ("images", "product_images", "image", "desc_blocks", "desc_info"):
        _tt_collect_images(product.get(key), images, seen)
    description = str(product.get("description") or "")
    if not description.strip():
        parts: list[str] = []
        _tt_collect_desc_text(product.get("desc_blocks") or product.get("desc_info"), parts)
        description = "\n".join(parts)
    sku_source = product.get("sku_info") if isinstance(product.get("sku_info"), list) else product.get("skus")
    skus: list[dict[str, Any]] = []
    for sku in (sku_source or [])[:60]:
        if not isinstance(sku, dict):
            continue
        specs: list[str] = []
        for spec in (sku.get("spec_details") or sku.get("specs") or sku.get("spec_paths") or []):
            if not isinstance(spec, dict):
                continue
            name = _clean_text(spec.get("name") or spec.get("spec_name") or spec.get("property_name") or "")
            value = _clean_text(spec.get("value") or spec.get("spec_value_name") or spec.get("value_name") or "")
            if value:
                specs.append(f"{name}: {value}" if name else value)
        sku_price_info = sku.get("sku_price_info") if isinstance(sku.get("sku_price_info"), dict) else {}
        price = sku.get("sku_price") or sku.get("price") or sku_price_info.get("sale_price")
        if isinstance(price, dict):
            price = price.get("sale_price_decimal") or price.get("sale_price_format") or price.get("price")
        skus.append({
            "spec": " / ".join(specs) or _clean_text(sku.get("sku_name") or sku.get("name") or ""),
            "price": _parse_decimal(price),
            "stock": _optional_int(sku.get("stock") or sku.get("sku_stock") or sku.get("total_stock")),
        })
    rate = product.get("rate_info") or product.get("review") or {}
    seller = product.get("seller_info") or product.get("seller") or {}
    if not isinstance(rate, dict):
        rate = {}
    if not isinstance(seller, dict):
        seller = {}
    shop_name = _clean_text(seller.get("shop_name") or seller.get("name") or seller.get("store_name") or "")
    sold_info = product.get("sold_info") if isinstance(product.get("sold_info"), dict) else {}
    sold = product.get("sold_count") or sold_info.get("sold_count")
    return {
        "images": images[:30],
        "description": re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t\u3000]+", " ", description)).strip()[:4000],
        "shop_name": shop_name,
        # 有 unique_id 就用它（那就是账号名），没有则退回店铺名试拼；拼不出就是空串，看板不挂链接。
        "store_url": _store_url_from_name(seller.get("unique_id") or shop_name),
        "shop_product_count": _optional_int(seller.get("product_count")),
        "price_max": _parse_decimal(price_info.get("max_sku_price")),
        "rating": _parse_decimal(rate.get("score") or rate.get("product_rating") or rate.get("avg_rating") or rate.get("average_rating")),
        "review_count": _parse_compact_number(str(rate.get("review_count") or rate.get("total") or rate.get("total_count") or "")),
        "sold_count": _parse_compact_number(str(sold or "")),
        "skus": skus,
    }


# 网页版根本没有店铺页：PDP 里的 seller.shop_link 只是 aweme:// 的 App 深链，用 seller_id 拼 web 地址全踩 404。
# 还能试的只有 seller.name —— 多数商家直接把 TikTok 账号名当店铺名（如 casora.br），拼成账号页就是唯一入口。
_STORE_NAME_HANDLE_RE = re.compile(r"^[A-Za-z0-9._]{3,24}$")


def _store_url_from_name(value: Any) -> str:
    """把店铺名收敛成 www.tiktok.com 账号页地址；带空格、中文、纯数字的都算拼不出，返回空串。"""
    name = _clean_text(str(value or ""))
    if not name or not _STORE_NAME_HANDLE_RE.match(name) or not re.search(r"[a-z]", name):
        return ""
    return f"https://www.tiktok.com/@{quote(name)}"


def _apply_tiktok_shop_detail(item: TrendItem, detail: dict[str, Any]) -> None:
    """把 PDP 抽到的详情字段合进列表条目：详情图/SKU/描述直接覆盖，价/评分/销量只补空。"""
    if detail.get("images"):
        item.images_full = list(detail["images"])
        if not item.image_url:
            item.image_url = item.images_full[0]
    if detail.get("skus"):
        item.sku_detail = list(detail["skus"])
    if detail.get("description"):
        item.description_raw = str(detail["description"])
    if detail.get("shop_name"):
        item.shop_name = str(detail["shop_name"])
    if detail.get("store_url"):
        item.store_url = str(detail["store_url"])
    if detail.get("shop_product_count") is not None:
        item.shop_product_count = int(detail["shop_product_count"])
    if detail.get("price_max") is not None:
        item.price_max = detail["price_max"]
    for key in ("rating", "review_count", "sold_count"):
        if getattr(item, key, None) is None and detail.get(key) is not None:
            setattr(item, key, detail[key])
    item.detail_at = datetime.now(timezone.utc).isoformat()
    item.metric_source = "公开商品页面 + 详情页"
    item.data_notes.append("详情图/SKU/描述来自详情页二次抓取，仅覆盖列表页前 N 个商品（可在 .env 调 TIKTOK_PDP_DETAIL_LIMIT）")
    bits: list[str] = []
    if item.images_full:
        bits.append(f"详情图 {len(item.images_full)} 张")
    if item.sku_detail:
        bits.append(f"SKU {len(item.sku_detail)} 款")
    if item.shop_name:
        bits.append(f"店铺 {item.shop_name}")
    if bits:
        item.summary = _clean_text(f"{item.summary} · {' · '.join(bits)}" if item.summary else " · ".join(bits))[:600]


def _enrich_tiktok_shop_details(items: list[TrendItem], source: dict[str, Any]) -> int:
    """对类目页前 N 个商品再抓一次 PDP，补详情图/SKU/描述/店铺（TIKTOK_PDP_DETAIL_LIMIT=0 那么完全关掉）。

    单个商品失败（限流、风控、页面改版）只在该条上记备注，不影响整批入库；
    跳区例外必须向上抛，那是代理出口地区的整体问题，继续抓只会把别国商品当成目标区数据。"""
    limit = max(0, int(settings.tiktok_pdp_detail_limit))
    if limit <= 0:
        return 0
    targets = [item for item in items if "/pdp/" in (item.url or "")][:limit]
    if not targets:
        return 0
    delay = max(0.3, float(settings.tiktok_pdp_detail_delay))
    enriched = 0
    for index, item in enumerate(targets):
        if index:
            time.sleep(delay)
        try:
            raw = _marketplace_fetch_raw(item.url, source)
        except MarketplaceRegionMismatch:
            raise
        except Exception as error:
            item.data_notes.append(f"详情图抓取失败：{error.__class__.__name__}: {str(error)[:60]}")
            continue
        detail = _parse_tiktok_shop_detail(raw)
        if not detail:
            item.data_notes.append("详情页未解析到图片/SKU 结构（可能页面改版或被风控）")
            continue
        _apply_tiktok_shop_detail(item, detail)
        enriched += 1
    return enriched


def _marketplace_meta_fallback(raw: str, url: str, source: dict[str, Any]) -> list[TrendItem]:
    """列表与结构化商品都解析不到时，退化为整页单条观察，保持旧行为不丢来源。"""
    parser = _PublicPageParser()
    parser.feed(raw[:2_000_000])
    jsonld = _jsonld_text(parser.jsonld_parts)
    title = parser.meta.get("og:title") or jsonld.get("name") or " ".join(parser.title_parts) or source.get("name", "公开商品页面")
    title = _clean_text(title)[:240]
    if not title:
        return []
    summary = parser.meta.get("og:description") or parser.meta.get("description") or jsonld.get("description") or " ".join(parser.text_parts[:8])
    return [_marketplace_item(source, product_url=url, title=title, image_url=_page_image_url(parser, jsonld), summary=_clean_text(summary))]


# 网址域名是比平台标签更可靠的依据：面板默认选中 Mercado Livre，大家贴 TK Shop / Amazon 链接时常忘记改平台。
_HOST_PLATFORM_HINTS = (
    ("shop.tiktok.com", "tiktok_shop"),
    ("amazon.", "amazon"),
    ("mercadolivre", "mercado_livre"),
    ("mercadolibre", "mercado_livre"),
)

# 店铺页（橱窗）常挂在 www.tiktok.com/@账号 下而不是 shop.tiktok.com，域名提示认不出来；
# 这类路径本身就是电商入口，归到 tiktok_shop 才能走 TK 解析分支 + 详情页富化。
_STOREFRONT_PATH_RE = re.compile(r"^/@[^/?#]+|/(store|shop|showcase)(/|$)", re.I)


def _effective_platform(source: dict[str, Any], url: str) -> str:
    """用网址域名纠正平台标签，避免选错解析分支后整页只落 1 条占位记录。"""
    declared = _clean_text(source.get("platform", "")).lower()
    parts = urlsplit(url)
    netloc = (parts.netloc or "").lower()
    for hint, platform in _HOST_PLATFORM_HINTS:
        if hint in netloc:
            return platform
    if "tiktok.com" in netloc and _STOREFRONT_PATH_RE.search(parts.path or ""):
        return "tiktok_shop"
    return declared


def _marketplace_query_keywords(source: dict[str, Any]) -> list[str]:
    """把品类词字段拆成多个搜索词：支持换行、逗号、分号分隔，去重后保留顺序。"""
    raw = str(source.get("query", "") or "")
    keywords: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[\n\r,;，；]+", raw):
        word = _clean_text(part)
        if word and word.lower() not in seen:
            seen.add(word.lower())
            keywords.append(word)
    return keywords


def _marketplace_fetch_raw(url: str, source: dict[str, Any]) -> str:
    """拉取单个公开商品页；限流时重试退避，遇拦截墙时抛错。"""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ValueError("公开商品页面 URL 必须是完整的 http 或 https 地址")
    headers = {
        "User-Agent": _MARKETPLACE_USER_AGENT,
        "Accept-Language": f"{source.get('language', 'pt-BR')},en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    raw = ""
    final_url = url.lower()
    last_error: Exception | None = None
    # Amazon 会对高频请求间歇性返回 503/429，重试并退避可以撑过瞬时限流。
    for attempt in range(3):
        try:
            response = _http_get(
                url,
                timeout=settings.public_page_timeout_seconds,
                follow_redirects=True,
                headers=headers,
            )
            status_code = getattr(response, "status_code", 200)
            if status_code in (429, 503):
                last_error = RuntimeError(f"HTTP {status_code}：平台限流，稍后重试")
                time.sleep(1.5 * (attempt + 1))
                continue
            response.raise_for_status()
            raw = response.content.decode("utf-8", errors="replace")
            final_url = str(getattr(response, "url", url) or url).lower()
            break
        except Exception as error:
            last_error = error
            time.sleep(1.5 * (attempt + 1))
    if not raw:
        raise last_error or RuntimeError("公开商品页面请求失败")
    # 先判跳区再判拦截墙：跳区页面内容正常、长度也够，不会被 blocked 逻辑抓到，却会把别国商品当成目标区数据。
    mismatch = _region_mismatch(url, final_url)
    if mismatch:
        raise MarketplaceRegionMismatch(mismatch)
    if _marketplace_blocked(final_url, raw):
        raise ValueError("公开商品页面被验证码、访问拒绝或登录墙拦截，未获得商品结果（Mercado Livre 通常需要可用代理）")
    return raw


# 平台风控/验证码壳页：页面能打开、有标题、字节数也不短，但整页只有安全校验，当成商品写进日报就是假数据。
# 只拿短标题比对，避免把商品名里带这些字样的正常页面误杀。
_ANTI_BOT_TITLE_MARKERS = (
    "security check",
    "verificação de segurança",
    "captcha",
    "unusual traffic",
    "access denied",
    "confirm you're human",
    "are you a human",
    "attention required",
    "poxo",
)


def _anti_bot_shell(raw: str) -> str:
    """识别平台风控壳页，命中时返回页面标题（用于报错文案），不是壳页返回空串。"""
    match = re.search(r"<title[^>]*>(.*?)</title>", raw[:200_000], re.S | re.I)
    title = _clean_text(unescape(match.group(1))) if match else ""
    if not title or len(title) > 80:
        return ""
    lowered = title.lower()
    # 壳页标题就是这几个字样本身（Security Check / Access Denied）或以它开头；
    # 只在短标题里做包含比对，避免把“Blusa ... Security Check Rare”这类商品名误杀。
    if lowered.startswith(_ANTI_BOT_TITLE_MARKERS):
        return title
    if len(lowered) <= 40 and any(marker in lowered for marker in _ANTI_BOT_TITLE_MARKERS):
        return title
    return ""


def _marketplace_parse_list(raw: str, url: str, source: dict[str, Any]) -> list[TrendItem]:
    """按平台把整页 HTML 解析成商品条目；解析不到时回退 JSON-LD / 整页单条。"""
    shell = _anti_bot_shell(raw)
    if shell:
        raise ValueError(
            f"页面返回平台安全校验（{shell}），整页没有商品；这类校验需要浏览器登录态和验证码，"
            f"后台直抓过不去，建议改用 TikTok 采集插件在浏览器里采集"
        )
    platform = _clean_text(source.get("platform", "")).lower()
    items: list[TrendItem] = []
    if platform == "amazon":
        items = _parse_amazon_list(raw, url, source)
    elif platform in {"mercado_livre", "mercadolibre", "mercadolivre"}:
        items = _items_from_jsonld_products(_extract_jsonld_products(raw), source, url) or _parse_mercado_livre_cards(raw, url, source)
    elif platform in {"tiktok_shop", "tiktok-shop", "ttshop"}:
        items = _parse_tiktok_shop_list(raw, url, source)
        if items:
            # 类目页内嵌数据只带封面图，这里逐个补抓详情页拿详情图/SKU/描述；没解析到列表时才退回单 PDP 解析。
            _enrich_tiktok_shop_details(items, source)
        else:
            items = _parse_tiktok_shop_page(raw, url, source)
    if not items:
        items = _items_from_jsonld_products(_extract_jsonld_products(raw), source, url)
    if not items:
        items = _marketplace_meta_fallback(raw, url, source)
    return items


def fetch_public_marketplace_page(source: dict[str, Any]) -> list[TrendItem]:
    """读取无需登录的公开商品页；品类词可填多个（换行/逗号分隔），逐词抓取整页列表并合并去重。"""
    source = {**source, "platform": _effective_platform(source, _clean_text(source.get("url", "")))}
    keywords = _marketplace_query_keywords(source)
    # 拆不出多词时沿用单 URL 行为（例如直接贴一个完整列表页 URL）。
    if len(keywords) <= 1:
        url = _marketplace_request_url(source)
        raw = _marketplace_fetch_raw(url, source)
        items = _marketplace_parse_list(raw, url, source)
        if not items:
            raise ValueError("公开商品页面未解析到可用商品；可能是列表结构变化、需要动态渲染或需要代理")
        return items

    merged: list[TrendItem] = []
    seen_keys: set[str] = set()
    fetched_urls: set[str] = set()
    errors: list[str] = []
    for keyword in keywords:
        per_source = {**source, "query": keyword}
        url = _marketplace_request_url(per_source)
        if url in fetched_urls:
            continue
        if fetched_urls:
            time.sleep(1.0)  # 品类词之间轻退避，降低 Amazon 连发限流
        fetched_urls.add(url)
        try:
            raw = _marketplace_fetch_raw(url, per_source)
        except MarketplaceRegionMismatch:
            # 跳区是代理 IP 地区的整体问题，继续跑剩下的品类词只会重复失败，直接抛出给来源状态。
            raise
        except Exception as error:
            errors.append(f"{keyword}: {error.__class__.__name__}: {str(error)[:60]}")
            continue
        for item in _marketplace_parse_list(raw, url, per_source):
            dedupe = (item.url or item.title).lower()
            if dedupe in seen_keys:
                continue
            seen_keys.add(dedupe)
            merged.append(item)
    if not merged:
        detail = " | ".join(errors[:4]) if errors else "可能是列表结构变化、需要动态渲染或需要代理"
        raise ValueError(f"公开商品页面各品类词均未采集到可用商品：{detail}")
    return merged


def offline_items(market: str = "MX") -> list[TrendItem]:
    market = normalize_market(market)
    if market == "BR":
        samples = [
            ("Final de futebol movimenta torcedores no Brasil", "体育", ["futebol", "torcedores", "final"], "巴西足球决赛相关讨论升温，适合验证不含球队标识的抽象球迷主题。", 0.86),
            ("Calendário de jogos concentra buscas de fãs", "体育", ["futebol", "jogos", "fãs"], "赛程节点适合做日期、城市和情绪口号的原创排版方向。", 0.80),
            ("Torcedores compartilham rituais para a grande final", "体育", ["futebol", "torcedor", "final"], "球迷仪式和观赛场景可转化为不含球队标识的生活方式设计。", 0.75),
            ("Festival de música anuncia novas datas em São Paulo", "演唱会与明星", ["show", "festival", "São Paulo"], "演唱会日期和城市坐标适合做抽象舞台、时间和地点信息设计。", 0.86),
            ("Agenda cultural reúne shows no fim de semana", "演唱会与明星", ["shows", "agenda cultural", "fim de semana"], "周末活动信息适合验证城市活动和礼物场景关键词。", 0.78),
            ("Fãs procuram presentes para noites de música", "演唱会与明星", ["presente", "música", "fãs"], "礼物需求信号可用于测试卫衣和 T 恤的非肖像设计。", 0.74),
            ("Novo filme de animação chega aos cinemas brasileiros", "动漫与电影", ["filme", "animação", "estreia"], "动画电影上映适合做原创几何角色和电影票根构图，不复刻角色。", 0.72),
            ("Sessões em família impulsionam planos de cinema", "动漫与电影", ["bilheteria", "cinema", "família"], "家庭观影场景适合做毛毯和观影夜主题，但需避开片名和角色元素。", 0.76),
            ("Atualização de série de anime gera conversa entre fãs", "动漫与电影", ["anime", "série", "atualização"], "动漫更新可观察粉丝情绪，但应只提炼原创符号和泛化氛围。", 0.70),
            ("Buscas por estreias crescem entre comunidades de fãs", "动漫与电影", ["estreias", "séries", "fãs"], "观影计划属于较宽泛机会，适合作为信息流观察项而非立即上新。", 0.65),
            ("Criadores recomendam roupas para eventos esportivos", "体育", ["criadores", "roupas", "eventos esportivos"], "内容创作者的穿搭讨论可用于验证 T 恤和卫衣的场景化表达。", 0.68),
            ("Tendência de pôsteres minimalistas chega às comunidades criativas", "综合趋势", ["pôsteres", "minimalista", "criativo"], "设计趋势可做跨类目参考，但不应单独作为上新依据。", 0.58),
        ]
        language = "pt-BR"
    else:
        samples = [
        ("Final de fútbol y celebración en México", "体育", ["futbol", "seleccion mexicana", "final"], "墨西哥足球决赛相关讨论升温，适合验证球队标识之外的抽象球迷主题。", 0.86),
        ("Calendario de partidos concentra búsquedas de aficionados", "体育", ["futbol", "partidos", "aficionados"], "赛程节点适合做日期、城市和情绪口号的原创排版方向。", 0.80),
        ("Aficionados comparten rituales para la gran final", "体育", ["futbol", "aficion", "final"], "球迷仪式和观赛场景可转化为不含球队标识的生活方式设计。", 0.75),
        ("Festival musical anuncia nuevas fechas en Ciudad de México", "演唱会与明星", ["concierto", "festival", "cdmx"], "演唱会日期和城市坐标适合做抽象舞台、时间和地点信息设计。", 0.86),
        ("Agenda cultural suma conciertos durante el fin de semana", "演唱会与明星", ["conciertos", "agenda cultural", "fin de semana"], "周末活动信息适合验证城市活动和礼物场景关键词。", 0.78),
        ("Fans buscan ideas de regalo para noches de música", "演唱会与明星", ["regalo", "musica", "fans"], "礼物需求信号可用于测试卫衣和 T 恤的非肖像设计。", 0.74),
        ("Nueva película de animación llega a salas mexicanas", "动漫与电影", ["pelicula", "animacion", "estreno"], "动画电影上映适合做原创几何角色和电影票根构图，不复刻角色。", 0.72),
        ("La taquilla familiar impulsa planes de cine", "动漫与电影", ["taquilla", "cine", "familia"], "家庭观影场景适合做毛毯和观影夜主题，但需避开片名和角色元素。", 0.76),
        ("Actualización de serie anime genera conversación entre fans", "动漫与电影", ["anime", "serie", "actualizacion"], "动漫更新可观察粉丝情绪，但应只提炼原创符号和泛化氛围。", 0.70),
        ("Búsquedas de planes para ver estrenos crecen en redes", "动漫与电影", ["estrenos", "series", "planes"], "观影计划属于较宽泛机会，适合作为信息流观察项而非立即上新。", 0.65),
        ("Creadores recomiendan prendas para eventos deportivos", "体育", ["creadores", "prendas", "eventos deportivos"], "内容创作者的穿搭讨论可用于验证 T 恤和卫衣的场景化表达。", 0.68),
        ("Tendencia de posters minimalistas llega a comunidades creativas", "综合趋势", ["posters", "minimalista", "creativo"], "设计趋势可做跨类目参考，但不应单独作为上新依据。", 0.58),
        ]
        language = "es-MX"
    published_at = datetime.now(timezone.utc).isoformat()
    return [TrendItem(id=_stable_id(f"offline|{market}|{title}"), title=title, summary=summary, url="https://example.com/offline-demo", source_name=f"离线演示（{market} 示例）", source_type="fixture", category=category, keywords=keywords, raw_score=raw_score, market=market, language=language, published_at=published_at) for title, category, keywords, summary, raw_score in samples]


def _parse_keywords(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(word).strip() for word in value if str(word).strip()]
    return [word.strip() for word in str(value or "").split(",") if word.strip()]


def _parse_url_list(value: Any) -> list[str]:
    """详情图字段兼容三种形态：JSON 数组、插件导出的“url | url”拼接串、单个直链；只留 http(s) 直链。

    必须按 | 拆串，否则整串会被当成 1 条图片地址，看板的图集数和批量上传都只拿得到第一张。"""
    if isinstance(value, list):
        parts: list[Any] = value
    elif isinstance(value, str):
        parts = value.split("|")
    else:
        parts = []
    urls: list[str] = []
    seen: set[str] = set()
    for part in parts:
        url = _clean_text(part)
        if url.startswith("http") and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def _parse_sku_rows(value: Any) -> list[dict[str, Any]]:
    """插件深挖导出的 sku_detail 是对象数组，只保留规格/价/库存三个可用字段。"""
    if not isinstance(value, list):
        return []
    rows: list[dict[str, Any]] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        rows.append({
            "spec": _clean_text(entry.get("spec", "")),
            "price": _optional_float(entry.get("price")),
            "stock": _optional_int(entry.get("stock")),
        })
    return rows


# 早期插件导出把 SKU 压成一串文本（"M/白 @ 价25.94 @ 存1539 ; L/黑 @ 价26.94 @ 存120"），
# Excel/CSV 通道也只能放这种串；不拆回来就会把整句当规格名，价格和库存全丢。
_SKU_SEGMENT_RE = re.compile(r"\s*;\s*")
_SKU_PART_RE = re.compile(r"\s*@\s*")


def _parse_sku_text(value: Any) -> list[dict[str, Any]]:
    """把拼好的 SKU 文本串还原成规格/价/库存结构；认不出价与库存时只保留规格。"""
    if not isinstance(value, str) or not value.strip():
        return []
    rows: list[dict[str, Any]] = []
    for segment in _SKU_SEGMENT_RE.split(value):
        if not segment.strip():
            continue
        spec, price, stock = "", None, None
        for piece in _SKU_PART_RE.split(segment.strip()):
            piece = piece.strip()
            if not piece:
                continue
            if piece.startswith("价"):
                price = _parse_decimal(piece[1:])
            elif piece.startswith("存"):
                stock = _parse_compact_number(piece[1:])
            elif not spec:
                spec = piece
        if spec or price is not None or stock is not None:
            rows.append({"spec": spec, "price": price, "stock": stock})
    return rows[:60]


def _optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    return _parse_compact_number(str(value))


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    return _parse_decimal(value)


def load_manual_imports(market: str = "MX") -> tuple[list[TrendItem], list[dict[str, Any]]]:
    market = normalize_market(market)
    language = MARKET_DEFAULTS[market]["language"]
    items: list[TrendItem] = []
    import_statuses: list[dict[str, Any]] = []
    for path in sorted(settings.inbox_dir.glob("*")):
        if path.suffix.lower() not in {".json", ".csv"}:
            continue
        accepted = 0
        rejected = 0
        errors: list[str] = []
        try:
            if path.suffix.lower() == ".json":
                payload = json.loads(path.read_text(encoding="utf-8"))
                rows = payload.get("items", payload) if isinstance(payload, dict) else payload
            else:
                with path.open(newline="", encoding="utf-8-sig") as handle:
                    rows = list(csv.DictReader(handle))
            if not isinstance(rows, list):
                raise ValueError("JSON 顶层必须是数组或包含 items 数组")
            for line_number, row in enumerate(rows, start=1):
                if not isinstance(row, dict) or not _clean_text(row.get("title", "")):
                    rejected += 1
                    errors.append(f"第 {line_number} 行缺少 title")
                    continue
                try:
                    raw_score = float(row.get("raw_score", 0.65) or 0.65)
                except (TypeError, ValueError):
                    rejected += 1
                    errors.append(f"第 {line_number} 行 raw_score 不是数字")
                    continue
                source_name = _clean_text(row.get("source_name", "")) or path.stem
                title = _clean_text(row["title"])
                items.append(TrendItem(
                    id=_stable_id(f"manual|{path.name}|{row.get('url', '')}|{title}"),
                    title=title,
                    summary=_clean_text(row.get("summary", "")),
                    url=_clean_text(row.get("url", "")) or "https://example.com/manual-import",
                    source_name=source_name,
                    source_type=_clean_text(row.get("source_type", "manual")) or "manual",
                    category=_clean_text(row.get("category", "综合趋势")) or "综合趋势",
                    market=_clean_text(row.get("market", market)) or market,
                    language=_clean_text(row.get("language", language)) or language,
                    published_at=_clean_text(row.get("published_at", "")),
                    keywords=_parse_keywords(row.get("keywords", "")),
                    raw_score=raw_score,
                    views=_optional_int(row.get("views")),
                    likes=_optional_int(row.get("likes")),
                    comments=_optional_int(row.get("comments")),
                    shares=_optional_int(row.get("shares")),
                    saves=_optional_int(row.get("saves")),
                    engagement_rate=_optional_float(row.get("engagement_rate")),
                    search_interest=_optional_float(row.get("search_interest")),
                    product_heat=_optional_float(row.get("product_heat")),
                    marketplace=_clean_text(row.get("marketplace", "")),
                    search_query=_clean_text(row.get("search_query", "")),
                    marketplace_rank=_optional_int(row.get("marketplace_rank")),
                    price=_optional_float(row.get("price")),
                    currency=_clean_text(row.get("currency", "")),
                    rating=_optional_float(row.get("rating")),
                    review_count=_optional_int(row.get("review_count")),
                    sold_count=_optional_int(row.get("sold_count")),
                    marketplace_signal_confidence=_clean_text(row.get("marketplace_signal_confidence", "未验证")) or "未验证",
                    metric_window=_clean_text(row.get("metric_window", "")),
                    metric_source=_clean_text(row.get("metric_source", "")),
                    metric_confidence=_clean_text(row.get("metric_confidence", "未验证")) or "未验证",
                    data_source=_clean_text(row.get("data_source", "imported")) or "imported",
                    data_notes=_parse_keywords(row.get("data_notes", "")),
                    image_url=_clean_text(row.get("image_url", "")),
                    # 插件“深挖本页全部/深度抓取选中”的结果会随导出行一起上传，这里接住才能入库。
                    shop_name=_clean_text(row.get("shop_name", "")),
                    store_url=_clean_text(row.get("store_url", ""))[:300],
                    shop_product_count=_optional_int(row.get("shop_product_count")),
                    price_max=_optional_float(row.get("price_max")),
                    images_full=_parse_url_list(row.get("images_full") or row.get("images")),
                    sku_detail=_parse_sku_rows(row.get("sku_detail")) or _parse_sku_text(row.get("skus")),
                    description_raw=str(row.get("description_raw") or row.get("description") or "")[:4000],
                    detail_at=_clean_text(row.get("detail_at", "")),
                    artwork_urls=_parse_keywords(row.get("artwork_urls", "")),
                    artwork_png_urls=_parse_keywords(row.get("artwork_png_urls", "")),
                ))
                accepted += 1
        except Exception as error:
            rejected += 1
            errors.append(f"文件读取失败：{error}")
        import_statuses.append({
            "file": path.name,
            "platform": next((token for token in ("instagram", "tiktok", "mercado", "amazon", "shop") if token in path.stem.lower()), "manual"),
            "status": "人工导入" if accepted else "导入失败",
            "accepted": accepted,
            "rejected": rejected,
            "errors": errors[:5],
        })
    return items, import_statuses


def _status(source: dict[str, Any], group: str, state: str, message: str = "", count: int = 0) -> SourceStatus:
    return SourceStatus(
        id=source.get("id", source.get("name", "unknown")),
        name=source.get("name", source.get("id", "未知来源")),
        group=group,
        source_type=source.get("source_type", "rss"),
        status=state,
        message=message,
        item_count=count,
        mode=source.get("mode", ""),
        url=source.get("url", ""),
    )


def collect_sources_detailed(offline: bool = False, market: str = "MX") -> SourceCollection:
    market = normalize_market(market)
    if offline:
        return SourceCollection(offline_items(market), [], [_status({"id": "offline", "name": f"离线演示（{market} 示例）", "source_type": "fixture", "market": market}, "演示", "演示数据", "不代表真实市场数据", 12)], [])

    config = load_source_config(market)
    items, manual_imports = load_manual_imports(market)
    statuses: list[SourceStatus] = []
    degraded: list[str] = []
    for group in ("instagram", "tiktok", "commerce"):
        for source in config.get(group, []):
            if source.get("hidden"):
                continue
            if source.get("mode") == "manual_import":
                tokens = [str(token).lower() for token in source.get("match_tokens", [])]
                matched_files = [entry for entry in manual_imports if not tokens or entry.get("platform") in tokens or any(token in entry.get("file", "").lower() for token in tokens)]
                matched = sum(entry.get("accepted", 0) for entry in matched_files)
                state = "人工导入" if matched else "未配置"
                message = "已从 data/inbox 读取人工或平台导出数据" if matched else "等待授权数据或平台导出文件"
                statuses.append(_status(source, group, state, message, matched))
            elif source.get("mode") == "authorized":
                statuses.append(_status(source, group, "未配置", "等待官方授权接口；当前不阻塞公开市场观察和文件导入", 0))
            elif source.get("mode") == "public_observed" and not source.get("enabled", True):
                statuses.append(_status(source, group, "未启用", "公开市场观察未启用", 0))

    jobs = []
    for source in config.get("public_pages", []):
        if not source.get("enabled", True):
            statuses.append(_status(source, "public_pages", "未启用", "配置中未启用", 0))
        elif not _clean_text(source.get("url", "")):
            statuses.append(_status(source, "public_pages", "未配置", "请在市场配置中填写无需登录的公开页面 URL", 0))
        else:
            jobs.append(("public_page", "public_pages", source))
    for group in ("news", "media", "trends"):
        jobs.extend(("rss", group, source) for source in config.get(group, []) if source.get("enabled", True))
    jobs.extend(("youtube", "youtube", source) for source in config.get("youtube", []) if source.get("enabled", True))
    for source in config.get("commerce", []):
        if source.get("hidden"):
            continue
        if source.get("mode") == "public_observed" and source.get("enabled", True):
            if _clean_text(source.get("url", "")):
                jobs.append(("marketplace", "commerce", source))
            else:
                statuses.append(_status(source, "commerce", "未配置", "请填写无需登录的公开商品页面 URL；遇到验证码或登录墙时将保持未验证", 0))

    def run_job(job):
        kind, _, source = job
        if kind == "rss":
            return fetch_feed(source)
        if kind == "youtube":
            return fetch_youtube(source)
        if kind == "marketplace":
            return fetch_public_marketplace_page(source)
        return fetch_public_page(source)

    with ThreadPoolExecutor(max_workers=min(8, max(1, len(jobs)))) as executor:
        futures = {executor.submit(run_job, job): job for job in jobs}
        for future in as_completed(futures):
            kind, group, source = futures[future]
            try:
                result = future.result()
                items.extend(result)
                if kind == "youtube" and not settings.youtube_api_key:
                    statuses.append(_status(source, group, "未配置", "未填写 YOUTUBE_API_KEY", 0))
                else:
                    if kind == "public_page":
                        message = "公开页面采集成功；不代表平台后台或官方授权数据"
                    elif kind == "marketplace":
                        message = "公开商品页面观察成功；不代表平台后台、全平台搜索量或真实总销量"
                    else:
                        message = "趋势信号 RSS；不等同于 Google Trends 完整官方 API" if source.get("provider") == "google_trends_rss" else "本次采集成功"
                    statuses.append(_status(source, group, "已成功", message, len(result)))
            except Exception as error:
                label = source.get("name", source.get("id", "未知来源"))
                degraded.append(f"{label}: {error.__class__.__name__}")
                statuses.append(_status(source, group, "本次失败", f"{error.__class__.__name__}: {str(error)[:160]}", 0))

    configured_names = {status.id for status in statuses}
    for group in ("news", "media", "trends", "youtube", "public_pages"):
        for source in config.get(group, []):
            if source.get("enabled", True) and source.get("id") not in configured_names:
                statuses.append(_status(source, group, "未启用", "配置中未启用", 0))
    statuses.sort(key=lambda status: (status.group, status.name))
    return SourceCollection(items, degraded, statuses, manual_imports)


def collect_sources(offline: bool = False, market: str = "MX") -> tuple[list[TrendItem], list[str]]:
    result = collect_sources_detailed(offline=offline, market=market)
    return result.items, result.degraded
