import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any
try:
    import httpx
except ImportError:
    httpx = None
from .models import ResearchReport, TrendItem
from .settings import settings

CATEGORY_KEYWORDS_BY_LANGUAGE = {
    "es": {"体育": ["futbol", "fútbol", "liga", "partido", "final", "seleccion", "selección", "mundial", "boxeo", "basquetbol", "béisbol", "beisbol"], "演唱会与明星": ["concierto", "cantante", "festival", "gira", "artista", "celebridad", "tour", "musica", "música"], "动漫与电影": ["anime", "pelicula", "película", "estreno", "serie", "manga", "cine", "animacion", "animación", "taquilla"]},
    "pt": {"体育": ["futebol", "jogo", "jogos", "partida", "final", "campeonato", "torcedor", "torcedores", "seleção", "basquete", "beisebol", "boxe", "ronaldinho", "flamengo", "palmeiras", "botafogo", "corinthians", "seedorf", "adriano", "brasileirão"], "演唱会与明星": ["show", "shows", "cantor", "cantora", "festival", "turnê", "artista", "celebridade", "música", "evento"], "动漫与电影": ["anime", "filme", "estreia", "série", "mangá", "cinema", "animação", "bilheteria"]},
}
IP_RULES_BY_LANGUAGE = {
    "es": [("球队徽标或官方标识", ["logo", "escudo", "club", "equipo", "seleccion mexicana", "selección mexicana"]), ("明星或公众人物肖像", ["cantante", "celebridad", "actor", "actriz", "famoso"]), ("电影、动漫或游戏角色", ["anime", "manga", "personaje", "película", "pelicula", "franquicia"]), ("赛事或品牌名称", ["oficial", "official", "mundial", "champions", "disney", "marvel"])],
    "pt": [("球队徽标或官方标识", ["logo", "escudo", "clube", "time", "seleção brasileira"]), ("明星或公众人物肖像", ["cantor", "cantora", "celebridade", "ator", "atriz", "famoso"]), ("电影、动漫或游戏角色", ["anime", "mangá", "personagem", "filme", "franquia"]), ("赛事或品牌名称", ["oficial", "mundial", "champions", "disney", "marvel"])],
}
STOPWORDS_BY_LANGUAGE = {
    "es": {"para", "sobre", "este", "esta", "desde", "como", "entre", "cuando", "despues", "después", "nueva", "nuevas", "llega", "llegan", "anuncia", "anuncian", "mexico", "méxico", "ciudad"},
    "pt": {"para", "sobre", "este", "esta", "desde", "como", "entre", "quando", "novo", "nova", "novas", "chega", "chegam", "anuncia", "anunciam", "brasil", "brasileiro", "brasileiros"},
}

def _text(item: TrendItem) -> str:
    return f"{item.title} {item.summary} {' '.join(item.keywords)}".lower()

def _language(item: TrendItem) -> str:
    return "pt" if item.market == "BR" or item.language.lower().startswith("pt") else "es"

def infer_keywords(item: TrendItem) -> list[str]:
    words = re.findall(r"[a-záéíóúñüãõç][a-záéíóúñüãõç-]{3,}", _text(item), flags=re.IGNORECASE)
    stopwords = STOPWORDS_BY_LANGUAGE[_language(item)]
    return list(dict.fromkeys([word.lower() for word in words if word.lower() not in stopwords]))[:10]

def classify(item: TrendItem) -> str:
    text = _text(item)
    scores = {category: sum(1 for keyword in keywords if keyword in text) for category, keywords in CATEGORY_KEYWORDS_BY_LANGUAGE[_language(item)].items()}
    return max(scores, key=scores.get) if max(scores.values()) else item.category

def assess_risk(item: TrendItem) -> tuple[str, list[str]]:
    text = _text(item)
    reasons = [label for label, words in IP_RULES_BY_LANGUAGE[_language(item)] if any(word in text for word in words)]
    if len(reasons) >= 2:
        return "高", reasons
    if reasons:
        return "中", reasons
    return "低", []

