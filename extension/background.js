// background.js —— MV3 service worker。
// 1) upload：把采集到的商品以 JSON 形式 POST 到本地看板 /api/imports/upload。
//    扩展 service worker 拥有 host_permissions，可绕过页面 CORS（看板未配置 CORS 也能通）。
// 2) openSearch：按关键词打开 TikTok Shop 搜索页，方便你边逛边采。
const DEFAULT_BASE = "http://127.0.0.1:8000";

async function baseUrl() {
  const { overrideBaseUrl } = await chrome.storage.local.get("overrideBaseUrl");
  const raw = (overrideBaseUrl || DEFAULT_BASE).replace(/\s+/g, "");
  return raw.replace(/\/+$/, "") || DEFAULT_BASE;
}

async function uploadRows(rows) {
  const list = Array.isArray(rows) ? rows.filter((r) => r && (r.title || r.url)) : [];
  if (!list.length) return { ok: false, message: "没有可上传的商品" };
  const base = await baseUrl();
  const term = (list[0].search_query || "select").replace(/[^A-Za-z0-9]+/g, "-").slice(0, 24) || "select";
  const filename = `tiktok-shop-${term}-${Date.now()}.json`;
  try {
    const resp = await fetch(`${base}/api/imports/upload`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename, content: JSON.stringify(list, null, 2) }),
    });
    const text = await resp.text();
    if (!resp.ok) return { ok: false, message: `看板返回 ${resp.status}：${text.slice(0, 160)}` };
    let data = {};
    try { data = JSON.parse(text); } catch (_) { /* 忽略 */ }
    return { ok: true, message: data.message || `已上传 ${list.length} 条到本地看板`, filename: data.filename || filename };
  } catch (err) {
    return { ok: false, message: `连不上本地看板（${base}）：${err.message}。请先在项目根目录运行 python run.py` };
  }
}

function searchUrl(term) {
  const t = encodeURIComponent(String(term || "").trim());
  // TikTok Shop 网页版搜索路径可能随改版变化；打不开时直接在浏览器地址栏搜索即可，插件仍会被动采集。
  return `https://shop.tiktok.com/search?q=${t}`;
}

// ---- 批量上传模板（依赖本地后端）----
// 可用模板（品类纵向）：从后端 config/tk_templates/ 目录枚举，供插件下拉切换。
async function fetchTemplates() {
  const base = await baseUrl();
  try {
    const resp = await fetch(`${base}/api/tk-bulk/templates`);
    if (!resp.ok) return { ok: false, message: `后端返回 ${resp.status}` };
    const data = await resp.json();
    return { ok: true, templates: data.templates || [] };
  } catch (err) {
    return { ok: false, message: `连不上后端（${base}）：${err.message}` };
  }
}

// 类目：从后端指定纵向模板加载允许的类目（与店铺实际模板同步，避免前端写死）。
async function fetchCategories(template) {
  const base = await baseUrl();
  const q = template ? `?template=${encodeURIComponent(template)}` : "";
  try {
    const resp = await fetch(`${base}/api/tk-bulk/categories${q}`);
    if (!resp.ok) return { ok: false, message: `后端返回 ${resp.status}` };
    const data = await resp.json();
    return { ok: true, template: data.template, categories: data.categories || [] };
  } catch (err) {
    return { ok: false, message: `连不上后端（${base}）：${err.message}` };
  }
}

const XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

// 在 service worker 里直接触发浏览器下载（popup 关闭也能完成），返回 downloadId（失败 null）。
function swDownload(dataUrl, filename) {
  return new Promise((resolve) => {
    try {
      chrome.downloads.download({ url: dataUrl, filename, saveAs: false, conflictAction: "uniquify" }, (id) => {
        resolve(chrome.runtime.lastError ? null : id);
      });
    } catch (_) { resolve(null); }
  });
}

// 系统通知（需 icons 图标）；失败静默。
function swNotify(id, title, message) {
  try {
    chrome.notifications.create(id, {
      type: "basic", iconUrl: chrome.runtime.getURL("icons/icon128.png"),
      title, message, priority: 1,
    });
  } catch (_) { /* 忽略 */ }
}

// 导出任务状态持久化到 storage，供 popup 重新打开时恢复进度（关窗不丢）。
const EXPORT_JOB_KEY = "tkshop_export_job";
const EXPORT_STALE_MS = 180000; // running 超过 3 分钟无更新视为已中断
async function setJob(patch) {
  try {
    const data = await chrome.storage.local.get(EXPORT_JOB_KEY);
    const job = Object.assign({ state: "idle" }, data[EXPORT_JOB_KEY] || {}, patch);
    await chrome.storage.local.set({ [EXPORT_JOB_KEY]: job });
    return job;
  } catch (_) { return null; }
}

