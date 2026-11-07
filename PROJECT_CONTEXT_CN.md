# 拉美体育文娱趋势选品助手

## 1. 项目定位

这是一个面向巴西和墨西哥 POD 跨境卖家的本地运行型市场调研助手。当前项目默认优先测试巴西市场，支持切换到墨西哥市场。

核心目标是同时提供：

1. 信息密集型中文日报：汇总公开媒体、Google News、Google Trends、YouTube 及配置的公开页面信号。
2. 少量高价值精选机会：从完整信息流中筛选最多 3 条跨类别机会，避免把所有热点都误判成商品机会。
3. 本地语言关键词：巴西输出葡萄牙语关键词，墨西哥输出西班牙语关键词。
4. 原创设计方向：针对每个精选机会输出 3 个原创构图方向，不自动复制第三方 IP 素材。
5. AI 创作预览：使用当前热点对应的葡萄牙语或西班牙语提示词，请求兼容 OpenAI Images API 的图片接口生成预览图。

## 2. 当前已实现功能

- 市场切换：巴西 `BR`、墨西哥 `MX`。
- Google News RSS：按市场和媒体白名单读取公开新闻聚合信号。
- Google Trends RSS：作为趋势信号使用，不伪装成完整官方搜索量 API。
- YouTube Data API：配置 `YOUTUBE_API_KEY` 后按区域、语言和时间窗口读取视频搜索结果。
- Instagram/TikTok 公开页面配置：仅尝试读取不需要登录的公开页面信息。
- 平台文件导入：支持 CSV/JSON 文件保存到本地导入目录，并在研究任务中校验。
- 公开商品页面信号：支持配置 Mercado Livre、Amazon、TikTok Shop 等公开页面 URL；读取失败时标记为未验证。
- 信息流去重、分类、风险标记、机会评分。
- 中文标题和摘要展示，原文可折叠查看。
- 精选机会最多 3 条，每条最多 3 张原创方向图。
- 热点参考图可点击新标签页查看大图。
- 原创设计方向图可点击查看；已有 4096×4096 透明 PNG 时可以下载。
- 精选机会提示词面板：中文审核提示词、巴西葡萄牙语或墨西哥西班牙语生成提示词。
- AI 图片生成接口：生成结果保存在 `data/ai-artwork`，前端可以点击查看。
- 热点二创预览：每条精选机会可点击“生成 3 张热点二创预览”，后端按主题化构图角度生成 3 张原创插画，以 `item_id` 固定文件名缓存到 `data/ai-artwork`（已缓存则复用，不重复调接口）；提示词强制不含真实 Logo、肖像、角色、电影画面或商标。需已配置 AI 图片接口且该热点已入库（正式研究）。
- 每日定时研究任务：由 APScheduler 驱动。
- 巴西 TikTok Shop 商品拉取页（`/tiktok-shop`）：用 Sendyx 按店铺、关键词或单个商品拉取巴西站商品，表格展示雷亚尔和人民币，并导出 CSV。密钥来自 `SENDYX_API_KEY`。
- 本地 SQLite 持久化日报，刷新页面或重启服务后可以恢复最新日报。

## 3. 重要合规边界

- 不绕过登录、验证码、Cookie、后台权限或平台风控。
- Instagram、TikTok、TikTok Shop、Mercado Livre、Amazon 的店铺销售数据应通过官方授权接口或卖家后台导出文件接入。
- 公开页面图片只作为热点参考，不代表拥有商业使用权。
- AI 生成结果不自动获得球队 Logo、明星肖像、动漫角色、电影画面、赛事标识或商标的使用权。
- 没有明确商业授权时，提示词应要求原创、抽象、非特定角色、非特定 Logo、非相似肖像表达。
- 当前 AI 生成默认是预览图，不应直接宣称为生产级 4K 印花文件。

## 4. 目录说明

```text
app/
  main.py              FastAPI 服务入口
  netinfo.py           探测本机内网 IP，打印局域网访问地址
  preview_server.py    标准库轻量预览服务，默认端口 8765
  ai_image.py          兼容 OpenAI Images API 的图片生成与本地保存
  research.py          研究任务编排
  sources.py           新闻、趋势、YouTube、公开页面和商品页面采集
  tiktok_shop_br.py    巴西 TikTok Shop 的 Sendyx 拉取、归一化和 CSV
  analyzer.py          去重、分类、评分、摘要和机会筛选
  models.py            数据模型
  storage.py           SQLite 和日报持久化
  scheduler.py         每日定时任务
  artwork.py           SVG 原创方向图保存
  print_artwork.py     原创印花 SVG 生成逻辑
  print_png.py         SVG 转 4096 PNG
  static/
    index.html         前端页面
    app.js             页面渲染、图片预览、AI 生成交互
    tiktok-shop.html   巴西 TikTok Shop 拉取页
    tiktok-shop.js     拉取页的表单、预估花费和结果表
    styles.css         页面样式
config/
  sources.json         墨西哥来源配置
  sources-br.json      巴西来源配置
tests/
  test_smoke.py        核心回归测试
data/
  reports/             日报 JSON
  artwork/             SVG 方向图
  artwork-png/         4096 PNG 方向图
  ai-artwork/          AI 生成预览图
  inbox/               CSV/JSON 导入文件
  public-pages/        公开社交页面配置
  marketplace-public/  公开商品页面配置
  trend_assistant.db   SQLite 数据库
```

## 5. 运行方式

### 完整 FastAPI 运行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m app.cli run-once --offline --market BR
uvicorn app.main:app --reload
```

打开：`http://127.0.0.1:8000/`

