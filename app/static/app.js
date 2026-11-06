const statusGrid = document.querySelector('#status-grid');
const summary = document.querySelector('#summary');
const digestPanel = document.querySelector('#digest-panel');
const opportunities = document.querySelector('#opportunities');
const feed = document.querySelector('#feed');
const opportunityCount = document.querySelector('#opportunity-count');
const feedCount = document.querySelector('#feed-count');
const tkHotSection = document.querySelector('#tk-hot-section');
const tkHot = document.querySelector('#tk-hot');
const tkHotCount = document.querySelector('#tk-hot-count');
const tkHotSearch = document.querySelector('#tk-hot-search');
const tkHotPlatform = document.querySelector('#tk-hot-platform');
const tkHotSort = document.querySelector('#tk-hot-sort');
const tkHotView = document.querySelector('#tk-hot-view');
const tkHotOrder = document.querySelector('#tk-hot-order');
const tkHotClear = document.querySelector('#tk-hot-clear');
const sourcePanel = document.querySelector('#source-panel');
const marketSelect = document.querySelector('#market-select');
const marketEyebrow = document.querySelector('#market-eyebrow');
const publicPageFields = document.querySelector('#public-page-fields');
const publicPageMessage = document.querySelector('#public-page-message');
const publicPageBody = document.querySelector('#public-page-config-body');
const publicPageMeta = document.querySelector('#public-page-meta');
const togglePublicPages = document.querySelector('#toggle-public-pages');
const marketplaceFields = document.querySelector('#marketplace-fields');
const marketplaceMessage = document.querySelector('#marketplace-message');
const marketplaceBody = document.querySelector('#marketplace-config-body');
const marketplaceMeta = document.querySelector('#marketplace-meta');
const toggleMarketplace = document.querySelector('#toggle-marketplace');
const importFile = document.querySelector('#import-file');
const importMessage = document.querySelector('#import-message');

const marketNames = { BR: '巴西', MX: '墨西哥' };

// 按热点 id 缓存已生成的 AI 二创预览图，避免同一页面内重复请求；currentOpportunities 用于生成后就地重渲染。
const directionCache = {};
let currentOpportunities = [];

function currentMarket() {
  return marketSelect?.value || 'BR';
}

function marketLabel(market) {
  return `${marketNames[market] || market} / ${market}`;
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>'"]/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'
  }[char]));
}

function publicPageRow(source = {}) {
  const categories = ['体育', '演唱会与明星', '动漫与电影', '综合趋势'];
  const categoryOptions = categories.map(category => `<option value="${category}" ${source.category === category ? 'selected' : ''}>${category}</option>`).join('');
  const displayName = source.name || '未命名公开页面';
  const displayMeta = `${source.category || '综合趋势'} · 公开页面`;
  return `<div class="public-page-row config-row">
    <div class="config-summary"><strong>${escapeHtml(displayName)}</strong><span>${escapeHtml(displayMeta)}</span><small>网址已隐藏，点击“编辑”查看或修改</small></div>
    <details class="source-editor" ${source.editing ? 'open' : ''}><summary>编辑网址与字段</summary><div class="editor-grid">
      <label>名称<input data-field="name" type="text" placeholder="名称，例如：巴西足球公开话题" value="${escapeHtml(source.name || '')}"/></label>
      <label>公开网址<input data-field="url" type="url" placeholder="https://..." value="${escapeHtml(source.url || '')}"/></label>
      <label>分类<select data-field="category">${categoryOptions}</select></label>
    </div><div class="row-actions"><button type="button" class="finish-edit secondary">完成编辑</button></div></details>
    <button type="button" class="edit-public-page secondary" title="展开并编辑这一行">编辑</button>
    <button type="button" class="remove-public-page" title="删除这一行">删除</button>
  </div>`;
}

function setConfigPanelOpen(body, button, open) {
  if (!body || !button) return;
  body.hidden = !open;
  button.textContent = open ? '收起配置' : '展开配置';
  button.setAttribute('aria-expanded', String(open));
}

function countConfiguredRows(container) {
  if (!container) return 0;
  return [...container.querySelectorAll('[data-field="url"]')]
    .filter(input => input.value.trim()).length;
}

function updateConfigPanelMeta() {
  const publicCount = countConfiguredRows(publicPageFields);
  const marketplaceCount = countConfiguredRows(marketplaceFields);
  if (publicPageMeta) publicPageMeta.textContent = publicCount ? `已配置 ${publicCount} 个来源` : '暂未配置来源';
  if (marketplaceMeta) marketplaceMeta.textContent = marketplaceCount ? `已配置 ${marketplaceCount} 个商品页面` : '暂未配置商品页面';
}

function renderPublicPageConfig(sources = []) {
  const entries = sources.length ? sources : [{}];
  publicPageFields.innerHTML = entries.map(publicPageRow).join('');
  publicPageFields.querySelectorAll('.remove-public-page').forEach(button => {
    button.addEventListener('click', () => {
      button.closest('.public-page-row')?.remove();
      if (!publicPageFields.children.length) publicPageFields.innerHTML = publicPageRow();
      updateConfigPanelMeta();
    });
  });
  publicPageFields.querySelectorAll('.edit-public-page').forEach(button => button.addEventListener('click', () => {
    const editor = button.closest('.public-page-row')?.querySelector('.source-editor');
    if (editor) editor.open = true;
  }));
  publicPageFields.querySelectorAll('.finish-edit').forEach(button => button.addEventListener('click', () => {
    const editor = button.closest('.source-editor');
    if (editor) editor.open = false;
  }));
  updateConfigPanelMeta();
}

function collectPublicPageConfig() {
  return [...publicPageFields.querySelectorAll('.public-page-row')].map(row => {
    const value = field => row.querySelector(`[data-field="${field}"]`)?.value.trim() || '';
    return { name: value('name'), url: value('url'), category: value('category') || '综合趋势' };
  }).filter(entry => entry.url);
}

