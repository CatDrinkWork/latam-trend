import json
import sqlite3
from pathlib import Path
from typing import Any
from .models import ResearchReport, TrendItem
from .settings import settings

class Storage:
    def __init__(self, path: Path | None = None):
        self.path = path or settings.database_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection
    def _init_db(self) -> None:
        with self._connect() as connection:
            connection.executescript("""
            CREATE TABLE IF NOT EXISTS trend_items (id TEXT PRIMARY KEY, payload TEXT NOT NULL, collected_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, payload TEXT NOT NULL, generated_at TEXT NOT NULL);
            """)
    def save_items(self, items: list[TrendItem]) -> None:
        with self._connect() as connection:
            connection.executemany("INSERT OR REPLACE INTO trend_items(id,payload,collected_at) VALUES (?,?,?)", [(item.id, json.dumps(item.to_dict(), ensure_ascii=False), item.collected_at) for item in items])
    def save_report(self, report: ResearchReport) -> None:
        payload = json.dumps(report.to_dict(), ensure_ascii=False)
        with self._connect() as connection:
            connection.execute("INSERT OR REPLACE INTO reports(id,payload,generated_at) VALUES (?,?,?)", (report.id, payload, report.generated_at))
        settings.report_dir.mkdir(parents=True, exist_ok=True)
        (settings.report_dir / f"{report.id}.json").write_text(payload, encoding="utf-8")
    def latest_report(self) -> dict[str, Any] | None:
        with self._connect() as connection:
            rows = connection.execute("SELECT payload FROM reports ORDER BY generated_at DESC").fetchall()
        for row in rows:
            payload = json.loads(row["payload"])
            if payload.get("items"):
                return payload
        return None
    def list_items(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute("SELECT payload FROM trend_items ORDER BY collected_at DESC LIMIT ?", (limit,)).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def get_item(self, item_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT payload FROM trend_items WHERE id = ?", (item_id,)).fetchone()
        return json.loads(row["payload"]) if row else None

    def delete_hot_items(self) -> dict[str, Any]:
        """删除“商品热品”列表能展示的整批商品数据：后端抓取的公开商品页（Amazon / Mercado Livre /
        TikTok Shop 全平台，不再要求来源名里带 tiktok——源一改名旧数据就永远删不掉）加插件采集入库的行。
        RSS / YouTube / 手工视频数据不受影响。返回 {deleted, by_platform, extension}，不可恢复。"""
        with self._connect() as connection:
            rows = connection.execute("SELECT id, payload FROM trend_items").fetchall()
            to_delete: list[str] = []
            by_platform: dict[str, int] = {}
            extension = 0
            for row in rows:
                try:
                    payload = json.loads(row["payload"])
                except (ValueError, TypeError):
                    continue
                is_public = payload.get("source_type") == "marketplace_public"
                is_extension = payload.get("data_source") == "extension"
                if not (is_public or is_extension):
                    continue
                to_delete.append(row["id"])
                if is_extension and not is_public:
                    extension += 1
                    continue
                key = str(payload.get("marketplace") or "其它").strip().lower() or "其它"
                by_platform[key] = by_platform.get(key, 0) + 1
            if to_delete:
                connection.executemany("DELETE FROM trend_items WHERE id = ?", [(item_id,) for item_id in to_delete])
        return {"deleted": len(to_delete), "by_platform": by_platform, "extension": extension}
