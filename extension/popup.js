// popup.js —— 控制面板：读采集结果、勾选、深度抓取详情、上传/导出。
const STORE_KEY = "tkshop_captured";
const SELECT_KEY = "tkshop_selected";
const DETAIL_KEY = "tkshop_detail";
const EXPORT_JOB_KEY = "tkshop_export_job"; // 后台写入的导出任务状态（关窗后重开可恢复）

// 预设类目：点击打开搜索页。PT-BR 面向巴西市场，另附英文常见叫法。
const PRESETS = [
  { label: "T恤 · camiseta", term: "camiseta" },
  { label: "T恤 · t-shirt", term: "t-shirt" },
  { label: "露脐装 · blusa cropped", term: "blusa cropped" },
  { label: "露脐装 · crop top", term: "crop top" },
  { label: "瑜伽服 · conjunto de yoga", term: "conjunto de yoga" },
  { label: "瑜伽服 · yoga set", term: "yoga set" },
];

// 富导出 CSV 列（列表字段 + 深度抓取字段合并展平）
const EXPORT_COLUMNS = [
  "title", "url", "product_id", "shop_name", "price", "price_max", "currency",
  "sold_count", "rating", "review_count", "sku_count", "images_count", "images",
  "skus", "description", "status", "search_query", "collected_at", "detail_at",
];

// —— TikTok 商家后台「批量上传」官方模板（Template 表 32 列，数据从第 7 行起）——
const TK_COLS = ["category","brand","product_name","product_description","main_image","image_2","image_3","image_4","image_5","image_6","image_7","image_8","image_9","gtin_type","gtin_code","property_name_1","property_value_1","property_1_image","property_name_2","property_value_2","parcel_weight","parcel_length","parcel_width","parcel_height","delivery","price","quantity","seller_sku","minimum_order_quantity","maximum_order_quantity","cumulative_order_quantity","size_chart"];
// 第 2 行配置（模板版本/模式），TikTok 解析依赖，原样复刻（以后端真实模板为准；此处仅前端回退用）。
const TK_CONFIG = ["V5.0.2","create_product","metric","category_v2","","021792199861532fdbddc5300310b040000000000000015d53e74","normal_file","TikTok Shop (0)","","","","","","","","","","","","","","","","","","","","","","",""];
const TK_LABELS = ["类目","品牌","商品名称","商品描述","主图","图片 2","图片 3","图片 4","图片 5","图片 6","图片 7","商品图片 8","商品图片 9","商品识别码类型","商品识别码","主要变体名称（主题）","主要变体值（选项）","主要变体图片 1","次要变体名称（主题）","次要变体值（选项）","包裹重量(g)","包裹长度(cm)","包裹宽度(cm)","包裹高度(cm)","物流方式","零售价（本地币种）","数量","商家 SKU","每单最低可购买量","每单最高可购买量","每位客户可购买总量","尺码表"];
const TK_REQ = ["必填","选填","必填","必填","必填","选填","选填","选填","选填","选填","选填","选填","选填","选填","选填","依条件必填","依条件必填","选填","依条件必填","选填","必填","依条件必填","依条件必填","依条件必填","选填","必填","必填","选填","选填","选填","选填","依条件必填"];
// 官方类目清单（仅作后端不可达时的前端回退；正常由 /api/tk-bulk/categories 从店铺模板动态加载）。
const TK_CATEGORIES = [["男士上装/马甲和背心","601194"],["男士上装/男士衬衫","601195"],["男士下装/男士短裤","601196"],["男士上装/男士夹克与风衣","601197"],["男士下装/男士牛仔裤","601202"],["男士套装与连体衣/男装套装","601210"],["男士上装/男士卫衣","601213"],["男士套装与连体衣/男士西服套装","601216"],["男士下装/男士长裤","601218"],["男士上装/男士毛衣与针织衫","601223"],["男士上装/男士T恤","601226"],["男士睡衣和家居服/男士连体睡衣","803344"],["男士套装与连体衣/男士连体衣","840840"],["男士特殊服饰/男士变装服饰","840968"],["男士特殊服饰/男士工作服","841096"],["男士特殊服饰/男士传统服饰","841224"],["男士内衣/男士内裤","841352"],["男士内衣/男士内穿背心","841480"],["男士内衣/男士保暖内衣","841608"],["男士内衣/男士袜子","841736"],["男士睡衣和家居服/睡衣","841864"],["男士睡衣和家居服/睡袍、浴袍","841992"],["男士睡衣和家居服/睡裙","842120"],["男士上装/男士背心","960648"],["男士上装/男士Polo衫","960776"]];
const TK_TITLE_MAX = 250; // 模板建议 <300，留余量
// “批量上传默认值”面板留空时的默认（零售价/重量g/库存/包裹长宽高cm/尺码表 URL）。
const TK_DEFAULTS = { price: 59.9, weight: 250, quantity: 999, length: 30, width: 20, height: 2, sizeChart: "https://img-agentos.oss-ap-southeast-1.aliyuncs.com/agentos/shared/size-charts/mens-tshirt-size-chart.png" };