// service worker 启动时：把上次残留的 running（后台曾重启/崩溃）归为中断，避免界面永远卡在“生成中”。
// 仅当 startedAt 足够旧（>EXPORT_STALE_MS）才重置，以免误杀刚启动的新任务。
(async () => {
  try {
    const data = await chrome.storage.local.get(EXPORT_JOB_KEY);
    const job = data[EXPORT_JOB_KEY];
    if (job && job.state === "running" && job.startedAt && (Date.now() - Date.parse(job.startedAt) > EXPORT_STALE_MS)) {
      await setJob({ state: "error", message: "上次导出被中断（后台已重启），请重试", error: "后台重启导致中断", finishedAt: new Date().toISOString() });
    }
  } catch (_) { /* 忽略 */ }
})();

// 生成可直接上传的 xlsx：POST 到后端，拿到二进制后【在后台直接下载】并弹通知，popup 关闭也能完成；
// 后台下载失败时才回传 base64 供仍开着的 popup 兜底。
async function buildBulkTemplate(msg) {
  const base = await baseUrl();
  await setJob({ state: "running", message: "正在后端生成可上传 Excel（图片重传 OSS）……", startedAt: new Date().toISOString(), finishedAt: null, error: null, filename: null, stats: null });
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 240000); // 240s 硬上限，防后端挂起导致永远 running
    let resp;
    try {
      resp = await fetch(`${base}/api/tk-bulk/build`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ products: msg.products, defaults: msg.defaults, template: msg.template, ...(msg.options || {}) }),
        signal: ctrl.signal,
      });
    } finally {
      clearTimeout(timer);
    }
    if (!resp.ok) {
      let detail = `${resp.status}`;
      try { const j = await resp.json(); detail = j.detail || detail; } catch (_) { /* 忽略 */ }
      await setJob({ state: "error", message: detail, error: detail, finishedAt: new Date().toISOString() });
      swNotify("tkbulk-err", "导出失败", detail);
      return { ok: false, message: detail };
    }
    const buf = await resp.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let bin = "";
    const CHUNK = 0x8000;
    for (let i = 0; i < bytes.length; i += CHUNK) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
    const b64 = btoa(bin);
    let stats = {};
    try { stats = JSON.parse(decodeURIComponent(resp.headers.get("X-Bulk-Stats") || "")); } catch (_) { /* 忽略 */ }
    const cd = resp.headers.get("Content-Disposition") || "";
    const fm = cd.match(/filename="?([^";]+)"?/);
    const filename = fm ? fm[1] : `tiktok-batch-${Date.now()}.xlsx`;
    const downloadId = await swDownload(`data:${XLSX_MIME};base64,${b64}`, filename);
    const written = stats.written != null ? `${stats.written} 条` : "";
    swNotify("tkbulk-done", downloadId != null ? "导出完成，已开始下载" : "导出完成", downloadId != null ? `${filename}${written ? " · " + written : ""}` : "请回插件窗口点下载");
    await setJob({ state: "done", message: downloadId != null ? "已完成并下载" : "已生成", finishedAt: new Date().toISOString(), filename, stats, downloaded: downloadId != null });
    return { ok: true, stats, filename, downloaded: downloadId != null, base64: downloadId != null ? undefined : b64 };
  } catch (err) {
    const aborted = err && (err.name === "AbortError" || /abort/i.test(String(err.message)));
    const m = aborted
      ? "生成超时（>240s）：可能商品/图片过多或代理卡住，请减少选中数量或确认代理后重试"
      : `连不上后端（${base}）：${err.message}。请先在项目根目录运行 python run.py`;
    await setJob({ state: "error", message: m, error: m, finishedAt: new Date().toISOString() });
    swNotify("tkbulk-err", "导出失败", m);
    return { ok: false, message: m };
  }
}