function marketplaceRow(source = {}) {
  const platformNames = {mercado_livre: 'Mercado Livre', amazon: 'Amazon', tiktok_shop: 'TikTok Shop'};
  const displayName = source.name || '未命名商品公开页面';
  const isHidden = Boolean(source.hidden);
  const queryKeywords = String(source.query || '').split(/[\n\r,;，；]+/).map(word => word.trim()).filter(Boolean);
  const queryMeta = queryKeywords.length > 1 ? `${queryKeywords.length} 个品类词 · ${queryKeywords.slice(0, 3).join(' / ')}${queryKeywords.length > 3 ? ' …' : ''}` : (queryKeywords[0] || '未填写品类词');
  const displayMeta = `${platformNames[source.platform] || '商品平台'} · ${queryMeta}${isHidden ? ' · 已停用（不参与抓取）' : ''}`;
  return `<div class="public-page-row marketplace-row config-row">
    <div class="config-summary"><strong>${escapeHtml(displayName)}</strong><span>${escapeHtml(displayMeta)}</span><small>网址已隐藏，点击“编辑”查看或修改</small></div>
    <details class="source-editor" ${source.editing ? 'open' : ''}><summary>编辑网址与品类词</summary><div class="editor-grid">
      <label>平台<select data-field="platform"><option value="mercado_livre" ${source.platform === 'mercado_livre' ? 'selected' : ''}>Mercado Livre</option><option value="amazon" ${source.platform === 'amazon' ? 'selected' : ''}>Amazon</option><option value="tiktok_shop" ${source.platform === 'tiktok_shop' ? 'selected' : ''}>TikTok Shop</option></select></label>
      <label>名称<input data-field="name" type="text" placeholder="名称，例如：巴西足球 T 恤公开搜索页" value="${escapeHtml(source.name || '')}"/></label>
      <label>公开网址<input data-field="url" type="url" placeholder="https://..." value="${escapeHtml(source.url || '')}"/></label>
      <label>品类词（可填多个，每行一个或用逗号分隔，会逐词抓取整页商品列表）<textarea data-field="query" rows="3" placeholder="camisa torcedor&#10;bola de futebol&#10;Camisetas">${escapeHtml(source.query || '')}</textarea></label>
      <label class="checkbox-row"><input data-field="hidden" type="checkbox" ${isHidden ? 'checked' : ''}/> 停用这一条（保留配置，但“立即研究”不再抓它）</label>
    </div><div class="row-actions"><button type="button" class="finish-edit secondary">完成编辑</button></div></details>
    <button type="button" class="edit-public-page secondary" title="展开并编辑这一行">编辑</button>
    <button type="button" class="remove-public-page" title="删除这一行">删除</button>
  </div>`;
}

function renderMarketplaceConfig(sources = []) {
  const entries = sources.length ? sources : [{}];
  marketplaceFields.innerHTML = entries.map(marketplaceRow).join('');
  marketplaceFields.querySelectorAll('.remove-public-page').forEach(button => {
    button.addEventListener('click', () => {
      button.closest('.marketplace-row')?.remove();
      if (!marketplaceFields.children.length) marketplaceFields.innerHTML = marketplaceRow();
      updateConfigPanelMeta();
    });
  });
  marketplaceFields.querySelectorAll('.edit-public-page').forEach(button => button.addEventListener('click', () => {
    const editor = button.closest('.marketplace-row')?.querySelector('.source-editor');
    if (editor) editor.open = true;
  }));
  marketplaceFields.querySelectorAll('.finish-edit').forEach(button => button.addEventListener('click', () => {
    const editor = button.closest('.source-editor');
    if (editor) editor.open = false;
  }));
  updateConfigPanelMeta();
}

function collectMarketplaceConfig() {
  return [...marketplaceFields.querySelectorAll('.marketplace-row')].map(row => {
    const value = field => row.querySelector(`[data-field="${field}"]`)?.value.trim() || '';
    return {platform: value('platform') || 'mercado_livre', name: value('name'), url: value('url'), query: value('query'), hidden: Boolean(row.querySelector('[data-field="hidden"]')?.checked)};
  }).filter(entry => entry.url);
}

async function loadMarketplaceConfig() {
  const response = await fetch(`/api/marketplace-public?market=${encodeURIComponent(currentMarket())}`);
  const payload = response.ok ? await response.json() : {sources: []};
  renderMarketplaceConfig(payload.sources || []);
}

async function saveMarketplaceConfig() {
  marketplaceMessage.textContent = '正在保存...';
  const sources = collectMarketplaceConfig();
  const invalid = sources.find(entry => {
    try {
      const url = new URL(entry.url);
      return !['http:', 'https:'].includes(url.protocol) || url.username || url.password;
    } catch (_) { return true; }
  });
  if (invalid) { marketplaceMessage.textContent = '请使用完整的公开 http/https URL，不要包含用户名或密码。'; return; }
  const response = await fetch(`/api/marketplace-public?market=${encodeURIComponent(currentMarket())}`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({sources})});
  const payload = await response.json();
  if (!response.ok) { marketplaceMessage.textContent = payload.detail || '保存失败，请检查 URL。'; return; }
  renderMarketplaceConfig(payload.sources || []);
  marketplaceMessage.textContent = `已保存 ${payload.sources?.length || 0} 个商品公开页面；点击“立即研究”开始观察。`;
}

async function loadPublicPageConfig() {
  const response = await fetch(`/api/public-pages?market=${encodeURIComponent(currentMarket())}`);
  const payload = response.ok ? await response.json() : { sources: [] };
  renderPublicPageConfig(payload.sources || []);
}

async function savePublicPageConfig() {
  publicPageMessage.textContent = '正在保存...';
  const sources = collectPublicPageConfig();
  const invalid = sources.find(entry => {
    try {
      const url = new URL(entry.url);
      return !['http:', 'https:'].includes(url.protocol) || url.username || url.password;
    } catch (_) {
      return true;
    }
  });
  if (invalid) {
    publicPageMessage.textContent = '请使用完整的公开 http/https URL，不要包含用户名或密码。';
    return;
  }
  const response = await fetch(`/api/public-pages?market=${encodeURIComponent(currentMarket())}`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({sources})
  });
  const payload = await response.json();
  if (!response.ok) {
    publicPageMessage.textContent = payload.detail || '保存失败，请检查 URL。';
    return;
  }
  renderPublicPageConfig(payload.sources || []);
  publicPageMessage.textContent = `已保存 ${payload.sources?.length || 0} 个公开页面；点击“立即研究”开始读取。`;
}

function getOpportunities(report) {
  if (Array.isArray(report?.opportunities) && report.opportunities.length) return report.opportunities;
  const onTopic = ['体育', '演唱会与明星', '动漫与电影'];
  return (report?.items || []).filter(item => onTopic.includes(item.category)).slice(0, 3);
}

function riskClass(level) {
  return level === '高' ? 'risk-high' : level === '中' ? 'risk-medium' : '';
}

