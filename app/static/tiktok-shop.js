const shopInput = document.querySelector('#shop-input');
const keywordInput = document.querySelector('#keyword-input');
const productInput = document.querySelector('#product-input');
const maxItems = document.querySelector('#max-items');
const storeSource = document.querySelector('#store-source');
const storeNote = document.querySelector('#store-note');
const titleContains = document.querySelector('#title-contains');
const maxCharge = document.querySelector('#max-charge');
const fxRate = document.querySelector('#fx-rate');
const fxSource = document.querySelector('#fx-source');
const refreshRate = document.querySelector('#refresh-rate');
const runPull = document.querySelector('#run-pull');
const exportCsv = document.querySelector('#export-csv');
const exportJson = document.querySelector('#export-json');
const runMessage = document.querySelector('#run-message');
const estimateValue = document.querySelector('#estimate-value');
const actualValue = document.querySelector('#actual-value');
const capValue = document.querySelector('#cap-value');
const rateValue = document.querySelector('#rate-value');
const estimateLines = document.querySelector('#estimate-lines');
const estimateNote = document.querySelector('#estimate-note');
const resultMessages = document.querySelector('#result-messages');
const resultBody = document.querySelector('#result-body');
const resultEmpty = document.querySelector('#result-empty');
const resultCount = document.querySelector('#result-count');
const tokenBanner = document.querySelector('#token-banner');

const kindLabels = { keyword: '关键词', store: '店铺', detail: '详情' };
let sources = [];
let latest = null;
let tokenConfigured = false;
let estimateTimer = 0;

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>'"]/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'
  }[char]));
}

function money(value, digits = 2) {
  if (value === null || value === undefined || value === '') return '';
  const number = Number(value);
  if (!Number.isFinite(number)) return '';
  return number.toFixed(digits);
}

let creditBrl = 0.6;

function usd(value) {
  const credits = money(value, 2);
  if (!credits) return '—';
  const brl = money(Number(value) * creditBrl, 2);
  return `${credits} 积分（约 R$ ${brl}）`;
}

function payload() {
  return {
    shops: shopInput.value,
    keywords: keywordInput.value,
    products: productInput.value,
    max_items: Number(maxItems.value || 10),
    store_source: storeSource.value || 'sendyx',
    title_contains: titleContains.value,
    brl_cny_rate: Number(fxRate.value || 0),
    max_charge_usd: Number(maxCharge.value || 0),
    with_details: Boolean(document.querySelector('#with-details')?.checked),
    sort_by: document.querySelector('#sort-by')?.value || 'revenue',
    shop_window: Number(document.querySelector('#shop-window')?.value || 30)
  };
}

function hasInput() {
  return [shopInput.value, keywordInput.value, productInput.value].some(value => value.trim());
}

function selectedSource() {
  return sources.find(source => source.id === storeSource.value) || sources[0];
}

function renderSourceNote() {
  const source = selectedSource();
  storeNote.textContent = source ? `${source.actor}。${source.note}` : '';
}

function renderCosts(estimate, actual) {
  if (estimate) {
    estimateValue.textContent = usd(estimate.estimate_usd);
    capValue.textContent = usd(estimate.cap_usd ?? maxCharge.value);
    estimateLines.innerHTML = (estimate.lines || []).map(line => `<li>${escapeHtml(line.label)}：${escapeHtml(usd(line.usd))}（${escapeHtml(line.detail || '')}）</li>`).join('');
    estimateNote.textContent = estimate.note || '';
  }
  if (actual) {
    if (actual.actual_cost_usd === null || actual.actual_cost_usd === undefined) {
      actualValue.textContent = actual.calls?.length ? '未返回' : '—';
    } else {
      actualValue.textContent = usd(actual.actual_cost_usd) + (actual.cost_complete === false ? ' 起' : '');
    }
  }
  rateValue.textContent = money(fxRate.value, 4) || '—';
}

function renderMessages(result) {
  const blocks = [];
  (result.notices || []).forEach(text => {
    blocks.push(`<div class="shop-banner">${escapeHtml(text)}</div>`);
  });
  (result.errors || []).forEach(text => {
    blocks.push(`<div class="shop-banner is-error">${escapeHtml(text)}</div>`);
  });
  resultMessages.innerHTML = blocks.join('');
}