def design_direction(item: TrendItem) -> str:
    palette = {"体育": "巴西绿、暖黄、炭黑，使用抽象动势线和年份数字占位" if item.market == "BR" else "墨西哥绿、奶油白、炭黑，使用抽象动势线和年份数字占位", "演唱会与明星": "黑色、银灰、荧光绿，使用舞台光束和城市坐标感，不使用人物肖像", "动漫与电影": "深蓝、紫红、橙色，使用原创几何角色轮廓和电影票根构图，不复刻受保护角色"}
    return f"{palette.get(item.category, '黑白基础色加一组高饱和强调色')}；主题关键词：{', '.join(item.keywords[:4])}。"


def build_design_prompts(item: TrendItem) -> tuple[str, str]:
    """根据当前热点生成中文审核提示词和巴西葡萄牙语生成提示词。"""
    topic_zh = item.title_zh.strip() or item.title.strip() or "当前热点"
    topic_pt = item.title.strip() or "tendência atual"
    keywords_pt = ", ".join(item.keywords[:5]) or "tendência, fãs, cultura pop"
    products = "、".join(item.product_suggestions) or "T 恤、卫衣"
    if item.category == "体育":
        zh_style = "以比赛节奏、球迷情绪、城市能量和抽象运动轨迹为核心，使用巴西绿、暖黄和炭黑"
        pt_style = "composição esportiva com energia de torcida, linhas de movimento, ritmo de partida, verde brasileiro, amarelo quente e preto carvão"
    elif item.category == "演唱会与明星":
        zh_style = "以舞台灯光、声波、城市坐标和现场情绪为核心，使用黑色、银灰和荧光绿"
        pt_style = "composição de show com luzes de palco, ondas sonoras, coordenadas urbanas e energia de público, preto, prata e verde neon"
    elif item.category == "动漫与电影":
        zh_style = "以电影票根、镜头框线、原创几何角色轮廓和戏剧化光影为核心，使用深蓝、紫红和橙色"
        pt_style = "composição cinematográfica com bilhete de cinema, molduras de câmera, silhueta geométrica autoral e luz dramática, azul profundo, magenta e laranja"
    else:
        zh_style = "以热点关键词、城市文化符号和简洁高识别度构图为核心，使用高对比配色"
        pt_style = "composição de alta legibilidade baseada em palavras-chave da tendência e referências culturais urbanas, com cores de alto contraste"

    zh_prompt = (
        f"为巴西市场的 POD {products} 设计一张与“{topic_zh}”对应的印花图。"
        f"{zh_style}。将热点转化为清晰、可穿戴、适合电商缩略图识别的视觉主题。"
        f"本地关键词：{keywords_pt}。画布 4096×4096，RGBA 透明背景，主体居中，边缘清晰，保留安全边距，"
        "不出现服装样机、模特、衣架或复杂背景，不添加无关文字。"
        "如果使用球队 Logo、明星肖像、动漫角色、电影画面或商标，只能使用我上传且已获得商业生产授权的原始素材，"
        "并严格保留其原始身份、比例、颜色和关键细节；如果没有授权原始素材，则改用原创抽象表达，不生成相似 Logo、肖像或角色。"
    )
    pt_prompt = (
        f"Crie uma arte de estampa POD para o mercado brasileiro sobre o tema de tendência “{topic_pt}”. "
        f"Use {pt_style}. Transforme o assunto em uma composição clara, moderna e fácil de reconhecer em uma miniatura de e-commerce. "
        f"Palavras-chave locais: {keywords_pt}. Produtos-alvo: {products.replace('、', ', ')}. "
        "Arquivo final em 4096x4096 px, PNG RGBA com fundo transparente, composição centralizada, margem de segurança, "
        "contornos limpos e pronta para DTF, DTG e serigrafia. Não mostrar camiseta, modelo, cabide, mockup ou cenário complexo. "
        "Use logos, retratos, personagens, cenas de filmes ou marcas somente se eu anexar o arquivo original com autorização comercial; "
        "nesse caso, preserve fielmente identidade, proporções, cores e detalhes. Sem arquivo autorizado, use apenas uma interpretação abstrata e original, "
        "sem criar logo semelhante, retrato semelhante ou personagem semelhante."
    )
    return zh_prompt, pt_prompt


