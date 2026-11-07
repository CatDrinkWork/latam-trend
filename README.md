# 拉美体育文娱趋势选品助手

面向墨西哥和巴西 POD 卖家的本地可运行 MVP，当前可切换市场并优先测试巴西。

## 当前能力

- 配置化读取 Google News RSS，并按目标市场的媒体白名单拆分来源；墨西哥使用 El Universal、Milenio、Excélsior，巴西使用 Globo、UOL、CNN Brasil、Omelete 的 Google News 站点聚合查询。
- 读取目标市场的 Google Trends 趋势 RSS；页面明确标注它是趋势信号，不把它伪装成完整官方 API。
- YouTube Data API 支持巴西或墨西哥区域、当地语言关键词和发布时间窗口；未填写密钥时显示“未配置”。
- 第一阶段支持配置无需登录的 Instagram/TikTok 公开主页或 Hashtag URL，读取页面标题、描述、话题词和页面可见指标，并标记为公开页面信号。
- Instagram、TikTok、TikTok Shop、Mercado Libre、Amazon 通过授权接口或人工导出目录接入，未授权时显示真实状态，不伪造数据。
- 每个来源记录成功、未配置、人工导入、本次失败和演示数据状态，并在日报中显示失败原因和覆盖警告。
- 对热点去重、分类、机会评分和 IP 风险标记。
- 输出信息密集型中文日报、目标市场本地语言长尾关键词、产品建议和原创设计方向。
- 日报保留完整信息流，精选区默认只保留最多 3 条跨类别机会，避免把所有热点都误当成上新建议。
- 生成原创设计方向 SVG，不复制明星、球队、动漫或电影原始素材。
- 每个精选机会最多保留 3 个原创方向；安装 CairoSVG 后同步输出 4096×4096、RGBA 透明背景 PNG，可在页面点击预览或下载。
- 中文标题和摘要优先展示；没有配置可验证的翻译模型时，系统只显示规则关键词译文并保留原文折叠区，不把降级结果冒充完整翻译。
- 提供网页看板、JSON API 和一次性研究命令。

## 本地运行

需要 Python 3.12。

### 最简单：一键启动

在项目根目录执行下面任一种即可，会自动启动服务并打开浏览器（无需手打 uvicorn，也不会有相对导入报错）：

    python run.py                # 启动看板
    python run.py --offline      # 先用离线演示数据生成一份日报再启动
    python run.py --reload       # 开发模式，改代码自动重启

Windows 也可直接双击 启动看板.bat。

### 局域网访问（同事一起看看板）

默认已监听全网卡（`SERVER_HOST=0.0.0.0`），启动后控制台会同时打印本机和局域网地址，例如：

    本机访问：http://127.0.0.1:8000/
    局域网访问（同事用这个）：http://192.168.1.23:8000/

同一局域网内的电脑直接在浏览器里输上面那个内网 IP 即可打开看板（查本机 IP：`ipconfig`）。

- 首次监听全网卡时 Windows 可能弹防火墙提示，请勾选“专用网络”允许；仍访问不通就用管理员 PowerShell 放行端口：`New-NetFirewallRule -DisplayName "latam-trend" -Direction Inbound -LocalPort 8000 -Protocol TCP -Profile Private -Action Allow`。
- 只想本机访问：在 .env 里改成 `SERVER_HOST=127.0.0.1`，或启动时加 `--host 127.0.0.1`。
- 看板数据是本机 SQLite 数据库，局域网上的是同一个库；多人同时操作时注意别互相覆盖保存。

### 完整 FastAPI 手动运行

    python -m venv .venv
    .\.venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    python -m app.cli run-once
    uvicorn app.main:app --reload

打开 http://127.0.0.1:8000（局域网内其他电脑用本机内网 IP 访问，监听地址由 .env 的 `SERVER_HOST` 控制，默认 `0.0.0.0`）。

当前环境未安装第三方依赖时，可使用标准库预览服务：

    python -m app.preview_server

然后打开 http://127.0.0.1:8765。

离线验证：

    python -m app.cli run-once --offline --market BR

切换到墨西哥：

    python -m app.cli run-once --offline --market MX

## 配置

复制 .env.example 为 .env，按需填写 YouTube API、发布时间窗口、AI 模型、日报时间和时区；定时任务可用 `RESEARCH_MARKET=BR` 指定巴西。监听地址和端口用 `SERVER_HOST`（默认 `0.0.0.0`，局域网可访问）和 `SERVER_PORT`（默认 8000）。

Instagram、TikTok 和销售平台只允许通过授权接口、第三方合规服务或人工导入接入，不包含绕过登录、验证码或平台风控的抓取代码。
公开页面采集也不使用密码、Cookie、验证码或后台地址；页面需要登录、动态渲染失败或拒绝访问时，来源会显示失败，不会把缺失指标当成 0。

