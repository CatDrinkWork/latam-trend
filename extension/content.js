// content.js —— ISOLATED world（有 chrome.* 权限）。职责：
// 1) 接收 inject.js 转发的原始接口 JSON，递归找出商品对象并规范化；
// 2) DOM 兜底采集（商品卡 / 详情页），应对 SSR 内嵌或接口结构变化的情况；
// 3) 去重后写入 chrome.storage.local，供 popup 读取、上传或导出。
// 全程只读页面上"你本来就能看到"的公开数据；绝不读取 Cookie / 令牌 / 账号信息。
(() => {
  const CHANNEL = "__tkshop_inject__";
  const STORE_KEY = "tkshop_captured";
  const MAX_ITEMS = 3000;

  const TITLE_KEYS = ["title", "product_name", "productName", "product_title", "subject", "name"];
  const PRICE_KEYS = ["sale_price", "min_sale_price", "min_sku_price", "current_price", "discount_price", "price_str", "formatted_price", "selling_price", "price"];
  const CURRENCY_KEYS = ["currency", "currency_code", "currencyCode"];
  const SOLD_KEYS = ["sold_count", "sales_count", "sold_quantity", "total_sold", "sell_count", "sold", "sales"];
  const RATING_KEYS = ["product_rating", "avg_star", "star", "score", "rating"];
  const REVIEW_KEYS = ["review_count", "total_evaluate", "evaluate_count", "comment_count", "reviews"];
  const IMAGE_KEYS = ["cover_url", "coverUrl", "image_uri", "imageUri", "main_image", "img_url", "picture_url", "first_image", "thumbnail"];
  const ID_KEYS = ["main_product_id", "product_id", "productId", "id"];

  function clean(v) {
    return typeof v === "string" ? v.replace(/\s+/g, " ").trim() : "";
  }

  function firstValue(obj, keys) {
    for (const k of keys) {
      if (obj && obj[k] !== undefined && obj[k] !== null && obj[k] !== "") return obj[k];
    }
    return undefined;
  }

  function coercePrice(v) {
    if (v == null) return null;
    if (typeof v === "number") return v;
    if (typeof v === "object") {
      return coercePrice(v.amount ?? v.price ?? v.value ?? v.min_amount ?? v.sale_price);
    }
    const s = String(v).replace(/[^\d.,]/g, "");
    if (!s) return null;
    let t = s;
    if (t.includes(".") && t.includes(",")) {
      // 以最后出现的分隔符作为小数点
      t = t.lastIndexOf(",") > t.lastIndexOf(".")
        ? t.replace(/\./g, "").replace(",", ".")
        : t.replace(/,/g, "");
    } else if (t.includes(",")) {
      const parts = t.split(",");
      t = parts[parts.length - 1].length === 2 ? t.replace(",", ".") : t.replace(/,/g, "");
    }
    const n = parseFloat(t);
    return Number.isFinite(n) ? n : null;
  }

  function coerceInt(v) {
    if (v == null) return null;
    if (typeof v === "number") return Math.round(v);
    if (typeof v === "object") return coerceInt(v.count ?? v.value ?? v.total);
    const raw = String(v).toLowerCase().replace(/\s+/g, "");
    if (!raw) return null;
    let mult = 1;
    if (/mil\b|mil$/.test(raw)) mult = 1000;          // 西/葡语 mil = 千
    else if (/k$/.test(raw)) mult = 1000;
    else if (/m$|mi$|mm$/.test(raw)) mult = 1_000_000;
    const num = parseFloat(raw.replace(/[^0-9.]/g, ""));
    return Number.isFinite(num) ? Math.round(num * mult) : null;
  }

  function pickImage(v) {
    if (!v) return "";
    if (typeof v === "string") return /^https?:|^\/\//.test(v) ? v : "";
    if (Array.isArray(v)) {
      for (const el of v) {
        const u = pickImage(el);
        if (u) return u;
      }
      return "";
    }
    if (typeof v === "object") {
      return pickImage(v.url ?? v.urlList ?? v.uri ?? v.link ?? v.thumb ?? v.src);
    }
    return "";
  }

  function extractImage(obj) {
    let img = pickImage(firstValue(obj, IMAGE_KEYS));
    if (!img) {
      // 兜底：对象里任意值为图片直链
      for (const val of Object.values(obj)) {
        img = pickImage(val);
        if (img && /tos|p16|image|cdn|\.jpg|\.png|\.webp/i.test(img)) break;
      }
    }
    return img || "";
  }

  function extractUrl(obj, id) {
    for (const [k, val] of Object.entries(obj)) {
      if (typeof val === "string" && val.includes("/pdp/")) return absolutize(val);
      if (/pdp_link|product_url|detail_url|item_url/i.test(k) && typeof val === "string" && val) return absolutize(val);
    }
    if (id) return `https://shop.tiktok.com/pdp/${id}`;
    return "";
  }

  function absolutize(u) {
    if (/^https?:\/\//i.test(u)) return u;
    if (u.startsWith("//")) return "https:" + u;
    return "https://shop.tiktok.com" + (u.startsWith("/") ? u : "/" + u);
  }

  function currentTerm() {
    try {
      const q = new URLSearchParams(location.search);
      return clean(q.get("q") || q.get("query") || q.get("k") || q.get("keyword") || q.get("searchQuery") || document.title || "");
    } catch (_) {
      return clean(document.title || "");
    }
  }

  // 页面类型识别：商品详情页只采当前商品，搜索/类目/列表页才批量采。
  // TikTok PDP 网址形式多变（/pdp/{id}、/pdp/{slug}/{id}、/pdp/{slug}-{id}），不能只靠 /pdp/\d+。
  function currentProductId() {
    let m = location.pathname.match(/(\d{10,})/); // 商品 id 是 10+ 位长数字（类目 id 短，不会误中）
    if (m) return m[1];
    const og = document.querySelector('link[rel="canonical"],meta[property="og:url"]');
    if (og && og.href) { const mm = og.href.match(/(\d{10,})/); if (mm) return mm[1]; }
    return "";
  }
  function hasBuyButton() {
    const btns = document.querySelectorAll("button,[role=button],a");
    const n = Math.min(btns.length, 500);
    for (let i = 0; i < n; i++) {
      const t = (btns[i].innerText || btns[i].textContent || "").trim();
      if (/^(Comprar agora|Comprar|Adicionar ao carrinho|Adicionar \u00e0 sacola|Add to cart|Add to bag|Buy now|\u52a0\u5165\u8d2d\u7269\u8f66|\u7acb\u5373\u8d2d\u4e70)$/i.test(t)) return true;
    }
    return false;
  }
  // 店铺页（商家主页/橱窗）也属于列表页：这类地址里没有 /search、/c/ 这种明确标记，
  // 只靠“有没有立即购买按钮”兑底会误判成详情页（店铺首屏常带一个爆品卡的 Buy 按钮），
  // 一误判就只采当前一个商品，整店商品全拿不到。
  function isStorePage() {
    const p = location.pathname;
    return /^\/@[^/?#]+(\/|$)/.test(p) || /\/(store|shop|showcase)(\/|$)/i.test(p);
  }
  function isPdp() {
    const p = location.pathname;
    if (/\/(pdp|product|view\/product)\//.test(p)) return true; // 明确详情页
    if (isStorePage()) return false; // 店铺页永远是列表页，即使页面上有 Buy 按钮
    if (/\/(search|category|c\b|live)\b/.test(p)) return false; // 明确列表/搜索页
    return hasBuyButton(); // URL 不明时，用“立即购买”按钮兑底
  }

  function looksLikeProduct(obj) {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return false;
    const hasTitle = TITLE_KEYS.some((k) => clean(obj[k]));
    const hasPrice = PRICE_KEYS.some((k) => obj[k] != null);
    const hasId = ID_KEYS.some((k) => obj[k] != null && String(obj[k]).length >= 6);
    return (hasTitle && (hasPrice || hasId)) || (hasPrice && hasId);
  }

  function normalize(obj) {
    const title = clean(firstValue(obj, TITLE_KEYS));
    const idVal = firstValue(obj, ID_KEYS);
    const id = idVal != null ? String(idVal) : "";
    if (!title && !id) return null;
    const price = coercePrice(firstValue(obj, PRICE_KEYS));
    if (!title && price == null) return null;
    const currency = clean(firstValue(obj, CURRENCY_KEYS)) || (price != null ? detectCurrency(obj) : "");
    const item = {
      title: title || `TikTok Shop 商品 ${id}`,
      summary: "",
      url: extractUrl(obj, id),
      source_name: "TikTok Shop 浏览器采集",
      source_type: "manual",
      category: "综合趋势",
      market: "BR",
      language: "pt-BR",
      keywords: [currentTerm()].filter(Boolean),
      price,
      currency,
      rating: coerceFloatSafe(firstValue(obj, RATING_KEYS)),
      review_count: coerceInt(firstValue(obj, REVIEW_KEYS)),
      sold_count: coerceInt(firstValue(obj, SOLD_KEYS)),
      image_url: extractImage(obj),
      marketplace: "TikTok Shop",
      search_query: currentTerm(),
      marketplace_signal_confidence: "浏览器观察",
      metric_source: "browser-extension",
      data_source: "extension",
      collected_at: new Date().toISOString(),
    };
    return item;
  }

  function detectCurrency(obj) {
    const s = JSON.stringify(obj).slice(0, 400);
    if (/R\$|BRL/.test(s)) return "BRL";
    if (/\$|USD/.test(s)) return "USD";
    if (/MX\$|MXN/.test(s)) return "MXN";
    return "";
  }

  function coerceFloatSafe(v) {
    if (v == null) return null;
    if (typeof v === "number") return v;
    if (typeof v === "object") return coerceFloatSafe(v.score ?? v.value ?? v.rate);
    const n = parseFloat(String(v).replace(/[^\d.]/g, ""));
    return Number.isFinite(n) ? n : null;
  }

  function walk(node, sink, depth = 0) {
    if (depth > 12 || node == null) return;
    if (Array.isArray(node)) {
      for (const el of node) walk(el, sink, depth + 1);
      return;
    }
    if (typeof node === "object") {
      if (looksLikeProduct(node)) sink(normalize(node));
      for (const val of Object.values(node)) {
        if (val && typeof val === "object") walk(val, sink, depth + 1);
      }
    }
  }

  function keyOf(item) {
    if (!item) return "";
    return (item.url || `${item.title}|${item.price ?? ""}|${item.sold_count ?? ""}`).toLowerCase();
  }

  async function mergeItems(items) {
    const fresh = items.filter(Boolean);
    if (!fresh.length) return { added: 0, total: 0 };
    const data = await chrome.storage.local.get(STORE_KEY);
    const map = data[STORE_KEY] && data[STORE_KEY].items ? data[STORE_KEY].items : {};
    let added = 0;
    for (const it of fresh) {
      const k = keyOf(it);
      if (!k) continue;
      if (!map[k]) added++;
      // 已存在则用信息更全的一条覆盖（有图/有价/有售的优先）
      const prev = map[k];
      if (!prev || (it.sold_count != null && prev.sold_count == null) || (it.price != null && prev.price == null) || (it.image_url && !prev.image_url)) {
        map[k] = it;
      }
    }
    let entries = Object.entries(map);
    if (entries.length > MAX_ITEMS) entries = entries.slice(entries.length - MAX_ITEMS);
    await chrome.storage.local.set({ [STORE_KEY]: { items: Object.fromEntries(entries), updatedAt: Date.now() } });
    const data2 = await chrome.storage.local.get(STORE_KEY);
    return { added, total: Object.keys(data2[STORE_KEY]?.items || {}).length };
  }

  // ---- 接收 inject 转发的原始 JSON：只缓冲到内存，点「采集当前页」才落库 ----
  let netBuf = [];
  const MAX_NET_BUF = 400;
  window.addEventListener("message", async (event) => {
    const d = event.data;
    if (!d || d[CHANNEL] !== true || d.kind !== "raw") return;
    const found = [];
    try {
      walk(d.body, (item) => item && found.push(item));
    } catch (_) {
      return;
    }
    // 只缓冲，不自动入库；真正落库发生在用户点「采集当前页」时（见 harvestDom）。
    if (found.length) {
      netBuf.push(...found);
      if (netBuf.length > MAX_NET_BUF) netBuf.splice(0, netBuf.length - MAX_NET_BUF);
    }
  });

  // ---- DOM 兜底采集（图片/价格/已售/评分 稳健提取）----
  const IMG_CDN = /(ibyteimg\.com|tiktokcdn|bytetcdn|byteimg|p\d{2}-|\.webp|\.jpg|\.jpeg|\.png)/i;
  // 角标/占位图黑名单（按 URL 特征）：如 flash_sale_icon.png、各种 _icon / placeholder
  const BADGE_URL = /flash[_-]?sale|flash[_-]?icon|bolt|lightning|_icon\.|[-\/]icon[-\/\.]|badge|placeholder|default[-_]?img|no[-_]?image|live[-_]?icon|watermark/i;

  function pickFromSrcset(ss) {
    if (!ss) return "";
    let best = "";
    let bestW = -1;
    for (const part of ss.split(",")) {
      const bits = part.trim().split(/\s+/);
      if (!bits[0]) continue;
      const w = parseInt((bits[1] || "0").replace(/[^\d]/g, ""), 10) || 0;
      if (w >= bestW) { bestW = w; best = bits[0]; }
    }
    return best;
  }

  function normalizeImgUrl(u) {
    if (!u || /^data:/i.test(u)) return "";
    if (u.startsWith("//")) return "https:" + u;
    return u;
  }

  function imgCandidate(im) {
    return normalizeImgUrl(
      pickFromSrcset(im.getAttribute("srcset") || im.getAttribute("data-srcset")) ||
      im.currentSrc || im.src ||
      im.getAttribute("data-src") || im.getAttribute("data-original") || im.getAttribute("data-actualsrc") || im.getAttribute("data-url") || ""
    );
  }

  // 给图打分：面积越大越像商品封面；带角标/图标特征的直接排除
  function imgScore(im, url) {
    const meta = (((im.className && im.className.baseVal) || im.className || "") + " " + (im.alt || "")).toLowerCase();
    if (/badge|icon|logo|tag|label|live|gift|promo|avatar|watermark|flash|bolt/.test(meta)) return -1;
    if (BADGE_URL.test(url)) return -1; // 角标图（如 flash_sale_icon.png）即使被拉大也不当封面
    const w = im.naturalWidth || im.offsetWidth || im.clientWidth || 0;
    const h = im.naturalHeight || im.offsetHeight || 0;
    let area = w && h ? w * h : 0;
    const dim = url.match(/:(\d{2,4}):(\d{2,4})/) || url.match(/(\d{3,4})[-_x](\d{3,4})/);
    if (dim) area = Math.max(area, parseInt(dim[1], 10) * parseInt(dim[2], 10));
    return area || 1; // 没尺寸信息给个低保分
  }

  function bestImageUrl(root) {
    if (!root) return "";
    const imgs = root.matches && root.matches("img") ? [root] : Array.from(root.querySelectorAll("img"));
    let best = "";
    let bestScore = 0;
    for (const im of imgs) {
      const url = imgCandidate(im);
      if (!url || !IMG_CDN.test(url)) continue;
      const score = imgScore(im, url);
      if (score < 0) continue;
      if (score > bestScore) { bestScore = score; best = url; }
    }
    if (best) return best;
    // CSS 背景图兜底（同样取面积最大的）
    const nodes = [root].concat(Array.from(root.querySelectorAll("*")).slice(0, 60));
    let bgBest = "";
    let bgScore = 0;
    for (const n of nodes) {
      let url = "";
      const inline = n.getAttribute && n.getAttribute("style");
      const m = inline && inline.match(/background(?:-image)?\s*:\s*url\(["']?([^"')]+)["']?\)/i);
      if (m) url = normalizeImgUrl(m[1]);
      if (!url && window.getComputedStyle) {
        const bg = getComputedStyle(n).backgroundImage || "";
        const cm = bg.match(/url\(["']?([^"')]+)["']?\)/i);
        if (cm) url = normalizeImgUrl(cm[1]);
      }
      if (!url || !IMG_CDN.test(url) || BADGE_URL.test(url)) continue;
      const w = n.offsetWidth || n.clientWidth || 0;
      const h = n.offsetHeight || 0;
      let area = w && h ? w * h : 0;
      const dim = url.match(/:(\d{2,4}):(\d{2,4})/);
      if (dim) area = Math.max(area, parseInt(dim[1], 10) * parseInt(dim[2], 10));
      area = area || 1;
      if (area > bgScore) { bgScore = area; bgBest = url; }
    }
    return bgBest;
  }

  function cardFor(link) {
    let card = link.closest("li,div,section,article") || link.parentElement || link;
    for (let i = 0; i < 4 && card && !bestImageUrl(card); i++) {
      card = card.parentElement || card;
    }
    return card || link;
  }

  function extractPrice(text) {
    let m = text.match(/(?:R\$\s*|US\$\s*|MX\$\s*|\$\s*)(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?)/i);
    if (m) return coercePrice(m[1]);
    m = text.match(/(^|[^\d,.])(\d{1,3}(?:\.\d{3})*,\d{2})(?![\d])/);
    if (m) return coercePrice(m[2]);
    return null;
  }

  function parseSoldToken(raw) {
    let t = String(raw).trim().toLowerCase().replace(/\s+/g, " ");
    if (!t) return null;
    let mult = 1;
    if (/\bmil\b|mil$/.test(t)) mult = 1000;
    else if (/\bmi\b/.test(t)) mult = 1000000;
    else if (/\bk\b/.test(t)) mult = 1000;
    else if (/\bm\b/.test(t)) mult = 1000000;
    t = t.replace(/[^0-9.,]/g, "");
    if (!t) return null;
    // pt-BR：“.”为千分位，“,”为小数点
    if (t.includes(",")) t = t.replace(/\./g, "").replace(",", ".");
    else t = t.replace(/\.(?=\d{3}(\D|$))/g, "");
    const v = parseFloat(t);
    if (isNaN(v)) return null;
    return Math.round(v * mult);
  }

  function extractSold(card, text) {
    // 1) 节点级：卡片里形如 “171 vendido” / “1,2 mil vendidos” 的 span
    for (const s of card.querySelectorAll("span")) {
      const t = s.textContent.trim();
      const m = t.match(/(\d[\d.,]*\s*(?:mil|mi|k|m)?)\s*(?:vendid[oa]s?|sold|vendas|已售)/i);
      if (m) { const v = parseSoldToken(m[1]); if (v != null) return v; }
    }
    // 2) 全文兜底
    const m = text.match(/(\d[\d.,]*\s*(?:mil|mi|k)?)\s*(?:vendid[oa]s?|sold|vendas|已售)/i);
    if (m) return parseSoldToken(m[1]);
    return null;
  }

  function extractRating(card, text) {
    // 1) 观察到的评分节点：class 含 P3-Semibold 且为 0-5 的小数
    for (const s of card.querySelectorAll("span[class*='P3-Semibold']")) {
      const v = coerceFloatSafe(s.textContent.trim().replace(",", "."));
      if (v != null && v > 0 && v <= 5) return v;
    }
    // 2) 任意 span 文本正好形如 4.6 / 4,6（带小数，避免撞到价格）
    for (const s of card.querySelectorAll("span")) {
      const t = s.textContent.trim();
      if (/^\d[.,]\d{1,2}$/.test(t)) {
        const v = coerceFloatSafe(t.replace(",", "."));
        if (v != null && v > 0 && v <= 5) return v;
      }
    }
    // 3) 文本兜底：带 ★ 或 /5
    const m = text.match(/(\d[.,]\d)\s*(?:★|\/\s*5|estrelas?|rating)/i);
    if (m) { const v = coerceFloatSafe(m[1].replace(",", ".")); return v != null && v > 0 && v <= 5 ? v : null; }
    return null;
  }

  function extractTitle(card, img) {
    const alt = img && img.alt ? img.alt.trim() : "";
    if (alt && alt.length >= 4) return alt;
    const titled = card.querySelector('[class*="title" i], [class*="name" i]');
    if (titled && titled.textContent && titled.textContent.trim().length >= 4) return titled.textContent.trim().slice(0, 160);
    const lines = (card.innerText || "").split(/\n+/).map((s) => s.trim()).filter(Boolean);
    const cand = lines.find((l) => l.length >= 8 && !/^(?:R\$|US\$|\$|\d|[★\d.,]+\s*(?:vendid|sold))/i.test(l));
    return (cand || lines[0] || "").slice(0, 160);
  }

  function metaContent(names) {
    for (const n of names) {
      const el = document.querySelector(`meta[property="${n}"],meta[name="${n}"]`);
      if (el && el.content) return clean(el.content);
    }
    return "";
  }

  // 商品详情页：构造当前主商品一条（og 元信息 + 首屏价格/评分/销量），不碰下方推荐位。
  function buildPdpItem() {
    const url = location.href.split("?")[0];
    const pid = currentProductId();
    let title = metaContent(["og:title", "twitter:title"]);
    if (!title) {
      const h1 = document.querySelector("h1");
      title = clean(h1 && h1.textContent);
    }
    if (!title) title = clean(document.title).replace(/\s*[-|–].*$/, "").trim();
    const image = metaContent(["og:image", "twitter:image"]);
    const bodyText = (document.body && document.body.innerText ? document.body.innerText : "").replace(/\s+/g, " ");
    return {
      title: title || `TikTok Shop 商品 ${pid}`,
      summary: "",
      url,
      source_name: "TikTok Shop 浏览器采集",
      source_type: "manual",
      category: "综合趋势",
      market: "BR",
      language: "pt-BR",
      keywords: [currentTerm()].filter(Boolean),
      price: extractPrice(bodyText),
      currency: detectCurrency({ _s: bodyText.slice(0, 400) }),
      rating: extractRating(document, bodyText),
      sold_count: extractSold(document, bodyText),
      image_url: image,
      marketplace: "TikTok Shop",
      search_query: currentTerm(),
      marketplace_signal_confidence: "浏览器观察",
      metric_source: "browser-dom-pdp",
      data_source: "extension",
      collected_at: new Date().toISOString(),
    };
  }

  // 列表/搜索页：从页面上的 /pdp/ 卡片链接批量构造。
  function buildDomListItems() {
    const found = [];
    const seen = new Set();
    document.querySelectorAll('a[href*="/pdp/"]').forEach((link) => {
      const href = link.href.split("?")[0];
      if (seen.has(href)) return;
      seen.add(href);
      const card = cardFor(link);
      const text = (card.innerText || "").replace(/\s+/g, " ").trim();
      const img = card.querySelector("img");
      found.push({
        title: extractTitle(card, img) || "TikTok Shop 商品",
        summary: "",
        url: href,
        source_name: "TikTok Shop 浏览器采集",
        source_type: "manual",
        category: "综合趋势",
        market: "BR",
        language: "pt-BR",
        keywords: [currentTerm()].filter(Boolean),
        price: extractPrice(text),
        currency: detectCurrency({ _s: text }),
        rating: extractRating(card, text),
        sold_count: extractSold(card, text),
        image_url: bestImageUrl(card),
        marketplace: "TikTok Shop",
        search_query: currentTerm(),
        marketplace_signal_confidence: "浏览器观察",
        metric_source: "browser-dom",
        data_source: "extension",
        collected_at: new Date().toISOString(),
      });
    });
    return found;
  }

  // 当前页的商品清单（只给 /pdp/ 链接 + 商品 id）。
  // popup 的「深挖本页全部」必须按页取目标：storage 里的采集项是跨页累积的，
  // 直接“全选再深挖”会把历史页面的商品一起拖进来。
  function pageProductEntries() {
    const entries = new Map();
    const add = (href, title) => {
      const url = String(href || "").split("?")[0];
      if (!/(\/pdp\/|\/product\/)/.test(url)) return;
      if (entries.has(url)) return;
      const m = url.match(/(\d{10,})/);
      entries.set(url, { url, product_id: m ? m[1] : "", title: title || "" });
    };
    netBuf.forEach((it) => add(it.url, it.title)); // 接口数据里的标题更准，优先入表
    buildDomListItems().forEach((it) => add(it.url, it.title));
    return Array.from(entries.values());
  }

  // ---- 类目页/店铺页都是滚动懒加载：不滚到底，DOM 里只有首屏那 20 来个 /pdp/ 链接 ----
  function pagePdpLinks() {
    const set = new Set();
    document.querySelectorAll('a[href*="/pdp/"],a[href*="/product/"]').forEach((a) => {
      const url = String(a.href || "").split("?")[0];
      if (/(\/pdp\/|\/product\/)/.test(url)) set.add(url);
    });
    return set;
  }

  // 自动滚到底，直到 /pdp/ 链接数连续两轮不再增长（说明整店/整页商品已加载完）。
  // 滚动在页面里自己跑完，不依赖 popup 一直开着；下一批深挖仍由 popup 驱动，关掉再点会从断处续抓。
  async function expandPage(options) {
    const opts = options || {};
    const maxRounds = Math.max(1, Math.min(Number(opts.maxRounds) || 30, 120));
    const pauseMs = Math.max(250, Math.min(Number(opts.pauseMs) || 800, 3000));
    let previous = pagePdpLinks().size;
    let stable = 0;
    let rounds = 0;
    for (; rounds < maxRounds && stable < 2; rounds++) {
      window.scrollTo(0, document.body.scrollHeight);
      await new Promise((resolve) => setTimeout(resolve, pauseMs));
      const current = pagePdpLinks().size;
      if (current > previous) {
        previous = current;
        stable = 0;
      } else {
        stable++;
      }
    }
    return { ok: true, rounds, links: previous, exhausted: stable >= 2, store: isStorePage() };
  }

  // 用户点「采集当前页」时才落库：详情页取主商品（优先用接口缓冲里更全的那条），列表页取 DOM 卡片 + 接口缓冲（按商品 id 去重）。
  async function harvestDom() {
    let items;
    if (isPdp()) {
      const pid = currentProductId();
      const netMain = pid ? netBuf.filter((it) => (it.url || "").includes(pid)) : [];
      items = netMain.length ? netMain : [buildPdpItem()];
    } else {
      const netIds = new Set(netBuf.map((it) => ((it.url || "").match(/(\d{10,})/) || [])[1]).filter(Boolean));
      const dom = buildDomListItems().filter((it) => { const m = (it.url || "").match(/(\d{10,})/); return !(m && netIds.has(m[1])); });
      items = dom.concat(netBuf);
    }
    return mergeItems(items.filter(Boolean));
  }

  // ---- 与 popup / background 通信 ----
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    (async () => {
      if (msg && msg.type === "harvestDom") {
        sendResponse(await harvestDom());
      } else if (msg && msg.type === "getCaptured") {
        const data = await chrome.storage.local.get(STORE_KEY);
        const items = Object.values(data[STORE_KEY]?.items || {});
        sendResponse({ items, updatedAt: data[STORE_KEY]?.updatedAt || 0 });
      } else if (msg && msg.type === "clearCaptured") {
        await chrome.storage.local.remove(STORE_KEY);
        sendResponse({ ok: true });
      } else if (msg && msg.type === "pageKind") {
        sendResponse({ pdp: isPdp(), store: isStorePage(), pid: currentProductId(), url: location.href });
      } else if (msg && msg.type === "expandPage") {
        // 一键抓本页：先把懒加载的商品全部滚出来，再由 popup 取清单、逐个进详情页。
        sendResponse(await expandPage(msg));
      } else if (msg && msg.type === "pageItems") {
        // 详情页只有一个主商品，同样按清单返回，保证两条入口行为一致。
        sendResponse({
          pdp: isPdp(),
          url: location.href,
          items: isPdp()
            ? [{ url: location.href.split("?")[0], product_id: currentProductId(), title: clean(document.title) }]
            : pageProductEntries(),
        });
      } else {
        sendResponse({ error: "unknown_message" });
      }
    })();
    return true; // 异步响应
  });

  // 不再进入页面自动采集；仅当用户点「采集当前页」（popup 发 harvestDom 消息）时才落库。
})();
