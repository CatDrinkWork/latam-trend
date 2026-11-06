# TikTok Shop 选品采集插件（MV3）

在你**自己已登录的浏览器**里被动采集 TikTok Shop **搜索页 / 类目页 / 商品页** 上你本来就能看到的商品数据（标题、价格、已售、评分、评价数、图片、链接），一键**回传本地趋势看板**或导出 CSV/JSON。

> 为什么用浏览器插件而不是让服务器抓？
> 后端 `httpx` 拿到的 TikTok Shop 类目/搜索页是前端异步渲染的空壳，还会撞验证码。插件跑在你已加载好的页面里，直接截获**页面自己请求到的接口 JSON**（并有 DOM 兜底），天然绕开渲染和验证码问题。

## 合规红线
- 插件**不读取、不上传**任何账号、密码、Cookie 或令牌。
- 只采集你当前浏览页面上可见的公开数据。
- 请**低频、个人选品研究**用途，不要高频爬全站，遵守 TikTok 条款、降低账号风险。

## 安装（Chrome / Edge）
1. 打开 `chrome://extensions`（Edge 用 `edge://extensions`）。
2. 右上角开启「开发者模式」。
3. 点「加载已解压的扩展程序」，选择本目录 `extension/`。
4. 工具栏出现「TikTok Shop 选品采集」图标。

## 使用流程
1. 先在项目根目录启动看板：`python run.py`（默认 `http://127.0.0.1:8000`）。
2. 正常在 `shop.tiktok.com` 搜索 / 浏览类目页（如 T恤 `camiseta`、露脐装 `blusa cropped`、瑜伽服 `conjunto de yoga`，或你自己的搜索词）。
   - 也可用插件面板里的「预设类目」按钮或「打开搜索页」批量开标签。
3. 逛到目标页后点「采集当前页」才会采集（进入页面不再自动采集；接口数据先缓存在内存，点采集时才落库）。
4. 点「上传到本地看板」→ 数据写入 `data/inbox/`。
5. 回到看板点「立即研究」，这些商品信号（价格 / 已售 / 评分）就会进日报。
   - 不想开看板时，可用「导出 CSV / JSON / Excel」自己留存。

## 各文件职责
| 文件 | 运行环境 | 作用 |
|---|---|---|
| `manifest.json` | — | MV3 配置；申请 `shop.tiktok.com` + 本地看板 host 权限 |
| `inject.js` | 页面 MAIN world | 钩住 `fetch` / `XHR`，截获商品接口 JSON 转发给内容脚本 |
| `content.js` | 隔离世界 | 递归识别商品对象、规范化字段、DOM 兜底、去重存 `chrome.storage.local` |
| `background.js` | service worker | 代理上传到看板（绕开页面 CORS）、按词打开搜索页 |
| `popup.html` / `popup.js` | 面板 | 预设类目、自定义词、采集/上传/导出控制台 |

## 数据字段映射
采集结果按看板 `load_manual_imports` 可识别的字段输出：
`title / url / price / currency / rating / review_count / sold_count / image_url / marketplace / search_query / data_source=extension / marketplace_signal_confidence=浏览器观察`，其余（summary、category、market=BR、language=pt-BR 等）留默认值，看板入库时会自动补齐。

## 已知边界
- 字段完整度取决于页面接口结构：接口里有什么就采什么；解析不到时 DOM 兜底通常只有标题 / 价格 / 图片。
- `openSearch` 用的搜索 URL（`/search?q=`）可能随 TikTok 改版变化；打不开就直接在地址栏搜，到页后点「采集当前页」即可。
- 只支持 `shop.tiktok.com` 网页版；`tiktok.com` 视频流带货、卖家中心罗盘不在本插件范围内。
- 若看板端口不是 8000：在扩展的 service worker 控制台执行
  `chrome.storage.local.set({overrideBaseUrl:"http://127.0.0.1:xxxx"})`。
