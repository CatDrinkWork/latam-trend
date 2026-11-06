from .analyzer import build_report
from .artwork import save_direction_svgs
from .print_png import save_direction_pngs
from .sources import collect_sources_detailed
from .storage import Storage

def run_research(offline: bool = False, market: str = "MX", persist: bool = True):
    collection = collect_sources_detailed(offline=offline, market=market)
    report = build_report(collection.items, collection.degraded, collection.statuses, collection.manual_imports, market=market)
    for item in report.items:
        item.artwork_urls = item.artwork_urls[:3] or save_direction_svgs(item)
        try:
            item.artwork_png_urls = item.artwork_png_urls[:3] or save_direction_pngs(item)
        except RuntimeError as error:
            item.data_notes = list(dict.fromkeys(item.data_notes + [str(error)]))
        item.design_direction = f"{item.design_direction} 设计方向图：{item.artwork_urls[0]}"
    if persist and report.items:
        storage = Storage()
        storage.save_items(report.items)
        storage.save_report(report)
    return report