# 三个不同的构图角度，让同一条热点的 3 张二创预览彼此有差异，而不是重复构图。
DIRECTION_COMPOSITIONS = (
    "emblema central simétrico, un solo foco en el centro, ideal para el bolsillo de una camiseta",
    "escena ilustrada con profundidad, silueta de estadio o escenario y cielo degradado",
    "símbolo minimalista de trazo limpio y alto contraste, reconocible en miniatura de e-commerce",
)


def build_direction_prompts(item: TrendItem) -> list[str]:
    """为一条热点生成 3 个构图角度不同的本地语言原创二创提示词。

    在已有生成提示词基底上追加构图变化，并强制“完全原创插画、不复制真实 Logo、
    球队徽章、人物肖像、动漫角色、电影画面或商标”，与项目合规边界一致。
    """
    base = (item.design_prompt_pt or build_design_prompts(item)[1]).strip()
    prompts: list[str] = []
    for angle in DIRECTION_COMPOSITIONS:
        prompts.append(
            f"{base} Variación de composición: {angle}. "
            "Ilustración totalmente original inspirada únicamente en el tema y las palabras clave; "
            "no copies ni imites logos reales, escudos de equipos, retratos de personas, "
            "personajes de anime, fotogramas de películas ni marcas registradas."
        )
    return prompts[:3]

def _keyword_seed(item: TrendItem) -> str:
    candidates = [word.lower() for word in item.keywords if re.search(r"[a-záéíóúñüãõç]", word, flags=re.IGNORECASE)]
    return candidates[0] if candidates else ("tendência" if item.market == "BR" else "tendencia")

def build_spanish_keywords(item: TrendItem) -> list[str]:
    if item.market == "BR":
        seed = _keyword_seed(item)
        if item.category == "体育":
            phrases = [f"camiseta {seed} Brasil", "presente para fã de futebol", "moletom futebol brasileiro", "manta para torcedor", "design futebol brasileiro"]
        elif item.category == "演唱会与明星":
            phrases = [f"camiseta show {seed} São Paulo", "presente para fã de música", "moletom festival musical", "design de show sem retrato", "camiseta evento musical"]
        elif item.category == "动漫与电影":
            phrases = [f"camiseta estreia {seed}", "presente para fã de anime", "moletom noite de cinema", "manta para maratona de séries", "design de personagem original"]
        else:
            phrases = [f"camiseta {seed}", f"moletom {seed}", f"presente {seed}", f"design original {seed}"]
        return list(dict.fromkeys(phrases))
    seed = _keyword_seed(item)
    if item.category == "体育":
        phrases = [f"camiseta {seed} mexicano", "regalo para fan del futbol", "sudadera futbol mexicano", "manta para aficionado del futbol", "diseño futbol mexicano"]
    elif item.category == "演唱会与明星":
        phrases = [f"camiseta {seed} CDMX", "regalo para fan de musica", "sudadera festival musical", "diseño concierto ciudad", "merch abstracto concierto"]
    elif item.category == "动漫与电影":
        phrases = [f"camiseta estreno {seed}", "regalo para fan del anime", "sudadera noche de pelicula", "manta para maraton de series", "diseño personaje original"]
    else:
        phrases = [f"camiseta {seed}", f"sudadera {seed}", f"regalo {seed}", f"diseño original {seed}"]
    return list(dict.fromkeys(phrases))


def _metric_normalized(value: int | None, cap: int) -> float:
    if value is None or value <= 0:
        return 0.0
    return min(1.0, math.log1p(value) / math.log1p(cap))


def _public_metric_signal(item: TrendItem) -> tuple[float, float]:
    values = [item.views, item.likes, item.comments, item.shares, item.saves]
    observed = sum(value is not None for value in values)
    if not observed:
        return 0.0, 0.0
    view_signal = _metric_normalized(item.views, 1_000_000)
    interaction_total = sum(value or 0 for value in (item.likes, item.comments, item.shares, item.saves))
    if item.views and item.views > 0 and interaction_total > 0:
        item.engagement_rate = round(interaction_total / item.views, 4)
    interaction_signal = min(1.0, math.log1p(interaction_total) / math.log1p(100_000)) if interaction_total else 0.0
    return round(view_signal * 0.65 + interaction_signal * 0.35, 4), observed / len(values)