function renderReferenceImage(item) {
  if (!item?.image_url) return '';
  return `<div class="hotspot-reference"><div class="visual-label">\u70ed\u70b9\u53c2\u8003\u56fe</div><a class="image-link" href="${escapeHtml(item.image_url)}" target="_blank" rel="noreferrer" title="\u70b9\u51fb\u67e5\u770b\u70ed\u70b9\u539f\u56fe"><img src="${escapeHtml(item.image_url)}" alt="\u70ed\u70b9\u6765\u6e90\u53c2\u8003\u56fe" loading="lazy" referrerpolicy="no-referrer"/></a><small>\u4ec5\u7528\u4e8e\u8d8b\u52bf\u53c2\u8003\uff0c\u4e0d\u4ee3\u8868\u62e5\u6709\u4f7f\u7528\u6743\uff1b\u70b9\u51fb\u56fe\u7247\u67e5\u770b\u5927\u56fe</small></div>`;
}

function renderDesignGallery(item) {
  const aiPaths = directionCache[item.id] || [];
  if (aiPaths.length) {
    const tiles = aiPaths.map((path, index) => `<figure class="design-tile ai-tile"><a href="${escapeHtml(path)}" target="_blank" rel="noreferrer" title="打开二创方案 ${index + 1}"><img src="${escapeHtml(path)}" alt="AI 二创预览 ${index + 1}" loading="lazy"/></a><figcaption>二创方案 ${index + 1} · AI 预览</figcaption></figure>`).join('');
    return `<div class="design-section"><div class="visual-label">热点二创图（AI 原创预览）· ${aiPaths.length} 张</div><div class="design-gallery ai-gallery">${tiles}</div><small class="visual-note">这些图由 AI 依据当前热点主题生成的原创插画预览，不含球队标识、肖像、角色、电影画面或商标；发布前仍需授权、原创性与生产文件检查，不等同于生产级 4K 文件。</small><div class="design-actions"><button type="button" class="generate-directions secondary" data-item-id="${escapeHtml(item.id)}">重新生成二创预览</button><span class="design-status visual-note"></span></div></div>${renderPromptBlock(item)}`;
  }
  // 未生成时不再展示与热点无关的通用抽象方向图，改为提示用户点击生成。
  const hint = '该热点还没有对应的印花图。点击下方按钮，系统会依据当前热点主题生成 3 张原创二创预览（不含球队标识、肖像、角色、电影画面或商标）。';
  return `<div class="design-section"><div class="visual-label">热点二创图</div><div class="design-placeholder">${hint}</div><div class="design-actions"><button type="button" class="generate-directions secondary" data-item-id="${escapeHtml(item.id)}">生成 3 张热点二创预览</button><span class="design-status visual-note"></span></div></div>${renderPromptBlock(item)}`;
}

function renderPromptBlock(item) {
  const chinesePrompt = item.design_prompt_zh || '暂无中文设计提示词';
  const portuguesePrompt = item.design_prompt_pt || '暂无葡萄牙语设计提示词';
  return `<details class="prompt-panel"><summary>展开查看热点对应提示词</summary><div class="prompt-field"><div class="prompt-heading"><strong>中文审核提示词</strong><button type="button" class="copy-prompt secondary" data-prompt="${escapeHtml(chinesePrompt)}">复制</button></div><textarea readonly rows="7">${escapeHtml(chinesePrompt)}</textarea></div><div class="prompt-field"><div class="prompt-heading"><strong>葡萄牙语生成提示词</strong><button type="button" class="copy-prompt secondary" data-prompt="${escapeHtml(portuguesePrompt)}">复制</button></div><textarea readonly rows="7">${escapeHtml(portuguesePrompt)}</textarea></div><small class="visual-note">提示词已根据当前热点、分类、本地关键词和精选产品生成；涉及第三方 Logo、肖像、角色、电影画面或商标时，仅使用你上传的授权原始素材。</small></details>`;
}

// 覆盖提示词渲染，保留原有中文审核提示词并增加可编辑的 AI 创作入口。
function renderPromptBlock(item) {
  const chinesePrompt = item.design_prompt_zh || '暂无中文设计提示词';
  const portuguesePrompt = item.design_prompt_pt || '暂无葡萄牙语设计提示词';
  return `<details class="prompt-panel"><summary>展开查看热点对应提示词与 AI 创作</summary><div class="prompt-field"><div class="prompt-heading"><strong>中文审核提示词</strong><button type="button" class="copy-prompt secondary" data-prompt="${escapeHtml(chinesePrompt)}">复制</button></div><textarea readonly rows="7">${escapeHtml(chinesePrompt)}</textarea></div><div class="prompt-field"><div class="prompt-heading"><strong>葡萄牙语 AI 生成提示词</strong><button type="button" class="copy-prompt secondary" data-prompt="${escapeHtml(portuguesePrompt)}">复制</button></div><textarea class="ai-prompt-input" rows="7">${escapeHtml(portuguesePrompt)}</textarea></div><div class="ai-create-panel"><div class="prompt-heading"><strong>AI 创作预览</strong><button type="button" class="generate-ai-image secondary">生成图片</button></div><span class="ai-create-status visual-note">使用上方葡萄牙语提示词生成原创预览；生成结果仅供设计验证。</span><div class="ai-create-result"></div></div><small class="visual-note">提示词已根据当前热点、分类、本地关键词和精选产品生成；涉及第三方 Logo、肖像、角色、电影画面或商标时，仅使用你上传的授权原始素材。AI 生成结果不会自动获得商业使用权。</small></details>`;
}

document.addEventListener('error', event => {
  if (!(event.target instanceof HTMLImageElement)) return;
  event.target.hidden = true;
  const note = document.createElement('span');
  note.className = 'image-unavailable';
  note.textContent = '图片暂不可用';
  event.target.after(note);
}, true);

document.addEventListener('click', async event => {
  const button = event.target.closest('.copy-prompt');
  if (!button) return;
  const prompt = button.dataset.prompt || '';
  try {
    await navigator.clipboard.writeText(prompt);
    button.textContent = '已复制';
    window.setTimeout(() => { button.textContent = '复制'; }, 1600);
  } catch (_) {
    button.textContent = '复制失败';
    window.setTimeout(() => { button.textContent = '复制'; }, 1600);
  }
});

