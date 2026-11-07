import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from .ai_image import AIImageError, generate_directions, generate_image
from .analyzer import build_direction_prompts
from .models import TrendItem
from .netinfo import access_lines
from .research import run_research
from .settings import settings
from .sources import MARKET_DEFAULTS, load_source_config, normalize_market, public_marketplace_config, public_page_config, save_public_marketplace_config, save_public_page_config
from .tiktok_shop_br import TikTokShopCallError, TikTokShopConfigError, account_usage, enrich_saved_product, estimate_pull, load_latest, parse_request, products_to_csv, public_config, pull as pull_tiktok_shop, save_latest
from .storage import Storage

ROOT = Path(__file__).parent
storage = Storage()

class Handler(BaseHTTPRequestHandler):
    def _send(self, status, content, content_type="application/json; charset=utf-8"):
        if isinstance(content, str):
            content = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            return self._send(200, json.dumps({"status":"ok","app":settings.app_name}, ensure_ascii=False))
        if parsed.path == "/api/config":
            market = normalize_market(parse_qs(parsed.query).get("market", ["MX"])[0])
            config = load_source_config(market)
            language = "pt-BR" if market == "BR" else "es-MX"
            return self._send(200, json.dumps({"market": market, "language": language, "research_time": settings.research_time, "timezone": MARKET_DEFAULTS[market]["timezone"], "source_groups": {key: len(value) for key, value in config.items()}, "public_pages": public_page_config(market)}, ensure_ascii=False))
        if parsed.path == "/api/public-pages":
            market = normalize_market(parse_qs(parsed.query).get("market", ["BR"])[0])
            return self._send(200, json.dumps({"market": market, "sources": public_page_config(market)}, ensure_ascii=False))
        if parsed.path == "/api/marketplace-public":
            market = normalize_market(parse_qs(parsed.query).get("market", ["BR"])[0])
            return self._send(200, json.dumps({"market": market, "sources": public_marketplace_config(market)}, ensure_ascii=False))
        if parsed.path == "/api/briefs/latest":
            report = storage.latest_report()
            return self._send(200 if report else 404, json.dumps(report or {"detail":"还没有日报"}, ensure_ascii=False))
        if parsed.path.startswith("/artwork/"):
            return self._file(settings.artwork_dir / Path(parsed.path.removeprefix("/artwork/")).name, "image/svg+xml")
        if parsed.path.startswith("/artwork-png/"):
            return self._file(settings.artwork_png_dir / Path(parsed.path.removeprefix("/artwork-png/")).name, "image/png")
        if parsed.path.startswith("/ai-artwork/"):
            return self._file(settings.ai_artwork_dir / Path(parsed.path.removeprefix("/ai-artwork/")).name, "image/png")
        if parsed.path == "/tiktok-shop":
            return self._file(ROOT / "static" / "tiktok-shop.html", "text/html; charset=utf-8")
        if parsed.path == "/api/tiktok-shop/usage":
            try:
                payload = account_usage()
            except TikTokShopCallError as error:
                payload = {"configured": True, "credits_remaining": None, "error": str(error)}
            return self._send(200, json.dumps(payload, ensure_ascii=False))
        if parsed.path == "/api/tiktok-shop/config":
            live = parse_qs(parsed.query).get("live_rate", ["false"])[0].lower() in {"1", "true", "yes"}
            return self._send(200, json.dumps(public_config(live_rate=live), ensure_ascii=False))
        if parsed.path == "/api/tiktok-shop/latest":
            latest = load_latest()
            return self._send(200 if latest else 404, json.dumps(latest or {"detail": "还没有拉取结果"}, ensure_ascii=False))
        if parsed.path == "/api/tiktok-shop/export.csv":
            latest = load_latest()
            if not latest:
                return self._send(404, json.dumps({"detail": "还没有拉取结果"}, ensure_ascii=False))
            content = products_to_csv(latest.get("products") or [])
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="tiktok-shop-br.csv"')
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        if parsed.path == "/" or parsed.path.startswith("/static/"):
            relative = "index.html" if parsed.path == "/" else parsed.path.removeprefix("/static/")
            content_type = "text/html; charset=utf-8" if relative.endswith(".html") else "text/css; charset=utf-8" if relative.endswith(".css") else "application/javascript; charset=utf-8"
            return self._file(ROOT / "static" / relative, content_type)
        return self._send(404, "Not Found", "text/plain; charset=utf-8")
    def _file(self, path, content_type):
        if not path.exists() or not path.is_file():
            return self._send(404, "Not Found", "text/plain; charset=utf-8")
        return self._send(200, path.read_bytes(), content_type)
    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/public-pages":
            market = normalize_market(parse_qs(parsed.query).get("market", ["BR"])[0])
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                saved = save_public_page_config(payload.get("sources", []), market)
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                return self._send(400, json.dumps({"detail": str(error)}, ensure_ascii=False))
            return self._send(200, json.dumps({"market": market, "sources": saved}, ensure_ascii=False))
        if parsed.path == "/api/marketplace-public":
            market = normalize_market(parse_qs(parsed.query).get("market", ["BR"])[0])
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                saved = save_public_marketplace_config(payload.get("sources", []), market)
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                return self._send(400, json.dumps({"detail": str(error)}, ensure_ascii=False))
            return self._send(200, json.dumps({"market": market, "sources": saved}, ensure_ascii=False))
        if parsed.path == "/api/imports/upload":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                filename = str(payload.get("filename", "")).strip()
                content = payload.get("content")
                suffix = Path(filename).suffix.lower()
                if suffix not in {".csv", ".json"}:
                    raise ValueError("目前只支持 CSV 或 JSON 文件")
                if not isinstance(content, str) or not content.strip():
                    raise ValueError("文件内容为空")
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name).strip("._") or f"import{suffix}"
                target = settings.inbox_dir / safe_name
                target.write_text(content, encoding="utf-8-sig" if suffix == ".csv" else "utf-8")
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                return self._send(400, json.dumps({"detail": str(error)}, ensure_ascii=False))
            return self._send(200, json.dumps({"filename": safe_name, "status": "已保存", "message": "文件已保存到本地导入目录；点击立即研究后会校验并纳入报告"}, ensure_ascii=False))
        if parsed.path == "/api/ai/generate-image":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                result = generate_image(payload.get("prompt", ""))
            except (AIImageError, TypeError, json.JSONDecodeError) as error:
                return self._send(400, json.dumps({"detail": str(error)}, ensure_ascii=False))
            return self._send(200, json.dumps({**result, "message": "AI 生成预览已保存到本机"}, ensure_ascii=False))
        if parsed.path == "/api/ai/generate-directions":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                item_id = str(payload.get("item_id", "")).strip()
                if not item_id:
                    raise ValueError("缺少 item_id")
                stored = storage.get_item(item_id)
                if not stored:
                    raise ValueError("该热点尚未入库；请先用“立即研究”生成正式日报后再生成二创图。")
                fields = TrendItem.__dataclass_fields__
                item = TrendItem(**{key: value for key, value in stored.items() if key in fields})
                result = generate_directions(build_direction_prompts(item), item_id)
            except (AIImageError, TypeError, ValueError, json.JSONDecodeError) as error:
                return self._send(400, json.dumps({"detail": str(error)}, ensure_ascii=False))
            return self._send(200, json.dumps({**result, "message": "已生成或复用该热点的 3 张原创二创预览"}, ensure_ascii=False))
        if parsed.path == "/api/tiktok-shop/detail":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                result = enrich_saved_product(payload)
            except (TikTokShopConfigError, TikTokShopCallError, TypeError, ValueError, json.JSONDecodeError) as error:
                status = 402 if isinstance(error, TikTokShopCallError) and ("402" in str(error) or "余额不足" in str(error)) else 400
                return self._send(status, json.dumps({"detail": str(error)}, ensure_ascii=False))
            except Exception as error:
                return self._send(500, json.dumps({"detail": f"拉取详情失败：{error.__class__.__name__}: {str(error)[:240]}"}, ensure_ascii=False))
            return self._send(200, json.dumps(result, ensure_ascii=False))
        if parsed.path in {"/api/tiktok-shop/estimate", "/api/tiktok-shop/pull"}:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                request = parse_request(payload)
                if parsed.path.endswith("/estimate"):
                    result = estimate_pull(request)
                else:
                    result = pull_tiktok_shop(request)
                    try:
                        save_latest(result)
                    except OSError as error:
                        result.setdefault("notices", []).append(f"结果已返回，但没能写到本机：{error}")
            except (TikTokShopConfigError, TypeError, ValueError, json.JSONDecodeError) as error:
                return self._send(400, json.dumps({"detail": str(error)}, ensure_ascii=False))
            except Exception as error:
                return self._send(500, json.dumps({"detail": f"拉取失败：{error.__class__.__name__}: {str(error)[:240]}"}, ensure_ascii=False))
            return self._send(200, json.dumps(result, ensure_ascii=False))
        if parsed.path != "/api/research/run":
            return self._send(404, "Not Found", "text/plain; charset=utf-8")
        offline = parse_qs(parsed.query).get("offline", ["false"])[0].lower() == "true"
        market = normalize_market(parse_qs(parsed.query).get("market", ["MX"])[0])
        report = run_research(offline=offline, market=market, persist=not offline)
        return self._send(200, json.dumps(report.to_dict(), ensure_ascii=False))
    def log_message(self, format, *args):
        return

def main():
    port = int(os.getenv("PREVIEW_PORT", "8765"))
    # 监听地址与看板服务保持一致，默认 0.0.0.0 方便局域网内其他电脑一起验收页面。
    host = settings.server_host
    server = ThreadingHTTPServer((host, port), Handler)
    for line in access_lines(host, port):
        print(line)
    server.serve_forever()

if __name__ == "__main__":
    main()