def _marketplace_signal(item: TrendItem) -> tuple[float, float]:
    signals: list[float] = []
    if item.product_heat is not None:
        signals.append(max(0.0, min(1.0, item.product_heat / 100 if item.product_heat > 1 else item.product_heat)))
    if item.marketplace_rank is not None and item.marketplace_rank > 0:
        signals.append(1 / math.sqrt(item.marketplace_rank))
    if item.sold_count is not None and item.sold_count > 0:
        signals.append(_metric_normalized(item.sold_count, 10_000))
    if item.review_count is not None and item.review_count > 0:
        signals.append(_metric_normalized(item.review_count, 5_000))
    if not signals:
        return 0.0, 0.0
    return round(sum(signals) / len(signals), 4), min(1.0, len(signals) / 4)

def _search_signal(item: TrendItem) -> tuple[float, float]:
    if item.search_interest is None:
        return 0.0, 0.0
    value = item.search_interest / 100 if item.search_interest <= 100 else _metric_normalized(int(item.search_interest), 10_000)
    return max(0.0, min(1.0, value)), 1.0

def enrich_item(item: TrendItem, position: int = 0) -> TrendItem:
    item.category = classify(item)
    item.keywords = list(dict.fromkeys(item.keywords + infer_keywords(item)))[:12]
    item.risk_level, item.risk_reasons = assess_risk(item)
    item.spanish_keywords = build_spanish_keywords(item)
    product_map = {"体育":["T 恤","卫衣","毛毯"], "演唱会与明星":["T 恤","卫衣"], "动漫与电影":["T 恤","毛毯"]}
    item.product_suggestions = product_map.get(item.category, ["T 恤","卫衣"])
    item.design_direction = design_direction(item)
    item.design_prompt_zh, item.design_prompt_pt = build_design_prompts(item)
    momentum = max(0, 1 - position * 0.035)
    cross_signal = min(1.0, 0.35 + len(item.keywords) * 0.04)
    metric_signal, metric_coverage = _public_metric_signal(item)
    marketplace_signal, marketplace_coverage = _marketplace_signal(item)
    search_signal, search_coverage = _search_signal(item)
    risk_penalty = {"低":0.0, "中":0.12, "高":0.28}[item.risk_level]
    # 可选信号缺失时重新归一化，不把缺失字段当成零热度。
    components = [(item.raw_score, 0.24), (momentum, 0.20), (cross_signal, 0.14)]
    optional_components = []
    if metric_coverage:
        components.append((metric_signal, 0.18))
        optional_components.append((metric_signal, 0.18))
    if marketplace_coverage:
        components.append((marketplace_signal, 0.16))
        optional_components.append((marketplace_signal, 0.16))
    if search_coverage:
        components.append((search_signal, 0.08))
        optional_components.append((search_signal, 0.08))
    base_weight = 0.24 + 0.20 + 0.14
    base_signal = (
        item.raw_score * 0.24
        + momentum * 0.20
        + cross_signal * 0.14
    ) / base_weight
    optional_signal = sum(value * weight for value, weight in optional_components)
    signal_lift = min(0.22, optional_signal * 0.35)
    item.opportunity_score = round(max(0, (base_signal + signal_lift - risk_penalty) * 100), 1)
    if not metric_coverage:
        item.data_notes = list(dict.fromkeys(item.data_notes + ["当前没有可验证的观看或互动指标；缺失字段未按 0 计"]))
    if not marketplace_coverage:
        item.data_notes = list(dict.fromkeys(item.data_notes + ["当前没有可验证的商品公开信号或授权销售数据；缺失字段未按 0 计"]))
    if not search_coverage:
        item.data_notes = list(dict.fromkeys(item.data_notes + ["当前没有可验证的搜索热度字段；缺失字段未按 0 计"]))
    if item.data_source == "public_observed":
        item.data_notes = list(dict.fromkeys(item.data_notes + ["数据来源：公开页面观察"]))
    elif item.data_source == "imported":
        item.data_notes = list(dict.fromkeys(item.data_notes + ["数据来源：用户或平台导入文件"]))
    return item