document.addEventListener('click', async event => {
  const button = event.target.closest('.generate-ai-image');
  if (!button) return;
  const panel = button.closest('.ai-create-panel');
  const promptPanel = button.closest('.prompt-panel');
  const input = promptPanel?.querySelector('.ai-prompt-input');
  const status = panel?.querySelector('.ai-create-status');
  const result = panel?.querySelector('.ai-create-result');
  const prompt = input?.value?.trim() || '';
  if (!prompt || !status || !result) return;
  button.disabled = true;
  status.textContent = '正在生成 AI 预览，请稍候...';
  result.innerHTML = '';
  try {
    const response = await fetch('/api/ai/generate-image', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({prompt})});
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || 'AI 图片接口调用失败');
    result.innerHTML = `<a class="image-link" href="${escapeHtml(payload.url)}" target="_blank" rel="noreferrer" title="打开 AI 生成预览"><img src="${escapeHtml(payload.url)}" alt="AI 生成预览" loading="lazy"/></a><small class="visual-note">模型：${escapeHtml(payload.model || '未返回')} · 尺寸：${escapeHtml(payload.size || '未返回')} · 点击图片查看大图。当前结果是 AI 预览，不等同于生产级 4K 文件。</small>`;
    status.textContent = 'AI 预览已生成；请继续进行授权、原创性和生产文件检查。';
  } catch (error) {
    status.textContent = error.message || 'AI 图片生成失败，请检查配置。';
  } finally {
    button.disabled = false;
  }
});

document.addEventListener('click', async event => {
  const button = event.target.closest('.generate-directions');
  if (!button) return;
  const section = button.closest('.design-section');
  const status = section?.querySelector('.design-status');
  const itemId = button.dataset.itemId || '';
  if (!itemId) return;
  button.disabled = true;
  if (status) status.textContent = '正在生成 3 张二创预览，请稍候（每张需调用一次 AI 接口）...';
  try {
    const response = await fetch('/api/ai/generate-directions', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ item_id: itemId }) });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || '二创图生成失败');
    directionCache[itemId] = payload.urls || [];
    opportunities.innerHTML = currentOpportunities.map(renderCard).join('');
    // 重新渲染后定位该热点卡片，回填“已完成 / 未完成”提示（部分失败时也会显示成功图）。
    const newStatus = opportunities.querySelector(`.generate-directions[data-item-id="${CSS.escape(itemId)}"]`)?.closest('.design-section')?.querySelector('.design-status');
    if (newStatus) newStatus.textContent = payload.message || '';
  } catch (error) {
    if (status) status.textContent = error.message || '二创图生成失败，请检查 AI 图片接口配置。';
    button.disabled = false;
  }
});

function renderStatus(report) {
  const sourceCount = report?.source_count ?? 0;
  const itemCount = report?.items?.length ?? 0;
  const selectedCount = getOpportunities(report).length;
  const highRisk = report?.items?.filter(item => item.risk_level === '高').length ?? 0;
  statusGrid.innerHTML = [
    ['市场', marketLabel(report?.market || currentMarket())],
    ['日报来源', `${sourceCount} 个`],
    ['信息流', `${itemCount} 条`],
    ['精选机会', `${selectedCount} 条 · 高风险 ${highRisk} 条`]
  ].map(([label, value]) => `<div class="status"><span>${label}</span><strong>${escapeHtml(value)}</strong></div>`).join('');
}

function renderDigest(report) {
  const digest = report?.daily_digest || {};
  const notes = (digest.category_notes || []).map(note => `<div class="digest-note"><strong>${escapeHtml(note.category)} · ${note.count} 条</strong><span>${escapeHtml(note.signal)}</span></div>`).join('');
  const sources = (digest.source_breakdown || []).map(source => `<span class="source-chip">${escapeHtml(source.name)} ${source.count}</span>`).join('');
  const risk = digest.risk_breakdown || {};
  const warnings = (digest.coverage_warnings || []).map(warning => `<div class="coverage-warning">${escapeHtml(warning)}</div>`).join('');
  digestPanel.innerHTML = `
    <div class="digest-heading"><div><p class="eyebrow">信息密集型日报</p><h2>${escapeHtml(report?.title || `${marketNames[currentMarket()] || '目标市场'}体育文娱趋势日报`)}</h2></div><span class="generated-at">${report?.generated_at ? `生成于 ${new Date(report.generated_at).toLocaleString()}` : ''}</span></div>
    <p class="digest-overview">${escapeHtml(digest.overview || '日报正在生成，完整信息流将在这里保留。')}</p>
    <div class="digest-grid">${notes || '<div class="digest-note">暂无分类摘要</div>'}</div>
    ${warnings ? `<div class="coverage-warnings">${warnings}</div>` : ''}
    <div class="digest-meta"><span>来源覆盖</span>${sources || '<span class="source-chip">暂无来源</span>'}<span>风险：低 ${risk['低'] || 0} · 中 ${risk['中'] || 0} · 高 ${risk['高'] || 0}</span></div>
    <p class="method-note">${escapeHtml(digest.method_note || '机会分仅用于内部排序，不能替代平台搜索量、竞品和 IP 审核。')}</p>`;
}

function sourceStatusClass(status) {
  if (status === '已成功' || status === '人工导入') return 'source-ok';
  if (status === '未配置' || status === '未启用') return 'source-pending';
  if (status === '演示数据') return 'source-demo';
  return 'source-error';
}

function renderSourcePanel(report) {
  const statuses = report?.source_status || [];
  const imports = report?.manual_imports || [];
  const statusRows = statuses.map(source => `<div class="source-row"><div><strong>${escapeHtml(source.name)}</strong><small>${escapeHtml(source.group)} · ${escapeHtml(source.source_type)}</small></div><span class="source-state ${sourceStatusClass(source.status)}">${escapeHtml(source.status)}</span><span class="source-count">${source.item_count || 0} 条</span><p>${escapeHtml(source.message || '')}</p></div>`).join('');
  const importRows = imports.map(item => `<div class="import-row"><strong>${escapeHtml(item.file)}</strong><span>${escapeHtml(item.status)} · 成功 ${item.accepted} · 失败 ${item.rejected}</span>${item.errors?.length ? `<small>${escapeHtml(item.errors.join('；'))}</small>` : ''}</div>`).join('');
  sourcePanel.innerHTML = `<div class="source-heading"><div><p class="eyebrow">真实接入进度</p><h2>数据源状态</h2></div><span class="generated-at">未授权的平台不会被伪装成已接入</span></div><div class="source-list">${statusRows || '<p class="muted">暂无来源状态</p>'}</div>${importRows ? `<div class="import-list"><h3>人工导入校验</h3>${importRows}</div>` : ''}`;
}

