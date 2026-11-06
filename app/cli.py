import argparse
import json
import sys
from pathlib import Path

from .research import run_research

DEFAULT_TEMPLATE = str(Path(__file__).resolve().parents[1] / "config" / "tk_bulk_template.xlsx")


def _run_once(args: argparse.Namespace) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(run_research(offline=args.offline, market=args.market).to_dict(), ensure_ascii=False, indent=2))


def _tk_bulk(args: argparse.Namespace) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    from .tk_bulk_upload import load_products_file, list_categories, build_bulk_upload, BulkDefaults

    template = args.template
    if args.list_categories:
        for i, (name, cid) in enumerate(list_categories(template), start=1):
            print(f"{i:>2}. {name}  (id={cid})")
        return

    if not args.input:
        raise SystemExit("需要 --input 指定插件导出的选中商品 JSON")
    products = load_products_file(args.input)
    if not products:
        raise SystemExit("导出文件里没有可用商品（需含标题或图片）")

    missing = [n for n, v in (("--category", args.category), ("--price", args.price), ("--quantity", args.quantity), ("--weight", args.weight)) if v in (None, "")]
    if missing and not args.defaults_json:
        raise SystemExit("缺少整批必填项：" + " ".join(missing) + "；或用 --defaults-json 提供")

    if args.defaults_json:
        data = json.loads(Path(args.defaults_json).read_text(encoding="utf-8-sig"))
        defaults = BulkDefaults(**data)
    else:
        defaults = BulkDefaults(
            category=args.category, price=args.price, quantity=args.quantity, parcel_weight=args.weight,
            brand=args.brand, parcel_length=args.length, parcel_width=args.width, parcel_height=args.height,
            delivery=args.delivery, seller_sku_prefix=args.sku_prefix, max_images=args.max_images,
            property_name_1=args.property_name, property_value_1=args.property_value,
            min_order=args.min_order, max_order=args.max_order, size_chart=args.size_chart,
        )

    oss_client = None
    if not args.dry_run:
        from .object_storage import ObjectStorageClient, ObjectStorageConfig
        oss_client = ObjectStorageClient(ObjectStorageConfig.load(args.oss_config))

    from datetime import datetime
    out = args.out or str(Path(args.input).with_name(Path(args.input).stem + f"-bulk-{datetime.now():%Y%m%d-%H%M%S}.xlsx"))
    stats = build_bulk_upload(
        products, defaults, template, out,
        oss_client=oss_client, batch=args.batch, prefix=args.prefix, dry_run=args.dry_run,
        convert_png=not args.no_convert,
    )
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    if stats.get("image_failures"):
        print(f"\n⚠ 有 {len(stats['image_failures'])} 张图重传失败（前 5 条）：")
        for f in stats["image_failures"][:5]:
            print("  -", f)


def main() -> None:
    parser = argparse.ArgumentParser(description="拉美体育文娱趋势研究 / TikTok 批量上传工具")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run-once", help="运行一次研究")
    run_parser.add_argument("--offline", action="store_true", help="使用离线演示数据")
    run_parser.add_argument("--market", choices=("MX", "BR"), default="MX", help="目标市场")
    run_parser.set_defaults(func=_run_once)

    tk = subparsers.add_parser("tk-bulk", help="把插件导出的选中商品生成 TikTok 批量上传 Excel（图片重传自有 OSS）")
    tk.add_argument("--input", help="插件“导出选中·JSON”得到的文件")
    tk.add_argument("--template", default=DEFAULT_TEMPLATE, help="官方批量上传模板 xlsx（默认 config/tk_bulk_template.xlsx）")
    tk.add_argument("--out", help="输出 xlsx 路径（默认与 input 同名 -bulk.xlsx）")
    tk.add_argument("--list-categories", action="store_true", help="打印模板允许的类目后退出")
    tk.add_argument("--defaults-json", help="用 JSON 提供整批默认值（覆盖命令行）")
    # 整批统一必填
    tk.add_argument("--category", help="类目路径文本，须在下拉列表内（见 --list-categories）")
    tk.add_argument("--price", type=float, help="零售价（本地币种，不含符号）")
    tk.add_argument("--quantity", type=int, help="库存数量")
    tk.add_argument("--weight", type=float, help="包裹重量(g)")
    tk.add_argument("--brand", default="无品牌", help="品牌，默认“无品牌”")
    # 整批可选
    tk.add_argument("--length", type=float)
    tk.add_argument("--width", type=float)
    tk.add_argument("--height", type=float)
    tk.add_argument("--delivery", default="")
    tk.add_argument("--sku-prefix", default="", help="商家 SKU 前缀（后接商品ID）")
    tk.add_argument("--property-name", default="", help="主要变体名称，如 颜色")
    tk.add_argument("--property-value", default="", help="主要变体值，如 黑/白/粉")
    tk.add_argument("--min-order", type=int)
    tk.add_argument("--max-order", type=int)
    tk.add_argument("--size-chart", default="")
    tk.add_argument("--max-images", type=int, default=9, help="每个商品最多重传几张图（模板上限 9）")
    # 存储 / 批次
    tk.add_argument("--prefix", default="tk-listing", help="OSS 目录前缀")
    tk.add_argument("--batch", help="OSS 批次号，默认时间戳")
    tk.add_argument("--oss-config", help="object_storage.json 路径（含 AGENTOS_S3_* 键）")
    tk.add_argument("--dry-run", action="store_true", help="不下载不上传，直接用原图链接填充，用于验证列映射")
    tk.add_argument("--no-convert", action="store_true", help="不转 PNG，保留原图格式（默认将 webp/jpeg 等转成 PNG）")
    tk.set_defaults(func=_tk_bulk)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
