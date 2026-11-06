"""S3 兼容对象存储客户端（阿里云 OSS / AWS S3 / Cloudflare R2 / MinIO）。

移植自 AgentOs 的 staging_service：手写 AWS SigV4、非 chunked、带真实 payload 哈希，
正好绕开 boto3 对阿里云 OSS 的 V4+chunked 不兼容问题。只实现上传（PUT）。

配置来源（优先级：显式路径 > 环境变量 > 默认文件）：
- 构造函数传入 path；或环境变量 LATAM_OBJECT_STORAGE_CONFIG 指定 json 文件；
- 或项目根/data 下的 object_storage.json；
- 键名沿用 AGENTOS_S3_*（provider/endpoint/region/bucket/access_key_id/secret/public_base_url/addressing）。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen


def _strip_scheme(value: str) -> str:
    text = str(value or "").strip()
    for prefix in ("https://", "http://"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
    return text.rstrip("/")


@dataclass(frozen=True)
class ObjectStorageConfig:
    bucket: str
    access_key_id: str
    secret_access_key: str
    public_base_url: str
    provider: str = "aliyun_oss"
    endpoint_host: str = ""
    region: str = "ap-southeast-1"
    addressing: str = "virtual"

    @classmethod
    def load(cls, path: str | os.PathLike | None = None) -> "ObjectStorageConfig":
        settings = _read_settings(path)
        required = {
            "endpoint": _strip_scheme(settings.get("AGENTOS_S3_ENDPOINT", "")),
            "region": settings.get("AGENTOS_S3_REGION", ""),
            "bucket": settings.get("AGENTOS_S3_BUCKET", ""),
            "access_key_id": settings.get("AGENTOS_S3_ACCESS_KEY_ID", ""),
            "secret_access_key": settings.get("AGENTOS_S3_SECRET_ACCESS_KEY", ""),
            "public_base_url": settings.get("AGENTOS_S3_PUBLIC_BASE_URL", "").rstrip("/"),
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise ValueError("对象存储尚未配置：" + "、".join(missing) + "（请提供 object_storage.json 或设置环境变量）")
        parsed = urlparse(required["public_base_url"])
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("AGENTOS_S3_PUBLIC_BASE_URL 必须是 HTTPS 域名")
        provider = settings.get("AGENTOS_S3_PROVIDER", "") or "aliyun_oss"
        addressing = settings.get("AGENTOS_S3_ADDRESSING", "").lower()
        if addressing not in {"path", "virtual"}:
            addressing = "virtual" if provider in {"aliyun_oss", "aws_s3"} else "path"
        return cls(
            bucket=required["bucket"],
            access_key_id=required["access_key_id"],
            secret_access_key=required["secret_access_key"],
            public_base_url=required["public_base_url"],
            provider=provider,
            endpoint_host=required["endpoint"],
            region=required["region"] or "ap-southeast-1",
            addressing=addressing,
        )


def _read_settings(path: str | os.PathLike | None) -> dict[str, str]:
    """合并配置：文件为底，环境变量覆盖。文件缺失时仅用环境变量。"""
    settings: dict[str, str] = {}
    cfg_path = _locate_config(path)
    if cfg_path is not None:
        try:
            raw = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                settings = {str(k): str(v) for k, v in raw.items() if v is not None}
        except (OSError, ValueError):
            pass
    for key in (
        "AGENTOS_S3_PROVIDER", "AGENTOS_S3_ENDPOINT", "AGENTOS_S3_REGION", "AGENTOS_S3_BUCKET",
        "AGENTOS_S3_ACCESS_KEY_ID", "AGENTOS_S3_SECRET_ACCESS_KEY", "AGENTOS_S3_PUBLIC_BASE_URL",
        "AGENTOS_S3_ADDRESSING",
    ):
        env_value = os.getenv(key, "").strip()
        if env_value:
            settings[key] = env_value
    return settings


def _locate_config(path: str | os.PathLike | None) -> Path | None:
    candidates: list[Path] = []
    override = path or os.getenv("LATAM_OBJECT_STORAGE_CONFIG", "").strip()
    if override:
        candidates.append(Path(override).expanduser())
    here = Path(__file__).resolve()
    root = here.parents[1]
    candidates += [
        Path.cwd() / "object_storage.json",
        root / "object_storage.json",
        root / "data" / "object_storage.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


class ObjectStorageClient:
    """S3 兼容 PUT 客户端（非 chunked，真实 payload 哈希，兼容阿里云 OSS）。"""

    def __init__(self, config: ObjectStorageConfig):
        self.config = config
        self.region = config.region or "ap-southeast-1"
        if config.addressing == "virtual":
            self.host = f"{config.bucket}.{config.endpoint_host}"
        else:
            self.host = config.endpoint_host

    def put(self, object_key: str, content: bytes, mime_type: str) -> str:
        self._request("PUT", object_key, content, mime_type)
        return f"{self.config.public_base_url}/{quote(object_key, safe='/')}"

    def _canonical_uri(self, object_key: str) -> str:
        if self.config.addressing == "virtual":
            return "/" + quote(object_key, safe="/")
        return "/" + quote(self.config.bucket, safe="") + "/" + quote(object_key, safe="/")

    def _request(self, method: str, object_key: str, body: bytes, mime_type: str) -> None:
        now = datetime.now(timezone.utc)
        date_stamp = now.strftime("%Y%m%d")
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        payload_hash = hashlib.sha256(body).hexdigest()
        canonical_uri = self._canonical_uri(object_key)
        canonical_headers = (
            f"content-type:{mime_type}\n"
            f"host:{self.host}\n"
            f"x-amz-content-sha256:{payload_hash}\n"
            f"x-amz-date:{amz_date}\n"
        )
        signed_headers = "content-type;host;x-amz-content-sha256;x-amz-date"
        canonical_request = "\n".join([method, canonical_uri, "", canonical_headers, signed_headers, payload_hash])
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical_request.encode()).hexdigest()])
        signing_key = self._signing_key(date_stamp)
        signature = hmac.new(signing_key, string_to_sign.encode(), hashlib.sha256).hexdigest()
        authorization = (
            "AWS4-HMAC-SHA256 "
            f"Credential={self.config.access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        request = Request(
            f"https://{self.host}{canonical_uri}",
            data=body if method != "DELETE" else None,
            method=method,
            headers={
                "Authorization": authorization,
                "Content-Type": mime_type,
                "Host": self.host,
                "x-amz-content-sha256": payload_hash,
                "x-amz-date": amz_date,
            },
        )
        with urlopen(request, timeout=90) as response:
            if response.status not in {200, 201, 204}:
                raise RuntimeError(f"对象存储请求失败：HTTP {response.status}")

    def _signing_key(self, date_stamp: str) -> bytes:
        secret = ("AWS4" + self.config.secret_access_key).encode()
        date_key = hmac.new(secret, date_stamp.encode(), hashlib.sha256).digest()
        region_key = hmac.new(date_key, self.region.encode(), hashlib.sha256).digest()
        service_key = hmac.new(region_key, b"s3", hashlib.sha256).digest()
        return hmac.new(service_key, b"aws4_request", hashlib.sha256).digest()