function cellCount(value) {
  if (value === null || value === undefined || value === '') return '—';
  return escapeHtml(value);
}

function renderTable(products) {
  const rows = products || [];
  resultCount.textContent = rows.length ? `${rows.length} 条` : '';
  resultEmpty.hidden = rows.length > 0;
  resultBody.innerHTML = rows.map(item => {
    const kind = kindLabels[item.source_kind] || item.source_kind || '';
    const kindClass = item.source_kind === 'store' ? 'is-store' : item.source_kind === 'detail' ? 'is-detail' : '';
    const price = item.price_brl != null
      ? `R$ ${money(item.price_brl)}`
      : (item.price != null ? `${item.price_currency || ''} ${money(item.price)}` : '—');
    const range = item.price_min_brl != null && item.price_max_brl != null && item.price_min_brl !== item.price_max_brl
      ? `<span class="shop-sub">R$ ${money(item.price_min_brl)} – ${money(item.price_max_brl)}</span>` : '';
    const cny = item.price_cny != null ? `¥ ${money(item.price_cny)}` : '—';
    const gallery = (item.images && item.images.length) ? item.images : (item.image_url ? [item.image_url] : []);
    const main = item.image_url || gallery[0] || '';
    const rest = gallery.filter(url => url !== main);
    const thumb = (url, mainShot) => `<a class="${mainShot ? 'shop-main' : ''}" href="${escapeHtml(url)}" target="_blank" rel="noreferrer"><img class="shop-thumb${mainShot ? ' is-main' : ''}" src="${escapeHtml(url)}" alt="" loading="lazy" referrerpolicy="no-referrer"/>${mainShot ? '<span>主图</span>' : ''}</a>`;
    const shown = rest.slice(0, 8);
    const hidden = rest.length - shown.length;
    const enriched = Boolean(item.detail_fetched) || gallery.length > 1;
    const canDetail = Boolean(item.product_id || item.url);
    const detailBtn = canDetail
      ? `<button type="button" class="shop-detail" data-detail="1" data-product-id="${escapeHtml(item.product_id || '')}" data-product-url="${escapeHtml(item.url || '')}" title="只拉这一条，0.10 积分（约 R$ 0.06）">${enriched ? '再拉详情' : '拉取详情'}</button>`
      : '';
    const img = (main || detailBtn)
      ? `<div class="shop-gallery">${main ? thumb(main, true) : ''}${detailBtn}${shown.map(url => thumb(url, false)).join('')}${hidden > 0 ? `<span class="shop-sub">共 ${gallery.length} 张，还有 ${hidden} 张</span>` : (gallery.length > 1 ? `<span class="shop-sub">共 ${gallery.length} 张</span>` : '')}</div>`
      : '';
    const desc = item.description ? `<span class="shop-desc">${escapeHtml(item.description)}</span>` : '';
    const specs = item.specifications ? `<span class="shop-sub">规格：${escapeHtml(item.specifications)}</span>` : '';
    const skuNote = (item.skus || []).length ? `<span class="shop-sub">SKU ${(item.skus || []).length} 款</span>` : '';
    const shop = [item.seller_name, item.seller_id].filter(Boolean).join(' · ');
    const gmv = item.gmv_30d == null ? '—' : `${escapeHtml(item.gmv_currency || '')} ${money(item.gmv_30d)}`.trim();
    const title = item.url
      ? `<a href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">${escapeHtml(item.title || item.product_id)}</a>`
      : escapeHtml(item.title || item.product_id || '未命名商品');
    return `<tr>
      <td>${img}</td>
      <td><div class="shop-title">${title}</div><span class="shop-sub">${escapeHtml(item.product_id || '')}${item.source_query ? ` · ${escapeHtml(item.source_query)}` : ''}</span>${skuNote}${specs}${desc}</td>
      <td>${escapeHtml(price)}${range}</td>
      <td>${escapeHtml(cny)}</td>
      <td>${cellCount(item.rating)}</td>
      <td>${cellCount(item.review_count)}</td>
      <td>${cellCount(item.sold_count)}</td>
      <td>${cellCount(item.sold_30d)}</td>
      <td>${gmv}</td>
      <td>${escapeHtml(shop || '—')}</td>
      <td><span class="shop-kind ${kindClass}">${escapeHtml(kind)}</span></td>
    </tr>`;
  }).join('');
}