function numOrNull(v) { const n = parseFloat(String(v == null ? "" : v).trim()); return Number.isFinite(n) ? n : null; }
function intOrNull(v) { const n = parseInt(String(v == null ? "" : v).trim(), 10); return Number.isFinite(n) ? n : null; }

// 把采集项按官方 Template 列布局组装成矩阵：第1~4行表头 + 5/6空行 + 第7行起数据。
function buildTkTemplateMatrix(chosen, detail, def) {
  const rows = [TK_COLS.slice(), TK_CONFIG.slice(), TK_LABELS.slice(), TK_REQ.slice(), [], []];
  for (const it of chosen) {
    const d = detail[normUrl(it.url)] || {};
    const title = String(d.title || it.title || "").replace(/\s+/g, " ").trim().slice(0, TK_TITLE_MAX);
    const desc = String(d.description || it.summary || title || "").replace(/\s+/g, " ").trim();
    const imgs = (d.images && d.images.length) ? d.images : (it.image_url ? [it.image_url] : []);
    const pid = String(d.product_id || "").trim();
    const price = def.price != null ? def.price : (d.price != null ? d.price : it.price); // 面板价优先
    const row = new Array(32).fill("");
    row[0] = def.category || "";                 // category 必填
    row[1] = def.brand || "无品牌";               // brand
    row[2] = title;                               // product_name 必填
    row[3] = desc;                                // product_description 必填
    row[4] = imgs[0] || "";                       // main_image 必填
    for (let i = 1; i < Math.min(imgs.length, 9); i++) row[4 + i] = imgs[i]; // image_2..image_9
    row[20] = def.weight != null ? def.weight : ""; // parcel_weight 必填
    row[21] = def.length != null ? def.length : ""; // parcel_length
    row[22] = def.width != null ? def.width : "";   // parcel_width
    row[23] = def.height != null ? def.height : ""; // parcel_height
    row[25] = price != null ? price : "";           // price 必填
    row[26] = def.quantity != null ? def.quantity : ""; // quantity 必填
    row[27] = pid;                                // seller_sku
    row[31] = def.size_chart || "";               // size_chart
    rows.push(row);
  }
  return rows;
}

const $ = (id) => document.getElementById(id);