function renderCard(item) {
  const keywords = (item.spanish_keywords || []).slice(0, 5).map(keyword => `<span class="keyword">${escapeHtml(keyword)}</span>`).join('');
  const metrics = item.views || item.likes || item.comments || item.shares ? `\u516c\u5f00\u6307\u6807\uff1a${item.views ?? '\u2014'} \u6b21\u89c2\u770b \u00b7 ${item.likes ?? '\u2014'} \u8d5e \u00b7 ${item.comments ?? '\u2014'} \u8bc4\u8bba \u00b7 ${item.shares ?? '\u2014'} \u5206\u4eab` : '\u516c\u5f00\u6307\u6807\uff1a\u9875\u9762\u672a\u66b4\u9732\u53ef\u9a8c\u8bc1\u6570\u503c';
  const marketplace = item.marketplace ? `\u5546\u54c1\u4fe1\u53f7\uff1a${escapeHtml(item.marketplace)} \u00b7 \u6392\u540d ${escapeHtml(item.marketplace_rank ?? '\u2014')} \u00b7 \u8bc4\u4ef7 ${escapeHtml(item.review_count ?? '\u2014')} \u00b7 \u5df2\u552e ${escapeHtml(item.sold_count ?? '\u2014')}` : '\u5546\u54c1\u4fe1\u53f7\uff1a\u6682\u65e0\u516c\u5f00\u6216\u6388\u6743\u6570\u636e';
  const title = item.title_zh || item.title;
  const summaryText = item.summary_zh || item.summary || '暂无中文摘要';
  return `<article class="card"><div class="card-visuals">${renderReferenceImage(item)}${renderDesignGallery(item)}</div><div class="card-body"><div class="badge-row"><span class="badge ${riskClass(item.risk_level)}">${escapeHtml(item.risk_level)}\u98ce\u9669 \u00b7 ${escapeHtml(item.category)}</span><span class="score">${escapeHtml(item.opportunity_score)}</span></div><h3>${escapeHtml(title)}</h3><p>${escapeHtml(summaryText)}</p><p class="translation-status">中文状态：${escapeHtml(item.translation_status || '待翻译')}</p><p><strong>\u5efa\u8bae\uff1a</strong>${escapeHtml((item.product_suggestions || []).join('\u3001'))}</p><p class="metric-copy">${escapeHtml(metrics)} \u00b7 \u53ef\u4fe1\u5ea6 ${escapeHtml(item.metric_confidence || '\u672a\u9a8c\u8bc1')}</p><p class="metric-copy">${marketplace} \u00b7 ${escapeHtml(item.marketplace_signal_confidence || '\u672a\u9a8c\u8bc1')}</p><div class="keywords">${keywords}</div><p class="design-copy">${escapeHtml(item.design_direction || '')}</p><details class="original-copy"><summary>展开查看原文</summary><p><strong>原文标题：</strong>${escapeHtml(item.title || '')}</p><p><strong>原文摘要：</strong>${escapeHtml(item.summary || '暂无')}</p><p><strong>翻译来源：</strong>${escapeHtml(item.translation_source || '未配置翻译服务')}</p></details><div class="source">\u6765\u6e90\uff1a${escapeHtml(item.source_name)} \u00b7 <a href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">\u67e5\u770b\u539f\u6587</a></div></div></article>`;
}

function renderFeed(report) {
  const rows = (report?.items || []).map(item => `<tr><td>${item.image_url ? `<img class="feed-thumb" src="${escapeHtml(item.image_url)}" alt="热点图" loading="lazy" referrerpolicy="no-referrer"/>` : ""}<strong>${escapeHtml(item.title_zh || item.title)}</strong><small>${escapeHtml(item.summary_zh || item.summary || '')}</small><details class="feed-original"><summary>查看原文</summary><p><strong>${escapeHtml(item.title || '')}</strong></p><p>${escapeHtml(item.summary || '暂无原文摘要')}</p></details></td><td><span class="category-tag">${escapeHtml(item.category)}</span></td><td>${escapeHtml(item.source_name)}</td><td class="feed-score">${escapeHtml(item.opportunity_score)}</td><td><span class="risk-tag ${riskClass(item.risk_level)}">${escapeHtml(item.risk_level)}</span></td><td><details><summary>查看</summary><p>本地关键词：${escapeHtml((item.spanish_keywords || []).slice(0, 3).join(' · '))}</p><p>产品：${escapeHtml((item.product_suggestions || []).join('、'))}</p><p>互动指标：观看 ${escapeHtml(item.views ?? '—')} · 赞 ${escapeHtml(item.likes ?? '—')} · 评论 ${escapeHtml(item.comments ?? '—')}</p><p>商品信号：平台 ${escapeHtml(item.marketplace || '—')} · 搜索词 ${escapeHtml(item.search_query || '—')} · 排名 ${escapeHtml(item.marketplace_rank ?? '—')} · 价格 ${escapeHtml(item.price ?? '—')} ${escapeHtml(item.currency || '')} · 评价 ${escapeHtml(item.review_count ?? '—')} · 已售 ${escapeHtml(item.sold_count ?? '—')}</p><p>中文状态：${escapeHtml(item.translation_status || '待翻译')} · 数据来源：${escapeHtml(item.data_source || '未验证')}</p><p>数据备注：${escapeHtml((item.data_notes || []).join('；'))}</p><a href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">打开来源</a></details></td></tr>`).join('');
  feed.innerHTML = rows || '<tr><td colspan="6">暂无信息流</td></tr>';
}

function renderFeed(report) {
  const rows = (report?.items || []).map(item => {
    const image = item.image_url ? `<a class="feed-image-link" href="${escapeHtml(item.image_url)}" target="_blank" rel="noreferrer" title="打开热点参考图"><img class="feed-thumb" src="${escapeHtml(item.image_url)}" alt="热点图" loading="lazy" referrerpolicy="no-referrer"/></a>` : '';
    return `<tr><td>${image}<strong>${escapeHtml(item.title_zh || item.title)}</strong><small>${escapeHtml(item.summary_zh || item.summary || '')}</small><details class="feed-original"><summary>查看原文</summary><p><strong>${escapeHtml(item.title || '')}</strong></p><p>${escapeHtml(item.summary || '暂无原文摘要')}</p></details></td><td><span class="category-tag">${escapeHtml(item.category)}</span></td><td>${escapeHtml(item.source_name)}</td><td class="feed-score">${escapeHtml(item.opportunity_score)}</td><td><span class="risk-tag ${riskClass(item.risk_level)}">${escapeHtml(item.risk_level)}</span></td><td><details><summary>查看</summary><p>本地关键词：${escapeHtml((item.spanish_keywords || []).slice(0, 3).join(' · '))}</p><p>产品：${escapeHtml((item.product_suggestions || []).join('、'))}</p><p>互动指标：观看 ${escapeHtml(item.views ?? '—')} · 赞 ${escapeHtml(item.likes ?? '—')} · 评论 ${escapeHtml(item.comments ?? '—')}</p><p>商品信号：平台 ${escapeHtml(item.marketplace || '—')} · 搜索词 ${escapeHtml(item.search_query || '—')} · 排名 ${escapeHtml(item.marketplace_rank ?? '—')} · 价格 ${escapeHtml(item.price ?? '—')} ${escapeHtml(item.currency || '')} · 评价 ${escapeHtml(item.review_count ?? '—')} · 已售 ${escapeHtml(item.sold_count ?? '—')}</p><p>中文状态：${escapeHtml(item.translation_status || '待翻译')} · 数据来源：${escapeHtml(item.data_source || '未验证')}</p><p>数据备注：${escapeHtml((item.data_notes || []).join('；'))}</p><a href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">打开来源</a></details></td></tr>`;
  }).join('');
  feed.innerHTML = rows || '<tr><td colspan="6">暂无信息流</td></tr>';
}