function setExports(enabled) {
  exportCsv.disabled = !enabled;
  exportJson.disabled = !enabled;
}

async function refreshEstimate() {
  if (!hasInput()) {
    estimateValue.textContent = '0.00 积分';
    estimateLines.innerHTML = '';
    estimateNote.textContent = '填写店铺、关键词或商品后显示预估。Sendyx 每次列表或详情 0.10 积分，每页固定 10 条。';
    return;
  }
  try {
    const response = await fetch('/api/tiktok-shop/estimate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload())
    });
    const body = await response.json();
    if (!response.ok) {
      estimateNote.textContent = body.detail || '暂时无法估算。';
      return;
    }
    renderCosts(body, null);
  } catch (_) {
    estimateNote.textContent = '无法连接服务，请先启动看板。';
  }
}

function scheduleEstimate() {
  window.clearTimeout(estimateTimer);
  estimateTimer = window.setTimeout(() => { refreshEstimate(); }, 350);
  capValue.textContent = usd(maxCharge.value);
  rateValue.textContent = money(fxRate.value, 4) || '—';
}

async function loadConfig(live) {
  const response = await fetch(`/api/tiktok-shop/config?live_rate=${live ? 'true' : 'false'}`);
  const config = await response.json();
  tokenConfigured = Boolean(config.token_configured);
  sources = config.store_sources || [];
  const current = storeSource.value;
  storeSource.innerHTML = sources.map(source => `<option value="${escapeHtml(source.id)}">${escapeHtml(source.label)}</option>`).join('');
  if (current && sources.some(source => source.id === current)) storeSource.value = current;
  if (!fxRate.dataset.touched) {
    fxRate.value = config.brl_cny_rate ?? 1.21;
  }
  if (!maxCharge.dataset.touched && config.max_charge_usd) {
    maxCharge.value = config.max_charge_usd;
  }
  if (config.credit_brl) creditBrl = Number(config.credit_brl) || creditBrl;
  const bits = [config.rate_source || '配置值'];
  if (config.rate_as_of) bits.push(config.rate_as_of);
  fxSource.textContent = bits.join(' · ');
  if (config.rate_note) fxSource.textContent += `。${config.rate_note}`;
  tokenBanner.hidden = tokenConfigured;
  tokenBanner.textContent = tokenConfigured ? '' : '未配置 SENDYX_API_KEY。可以先看预估费用；在 .env 填写密钥并重启服务后才能真正拉取。不要把密钥写进页面或提交到仓库。';
  runPull.disabled = !tokenConfigured;
  renderSourceNote();
  scheduleEstimate();
}

function showResult(result) {
  latest = result;
  renderMessages(result);
  renderTable(result.products || []);
  renderCosts(result.estimate || { estimate_usd: result.estimate_usd, cap_usd: result.cap_usd, lines: [], note: '' }, result);
  setExports((result.products || []).length > 0);
  const when = result.fetched_at ? `，${result.fetched_at}` : '';
  const failed = (result.errors || []).length > 0;
  if (!(result.products || []).length) {
    resultEmpty.textContent = failed
      ? '这次没有商品。上方红字是请求失败或积分上限，不是字段没对上。'
      : '这次目录返回 0 条。上方黄字有 HTTP 状态、pagination.total、实际店铺 ID 和密钥环境。';
  }
  if (result.empty && failed) {
    runMessage.textContent = result.errors[0];
  } else if (result.empty) {
    runMessage.textContent = `拉取结束，目录 0 条${when}。请看上方说明。`;
  } else {
    runMessage.textContent = `拉取结束，${result.count || 0} 条${when}。`;
  }
}

async function loadLatest() {
  const response = await fetch('/api/tiktok-shop/latest');
  if (!response.ok) return;
  showResult(await response.json());
  runMessage.textContent = '已恢复上一次保存在本机的结果。';
}

refreshRate.addEventListener('click', async () => {
  refreshRate.disabled = true;
  fxRate.dataset.touched = '';
  try {
    await loadConfig(true);
  } catch (_) {
    fxSource.textContent = '实时汇率暂时不可用，仍使用当前输入。';
  } finally {
    refreshRate.disabled = false;
  }
});

