"""
lan_scanner.py - Quét mạng LAN tìm thiết bị iPhone có SSH mở
"""
import socket
import ipaddress
from typing import List, Optional, Tuple

from core.logger import logger


def get_local_ip() -> str:
    """Lấy địa chỉ IP của máy tính trên LAN."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "192.168.1.1"


def get_subnet_ips(local_ip: str, prefix: int = 24) -> List[str]:
    """Lấy danh sách tất cả IP trong subnet."""
    try:
        network = ipaddress.IPv4Network(f"{local_ip}/{prefix}", strict=False)
        hosts = [str(ip) for ip in network.hosts()]
        # Loại bỏ IP của chính máy
        return [ip for ip in hosts if ip != local_ip]
    except Exception as e:
        logger.error(f"[SCAN] Lỗi tính subnet: {e}")
        return []


def check_port_open(ip: str, port: int = 22, timeout: float = 1.2, retries: int = 2) -> bool:
    """
    Kiểm tra xem port có mở không. Thử lại `retries` lần để tránh mất gói.
    Windows giới hạn TCP half-open, nên retry giúp bắt được thiết bị bị miss lần đầu.
    """
    for attempt in range(retries):
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            result = sock.connect_ex((ip, port))
            if result == 0:
                return True
        except OSError:
            pass
        finally:
            if sock:
                try:
                    sock.close()
                except Exception:
                    pass
        # Tăng timeout nhẹ ở lần retry
        timeout = timeout * 1.3
    return False


def try_ssh_auth(
    ip: str,
    port: int = 22,
    usernames: List[str] = None,
    passwords: List[str] = None,
    timeout: float = 3.0,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Thử kết nối SSH với các username/password phổ biến.
    Trả về (username, password) nếu thành công, (None, None) nếu thất bại.
    """
    if usernames is None:
        usernames = ["root", "mobile"]
    if passwords is None:
        passwords = ["alpine", "1234", "0000", "1", "toor", ""]

    try:
        import paramiko
        for user in usernames:
            for pwd in passwords:
                try:
                    client = paramiko.SSHClient()
                    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                    client.connect(
                        hostname=ip,
                        port=port,
                        username=user,
                        password=pwd,
                        timeout=timeout,
                        banner_timeout=timeout,
                        auth_timeout=timeout,
                        look_for_keys=False,
                        allow_agent=False,
                    )
                    client.close()
                    logger.info(f"[SCAN] SSH thành công: {ip} ({user}/{pwd})")
                    return user, pwd
                except paramiko.AuthenticationException:
                    continue
                except Exception:
                    break  # Port đóng hoặc lỗi kết nối
    except Exception as e:
        logger.debug(f"[SCAN] SSH auth error {ip}: {e}")

    return None, None


def detect_device_type(ip: str, port: int = 22, timeout: float = 3.0) -> str:
    """Phát hiện loại thiết bị qua SSH banner."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((ip, port))
        banner = sock.recv(256).decode("utf-8", errors="replace").strip()
        sock.close()

        if "OpenSSH" in banner:
            if "iPhone" in banner or "Darwin" in banner:
                return "iPhone/iPad"
            return "SSH Device"
        return "Unknown"
    except Exception:
        return "Unknown"