def _deduplicate(items: list[TrendItem]) -> list[TrendItem]:
    seen: dict[str, TrendItem] = {}
    for item in items:
        title_key = re.sub(r"[^a-z0-9áéíóúñü]", "", item.title.lower())[:90]
        key = f"{item.source_type}|{title_key}"
        if key and key not in seen:
            seen[key] = item
    return list(seen.values())


def _select_report_items(items: list[TrendItem], limit: int = 50) -> list[TrendItem]:
    """在信息流上限内保留商品信号和少量带图热点，避免视觉来源被纯文本 RSS 挤掉。"""
    ordered = sorted(items, key=lambda item: (item.raw_score, item.published_at), reverse=True)
    # 商品按品类词轮转排列，保证每个搜索词都有代表进入精选，不被单一词占满。
    marketplace_buckets: dict[str, list[TrendItem]] = {}
    for item in ordered:
        if item.source_type == "marketplace_public":
            marketplace_buckets.setdefault(item.search_query or "", []).append(item)
    interleaved_marketplace: list[TrendItem] = []
    bucket_lists = list(marketplace_buckets.values())
    index = 0
    while True:
        added = False
        for bucket in bucket_lists:
            if index < len(bucket):
                interleaved_marketplace.append(bucket[index])
                added = True
        if not added:
            break
        index += 1
    priority_candidates = interleaved_marketplace + [item for item in ordered if item.data_source == "imported"]
    priority_candidates.extend(item for item in ordered if item.image_url)
    priority: list[TrendItem] = []
    seen_ids: set[str] = set()
    for item in priority_candidates:
        if item.id in seen_ids:
            continue
        priority.append(item)
        seen_ids.add(item.id)
        if len(priority) == 12:
            break
    priority_ids = {item.id for item in priority}
    remaining = [item for item in ordered if item.id not in priority_ids]
    return remaining[: max(0, limit - len(priority))] + priority

def _ai_summary(items: list[TrendItem]) -> str | None:
    if httpx is None or not all((settings.openai_base_url, settings.openai_api_key, settings.openai_model)):
        return None
    market_name = "巴西" if items and items[0].market == "BR" else "墨西哥"
    prompt = {"role":"user", "content":f"请用中文给出{market_name} POD 卖家的今日趋势摘要，只基于输入，不虚构数据：\n" + json.dumps([item.to_dict() for item in items[:12]], ensure_ascii=False)}
    try:
        response = httpx.post(f"{settings.openai_base_url}/chat/completions", headers={"Authorization":f"Bearer {settings.openai_api_key}"}, json={"model":settings.openai_model,"messages":[prompt],"temperature":0.2}, timeout=settings.request_timeout_seconds)
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


TRANSLATION_TERMS = {
    "pt": {
        "futebol": "足球", "torcedor": "球迷", "torcedores": "球迷", "final": "决赛",
        "jogo": "比赛", "jogos": "比赛", "campeonato": "联赛", "show": "演出",
        "shows": "演出", "festival": "音乐节", "música": "音乐", "musica": "音乐",
        "cantor": "歌手", "cantora": "歌手", "filme": "电影", "filmes": "电影",
        "anime": "动漫", "série": "剧集", "serie": "剧集", "cinema": "影院",
        "estreia": "上映", "estreias": "上映", "fãs": "粉丝", "fans": "粉丝",
        "brasileiro": "巴西", "brasileiros": "巴西",
    },
    "es": {
        "futbol": "足球", "fútbol": "足球", "aficionado": "球迷", "aficionados": "球迷",
        "final": "决赛", "partido": "比赛", "partidos": "比赛", "liga": "联赛",
        "concierto": "演唱会", "conciertos": "演唱会", "festival": "音乐节",
        "musica": "音乐", "música": "音乐", "cantante": "歌手", "pelicula": "电影",
        "película": "电影", "anime": "动漫", "serie": "剧集", "estreno": "上映",
        "estrenos": "上映", "cine": "影院", "fans": "粉丝", "mexicano": "墨西哥",
    },
}