## 巴西 TikTok Shop 商品拉取

看板右上角「巴西店品」，或直接打开 http://127.0.0.1:8000/tiktok-shop 。

在 `.env` 里配置下面几项。密钥只放在本机，不要写进代码，也不要提交到仓库：

```env
ANYAPI_KEY=
TIKTOK_SHOP_MAX_CHARGE_USD=1
TIKTOK_SHOP_TIMEOUT_SECONDS=60
BRL_CNY_RATE=1.21
```

`ANYAPI_KEY` 是 [AnyAPI](https://api.getanyapi.com) 的密钥，请求头使用 `Authorization: Bearer <ANYAPI_KEY>`。巴西 TikTok Shop 拉取走这一个接口，不再调用 Apify。`TIKTOK_SHOP_MAX_CHARGE_USD` 是这一次拉取的花费上限，到顶后停止继续发请求。旧环境变量 `APIFY_MAX_TOTAL_CHARGE_USD` 和 `APIFY_RUN_TIMEOUT_SECONDS` 仍可作为回退。`BRL_CNY_RATE` 是雷亚尔兑人民币，页面上的价格会同时显示 BRL 和按这个汇率换算的人民币；页面也可以临时读取一次公开汇率，读不到就用这里的配置（2026 年 11 月大约 1.21）。

费用按请求计算，不是按商品条数（2026-11 公开价）：

- 关键词 `POST /v1/run/tiktok_shop.search`：约 $0.00095/次，`limit` 1–30。巴西站常常一次就返回大约 30 条。
- 店铺 `POST /v1/run/tiktok_shop.shop_products`：约 $0.0012/页，每页大约 20 条。有 `nextCursor` 且还没到条数上限时才翻页。
- 详情 `POST /v1/run/tiktok_shop.product`：约 $0.00095/次。列表结果已经带主图、价格和销量；只有勾了「再拉商品详情」才会再请求。

页面上可以填：

- 店铺：数字 seller ID、带数字 ID 的店铺页，或 `https://vt.tiktok.com/XXXX/` 这类短链。短链的 HTTP 跳转会落到 `snssdk1180://ec/store?sellerId=<id>`，程序只解析这个地址里的 `sellerId`，不会再请求 App scheme，然后拼成 `https://www.tiktok.com/shop/store/shop/<sellerId>`。如果原链接已经是 `/store/<slug>/<id>`，就保留原来的 slug。只有名字、没有数字 ID 的店铺链接会被拒绝。
- 关键词：巴西站搜索。可以填「标题需包含」，过滤发生在本地；这一次请求的费用不会因为滤掉几行而减少。
- 单个商品：商品链接或商品 ID。已有的 TikTok 商品链接会原样交给详情接口；只有数字 ID 时拼成 `https://www.tiktok.com/shop/pdp/<id>`。详情结果通常有多张展示图、评分、销量和店铺名，往往没有长描述。

点拉取之前，页面按上面的单价显示预估花费。结果在表格里，可导出 CSV，最近一次也写在 `data/tiktok-shop/latest.json`。

## 输出目录

- data/reports：日报 JSON。
- data/artwork：原创设计方向 SVG。
- data/artwork-png：原创方向的 4096×4096 透明 PNG。PNG 只处理系统生成的原创方向图，或用户明确拥有授权的素材；不会直接复制未授权的球队标识、明星肖像、动漫角色、电影画面或商标。
- data/trend_assistant.db：本地 SQLite 数据库。

机会评分不是销量预测。体育、明星、动漫、电影热点默认经过 IP 风险门禁；高风险热点只输出研究和原创抽象方向。
每次研究会同时保存 `items`（完整信息流）、`opportunities`（精选机会）、`daily_digest`（日报摘要、分类分布、来源覆盖、覆盖警告与风险说明）、`source_status`（逐来源状态）和 `manual_imports`（导入文件校验结果），因此刷新页面或服务重启后仍可从最新日报恢复。

## 真实数据接入边界

- YouTube 使用官方 `search.list` 接口，配置 `YOUTUBE_API_KEY` 后才会发起请求，并默认只读取最近 72 小时结果。
- Google Trends 当前使用可读取的趋势 RSS，属于趋势信号；不能将其当作可任意查询的完整搜索量 API。
- Instagram、TikTok 和 TikTok Shop 需要对应账号类型、应用权限和令牌。没有这些条件时，只能把平台导出文件放入 `data/inbox`。
- Amazon 和 Mercado Libre 的销售、搜索或订单字段必须来自你有权访问的卖家报表或授权接口。系统不会绕过登录、验证码或风控抓取页面。
- 体育、明星、动漫和电影热点只用于研究与原创设计方向，发布前仍需完成商标、版权、肖像和赛事标识审核。
- 公开页面配置保存于 `data/public-pages/public-pages-br.json` 或对应市场文件，也可以在网页看板的公开页面配置区域保存。