let tkHotItems = [];
let tkHotSig = "";

function tkHotValue(item, field) {
  const raw = item[field];
  if (raw == null || raw === '') return null;
  const num = typeof raw === 'number' ? raw : Number(String(raw).replace(/[^0-9.\-]/g, ''));
  return Number.isFinite(num) ? num : null;
}

function toggleTkHotOrder() {
  if (!tkHotOrder) return;
  const ascending = tkHotOrder.dataset.order !== 'asc';
  tkHotOrder.dataset.order = ascending ? 'asc' : 'desc';
  tkHotOrder.textContent = ascending ? '↑ 升序' : '↓ 降序';
}

function renderTkHot(items) {
  if (!tkHot || !tkHotSection) return;
  tkHotItems = Array.isArray(items) ? items : [];
  if (!tkHotItems.length) {
    tkHotSection.hidden = true;
    tkHot.innerHTML = '';
    if (tkHotCount) tkHotCount.textContent = '';
    return;
  }
  tkHotSection.hidden = false;
  applyTkHotFilters();
}

// 按店铺归组：网页版没有店铺入口（用 seller_id 拼 web 地址、拿店铺名当账号、靠详情页同店推荐位三条路都试过不通），
// 同店商品只能靠多类目页 + 多搜索词反复采集攒齐；拿详情页给的 seller.product_count 算覆盖率，才看得出这家店还差多少没采到。
function tkHotGroups(items) {
  const groups = new Map();
  for (const item of items) {
    const name = String(item.shop_name || '').trim();
    if (!groups.has(name)) groups.set(name, { name, rows: [], total: null, sold: 0, prices: [], storeUrl: '' });
    const group = groups.get(name);
    group.rows.push(item);
    const count = Number(item.shop_product_count);
    if (Number.isFinite(count) && (group.total == null || count > group.total)) group.total = count;
    if (!group.storeUrl && item.store_url) group.storeUrl = item.store_url;
    const sold = Number(item.sold_count);
    if (Number.isFinite(sold)) group.sold += sold;
    const price = Number(item.price);
    if (Number.isFinite(price)) group.prices.push(price);
  }
  const list = [...groups.values()];
  // 没采到店铺名的那组（只抓了列表页）永远排最后，其余按已抓款数、合计销量从高到低。
  list.sort((a, b) => (a.name ? 0 : 1) - (b.name ? 0 : 1) || b.rows.length - a.rows.length || b.sold - a.sold);
  return list;
}

function tkHotGroupHtml(group, card) {
  const bits = [`已抓 ${group.rows.length} 款`];
  if (group.total != null) bits.push(`整店 ${group.total} 款 · 已覆盖 ${Math.min(100, Math.round(group.rows.length / group.total * 100))}%`);
  if (group.sold) bits.push(`合计已售 ${group.sold}`);
  if (group.prices.length > 1) bits.push(`价格带 ${Math.min(...group.prices)} ~ ${Math.max(...group.prices)}`);
  const name = group.name ? escapeHtml(group.name) : '未采到店铺（只有列表页数据，用插件“一键抓本页全部+详情”才有）';
  const link = group.storeUrl ? `<a href="${escapeHtml(group.storeUrl)}" target="_blank" rel="noreferrer">账号页</a>` : '';
  return `<div class="tk-hot-group"><div class="tk-hot-group-head"><span class="tk-hot-group-name">${name}</span>${link}${bits.map(bit => `<span>${escapeHtml(bit)}</span>`).join('')}</div>${group.rows.map(item => card(item, true)).join('')}</div>`;
}

