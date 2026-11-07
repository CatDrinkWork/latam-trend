import os
import sys
from dataclasses import dataclass
from pathlib import Path
try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(path):
        if not path.exists():
            return
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())

# 运行环境根目录：
# - 冻结成 exe 后，可写的 data/ 目录跟随 exe 所在目录，方便分发后就地持久化数据库、日报和设计图；
#   只读的内置资源（.env、config）从 PyInstaller 解包目录读取。
# - 普通源码运行时两者都是项目根目录，行为与之前完全一致。
if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
    BUNDLE = Path(getattr(sys, "_MEIPASS", ROOT))
else:
    ROOT = Path(__file__).resolve().parents[1]
    BUNDLE = ROOT

# .env 优先读 exe 同级（便于外部覆盖密钥），否则回退到随包内置的副本。
_env_file = ROOT / ".env"
if not _env_file.exists():
    _env_file = BUNDLE / ".env"
load_dotenv(_env_file)

@dataclass(frozen=True)
class Settings:
    app_name: str = os.getenv("APP_NAME", "拉美体育文娱趋势选品助手")
    # 监听地址：默认 0.0.0.0（全部网卡），同一局域网内的同事可直接打开看板；
    # 只想本机访问时在 .env 里改成 SERVER_HOST=127.0.0.1，或用 run.py --host 127.0.0.1 覆盖。
    server_host: str = os.getenv("SERVER_HOST", "0.0.0.0").strip() or "0.0.0.0"
    server_port: int = int(os.getenv("SERVER_PORT", "8000"))
    database_path: Path = ROOT / os.getenv("DATABASE_PATH", "data/trend_assistant.db")
    report_dir: Path = ROOT / os.getenv("REPORT_DIR", "data/reports")
    artwork_dir: Path = ROOT / os.getenv("ARTWORK_DIR", "data/artwork")
    artwork_png_dir: Path = ROOT / os.getenv("ARTWORK_PNG_DIR", "data/artwork-png")
    inbox_dir: Path = ROOT / "data" / "inbox"
    public_pages_dir: Path = ROOT / "data" / "public-pages"
    marketplace_pages_dir: Path = ROOT / "data" / "marketplace-public"
    source_config: Path = BUNDLE / "config" / "sources.json"
    research_time: str = os.getenv("RESEARCH_TIME", "08:00")
    research_market: str = os.getenv("RESEARCH_MARKET", "MX").upper()
    research_timezone: str = os.getenv("RESEARCH_TIMEZONE", "America/Sao_Paulo" if os.getenv("RESEARCH_MARKET", "MX").upper() == "BR" else "America/Mexico_City")
    youtube_api_key: str = os.getenv("YOUTUBE_API_KEY", "")
    youtube_lookback_hours: int = int(os.getenv("YOUTUBE_LOOKBACK_HOURS", "72"))
    public_page_timeout_seconds: int = int(os.getenv("PUBLIC_PAGE_TIMEOUT_SECONDS", "20"))
    public_page_max_items: int = int(os.getenv("PUBLIC_PAGE_MAX_ITEMS", "5"))
    public_page_user_agent: str = os.getenv("PUBLIC_PAGE_USER_AGENT", "LatamTrendAssistant/0.3 public-research")
    # TikTok 类目页内嵌数据只有封面图，详情图/SKU/描述需再逐个抓 PDP。
    # limit 是每个类目页最多富化的商品数（0 关掉，保持旧的只取列表行为），delay 是单请求间隔秒数。
    tiktok_pdp_detail_limit: int = int(os.getenv("TIKTOK_PDP_DETAIL_LIMIT", "20"))
    tiktok_pdp_detail_delay: float = float(os.getenv("TIKTOK_PDP_DETAIL_DELAY", "1.0"))
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "").rstrip("/")
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_model: str = os.getenv("OPENAI_MODEL", "")
    ai_image_model: str = os.getenv("AI_IMAGE_MODEL", "gpt-image-1")
    ai_image_size: str = os.getenv("AI_IMAGE_SIZE", "1024x1024")
    ai_image_quality: str = os.getenv("AI_IMAGE_QUALITY", "high")
    ai_image_background: str = os.getenv("AI_IMAGE_BACKGROUND", "transparent")
    # 图像生成比普通请求慢得多（中转站 gpt-image 系列常需 30~120s），单独给长超时。
    ai_image_timeout_seconds: int = int(os.getenv("AI_IMAGE_TIMEOUT_SECONDS", "180"))
    ai_artwork_dir: Path = ROOT / os.getenv("AI_ARTWORK_DIR", "data/ai-artwork")
    request_timeout_seconds: int = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "20"))
    # 巴西 TikTok Shop 走 Sendyx。密钥只从环境读取，禁止写进代码或提交到仓库。
    sendyx_api_key: str = os.getenv("SENDYX_API_KEY", "").strip()
    sendyx_base_url: str = os.getenv("SENDYX_BASE_URL", "https://developers.sendyx.com").rstrip("/")
    # 套餐价不同。文档只按积分计费（每次 0.10）。这里用 1 积分约 R$0.60 做页面上的约数，可改。
    sendyx_credit_brl: float = float(os.getenv("SENDYX_CREDIT_BRL", "0.60"))
    tiktok_shop_max_credits: float = float(os.getenv("SENDYX_MAX_CREDITS") or os.getenv("TIKTOK_SHOP_MAX_CHARGE_USD") or "5")
    tiktok_shop_timeout_seconds: int = int(os.getenv("TIKTOK_SHOP_TIMEOUT_SECONDS") or "60")
    # 2026-11 前后雷亚尔兑人民币大约 1.21；页面可改，也可临时拉一次公开汇率。
    brl_cny_rate: float = float(os.getenv("BRL_CNY_RATE", "1.21"))
    tiktok_shop_dir: Path = ROOT / "data" / "tiktok-shop"
    use_system_proxy: bool = os.getenv("USE_SYSTEM_PROXY", "false").strip().lower() in {"1", "true", "yes", "on"}
    outbound_proxy: str = os.getenv("OUTBOUND_PROXY", "").strip()
    # 仅在本机代理替换 HTTPS 证书且本机已确认代理可信时启用。
    allow_insecure_proxy_tls: bool = os.getenv("ALLOW_INSECURE_PROXY_TLS", "false").strip().lower() in {"1", "true", "yes", "on"}

settings = Settings()
settings.database_path.parent.mkdir(parents=True, exist_ok=True)
settings.report_dir.mkdir(parents=True, exist_ok=True)
settings.artwork_dir.mkdir(parents=True, exist_ok=True)
settings.artwork_png_dir.mkdir(parents=True, exist_ok=True)
settings.ai_artwork_dir.mkdir(parents=True, exist_ok=True)
settings.inbox_dir.mkdir(parents=True, exist_ok=True)
settings.public_pages_dir.mkdir(parents=True, exist_ok=True)
settings.marketplace_pages_dir.mkdir(parents=True, exist_ok=True)
settings.tiktok_shop_dir.mkdir(parents=True, exist_ok=True)