// 与 content.js 一致的取键方式，保证选中状态稳定对齐采集项
function keyOf(item) {
  if (!item) return "";
  return (item.url || `${item.title}|${item.price ?? ""}|${item.sold_count ?? ""}`).toLowerCase();
}
function normUrl(u) {
  return String(u || "").split("?")[0];
}
function esc(v) {
  return v == null ? "" : String(v);
}
function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}
function csvCell(v) {
  if (Array.isArray(v)) v = v.join("|");
  const s = v == null ? "" : String(v);
  if (/[",\n]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}
function toCsv(rows, columns) {
  const head = columns.join(",");
  const body = rows.map((r) => columns.map((c) => csvCell(r[c])).join(","));
  return head + "\r\n" + body.join("\r\n");
}

async function loadCaptured() {
  const data = await chrome.storage.local.get(STORE_KEY);
  const map = data[STORE_KEY]?.items || {};
  return Object.values(map).sort((a, b) => (b.sold_count || 0) - (a.sold_count || 0));
}
async function loadSelection() {
  const data = await chrome.storage.local.get(SELECT_KEY);
  return new Set(Object.keys(data[SELECT_KEY] || {}));
}
async function saveSelection(sel) {
  const obj = {};
  for (const k of sel) obj[k] = 1;
  await chrome.storage.local.set({ [SELECT_KEY]: obj });
}
async function loadDetail() {
  const data = await chrome.storage.local.get(DETAIL_KEY);
  return data[DETAIL_KEY] || {};
}

// 合并列表项 + 深度抓取详情为一条扁平行
function buildRow(item, detail) {
  const d = detail[normUrl(item.url)] || null;
  return {
    title: d && d.title ? d.title : item.title,
    url: item.url,
    product_id: d ? d.product_id || "" : "",
    shop_name: d ? d.shop_name || "" : "",
    price: d && d.price != null ? d.price : item.price,
    price_max: d ? d.price_max ?? null : null,
    currency: (d && d.currency) || item.currency || "",
    sold_count: d && d.sold_count != null ? d.sold_count : item.sold_count,
    rating: d && d.rating != null ? d.rating : item.rating,
    review_count: d && d.review_count != null ? d.review_count : item.review_count,
    sku_count: d ? d.sku_count || 0 : 0,
    images_count: d ? (d.images || []).length : item.image_url ? 1 : 0,
    images: d ? (d.images || []).join(" | ") : item.image_url || "",
    skus: d ? (d.skus || []).map((s) => [s.spec, s.price != null ? `价${s.price}` : "", s.stock != null ? `存${s.stock}` : ""].filter(Boolean).join(" @ ")).join(" ; ") : "",
    description: d ? String(d.description || "").replace(/\s+/g, " ").trim() : item.summary || "",
    status: d ? (d.blocked ? "被拦" : (d.product_id ? "已富化" : (d.error ? "抓取失败:" + d.error : (d.note || "未解析")))) : "仅列表",
    search_query: item.search_query || "",
    collected_at: item.collected_at || "",
    detail_at: d ? d.detail_at || "" : "",
    // 上传看板用的原字段（保持与既有采集行兼容）
    source_name: item.source_name,
    source_type: item.source_type,
    category: item.category,
    market: item.market,
    language: item.language,
    keywords: item.keywords,
    marketplace: item.marketplace,
    data_source: item.data_source,
    image_url: d && d.images && d.images[0] ? d.images[0] : item.image_url,
  };
}
// JSON 导出额外带上 SKU 明细、原始商品对象、以及保留换行的描述（description_raw，供后端生成上传模板）
function buildJsonRow(item, detail) {
  const row = buildRow(item, detail);
  const d = detail[normUrl(item.url)];
  if (d) {
    if (d.images) row.images_full = d.images;
    if (d.skus) row.sku_detail = d.skus;
    if (d.product_raw) row.product_raw = d.product_raw;
    if (d.description != null) row.description_raw = String(d.description);
    // 页面上看不到的卖家线索（店铺 id / 账号 unique_id / 可拼出的店铺地址），随导出带走便于核对
    if (d.seller_hints && d.seller_hints.length) row.seller_hints = d.seller_hints.join(" ; ");
    if (d.store_handle) row.store_handle = d.store_handle;
    if (d.store_url) row.store_url = d.store_url;
    if (d.shop_product_count != null) row.shop_product_count = d.shop_product_count;
  }
  if (!row.description_raw) row.description_raw = String(item.summary || "");
  return row;
}

let SEL = new Set();
let DETAIL = {};
let LAST_ITEMS = [];

function updateSelCount() {
  $("selCount").textContent = String(SEL.size);
  $("deepFetch").disabled = SEL.size === 0;
  const all = LAST_ITEMS.length > 0 && LAST_ITEMS.every((it) => SEL.has(keyOf(it)));
  $("selAll").checked = all;
}

// 根据后台导出任务状态渲染进度（重开 popup 时恢复）。
function renderExportJob(job) {
  if (!job || job.state === "idle") return;
  const btn = $("exportXlsx");
  if (job.state === "running") {
    if (btn) btn.disabled = true;
    setStatus((job.message || "导出进行中……") + "（可关闭本窗口，完成后会弹通知）", "");
  } else if (job.state === "done") {
    if (btn) btn.disabled = false;
    const st = job.stats || {};
    const parts = [`已写入 ${st.written ?? "?"} 条`];
    if (st.skipped_no_image) parts.push(`${st.skipped_no_image} 条无图跳过`);
    if (st.image_failures) parts.push(`${st.image_failures} 张图重传失败`);
    const bad = st.image_failures || st.skipped_no_image;
    setStatus(`导出完成：${job.filename || ""}（${parts.join("，")}）`, bad ? "err" : "ok");
  } else if (job.state === "error") {
    if (btn) btn.disabled = false;
    setStatus("导出失败：" + (job.error || job.message || "未知"), "err");
  }
}

function renderList(items) {
  LAST_ITEMS = items;
  $("count").textContent = String(items.length);
  const list = $("list");
  list.innerHTML = "";
  const frag = document.createDocumentFragment();
  for (const it of items) {
    const k = keyOf(it);
    const d = DETAIL[normUrl(it.url)];
    const li = document.createElement("li");
    const price = it.price != null ? `${esc(it.currency) || "¤"} ${it.price}` : "—";
    const sold = it.sold_count != null ? `已售 ${it.sold_count}` : "";
    const rating = it.rating != null ? `评分 ${it.rating}` : "";
    let mark = "";
    if (d) {
      const marks = [];
      if (d.store_handle) marks.push(`🏪 @${escapeHtml(String(d.store_handle).slice(0, 18))}`);
      else if (d.seller_hints && d.seller_hints.length) marks.push(`卖家线索 ${d.seller_hints.length}`);
      if (d.shop_product_count != null) marks.push(`在售 ${d.shop_product_count} 款`);
      const store = marks.length ? ` · ${marks.join(" · ")}` : "";
      mark = d.blocked
        ? `<span class="warn">🚫 被风控拦截</span>`
        : (d.product_id
          ? `<span class="enriched">🔎 已富化 · 图${(d.images || []).length} · SKU${d.sku_count || 0}${store || (d.shop_name ? " · " + escapeHtml(String(d.shop_name).slice(0, 14)) : "")}</span>`
          : `<span class="warn">⚠ ${escapeHtml((d.error || d.note || "未解析") + (d.diag ? " · " + d.diag : ""))}</span>`);
    }
    li.innerHTML =
      `<span class="ck"><input type="checkbox" data-key="${escapeHtml(k)}"${SEL.has(k) ? " checked" : ""} /></span>` +
      `<div class="cbody">` +
      `<span class="t">${escapeHtml(it.title || "(无标题)")}</span>` +
      `<span class="m"><span>${escapeHtml(price)}</span>` +
      (sold ? `<span>${escapeHtml(sold)}</span>` : "") +
      (rating ? `<span>${escapeHtml(rating)}</span>` : "") +
      (it.review_count != null ? `<span>评价 ${it.review_count}</span>` : "") +
      `</span>${mark}</div>`;
    frag.appendChild(li);
  }
  list.appendChild(frag);
  list.querySelectorAll("input[type=checkbox]").forEach((cb) => {
    cb.addEventListener("change", (e) => {
      const key = e.target.dataset.key;
      if (e.target.checked) SEL.add(key); else SEL.delete(key);
      saveSelection(SEL);
      updateSelCount();
    });
  });
  updateSelCount();
}

async function refresh() {
  const items = await loadCaptured();
  DETAIL = await loadDetail();
  SEL = await loadSelection();
  renderList(items);
  updatePageKind();
}

async function updatePageKind() {
  const el = $("pageKind");
  if (!el) return;
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const url = tab && tab.url ? tab.url : "";
    if (!/shop\.tiktok\.com/.test(url)) {
      el.textContent = "当前不在 TikTok Shop";
      el.className = "kind";
      return;
    }
    let pdp = null;
    let store = false;
    try {
      const r = await chrome.tabs.sendMessage(tab.id, { type: "pageKind" });
      if (r && typeof r.pdp === "boolean") pdp = r.pdp;
      if (r && r.store) store = true;
    } catch (_) { /* content 未注入时退回 URL 判断 */ }
    if (pdp == null) pdp = /\/(pdp|product)\//.test(url);
    if (pdp) {
      el.textContent = "当前：商品详情页 · 只采主商品";
      el.className = "kind kind-pdp";
    } else if (store) {
      el.textContent = "当前：店铺页 · 可一键抓全店商品+详情";
      el.className = "kind kind-list";
    } else {
      el.textContent = "当前：列表/搜索页 · 批量采集";
      el.className = "kind kind-list";
    }
  } catch (_) {
    el.textContent = "";
  }
}

function setStatus(msg, cls) {
  const el = $("status");
  el.textContent = msg || "";
  el.className = "status" + (cls ? " " + cls : "");
}

function selectedItems() {
  const chosen = LAST_ITEMS.filter((it) => SEL.has(keyOf(it)));
  return chosen.length ? chosen : LAST_ITEMS;
}

function download(filename, text, mime) {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

function downloadBlob(filename, blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

function downloadBase64(filename, b64, mime) {
  const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  downloadBlob(filename, new Blob([bytes], { type: mime || "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }));
}

// 读“批量上传默认值”面板（零售价/重量/库存/长宽高/尺码表留空时回退到 TK_DEFAULTS）。
function readBulkDefaults() {
  const price = numOrNull($("tkPrice") && $("tkPrice").value);
  const quantity = intOrNull($("tkQuantity") && $("tkQuantity").value);
  const weight = numOrNull($("tkWeight") && $("tkWeight").value);
  const length = numOrNull($("tkLength") && $("tkLength").value);
  const width = numOrNull($("tkWidth") && $("tkWidth").value);
  const height = numOrNull($("tkHeight") && $("tkHeight").value);
  const sizeChart = (($("tkSizeChart") && $("tkSizeChart").value) || "").trim();
  return {
    template: ($("tkTemplate") && $("tkTemplate").value) || "",
    category: ($("tkCategory") && $("tkCategory").value) || "",
    brand: (($("tkBrand") && $("tkBrand").value) || "").trim() || "无品牌",
    price: price != null ? price : TK_DEFAULTS.price,
    quantity: quantity != null ? quantity : TK_DEFAULTS.quantity,
    weight: weight != null ? weight : TK_DEFAULTS.weight,
    length: length != null ? length : TK_DEFAULTS.length,
    width: width != null ? width : TK_DEFAULTS.width,
    height: height != null ? height : TK_DEFAULTS.height,
    delivery: (($("tkDelivery") && $("tkDelivery").value) || "").trim(),
    size_chart: sizeChart || TK_DEFAULTS.sizeChart,
  };
}

function fillCategoryOptions(list) {
  const catSel = $("tkCategory");
  if (!catSel) return;
  const prev = catSel.value;
  catSel.innerHTML = "";
  const ph = document.createElement("option");
  ph.value = ""; ph.textContent = "— 选择类目 —";
  catSel.appendChild(ph);
  for (const c of list) {
    const name = typeof c === "string" ? c : c.name;
    const id = typeof c === "string" ? "" : (c.id || "");
    const o = document.createElement("option");
    o.value = name; o.textContent = id ? `${name} (${id})` : name;
    catSel.appendChild(o);
  }
  if (prev) catSel.value = prev;
}

// 按选中模板加载类目：后端可用时取该纵向模板的类目；后端不可用则回退内置男装清单。
async function reloadCategoriesForTemplate(template, fromBackend) {
  if (fromBackend) {
    try {
      const r = await chrome.runtime.sendMessage({ type: "getCategories", template });
      if (r && r.ok && Array.isArray(r.categories)) {
        fillCategoryOptions(r.categories);
        return;
      }
    } catch (_) { /* 后端中途不可用 */ }
    fillCategoryOptions([]);
    return;
  }
  fillCategoryOptions(TK_CATEGORIES.map(([name, id]) => ({ name, id })));
}

// 模板/纵向下拉：优先从后端 config/tk_templates/ 枚举，选中切换时重载类目；后端不可达回退内置。
async function populateTemplates() {
  const tplSel = $("tkTemplate");
  let templates = [];
  let fromBackend = false;
  try {
    const r = await chrome.runtime.sendMessage({ type: "getTemplates" });
    if (r && r.ok && Array.isArray(r.templates) && r.templates.length) {
      templates = r.templates; fromBackend = true;
    }
  } catch (_) { /* 回退 */ }
  if (!templates.length) {
    templates = [{ label: "内置（男装）", category_count: TK_CATEGORIES.length }];
  }
  if (tplSel) {
    tplSel.innerHTML = "";
    for (const t of templates) {
      const o = document.createElement("option");
      o.value = fromBackend ? t.label : "";
      o.textContent = t.category_count != null ? `${t.label}（${t.category_count} 类目）` : t.label;
      tplSel.appendChild(o);
    }
    tplSel.onchange = () => reloadCategoriesForTemplate(tplSel.value, fromBackend);
  }
  await reloadCategoriesForTemplate(tplSel ? tplSel.value : "", fromBackend);
}

async function activeTabId() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab ? tab.id : null;
}

// 深挖公用执行器：分批（每批 DEEP_BATCH 个）交给 service worker 执行，
// 每批完成就落库，中途被风控或后台回收都不会丢已完成部分，再点一次自动续抓。
const DEEP_BATCH = 8;
const DEEP_GAP_MS = 900;

async function runDeepFetch(targets, label) {
  if (!targets.length) return setStatus("没有需要深挖的商品", "err");
  $("deepFetch").disabled = true;
  $("deepPage").disabled = true;
  DETAIL = await loadDetail();
  const batches = [];
  for (let i = 0; i < targets.length; i += DEEP_BATCH) batches.push(targets.slice(i, i + DEEP_BATCH));
  let ok = 0, blocked = 0, failed = 0;
  for (let bi = 0; bi < batches.length; bi++) {
    const batch = batches[bi];
    setStatus(`${label}：第 ${bi + 1}/${batches.length} 批（共 ${batch.length} 个）……已成功 ${ok}、被拦 ${blocked}、未解析 ${failed}`);
    const r = await chrome.runtime.sendMessage({
      type: "deepFetch",
      urls: batch.map((it) => it.url),
      productIds: batch.map((it) => String(it.product_id || "").trim()),
      options: { max: DEEP_BATCH, delay: DEEP_GAP_MS },
    });
    if (!r || !r.ok) {
      await chrome.storage.local.set({ [DETAIL_KEY]: DETAIL });
      await refresh();
      $("deepPage").disabled = false;
      updateSelCount();
      const msg = (r && r.message) || "抓取失败（service worker 可能被回收，重试一次）";
      return setStatus(`${msg}。已富化 ${ok} 个，再点一次会从断处继续（已抓过的自动跳过）`, "err");
    }
    for (const res of r.results) {
      DETAIL[normUrl(res.url)] = res;
      if (res.blocked) blocked++;
      else if (res.product_id) ok++;
      else failed++;
    }
    await chrome.storage.local.set({ [DETAIL_KEY]: DETAIL });
  }
  await refresh();
  $("deepPage").disabled = false;
  updateSelCount();
  const parts = [`成功富化 ${ok} 个`];
  if (blocked) parts.push(`被风控拦截 ${blocked} 个（换更稳的节点或先在浏览器打开过该详情页，再点一次可续抓）`);
  if (failed) parts.push(`未解析 ${failed} 个`);
  setStatus("抓取完成：" + parts.join("，") + "。图/SKU/描述已入本地详情库，可直接导出或上传", ok ? "ok" : "err");
}

async function deepFetchSelected() {
  const chosen = LAST_ITEMS.filter((it) => SEL.has(keyOf(it)));
  if (!chosen.length) return setStatus("先勾选要深挖的商品", "err");
  const withUrl = chosen.filter((it) => it.url && (/\/pdp\//.test(it.url) || /\/product\//.test(it.url)));
  if (!withUrl.length) return setStatus("选中的商品没有详情页链接（/pdp/），无法深挖", "err");
  await runDeepFetch(withUrl.map((it) => ({ url: it.url, product_id: String(it.product_id || "").trim() })), `深挖选中 ${withUrl.length} 个商品`);
}

// 一键抓当前页：类目页/店铺页都是滚动懒加载，先让 content 自己滚到底把商品全部挂出来，
// 再取本页 /pdp/ 清单（而不是用跨页累积的采集项），并跳过 DETAIL 里已有 product_id 的项，
// 只补没抓过的，避免白吃风控额度。
async function deepFetchPage() {
  const id = await activeTabId();
  if (id == null) return setStatus("无法定位当前标签页", "err");
  $("deepPage").disabled = true;
  setStatus("正在滚动加载本页商品（类目页、店铺页首屏只挂 20 来个，要滚到底才是全部）……");
  try {
    const scroll = await chrome.tabs.sendMessage(id, { type: "expandPage", maxRounds: 30, pauseMs: 800 });
    setStatus(`已滚 ${scroll?.rounds ?? 0} 轮，本页共 ${scroll?.links ?? 0} 个商品，开始逐个进详情页……`);
  } catch (_) {
    /* 滚不动就按首屏继续抓，不阻断流程 */
  }
  let r;
  try {
    r = await chrome.tabs.sendMessage(id, { type: "pageItems" });
  } catch (_) {
    $("deepPage").disabled = false;
    return setStatus("当前页不是 shop.tiktok.com，或未加载完成", "err");
  }
  const onPage = ((r && r.items) || []).filter((it) => it && it.url);
  if (!onPage.length) {
    $("deepPage").disabled = false;
    return setStatus("当前页没有可深挖的商品（没有 /pdp/ 链接）；店铺页请先点页面上的「商品/All products」标签再试", "err");
  }
  // 先把本页卡片写入采集库，保证深挖结果能直接上传/导出。
  try { await chrome.tabs.sendMessage(id, { type: "harvestDom" }); } catch (_) { /* 采集失败不影响深挖 */ }
  DETAIL = await loadDetail();
  const fresh = onPage.filter((it) => !DETAIL[normUrl(it.url)] || !DETAIL[normUrl(it.url)].product_id);
  const skipped = onPage.length - fresh.length;
  if (!fresh.length) {
    await refresh();
    $("deepPage").disabled = false;
    return setStatus(`本页 ${onPage.length} 个商品的详情都已抓过，无需重复（要重来点“清空”）`, "ok");
  }
  await runDeepFetch(fresh, `深挖本页 ${fresh.length} 个（已抓过的 ${skipped} 个自动跳过）`);
}

document.addEventListener("DOMContentLoaded", async () => {
  const box = $("presets");
  for (const p of PRESETS) {
    const chip = document.createElement("button");
    chip.className = "chip";
    chip.textContent = p.label;
    chip.title = `打开搜索：${p.term}`;
    chip.addEventListener("click", () => chrome.runtime.sendMessage({ type: "openSearch", term: p.term }));
    box.appendChild(chip);
  }

  chrome.runtime.sendMessage({ type: "getBase" }, (r) => { $("base").textContent = "看板 " + (r?.base || ""); });

  // 模板/类目下拉：优先后端枚举 config/tk_templates/，失败回退内置（展示“名称 (ID)”，value 用纯名称以过校验）。
  await populateTemplates();

  await refresh();

  // 恢复上次/进行中的导出任务状态（关窗再打开不丢）。
  try {
    const jd = await chrome.storage.local.get(EXPORT_JOB_KEY);
    renderExportJob(jd[EXPORT_JOB_KEY]);
  } catch (_) { /* 忽略 */ }

  $("openSearch").addEventListener("click", () => {
    const terms = $("terms").value.split(/[\n,]+/).map((t) => t.trim()).filter(Boolean);
    if (!terms.length) return setStatus("请先填写搜索词", "err");
    terms.slice(0, 6).forEach((t) => chrome.runtime.sendMessage({ type: "openSearch", term: t }));
    setStatus(`正在打开 ${Math.min(terms.length, 6)} 个搜索页，逛到目标页后点「采集当前页」`, "ok");
  });

  $("harvestNow").addEventListener("click", async () => {
    const id = await activeTabId();
    if (id == null) return setStatus("无法定位当前标签页", "err");
    try {
      const r = await chrome.tabs.sendMessage(id, { type: "harvestDom" });
      setStatus(`本页采集完成，新增 ${r?.added ?? 0} 条`, "ok");
    } catch (e) {
      setStatus("当前页不是 shop.tiktok.com，或未加载完成", "err");
    }
    await refresh();
  });

  $("selAll").addEventListener("change", (e) => {
    if (e.target.checked) LAST_ITEMS.forEach((it) => SEL.add(keyOf(it)));
    else SEL.clear();
    saveSelection(SEL);
    renderList(LAST_ITEMS);
  });

  $("deepFetch").addEventListener("click", deepFetchSelected);
  $("deepPage").addEventListener("click", deepFetchPage);

  $("upload").addEventListener("click", async () => {
    const chosen = selectedItems();
    if (!chosen.length) return setStatus("没有可上传的商品", "err");
    $("upload").disabled = true;
    setStatus(`正在上传 ${SEL.size ? "选中 " + chosen.length : "全部 " + chosen.length} 条到本地看板……`);
    // 用带详情字段的行上传，看板才能拿到深挖到的详情图/SKU/描述；product_raw 整块太大，剔除后再传。
    const rows = chosen.map((it) => {
      const row = buildJsonRow(it, DETAIL);
      delete row.product_raw;
      return row;
    });
    const r = await chrome.runtime.sendMessage({ type: "upload", rows });
    $("upload").disabled = false;
    setStatus(r?.message || (r?.ok ? "上传成功" : "上传失败"), r?.ok ? "ok" : "err");
  });

  $("exportJson").addEventListener("click", async () => {
    const chosen = selectedItems();
    if (!chosen.length) return setStatus("没有数据可导出", "err");
    const rows = chosen.map((it) => buildJsonRow(it, DETAIL));
    download(`tiktok-shop-select-${Date.now()}.json`, JSON.stringify(rows, null, 2), "application/json");
    setStatus(`已导出 ${rows.length} 条（含详情/原始商品 JSON）`, "ok");
  });

  $("exportCsv").addEventListener("click", async () => {
    const chosen = selectedItems();
    if (!chosen.length) return setStatus("没有数据可导出", "err");
    const rows = chosen.map((it) => buildRow(it, DETAIL));
    download(`tiktok-shop-select-${Date.now()}.csv`, "\uFEFF" + toCsv(rows, EXPORT_COLUMNS), "text/csv;charset=utf-8");
    setStatus(`已导出 ${rows.length} 条 CSV`, "ok");
  });

  $("exportXlsx").addEventListener("click", async () => {
    const chosen = selectedItems();
    if (!chosen.length) return setStatus("没有数据可导出", "err");
    const def = readBulkDefaults();
    const missing = [];
    if (!def.category) missing.push("类目");
    if (missing.length) return setStatus(`先在“导出 Excel·批量上传默认值”选择：${missing.join("/")}（零售价/重量/库存留空则用默认 59.9/250g/999）`, "err");
    $("exportXlsx").disabled = true;
    setStatus("正在后端生成可上传 Excel（图片重传 OSS，十几秒到几十秒）……可关闭本窗口，完成后浏览器会自动下载并弹通知。");
    const products = chosen.map((it) => buildJsonRow(it, DETAIL));
    const r = await chrome.runtime.sendMessage({ type: "bulkTemplate", products, defaults: def, template: def.template, options: { convert_png: true } });
    $("exportXlsx").disabled = false;
    if (!r || !r.ok) {
      // 后端不可用/无 OSS 配置 → 回退前端模板（图不重传、单表，需 popup 仍开着），保证仍有产物。
      const matrix = buildTkTemplateMatrix(chosen, DETAIL, def);
      downloadBlob(`tk-batch-upload-template-${Date.now()}.xlsx`, buildXlsxMatrix(matrix, "Template"));
      setStatus(`后端生成失败（${(r && r.message) || "未知"}），已回退前端模板（图未重传、无 12 个工作表）。`, "err");
      return;
    }
    const st = r.stats || {};
    const parts = [`已写入 ${st.written ?? "?"} 条`];
    if (st.skipped_no_image) parts.push(`${st.skipped_no_image} 条无图跳过`);
    if (st.image_failures) parts.push(`${st.image_failures} 张图重传失败`);
    const bad = st.image_failures || st.skipped_no_image;
    if (r.downloaded) {
      // 后台已触发下载，窗口可关。
      setStatus(`已生成并开始下载（${parts.join("，")}），可关闭本窗口，进度看浏览器下载列表。`, bad ? "err" : "ok");
    } else {
      // 后台下载 API 不可用 → popup 兜底下载。
      downloadBase64(r.filename || `tiktok-batch-${Date.now()}.xlsx`, r.base64);
      setStatus(`已生成可上传 Excel（${parts.join("，")}，图片已重传 OSS）`, bad ? "err" : "ok");
    }
  });

  $("clear").addEventListener("click", async () => {
    await chrome.storage.local.remove([STORE_KEY, SELECT_KEY, DETAIL_KEY]);
    SEL = new Set();
    DETAIL = {};
    await refresh();
    setStatus("已清空本地采集缓存与选中/详情", "ok");
  });

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local") return;
    if (changes[STORE_KEY]) refresh();
    if (changes[EXPORT_JOB_KEY]) renderExportJob(changes[EXPORT_JOB_KEY].newValue);
  });
});