def _has_chinese(value: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", value or ""))


def _fallback_translation(item: TrendItem, reason: str = "") -> None:
    """没有翻译模型时只给出可追溯的规则译文，不把原文冒充完整中文翻译。"""
    if _has_chinese(item.title):
        item.title_zh = item.title
        title_status = "原文已是中文"
    else:
        words = re.findall(r"[a-záéíóúñüãõç][a-záéíóúñüãõç-]{2,}", item.title.lower())
        translated = list(dict.fromkeys(TRANSLATION_TERMS[_language(item)].get(word, "") for word in words))
        translated = [word for word in translated if word]
        item.title_zh = f"{item.category}热点：{'、'.join(translated[:4])}" if translated else f"{item.category}热点：{item.source_name}"
        title_status = "规则译文（关键词）"
    if _has_chinese(item.summary):
        item.summary_zh = item.summary
        summary_status = "已有中文摘要"
    else:
        item.summary_zh = "原文摘要暂未接入可验证的中文翻译服务，请展开原文查看。"
        summary_status = "待翻译"
    item.translation_status = "；".join(dict.fromkeys([title_status, summary_status]))
    item.translation_source = reason or "规则降级"


def _translate_items(items: list[TrendItem]) -> None:
    for item in items:
        _fallback_translation(item)
    if httpx is None or not all((settings.openai_base_url, settings.openai_api_key, settings.openai_model)):
        return
    payload = [{"index": index, "title": item.title, "summary": item.summary, "language": item.language} for index, item in enumerate(items)]
    prompt = {
        "role": "user",
        "content": "请把数组中的 title 和 summary 翻译成自然、简洁、适合中国跨境电商运营阅读的中文。只返回 JSON 数组，每项包含 index、title_zh、summary_zh；不要解释，不要添加原文没有的事实。\n" + json.dumps(payload, ensure_ascii=False),
    }
    try:
        response = httpx.post(
            f"{settings.openai_base_url}/chat/completions",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json={"model": settings.openai_model, "messages": [prompt], "temperature": 0.1},
            timeout=settings.request_timeout_seconds,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"].strip()
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE)
        translated = json.loads(content)
        for row in translated:
            index = int(row["index"])
            if not (0 <= index < len(items)):
                continue
            title_zh = str(row.get("title_zh", "")).strip()
            summary_zh = str(row.get("summary_zh", "")).strip()
            if title_zh and summary_zh:
                items[index].title_zh = title_zh
                items[index].summary_zh = summary_zh
                items[index].translation_status = "模型翻译"
                items[index].translation_source = settings.openai_model
    except Exception as error:
        for item in items:
            if item.translation_source == "规则降级":
                item.translation_source = f"规则降级：翻译服务不可用（{error.__class__.__name__}）"

def _build_daily_digest(items: list[TrendItem], degraded_sources: list[str], source_status: list[Any] | None = None, manual_imports: list[dict] | None = None) -> dict:
    category_count = Counter(item.category for item in items)
    source_count = Counter(item.source_name for item in items)
    risk_count = Counter(item.risk_level for item in items)
    category_notes = []
    for category in ("体育", "演唱会与明星", "动漫与电影"):
        category_items = [item for item in items if item.category == category]
        if not category_items:
            continue
        top = max(category_items, key=lambda item: item.opportunity_score)
        category_notes.append({
            "category": category,
            "count": len(category_items),
            "headline": top.title,
            "signal": f"本类共 {len(category_items)} 条；当前排序最高项为“{top.title}”，内部机会分 {top.opportunity_score}。",
        })
    statuses = [status.to_dict() if hasattr(status, "to_dict") else status for status in (source_status or [])]
    coverage_warnings = []
    if not items:
        coverage_warnings.append("本次没有采到可用于日报的信息条目；请检查网络、RSS 状态或放入授权导出文件。")
    if degraded_sources:
        coverage_warnings.append(f"有 {len(degraded_sources)} 个来源本次失败，不能把当前日报视为完整市场覆盖。")
    pending = [status.get("name") for status in statuses if status.get("status") in {"未配置", "未启用"}]
    if pending:
        coverage_warnings.append("以下来源尚未接入授权或导出数据：" + "、".join(pending) + "。")
    public_observed = [status.get("name") for status in statuses if status.get("source_type") == "marketplace_public" and status.get("status") == "已成功"]
    if public_observed:
        coverage_warnings.append("商品市场部分使用公开页面观察，仅表示页面可见信号，不等同于平台后台搜索量、全平台销量或官方热度。")
    return {
        "overview": f"今日信息流共 {len(items)} 条，覆盖 {len(source_count)} 个来源；其中体育 {category_count.get('体育', 0)} 条、演唱会与明星 {category_count.get('演唱会与明星', 0)} 条、动漫与电影 {category_count.get('动漫与电影', 0)} 条。",
        "category_notes": category_notes,
        "source_breakdown": [{"name": name, "count": count} for name, count in source_count.most_common()],
        "risk_breakdown": {key: risk_count.get(key, 0) for key in ("低", "中", "高")},
        "degraded_sources": degraded_sources,
        "source_status": statuses,
        "manual_imports": manual_imports or [],
        "coverage_warnings": coverage_warnings,
        "method_note": "机会分是内部排序信号，不是销量预测；系统按可用信号重新归一化，缺失字段不按 0 计。商品数据区分公开页面观察、用户导入和未来授权接口；本地语言词为待验证的选品搜索方向，发布前需检查搜索量、竞品和 IP 权利。",
    }

# 选品相关的三个主题类别；归不进这三类的“综合趋势”杂项（如警察查车、放假）不当作选品机会。
ON_TOPIC_CATEGORIES = ("体育", "演唱会与明星", "动漫与电影")


def _select_opportunities(items: list[TrendItem], limit: int = 3) -> list[TrendItem]:
    # 只从体育/演唱会与明星/动漫与电影三类里精选，排除与选品无关的杂项热搜。
    on_topic = [item for item in items if item.risk_level != "高" and item.category in ON_TOPIC_CATEGORIES]
    ordered = sorted(on_topic, key=lambda value: value.opportunity_score, reverse=True)
    selected: list[TrendItem] = []
    # 先每个类别各取分数最高的一条，保证主题多样性。
    for category in ON_TOPIC_CATEGORIES:
        if len(selected) >= limit:
            break
        for item in ordered:
            if item.category == category and item not in selected:
                selected.append(item)
                break
    # 不足 limit 再按分数补齐其他体育文娱热点。
    for item in ordered:
        if len(selected) >= limit:
            break
        if item not in selected:
            selected.append(item)
    return selected[:limit]

def build_report(items: list[TrendItem], degraded_sources: list[str], source_status: list[Any] | None = None, manual_imports: list[dict] | None = None, market: str = "MX") -> ResearchReport:
    items = _deduplicate(items)
    selected_items = _select_report_items(items)
    enriched = [enrich_item(item, index) for index, item in enumerate(selected_items)]
    _translate_items(enriched)
    for item in enriched:
        item.design_prompt_zh, item.design_prompt_pt = build_design_prompts(item)
    category_count = Counter(item.category for item in enriched)
    summary = _ai_summary(enriched)
    if not summary:
        category_text = "、".join(f"{key}{value}条" for key, value in category_count.items()) or "暂无有效热点"
        selected = _select_opportunities(enriched)
        selected_text = "、".join(item.title for item in selected) or "暂无"
        summary = f"今日信息流共 {len(enriched)} 条，主题分布为 {category_text}。系统从中精选 {len(selected)} 条机会：{selected_text}。其余信息保留在日报信息流中，用于持续观察；高风险条目只做原创抽象方向验证。"
    report_id = hashlib.sha1(datetime.now(timezone.utc).isoformat().encode()).hexdigest()[:16]
    market = "BR" if market.upper() == "BR" else "MX"
    title = "巴西体育文娱趋势日报" if market == "BR" else "墨西哥体育文娱趋势日报"
    return ResearchReport(id=report_id, generated_at=datetime.now(timezone.utc).isoformat(), market=market, title=title, executive_summary=summary, items=enriched, source_count=len({item.source_name for item in enriched}), degraded_sources=degraded_sources, opportunities=_select_opportunities(enriched), daily_digest=_build_daily_digest(enriched, degraded_sources, source_status, manual_imports), source_status=source_status or [], manual_imports=manual_imports or [])