function applyTkHotFilters() {
  if (!tkHot || !tkHotSection) return;
  const query = (tkHotSearch?.value || '').trim().toLowerCase();
  const platformFilter = tkHotPlatform?.value || '';
  let items = tkHotItems.filter(item => {
    if (platformFilter && (item.platform_name || '') !== platformFilter) return false;
    if (!query) return true;
    const haystack = [item.title, item.title_zh, item.search_query, item.source_name].filter(Boolean).join(' ').toLowerCase();
    return haystack.includes(query);
  });
  const field = tkHotSort?.value || 'sold';
  const direction = tkHotOrder?.dataset.order === 'asc' ? 1 : -1;
  items.sort((a, b) => {
    const av = tkHotValue(a, field);
    const bv = tkHotValue(b, field);
    if (av == null && bv == null) return 0;
    if (av == null) return 1;
    if (bv == null) return -1;
    return (av - bv) * direction;
  });
  const card = (item, hideShop) => {
    const price = item.price != null ? `${escapeHtml(item.currency || '')} ${escapeHtml(item.price)}`.trim() : '价格未采集';
    const sold = item.sold_count != null ? `已售 ${escapeHtml(item.sold_count)}` : '已售 —';
    const rating = item.rating != null ? `评分 ${escapeHtml(item.rating)}` : '评分 —';
    const review = item.review_count != null ? `评价 ${escapeHtml(item.review_count)}` : '';
    // 详情图/SKU/店铺来自详情页（类目页本身只给封面图），有值才占位，没深挖时不显示空字段。
    const galleryCount = Array.isArray(item.images_full) ? item.images_full.length : 0;
    const gallery = galleryCount > 1 ? `<span title="来自详情页抓取">详情图 ${galleryCount}</span>` : '';
    const skuCount = Array.isArray(item.sku_detail) ? item.sku_detail.length : 0;
    const skuTag = skuCount ? `<span>SKU ${skuCount}</span>` : '';
    // 网页版没有店铺页，商家 TikTok 账号页是唯一入口；拼不出地址（店铺名带空格/中文）时退回普通文字。
    const shopName = escapeHtml(String(item.shop_name || '').slice(0, 14));
    const shopTag = hideShop || !shopName ? '' : (item.store_url ? `<a href="${escapeHtml(item.store_url)}" target="_blank" rel="noreferrer" title="打开该商家的 TikTok 账号页">🏪 ${shopName}</a>` : `<span>店铺 ${shopName}</span>`);
    // 平台角标贴在商品图左上角：TK 与 Amazon 混排时靠颜色区分，不依赖阅读标题。
    const platformName = item.platform_name || 'TikTok Shop';
    const platformClass = platformName === 'Amazon' ? 'is-amazon' : platformName === 'Mercado Livre' ? 'is-ml' : 'is-tk';
    const platformTag = `<span class="tk-hot-platform ${platformClass}">${escapeHtml(platformName)}</span>`;
    const img = item.image_url ? `<a class="tk-hot-img" href="${escapeHtml(item.url || item.image_url)}" target="_blank" rel="noreferrer" title="打开商品"><img src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.title_zh || item.title)}" loading="lazy" referrerpolicy="no-referrer"/>${platformTag}</a>` : `<div class="tk-hot-img tk-hot-noimg">无图${platformTag}</div>`;
    const term = item.search_query ? `<span class="tk-hot-term">搜索词：${escapeHtml(item.search_query)}</span>` : '';
    const badge = item.tk_source ? `<span class="tk-hot-badge ${item.tk_source === '后端抓取' ? 'is-backend' : 'is-plugin'}">${escapeHtml(item.tk_source)}</span>` : '';
    return `<article class="tk-card">${img}<div class="tk-card-body"><h3>${escapeHtml(item.title_zh || item.title)}</h3><div class="tk-metrics"><span class="tk-price">${price}</span><span>${sold}</span><span>${rating}</span>${review ? `<span>${review}</span>` : ''}${gallery}${skuTag}${shopTag}</div>${term}<div class="tk-card-foot"><a href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">打开商品</a><span class="tk-hot-meta">${badge}<span class="tk-hot-src">${escapeHtml(item.source_name || platformName)}</span></span></div></div></article>`;
  };
  const groups = (tkHotView?.value || '') === 'shop' ? tkHotGroups(items) : null;
  tkHot.innerHTML = (groups ? groups.map(group => tkHotGroupHtml(group, card)).join('') : items.map(item => card(item, false)).join('')) || '<p class="tk-hot-empty">没有匹配的商品，试试其他关键词。</p>';
  const grouped = {};
  tkHotItems.forEach(item => { const name = item.platform_name || '其它平台'; grouped[name] = (grouped[name] || 0) + 1; });
  const breakdown = Object.entries(grouped).map(([name, count]) => `${name} ${count}`).join(' · ');
  const head = query || platformFilter ? `筛出 ${items.length} / ${tkHotItems.length} 个商品` : `${tkHotItems.length} 个商品`;
  const shopNote = groups ? `，已归组 ${groups.filter(group => group.name).length} 家店铺` : '';
  if (tkHotCount) tkHotCount.textContent = `${breakdown ? `${head}（${breakdown}）` : head}${shopNote}`;
}

async function loadTkHot(silent) {
  if (!tkHot || !tkHotSection) return;
  try {
    const response = await fetch(`/api/tk-hot?market=${encodeURIComponent(currentMarket())}`);
    const payload = response.ok ? await response.json() : { items: [] };
    const items = payload.items || [];
    // 数据指纹：链接 + 关键字段；轮询时没变化就不重绘，避免闪烁/打断筛选
    const sig = items.map(i => `${i.url}|${i.sold_count ?? ''}|${i.rating ?? ''}|${i.price ?? ''}|${i.image_url ? 1 : 0}|${(i.images_full || []).length}|${i.shop_name ?? ''}|${i.store_url ?? ''}|${i.shop_product_count ?? ''}|${i.tk_source ?? ''}|${i.platform_name ?? ''}`).join(';');
    if (silent && sig === tkHotSig) return;
    tkHotSig = sig;
    renderTkHot(items);
  } catch (_) {
    if (!silent) renderTkHot([]);
  }
}

function renderReport(report) {
  if (!report) {
    summary.textContent = '\u8fd8\u6ca1\u6709\u65e5\u62a5\u3002\u70b9\u51fb\u201c\u8fd0\u884c\u6f14\u793a\u201d\u53ea\u751f\u6210\u9884\u89c8\uff0c\u4e0d\u4f1a\u8986\u76d6\u5df2\u4fdd\u5b58\u65e5\u62a5\uff1b\u70b9\u51fb\u201c\u7acb\u5373\u7814\u7a76\u201d\u624d\u4f1a\u4fdd\u5b58\u6b63\u5f0f\u65e5\u62a5\u3002';
    digestPanel.innerHTML = '';
    sourcePanel.innerHTML = '';
    opportunities.innerHTML = '';
    currentOpportunities = [];
    feed.innerHTML = '';
    opportunityCount.textContent = '';
    feedCount.textContent = '';
    if (tkHotSection) tkHotSection.hidden = true;
    return;
  }
  summary.textContent = report.executive_summary;
  const selected = getOpportunities(report);
  currentOpportunities = selected;
  renderSourcePanel(report);
  renderDigest(report);
  opportunities.innerHTML = selected.map(renderCard).join('');
  renderFeed(report);
  opportunityCount.textContent = `${selected.length} 条精选`;
  feedCount.textContent = `${report.items?.length || 0} 条信息`;
}

async function load() {
  const response = await fetch('/api/briefs/latest');
  const report = response.ok ? await response.json() : null;
  if (report?.market && marketSelect) marketSelect.value = report.market;
  marketEyebrow.textContent = `${marketNames[report?.market || currentMarket()] || '目标市场'}市场 · POD 研究台`;
  renderStatus(report);
  renderReport(report);
  loadTkHot();
}

async function runResearch(offline) {
  const market = currentMarket();
  marketEyebrow.textContent = `${marketNames[market] || '目标市场'}市场 · POD 研究台`;
  summary.textContent = offline ? '\u6b63\u5728\u751f\u6210\u79bb\u7ebf\u6f14\u793a\u9884\u89c8\uff0c\u4e0d\u4f1a\u8986\u76d6\u5df2\u4fdd\u5b58\u65e5\u62a5...' : '\u6b63\u5728\u8bfb\u53d6\u516c\u5f00\u6765\u6e90\uff0c\u5355\u4e2a\u6765\u6e90\u5931\u8d25\u4f1a\u81ea\u52a8\u964d\u7ea7...';
  const response = await fetch(`/api/research/run?offline=${offline}&market=${encodeURIComponent(market)}`, { method: 'POST' });
  const report = await response.json();
  renderStatus(report);
  renderReport(report);
  loadTkHot();
  if (offline) summary.textContent = `\u6f14\u793a\u9884\u89c8\uff08\u672a\u4fdd\u5b58\uff09\uff1a${report.executive_summary || ''}`;
}