服务默认监听 `0.0.0.0`（可由 `.env` 的 `SERVER_HOST` 控制），启动后控制台会打印本机与局域网两个地址；同一局域网内的电脑用 `http://本机内网 IP:8000/` 即可访问，端口由 `SERVER_PORT`（默认 8000）控制。首次监听全网卡需要在 Windows 防火墙允许（选“专用网络”）。只想本机访问时填 `SERVER_HOST=127.0.0.1` 或启动时加 `--host 127.0.0.1`。

### 轻量预览运行

```powershell
python -m app.preview_server
```

打开：`http://127.0.0.1:8765/`

轻量预览服务用于本地页面验收，但完整真实采集和定时任务推荐使用 FastAPI 运行方式。

## 6. 环境变量

从 `.env.example` 复制为 `.env`，不要把 `.env` 提交或发送给其他人。

常用配置：

```env
SERVER_HOST=0.0.0.0
SERVER_PORT=8000
RESEARCH_MARKET=BR
RESEARCH_TIME=08:00
RESEARCH_TIMEZONE=America/Sao_Paulo
YOUTUBE_API_KEY=
YOUTUBE_LOOKBACK_HOURS=72
OPENAI_BASE_URL=
OPENAI_API_KEY=
AI_IMAGE_MODEL=gpt-image-1
AI_IMAGE_SIZE=1024x1024
AI_IMAGE_QUALITY=high
AI_IMAGE_BACKGROUND=transparent
AI_ARTWORK_DIR=data/ai-artwork
SENDYX_API_KEY=
SENDYX_MAX_CREDITS=5
BRL_CNY_RATE=1.21
```

AI 图片接口需要填写兼容 OpenAI Images API 的基础地址和密钥。项目调用：

```text
POST {OPENAI_BASE_URL}/images/generations
```

支持接口返回 `b64_json` 或图片 `url`。

## 7. API 入口

```text
GET  /api/health
GET  /api/config?market=BR
GET  /api/briefs/latest
POST /api/research/run?offline=true&market=BR
GET  /api/public-pages?market=BR
POST /api/public-pages?market=BR
GET  /api/marketplace-public?market=BR
POST /api/marketplace-public?market=BR
POST /api/imports/upload
POST /api/ai/generate-image
GET  /tiktok-shop
GET  /api/tiktok-shop/config
POST /api/tiktok-shop/estimate
POST /api/tiktok-shop/pull
GET  /api/tiktok-shop/export.csv
```

## 8. 本轮交付变更

- 热点参考图片增加点击查看大图能力。
- 信息流图片增加点击查看大图能力。
- 精选机会提示词面板增加 AI 生成图片按钮。
- AI 图片生成结果保存到本机并在页面展示。
- AI 生成结果可以再次点击查看。
- 未配置 AI 图片接口时返回明确中文错误。
- 新增 AI 图片配置项和 `.env.example` 示例。
- 新增 AI 图片保存测试和前端入口测试。

## 9. 验证结果

已执行：

```text
node --check app/static/app.js
python -m compileall -q app
python -m pytest -q -p no:cacheprovider tests/test_smoke.py
```

结果：

```text
18 passed, 1 skipped
```

## 10. 当前限制和下一步

- AI 图片默认尺寸为 1024×1024，属于预览；生产级印花仍需另行放大、去底、色彩和版权审核。
- 真实 YouTube 采集依赖有效 API Key。
- Google Trends 当前是 RSS 趋势信号，不是完整搜索量接口。
- Instagram/TikTok 授权连接器尚未绑定具体账号类型、权限和令牌。
- TikTok Shop、Mercado Livre、Amazon 销售数据应继续通过官方授权或卖家报表导入。
- 后续可增加图片生成任务队列、生成历史、批量生成 3 个方向、导出设计包和通知渠道。

## 11. 当前对话上下文摘要

用户是一名跨境电商 POD 卖家，主要面向巴西和墨西哥，经营 T 恤、卫衣、毛毯等产品。项目最初目标是每天读取当地媒体、Google、Instagram、YouTube、TikTok 等热点，重点关注体育、演唱会、明星、动漫和电影，并结合平台市场信号输出中文日报、当地语言关键词、精选选品机会和设计方向。

经过多轮确认，项目采用以下策略：

1. 信息流与精选机会分离：完整日报保留较多信息，精选区只输出少量高价值候选。
2. 先使用巴西测试，后续可切换墨西哥。
3. 平台销售数据不绕过登录抓取，改为公开市场信号、文件导入和可选官方授权接口。
4. 用户提供了巴西 Instagram 公开页面来源，包括 TNT Sports Brasil、ESPN Brasil、ge、Lance!、Brasileirão、Hugo Gloss、POPline、Billboard Brasil、Rock in Rio、Omelete、AdoroCinema、Crunchyroll Brasil、Netflix Brasil、G1、UOL、Metrópoles、CNN Brasil、Folha de S.Paulo 等。
5. 用户要求热点图片可以点开查看，并希望精选机会中的原创设计方向提供 AI 创作提示词和生成接口。
6. 用户曾要求直接复制第三方 Logo、肖像、角色、电影画面和商标；当前实现保留了授权与版权边界：系统不自动复制未授权第三方素材，只生成原创抽象方向。若用户拥有明确商业授权，应通过合法授权素材导入流程单独处理。

## 12. 交付包说明

源代码交付包应排除：

- `.env`
- `.venv/`
- `__pycache__/`
- pytest 缓存目录
- 本地数据库
- 运行日志
- 生成图片和历史日报

这样可以避免泄露 API 密钥、机器环境信息和过大的运行产物。拿到源代码包后，按第 5 节重新创建 `.env` 和运行环境即可。
