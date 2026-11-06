"""局域网访问辅助：探测本机内网 IPv4 地址，用于在控制台打印同事可直接打开的看板地址。

服务默认监听 0.0.0.0（全部网卡），同一局域网内的其他电脑即可访问看板；
本机浏览器仍然用 127.0.0.1 打开，避免把 0.0.0.0 当成访问地址。
"""

import ipaddress
import socket

# Windows 拿不到 DHCP 地址时会自赋 169.254.x.x，这种地址同事访问不通，展示时排除。
LINK_LOCAL_PREFIX = "169.254."


def _is_publishable(ip: str) -> bool:
    """只保留真正可用于局域网访问的 IPv4 地址（排除回环、未指定地址和自赋地址）。"""
    if ip.startswith(LINK_LOCAL_PREFIX):
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return addr.version == 4 and not addr.is_loopback and not addr.is_unspecified


def lan_addresses() -> list[str]:
    """返回本机的局域网 IPv4 地址列表，默认出口网卡排在最前面。"""
    ordered: list[str] = []

    # UDP connect 不会真的发包，只是让系统按路由表选出默认出口网卡，取到它的地址。
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("8.8.8.8", 80))
        ip = probe.getsockname()[0]
        if _is_publishable(ip):
            ordered.append(ip)
    except OSError:
        pass
    finally:
        probe.close()

    # 多网卡（有线 + 无线 + 虚拟网卡）时再补上其余地址，按探测顺序去重。
    try:
        _, _, host_ips = socket.gethostbyname_ex(socket.gethostname())
    except OSError:
        host_ips = []
    for ip in host_ips:
        if _is_publishable(ip) and ip not in ordered:
            ordered.append(ip)
    return ordered


def access_lines(host: str, port: int) -> list[str]:
    """根据监听地址生成给用户看的访问地址：本机固定 127.0.0.1，局域网列出默认网卡地址。"""
    if host not in {"0.0.0.0", "::", ""}:
        # 只绑了单一地址（含 127.0.0.1）时该地址既是监听地也是访问地，不需要重复列。
        return [f"    访问地址（仅 {host}）：http://{host}:{port}/"]
    lines = [f"    本机访问：http://127.0.0.1:{port}/"]
    ips = lan_addresses()
    if not ips:
        lines.append("    局域网访问：未探测到内网 IP，请用 ipconfig 查看本机地址")
        return lines
    lines.append(f"    局域网访问（同事用这个）：http://{ips[0]}:{port}/")
    # 多网卡时其余地址往往是虚拟网卡（WSL/Hyper-V/虚拟机），只并列提示、不推荐当访问地址。
    if len(ips) > 1:
        lines.append("    其余网卡地址（可能为虚拟网卡）：" + "、".join(ips[1:]))
    return lines