document.querySelector('#run-offline').addEventListener('click', () => runResearch(true));
document.querySelector('#run-live').addEventListener('click', () => runResearch(false));
tkHotSearch?.addEventListener('input', () => applyTkHotFilters());
tkHotPlatform?.addEventListener('change', () => applyTkHotFilters());
tkHotSort?.addEventListener('change', () => {
  if (tkHotSort.value === 'price' && tkHotOrder && tkHotOrder.dataset.order !== 'asc') {
    toggleTkHotOrder();
  }
  applyTkHotFilters();
});
tkHotOrder?.addEventListener('click', () => { toggleTkHotOrder(); applyTkHotFilters(); });
tkHotView?.addEventListener('change', () => applyTkHotFilters());
tkHotClear?.addEventListener('click', async () => {
  if (!confirm('确定清空商品热品列表？将删除插件采集的商品文件与后端入库的全部商品（TikTok Shop / Amazon / Mercado Livre），不可恢复；RSS、YouTube、手工视频数据不受影响。下一次“立即研究”会重新抓取商品页。')) return;
  tkHotClear.disabled = true;
  try {
    const response = await fetch('/api/tk-hot/clear', { method: 'POST' });
    const payload = await response.json();
    if (!response.ok) { alert(payload.detail || '清除失败'); return; }
    const platformNames = { amazon: 'Amazon', mercado_livre: 'Mercado Livre', mercadolivre: 'Mercado Livre', tiktok_shop: 'TikTok Shop', tiktok: 'TikTok Shop' };
    const parts = Object.entries(payload.by_platform || {}).map(([name, count]) => `${platformNames[name] || name} ${count}`);
    if (payload.extension_rows) parts.push(`插件采集 ${payload.extension_rows}`);
    const cleared = Number(payload.cleared_items || 0) + Number(payload.cleared_files || 0);
    // 把删了什么说出来：以前点完静悄悄，列表纹丝不动看着就像按钮坏了。
    if (!cleared) alert('列表里没有可清除的商品数据（可能已经清过）；下一次“立即研究”会重新抓取。');
    tkHotSig = '';
    await loadTkHot(false);
    if (cleared && tkHotCount) {
      tkHotCount.textContent = `已清除 ${payload.cleared_items || 0} 条商品${parts.length ? `（${parts.join(' · ')}）` : ''}${payload.cleared_files ? ` + ${payload.cleared_files} 个采集文件` : ''}；下一次立即研究会重新抓取`;
    }
  } catch (_) {
    alert('清除失败，请确认服务正在运行。');
  } finally {
    tkHotClear.disabled = false;
  }
});
togglePublicPages?.addEventListener('click', () => {
  const open = Boolean(publicPageBody?.hidden);
  setConfigPanelOpen(publicPageBody, togglePublicPages, open);
});
toggleMarketplace?.addEventListener('click', () => {
  const open = Boolean(marketplaceBody?.hidden);
  setConfigPanelOpen(marketplaceBody, toggleMarketplace, open);
});
marketSelect.addEventListener('change', () => {
  const market = currentMarket();
  marketEyebrow.textContent = `${marketNames[market] || '目标市场'}市场 · POD 研究台`;
  loadPublicPageConfig().catch(() => { publicPageMessage.textContent = '无法读取公开页面配置。'; });
  loadMarketplaceConfig().catch(() => { marketplaceMessage.textContent = '无法读取商品公开页面配置。'; });
  loadTkHot();
});
document.querySelector('#add-public-page').addEventListener('click', () => {
  setConfigPanelOpen(publicPageBody, togglePublicPages, true);
  publicPageFields.insertAdjacentHTML('beforeend', publicPageRow({editing: true}));
  const addedRow = publicPageFields.lastElementChild;
  renderPublicPageConfig([...publicPageFields.querySelectorAll('.public-page-row')].map(row => ({
    name: row.querySelector('[data-field="name"]')?.value || '',
    url: row.querySelector('[data-field="url"]')?.value || '',
    category: row.querySelector('[data-field="category"]')?.value || '综合趋势',
    editing: row === addedRow
  })));
  publicPageFields.lastElementChild?.querySelector('[data-field="name"]')?.focus();
});
document.querySelector('#save-public-pages').addEventListener('click', () => savePublicPageConfig().catch(() => { publicPageMessage.textContent = '保存失败，请确认服务正在运行。'; }));
document.querySelector('#add-marketplace').addEventListener('click', () => {
  setConfigPanelOpen(marketplaceBody, toggleMarketplace, true);
  marketplaceFields.insertAdjacentHTML('beforeend', marketplaceRow({editing: true}));
  const addedRow = marketplaceFields.lastElementChild;
  renderMarketplaceConfig([...marketplaceFields.querySelectorAll('.marketplace-row')].map(row => ({
    platform: row.querySelector('[data-field="platform"]')?.value || 'mercado_livre',
    name: row.querySelector('[data-field="name"]')?.value || '',
    url: row.querySelector('[data-field="url"]')?.value || '',
    query: row.querySelector('[data-field="query"]')?.value || '',
    hidden: Boolean(row.querySelector('[data-field="hidden"]')?.checked),
    editing: row === addedRow
  })));
  marketplaceFields.lastElementChild?.querySelector('[data-field="name"]')?.focus();
});
document.querySelector('#save-marketplace').addEventListener('click', () => saveMarketplaceConfig().catch(() => { marketplaceMessage.textContent = '保存失败，请确认服务正在运行。'; }));
document.querySelector('#upload-import').addEventListener('click', async () => {
  const file = importFile.files?.[0];
  if (!file) { importMessage.textContent = '请先选择 CSV 或 JSON 文件。'; return; }
  importMessage.textContent = '正在上传并保存到本机...';
  try {
    const response = await fetch('/api/imports/upload', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({filename: file.name, content: await file.text()})});
    const payload = await response.json();
    importMessage.textContent = response.ok ? `${payload.filename} 已保存；点击“立即研究”后校验并纳入日报。` : (payload.detail || '导入失败。');
  } catch (_) { importMessage.textContent = '导入失败，请确认服务正在运行。'; }
});
load().then(() => Promise.all([loadPublicPageConfig(), loadMarketplaceConfig()])).catch(() => { summary.textContent = '无法连接服务，请先启动后端。'; });

// TK 热品自动刷新：插件上传后几秒内看板自己更新（只在标签页可见时轮询，数据没变不重绘）
setInterval(() => { if (!document.hidden) loadTkHot(true); }, 4000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) loadTkHot(true); });
