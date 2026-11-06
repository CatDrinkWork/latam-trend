import base64
import re
import uuid

try:
    import httpx
except ImportError:
    httpx = None

from .settings import settings


class AIImageError(RuntimeError):
    """AI 图片接口不可用或返回内容无法保存时使用。"""


# 单张图下载上限，防止中转站返回异常超大内容撞爆本地磁盘。
_MAX_IMAGE_BYTES = 40 * 1024 * 1024


def _require_configuration() -> None:
    if httpx is None:
        raise AIImageError("当前环境未安装 httpx，无法调用 AI 图片接口")
    if not settings.openai_base_url or not settings.openai_api_key:
        raise AIImageError("尚未配置 AI 图片接口，请在 .env 中填写 OPENAI_BASE_URL 和 OPENAI_API_KEY")
    if not settings.ai_image_model:
        raise AIImageError("尚未配置 AI_IMAGE_MODEL，请在 .env 中填写可用的图片模型名称")


def _save_bytes(content: bytes, filename: str | None = None) -> str:
    if not content:
        raise AIImageError("AI 图片接口返回了空文件")
    if len(content) > _MAX_IMAGE_BYTES:
        raise AIImageError("AI 图片接口返回的文件过大，已拒绝保存")
    filename = filename or f"{uuid.uuid4().hex}.png"
    target = settings.ai_artwork_dir / filename
    target.write_bytes(content)
    return filename


def _relay_error(response) -> None:
    """把中转站/第三方图像服务的 HTTP 错误翻译成可操作的中文提示（参照 element-studio）。"""
    status = getattr(response, "status_code", 200)
    if status < 400:
        return
    message = ""
    code = ""
    try:
        body = response.json()
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("msg") or "")[:200]
            code = str(error.get("code") or "")
        elif isinstance(error, str):
            message = error[:200]
        elif isinstance(body, dict):
            message = str(body.get("message") or body.get("msg") or body.get("detail") or "")[:200]
            code = str(body.get("code") or "")
    except (ValueError, AttributeError):
        pass
    suffix = f"（服务返回：{message}）" if message else ""
    if status == 401:
        raise AIImageError("中转站图像服务密钥无效或已失效（401），请核对 .env 里的 OPENAI_API_KEY" + suffix)
    if status == 403:
        raise AIImageError("中转站图像服务拒绝访问（403），请检查密钥权限与模型访问权限" + suffix)
    if status == 404:
        raise AIImageError("中转站找不到该模型或接口（404），请核对 AI_IMAGE_MODEL 与 OPENAI_BASE_URL" + suffix)
    if status == 429:
        reason = "中转站额度不足，请检查账单与余额" if code == "insufficient_quota" else "中转站限流或额度受限（429），请稍后重试"
        raise AIImageError(reason + suffix)
    if code in ("moderation_blocked", "content_policy_violation"):
        raise AIImageError("中转站未接受本次图像内容，请调整提示词后重试" + suffix)
    if status >= 500:
        raise AIImageError(f"中转站图像服务返回错误（HTTP {status}），本次未成功出图，可稍后重试" + suffix)
    raise AIImageError(f"中转站图像服务请求未通过（HTTP {status}），请核对模型名称、接口地址与参数" + suffix)


