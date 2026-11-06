from .models import TrendItem
from .print_artwork import make_print_svg
from .settings import settings


def save_direction_svgs(item: TrendItem) -> list[str]:
    urls = []
    for variant in range(3):
        filename = f"{item.id}-{variant + 1}.svg"
        target = settings.artwork_dir / filename
        target.write_text(make_print_svg(item, variant), encoding="utf-8")
        urls.append(f"/artwork/{filename}")
    return urls


def save_direction_svg(item: TrendItem) -> str:
    return save_direction_svgs(item)[0]