runPull.addEventListener('click', async () => {
  if (!tokenConfigured) return;
  runPull.disabled = true;
  runMessage.textContent = '正在拉取。Sendyx 按页请求，每页 10 条，单个来源失败不会丢掉其它结果。';
  resultMessages.innerHTML = '';
  try {
    const response = await fetch('/api/tiktok-shop/pull', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload())
    });
    const body = await response.json();
    if (!response.ok) {
      runMessage.textContent = body.detail || '拉取失败。';
      resultMessages.innerHTML = `<div class="shop-banner is-error">${escapeHtml(body.detail || '拉取失败。')}</div>`;
      return;
    }
    showResult(body);
  } catch (_) {
    runMessage.textContent = '拉取失败，请确认服务仍在运行。';
  } finally {
    runPull.disabled = !tokenConfigured;
  }
});

exportCsv.addEventListener('click', () => {
  window.location.href = '/api/tiktok-shop/export.csv';
});

exportJson.addEventListener('click', () => {
  const blob = new Blob([JSON.stringify(latest || {}, null, 2)], { type: 'application/json' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'tiktok-shop-br.json';
  link.click();
  URL.revokeObjectURL(link.href);
});

resultBody?.addEventListener('click', async (event) => {
  const button = event.target.closest('[data-detail]');
  if (!button) return;
  if (!tokenConfigured) {
    runMessage.textContent = '未配置 SENDYX_API_KEY，不能拉详情。';
    return;
  }
  const productId = button.dataset.productId || '';
  const productUrl = button.dataset.productUrl || '';
  button.disabled = true;
  button.textContent = '拉取中…';
  runMessage.textContent = '正在拉取这一条详情，0.10 积分（约 R$ 0.06）。';
  try {
    const response = await fetch('/api/tiktok-shop/detail', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ product_id: productId, url: productUrl, brl_cny_rate: Number(fxRate.value || 0) || undefined })
    });
    const body = await response.json();
    if (!response.ok) {
      runMessage.textContent = body.detail || '拉取详情失败。';
      button.disabled = false;
      button.textContent = '拉取详情';
      return;
    }
    const products = latest?.products || [];
    const nextId = String(body.product?.product_id || productId);
    const index = products.findIndex(item => String(item.product_id || '') === nextId);
    if (index >= 0) products[index] = body.product;
    else products.push(body.product);
    if (!latest) latest = { products };
    latest.products = products;
    if (body.actual_cost_usd != null) latest.actual_cost_usd = body.actual_cost_usd;
    renderTable(products);
    renderCosts(latest.estimate || null, latest);
    runMessage.textContent = body.message || '已拉取这一条详情。';
  } catch (_) {
    runMessage.textContent = '拉取详情失败，请确认服务仍在运行。';
    button.disabled = false;
    button.textContent = '拉取详情';
  }
});

document.querySelector('#with-details')?.addEventListener('change', scheduleEstimate);
document.querySelector('#sort-by')?.addEventListener('change', scheduleEstimate);
document.querySelector('#shop-window')?.addEventListener('change', scheduleEstimate);
fetch('/api/tiktok-shop/usage').then(response => response.ok ? response.json() : null).then(usage => {
  if (!usage?.configured || usage.credits_remaining == null || usage.credits_remaining === '') return;
  const where = usage.environment === 'sandbox' ? '测试密钥，不扣积分。' : '';
  tokenBanner.hidden = false;
  tokenBanner.textContent = `Sendyx 剩余 ${usage.credits_remaining} 积分。目录大约比 TikTok 站内晚一天，不是实时搜索。${where}`;
}).catch(() => {});
[shopInput, keywordInput, productInput, maxItems, titleContains, maxCharge, fxRate].forEach(element => {
  element.addEventListener('input', () => {
    if (element === fxRate) fxRate.dataset.touched = '1';
    if (element === maxCharge) maxCharge.dataset.touched = '1';
    scheduleEstimate();
  });
});
storeSource.addEventListener('change', () => {
  renderSourceNote();
  scheduleEstimate();
});

loadConfig(false).then(loadLatest).catch(() => {
  tokenBanner.hidden = false;
  tokenBanner.textContent = '无法连接服务，请先启动看板。';
});
