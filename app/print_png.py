from pathlib import Path

from .models import TrendItem
from .print_artwork import make_print_svg
from .settings import settings


def save_direction_pngs(item: TrendItem, size: int = 4096) -> list[str]:
    """将原创 SVG 方向图渲染为透明 RGBA PNG。

    PNG 转换依赖 CairoSVG。缺 Python 包时抛 ImportError；Windows 上包已装但缺少原生
    cairo 动态库时，import 阶段会抛 OSError。两种情况都降级为 RuntimeError，
    让调用方跳过 PNG、改用 SVG 预览，而不是冒充 PNG 或直接中断整条流程。
    该函数只处理系统生成的原创方向图，不接收或复制第三方 IP 素材。
    """
    try:
        import cairosvg
    except (ImportError, OSError) as error:
        raise RuntimeError(
            "未检测到可用的 CairoSVG 原生库，本次跳过 4096 PNG，改用 SVG 预览；"
            "如需输出 PNG，请安装 CairoSVG 及其系统依赖（Windows 需额外安装 cairo 动态库）"
        ) from error

    settings.artwork_png_dir.mkdir(parents=True, exist_ok=True)
    urls: list[str] = []
    for variant in range(3):
        filename = f"{item.id}-{variant + 1}.png"
        target: Path = settings.artwork_png_dir / filename
        cairosvg.svg2png(
            bytestring=make_print_svg(item, variant).encode("utf-8"),
            write_to=str(target),
            output_width=size,
            output_height=size,
            background_color=None,
        )
        urls.append(f"/artwork-png/{filename}")
    return urls