// ---- 深度抓取：用当前浏览器会话 fetch 商品详情页（PDP），解析内嵌商品 JSON ----
// 走 fetch(credentials:"include") 会带上你已登录的 cookie，并复用浏览器真实出口/IP，
// 比后端裸抓可靠得多。只读取页面上本来就能看到的数据，不碰账号信息。
const PDP_IMG = /(ibyteimg\.com|tiktokcdn|bytetcdn|byteimg|p\d{2}-|\.webp|\.jpg|\.jpeg|\.png)/i;
const PDP_BADGE = /flash[_-]?sale|flash[_-]?icon|bolt|lightning|_icon\.|[-\/]icon[-\/.]|badge|placeholder|default[-_]?img|no[-_]?image|live[-_]?icon|watermark|avatar|sprite|loading/i;
const PDP_BLOCK = /security check|oec-ttweb-captcha|captcha-config|tiktok_web_login|are you a robot|unusual traffic|访问验证|安全校验/i;

function numOr(v) {
  if (v == null) return null;
  if (typeof v === "number") return v;
  const n = parseFloat(String(v).replace(/[^\d.]/g, ""));
  return Number.isFinite(n) ? n : null;
}

function collectImageUrls(node, out, depth = 0) {
  if (depth > 14 || node == null) return;
  if (Array.isArray(node)) { for (const el of node) collectImageUrls(el, out, depth + 1); return; }
  if (typeof node === "object") {
    for (const v of Object.values(node)) {
      if (typeof v === "string") {
        let u = v;
        if (u.startsWith("//")) u = "https:" + u;
        if (/^https?:\/\//.test(u) && PDP_IMG.test(u) && !PDP_BADGE.test(u)) out.add(u.trim());
      } else collectImageUrls(v, out, depth + 1);
    }
  }
}

// 提取页面里所有内嵌商品 JSON：除了 <script id="__…">（单/双引号、任意属性顺序），
// 还兼容无 id 但内容像路由数据的块，以及 window.__X__ = {...} 赋值形式。
function extractEmbeddedJsons(html) {
  const datas = [];
  const seen = new Set();
  const push = (data) => {
    try { seen.add(JSON.stringify(data).slice(0, 200)); } catch (_) { return; }
    datas.push(data);
  };
  const re = /<script\b[^>]*>([\s\S]*?)<\/script>/gi;
  let m;
  while ((m = re.exec(html))) {
    const blob = (m[1] || "").trim();
    if (!blob) continue;
    let parsed = null;
    if (blob[0] === "{" || blob[0] === "[") {
      try { parsed = JSON.parse(blob); } catch (_) { /* 非纯 JSON */ }
    }
    if (!parsed) {
      // window.__X__ = {…}; 形式：从第一个 { 截到最后一个 } 再试
      const eq = blob.indexOf("=");
      const s = blob.indexOf("{");
      const e = blob.lastIndexOf("}");
      if (eq > -1 && eq < 80 && s > -1 && e > s) {
        try { parsed = JSON.parse(blob.slice(s, e + 1)); } catch (_) { /* 跳过 */ }
      }
    }
    if (!parsed) continue;
    push(parsed);
  }
  return datas;
}

// 递归找出商品对象（含 product_id + title 且有 sku/价格/图/评分任一细节）。
// 兼容 TikTok 双重编码：商品 JSON 常被转义成字符串嵌在外层对象里，遇到就再 parse 一层。
function findProductObjects(node, sink, depth = 0) {
  if (depth > 16 || node == null) return;
  if (typeof node === "string") {
    const t = node.trim();
    if (t.length > 120 && (t[0] === "{" || t[0] === "[") && /product_id|sku_info|"title"|"image"/.test(t)) {
      try { findProductObjects(JSON.parse(t), sink, depth + 1); } catch (_) { /* 非 JSON 字符串 */ }
    }
    return;
  }
  if (Array.isArray(node)) { for (const el of node) findProductObjects(el, sink, depth + 1); return; }
  if (typeof node === "object") {
    const pid = node.product_id ?? node.main_product_id ?? node.productId ?? node.id;
    const title = node.title ?? node.product_name ?? node.subject ?? node.name;
    if (pid && title && String(pid).length >= 6 && (node.sku_info || node.product_price_info || node.image || node.rate_info || node.images || node.price || node.skus || node.sale_props || node.desc_blocks || node.review)) {
      sink.push(node);
      return; // 命中商品对象后不再深入其子结构
    }
    for (const v of Object.values(node)) if (v != null && (typeof v === "object" || typeof v === "string")) findProductObjects(v, sink, depth + 1);
  }
}

function parsePdp(html, url, respStatus) {
  const head = html.slice(0, 4000);
  const hasData = html.includes("__MODERN_ROUTER_DATA__") || html.includes("__UNIVERSAL_DATA");
  if (PDP_BLOCK.test(head) && !hasData) return { blocked: true, url };
  const datas = extractEmbeddedJsons(html);
  const candidates = [];
  for (const d of datas) findProductObjects(d, candidates);
  if (!candidates.length) {
    if (PDP_BLOCK.test(head)) return { blocked: true, url };
    const ids = [];
    const idRe = /<script[^>]*\bid=["']?([^"'\s>]+)/gi;
    let im;
    while ((im = idRe.exec(html)) && ids.length < 12) ids.push(im[1]);
    return {
      blocked: false, url,
      note: "未找到内嵌商品 JSON（可能页面结构变化或被拦）",
      diag: `http=${respStatus} len=${html.length} scripts=[${ids.join(",")}]`,
    };
  }
  // 取信息最全的对象（PDP 详情对象通常最大）
  const product = candidates.sort((a, b) => JSON.stringify(b).length - JSON.stringify(a).length)[0];
  return shapeFromProduct(product, url);
}

// 从 desc_blocks 等块结构里抽取纯文本（只认 text/description/content/plain_text 字段，避免噪声）。
function collectDescText(node, out, depth = 0) {
  if (depth > 8 || node == null) return;
  if (Array.isArray(node)) { for (const el of node) collectDescText(el, out, depth + 1); return; }
  if (typeof node === "object") {
    for (const [k, v] of Object.entries(node)) {
      if ((k === "text" || k === "description" || k === "content" || k === "plain_text") && typeof v === "string" && v.trim()) out.push(v.trim());
      else if (v && typeof v === "object") collectDescText(v, out, depth + 1);
    }
  }
}

// 详情页面上常常不渲染卖家信息（没店铺入口），但内嵌 JSON 里一般带 seller_info / seller：
// 店铺 id、账号 unique_id 等。把这类字段全部扒下来，才能判断能否拼出网页版店铺地址。
const SELLER_KEY_RE = /seller|shop|store|account|unique_id|official|showcase|creator|brand/i;

function collectSellerHints(node, path, out, depth) {
  if (depth > 14 || node == null || out.length >= 120) return;
  if (typeof node === "string") {
    const s = node.trim();
    // TikTok 常把内层结构再编码成字符串（双重 JSON），不二次解开就会整段错漏
    if (s.length > 100 && (s[0] === "{" || s[0] === "[")) {
      try {
        collectSellerHints(JSON.parse(s), path + "~json", out, depth + 1);
      } catch (_) { /* 不是 JSON 字符串 */ }
    }
    return;
  }
  if (Array.isArray(node)) {
    node.slice(0, 3).forEach((v, i) => collectSellerHints(v, `${path}[${i}]`, out, depth + 1));
    return;
  }
  if (typeof node === "object") {
    // seller / seller_info / shop_info 这类卖家对象里的字段名常常很普通（name、product_count），
    // 按关键词筛会漏掉最关键的店铺名与整店在售数，所以进了卖家对象就全部收下。
    const underSeller = /(^|\.)(seller|seller_info|shop|shop_info|store|store_info)(~json)?(\[\d+\])?$/.test(path);
    for (const [key, value] of Object.entries(node)) {
      const p = path ? `${path}.${key}` : key;
      const scalar = typeof value === "string" || typeof value === "number" || typeof value === "boolean";
      if (scalar && (underSeller || SELLER_KEY_RE.test(key))) out.push(`${p}=${value}`);
      collectSellerHints(value, p, out, depth + 1);
    }
  }
}

// 账号名（unique_id）是网页店铺页唯一能用的入口；纯数字的 id 拼不出地址。
// 实测 PDP 里只给 seller_id + aweme:// 的 App 店铺链接，没有 unique_id；
// 但 seller.name 常常就是商家 TikTok 账号名（如 casora.br），拿它去试 www.tiktok.com/@名字 是最现实的一条。
function pickStoreHandle(hints, sellerName) {
  for (const h of hints || []) {
    const m = String(h).match(/(?:official_account_unique_id|unique_id)=([^=]+)$/i);
    if (m) {
      const value = String(m[1]).trim();
      if (value && value.length >= 2 && !/^\d+$/.test(value)) return value;
    }
  }
  const name = String(sellerName || "").trim();
  if (/^[A-Za-z0-9._]{3,24}$/.test(name) && /[a-z]/.test(name)) return name;
  return "";
}

// 把商品对象成型为深度抓取结果（fetch 解析与标签页 DOM 读取共用）。
// 兼容两套 schema：列表页(product_price_info/image/sku_info/rate_info/seller_info) 与 PDP(price/images/skus/review/seller/desc_blocks)。
function shapeFromProduct(product, url) {
  const priceInfo = product.product_price_info || product.price || {};
  const sold = product.sold_count ?? (product.sold_info || {}).sold_count;
  const rate = product.rate_info || product.review || {};
  const seller = product.seller_info || product.seller || {};
  const shop = seller.shop_name || seller.name || seller.store_name || "";
  const imgSet = new Set();
  const urlList = (product.image || {}).url_list;
  if (Array.isArray(urlList)) for (const u of urlList) imgSet.add(String(u).trim());
  if (Array.isArray(product.images)) for (const im of product.images) {
    if (typeof im === "string") imgSet.add(im.trim());
    else if (im && Array.isArray(im.url_list)) for (const u of im.url_list) imgSet.add(String(u).trim());
  }
  collectImageUrls(product.images ?? product.product_images ?? product.image ?? {}, imgSet);
  let description = String(product.description ?? (product.desc_info && product.desc_info.description) ?? (product.product_description && product.product_description.text) ?? "");
  if (!description && Array.isArray(product.desc_blocks)) {
    const parts = [];
    collectDescText(product.desc_blocks, parts);
    description = parts.join("\n");
  }
  const skuInfo = Array.isArray(product.sku_info) ? product.sku_info : (Array.isArray(product.skus) ? product.skus : []);
  const sellerHints = [];
  collectSellerHints(product, "", sellerHints, 0);
  const sellerObject = (product.seller_info || product.seller || product.shop_info || product.store_info || {});
  const storeHandle = pickStoreHandle(sellerHints, shop);
  const shopProductCount = numOr((sellerObject || {}).product_count);
  const skus = skuInfo.map((s) => {
    const specs = (s.spec_details || s.specs || s.spec_paths || []).map((sp) => {
      const n = sp.name || sp.spec_name || sp.property_name || sp.prop_name || "";
      const v = sp.value || sp.spec_value_name || sp.value_name || sp.prop_value || "";
      return v ? `${n ? n + ": " : ""}${v}` : "";
    }).filter(Boolean);
    const spi = s.sku_price_info || s.price_info || {};
    let rawPrice = s.sku_price ?? s.price ?? spi.sale_price ?? spi.sale_price_format;
    if (rawPrice && typeof rawPrice === "object") rawPrice = rawPrice.sale_price_decimal ?? rawPrice.sale_price_format ?? rawPrice.sale_price ?? rawPrice.price;
    return {
      sku_id: String(s.sku_id ?? s.id ?? s.skuId ?? ""),
      spec: specs.join(" / ") || String(s.sku_name ?? s.name ?? ""),
      price: numOr(rawPrice),
      stock: s.stock ?? s.sku_stock ?? s.total_stock ?? s.quantity ?? null,
    };
  });
  return {
    blocked: false,
    url,
    product_id: String(product.product_id ?? product.id ?? ""),
    title: String(product.title || "").trim(),
    price: numOr(priceInfo.sale_price_decimal ?? priceInfo.sale_price_format ?? priceInfo.min_sku_price ?? priceInfo.price),
    price_max: numOr(priceInfo.max_sku_price),
    currency: String(priceInfo.currency_name || priceInfo.currency || ""),
    sold_count: numOr(sold),
    rating: numOr(rate.score ?? rate.product_rating ?? rate.rating ?? rate.avg_rating ?? rate.average_rating),
    review_count: numOr(rate.review_count ?? rate.total ?? rate.count ?? rate.total_count),
    shop_name: String(shop),
    description,
    images: Array.from(imgSet),
    skus,
    sku_count: skus.length,
    // 页面不展示但 JSON 里有的卖家线索：导出后能直接判断拼不拼得出店铺页。
    seller_hints: sellerHints,
    seller_info: sellerObject,
    store_handle: storeHandle,
    store_url: storeHandle ? `https://www.tiktok.com/@${encodeURIComponent(storeHandle)}` : "",
    shop_product_count: shopProductCount,
    product_raw: product,
    detail_at: new Date().toISOString(),
  };
}

// 兜底：fetch 拿不到时，从浏览器里已打开的详情页标签 DOM 直接读内嵌 JSON（用户会话渲染的页面必有数据）。
async function readFromOpenTab(productId) {
  if (!productId) return null;
  try {
    const tabs = await chrome.tabs.query({ url: "https://shop.tiktok.com/*" });
    const hit = tabs.find((t) => t.id && /\/(pdp|product)\/\d/.test(t.url || "") && (!productId || t.url.includes(productId)));
    if (!hit) return null;
    const [inj] = await chrome.scripting.executeScript({
      target: { tabId: hit.id },
      func: () => Array.from(document.querySelectorAll("script"))
        .map((s) => (s.textContent || "").trim())
        .filter((x) => x.length > 5000 && x[0] === "{")
        .slice(0, 3),
    });
    const blobs = inj && inj.result;
    if (!blobs || !blobs.length) return null;
    for (const blob of blobs) {
      try {
        const candidates = [];
        findProductObjects(JSON.parse(blob), candidates);
        if (candidates.length) return candidates.sort((a, b) => JSON.stringify(b).length - JSON.stringify(a).length)[0];
      } catch (_) { /* 非纯 JSON 块跳过 */ }
    }
    return null;
  } catch (_) {
    return null;
  }
}

function normDetailKey(u) {
  return String(u || "").split("?")[0];
}

// urls / productIds 按下标配对；options: { max 单条消息最多抓几个, delay 单请求间隔 ms, skipUrls 已富化要跳过的 }
// popup 侧按批多次调用，每次只抓一小批就返回，避免 MV3 service worker 空闲被回收后整批详情丢失。
async function deepFetchUrls(urls, productIds, options) {
  const opts = options || {};
  const maxCount = Math.max(1, Math.min(Number(opts.max) || 40, 200));
  const gapMs = Math.max(150, Math.min(Number(opts.delay) || 500, 5000));
  const skip = new Set((Array.isArray(opts.skipUrls) ? opts.skipUrls : []).map(normDetailKey));
  const ids = Array.isArray(productIds) ? productIds : [];
  const targets = [];
  (Array.isArray(urls) ? urls : []).forEach((u, i) => {
    if (typeof u !== "string" || !/(\/pdp\/|\/product\/)/.test(u)) return;
    if (skip.has(normDetailKey(u))) return;
    targets.push({ url: u, productId: String(ids[i] || "").trim() });
  });
  if (!targets.length) {
    return { ok: false, skipped: skip.size, message: skip.size ? "本页商品的详情都已经抓过了，无需重复" : "选中的商品没有可用的详情页链接（/pdp/）" };
  }
  const list = targets.slice(0, maxCount);
  const results = [];
  for (let i = 0; i < list.length; i++) {
    const url = list[i].url;
    let res = null;
    try {
      const resp = await fetch(url, { credentials: "include", headers: { "Accept-Language": "pt-BR,en;q=0.8" } });
      const html = await resp.text();
      res = parsePdp(html, url, resp.status);
    } catch (err) {
      res = { blocked: false, url, error: err.message };
    }
    // fetch 路径没解析到商品 → 改从已打开的标签页 DOM 读（浏览器会话渲染的页面一定有数据）。
    if (!res.blocked && !res.product_id) {
      const raw = await readFromOpenTab(list[i].productId || (url.match(/\/pdp\/(\d+)/) || [])[1] || "");
      if (raw) {
        res = { ...res, ...shapeFromProduct(raw, url), note: undefined };
      }
    }
    results.push(res);
    if (i < list.length - 1) await new Promise((r) => setTimeout(r, gapMs)); // 逐条轻退避，降低触发风控概率
  }
  return { ok: true, results, requested: targets.length, fetched: list.length, skipped: skip.size, truncated: Math.max(0, targets.length - list.length) };
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    if (msg && msg.type === "upload") {
      sendResponse(await uploadRows(msg.rows));
    } else if (msg && msg.type === "deepFetch") {
      sendResponse(await deepFetchUrls(msg.urls, msg.productIds, msg.options));
    } else if (msg && msg.type === "openSearch") {
      await chrome.tabs.create({ url: searchUrl(msg.term) });
      sendResponse({ ok: true });
    } else if (msg && msg.type === "getTemplates") {
      sendResponse(await fetchTemplates());
    } else if (msg && msg.type === "getCategories") {
      sendResponse(await fetchCategories(msg.template));
    } else if (msg && msg.type === "bulkTemplate") {
      sendResponse(await buildBulkTemplate(msg));
    } else if (msg && msg.type === "getBase") {
      sendResponse({ base: await baseUrl() });
    } else {
      sendResponse({ ok: false, message: "unknown_message" });
    }
  })();
  return true;
});