def generate_image(prompt: str, save_as: str | None = None) -> dict[str, str]:
    """调用兼容 OpenAI Images API 的图片接口（含第三方中转站），并保存为本地 PNG。

    save_as 为固定文件名时，可用于按热点缓存二创预览；为空时仍用随机名。
    中转站常返回托管图片 URL，这里会跟随重定向下载且不把密钥发给图片主机。
    """
    _require_configuration()
    prompt = str(prompt or "").strip()
    if not prompt:
        raise AIImageError("图片提示词不能为空")
    if len(prompt) > 8000:
        raise AIImageError("图片提示词过长，请控制在 8000 个字符以内")

    payload: dict[str, object] = {"model": settings.ai_image_model, "prompt": prompt, "n": 1}
    # 只发送非空的可选参数，避免部分中转站因不支持 background/quality 而报错。
    for key, value in (
        ("size", settings.ai_image_size),
        ("quality", settings.ai_image_quality),
        ("background", settings.ai_image_background),
    ):
        if str(value or "").strip():
            payload[key] = value
    headers = {"Authorization": f"Bearer {settings.openai_api_key}"}
    # 优先用图像专用超时；缺失时回退到通用请求超时（兼容旧配置与测试桩）。
    timeout_seconds = getattr(settings, "ai_image_timeout_seconds", 0) or settings.request_timeout_seconds
    # 连接阶段单独给短超时，避免中转站不可达时干等满整段出图超时；读取仍用完整超时。
    try:
        request_timeout = httpx.Timeout(timeout_seconds, connect=min(30, timeout_seconds))
    except AttributeError:
        request_timeout = timeout_seconds
    try:
        response = httpx.post(
            f"{settings.openai_base_url}/images/generations",
            headers=headers,
            json=payload,
            timeout=request_timeout,
        )
    except httpx.TimeoutException as error:
        raise AIImageError(f"中转站出图超时（{timeout_seconds}s），可提高 AI_IMAGE_TIMEOUT_SECONDS 或稍后重试") from error
    except httpx.RequestError as error:
        raise AIImageError(f"无法连接中转站图像服务（{settings.openai_base_url}），请检查网络、地址或代理：{error}") from error
    try:
        _relay_error(response)
        response.raise_for_status()
        data = response.json().get("data", [])
        if not data:
            raise AIImageError("AI 图片接口没有返回图片数据")
        first = data[0]
        encoded = first.get("b64_json")
        if encoded:
            filename = _save_bytes(base64.b64decode(encoded), save_as)
        else:
            image_url = str(first.get("url", "")).strip()
            if not image_url.startswith(("http://", "https://")):
                raise AIImageError("AI 图片接口未返回有效的 b64_json 或图片链接")
            # 下载中转站托管图片时不带 Authorization，避免密钥泄露给图片主机；跟随重定向。
            image_response = httpx.get(image_url, timeout=request_timeout, follow_redirects=True)
            image_response.raise_for_status()
            filename = _save_bytes(image_response.content, save_as)
    except AIImageError:
        raise
    except Exception as error:
        raise AIImageError(f"AI 图片生成失败：{error}") from error

    return {
        "url": f"/ai-artwork/{filename}",
        "model": settings.ai_image_model,
        "size": settings.ai_image_size,
        "status": "generated",
    }


def generate_directions(prompts: list[str], item_id: str) -> dict:
    """为一条热点生成最多 3 张主题化原创二创预览，按 item_id 固定文件名缓存。

    已存在且非空的缓存图直接复用（不重复调接口）；缺依赖或未配置时抛 AIImageError。
    单张生成失败不再中断整批：跳过该张继续生成其余，最后把已完成与未完成一起返回。
    提示词已在构建阶段强制“不含真实 Logo、肖像、角色、电影画面或商标”，这里不接收第三方素材。
    """
    _require_configuration()
    safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", str(item_id or "")).strip("._") or "item"
    urls: list[str] = []
    generated = 0
    cached = 0
    errors: list[dict] = []
    for index, prompt in enumerate(prompts[:3]):
        direction = index + 1
        filename = f"{safe_id}-dir-{direction}.png"
        target = settings.ai_artwork_dir / filename
        if target.exists() and target.stat().st_size > 0:
            urls.append(f"/ai-artwork/{filename}")
            cached += 1
            continue
        try:
            result = generate_image(prompt, save_as=filename)
        except AIImageError as error:
            # 单张失败只记录原因并继续下一张，不让一张拖垮整批。
            errors.append({"direction": direction, "message": str(error)})
            continue
        urls.append(result["url"])
        generated += 1
    return {
        "urls": urls,
        "generated": generated,
        "cached": cached,
        "failed": len(errors),
        "errors": errors,
        "model": settings.ai_image_model,
        "size": settings.ai_image_size,
    }
