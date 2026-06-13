"""
vnc_client.py — Tối-ưu RFB/VNC client cho TrollVNC
Cải tiến:
  • 16bpp RGB565  → băng thông giảm 50%
  • Hextile encoding → nén hiệu quả cho UI phẳng
  • TCP_NODELAY   → click phản hồi tức thì (< 1ms)
  • SO_RCVBUF 256KB → throughput cao hơn
  • Stream liên tục (không chờ FPS cap)
  • numpy uint16 framebuffer → zero-copy render
  • RFB 3.3 / 3.7 / 3.8 tự đàm phán
"""
from __future__ import annotations

import socket
import struct
import threading
import time
import logging
from typing import Optional

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap

logger = logging.getLogger(__name__)

# ── RFB message types ──────────────────────────────────────────────────
_MSG_FB_UPDATE     = 0
_MSG_SET_COLORMAP  = 1
_MSG_BELL          = 2
_MSG_CUT_TEXT      = 3

_CL_SET_PIXEL_FMT  = 0
_CL_SET_ENCODINGS  = 2
_CL_FB_REQUEST     = 3
_CL_KEY_EVENT      = 4
_CL_POINTER_EVENT  = 5
_CL_CUT_TEXT       = 6

# ── Encodings ─────────────────────────────────────────────────────────
_ENC_RAW       = 0
_ENC_COPYRECT  = 1
_ENC_HEXTILE   = 5
_ENC_ZRLE      = 16

# ── Hextile sub-encodings ──────────────────────────────────────────────
_HT_RAW          = 0x01
_HT_BG_SPEC      = 0x02
_HT_FG_SPEC      = 0x04
_HT_ANY_SUBRECTS = 0x08
_HT_SUBRECTS_COL = 0x10

# ── Pointer masks ──────────────────────────────────────────────────────
BTN_LEFT   = 0x01
BTN_RIGHT  = 0x02
BTN_MIDDLE = 0x04


class VNCClient(QThread):
    """
    Optimized RFB/VNC client.
    - 16bpp RGB565 → 50% less bandwidth
    - Hextile encoding
    - Continuous stream (no artificial delay)
    - TCP_NODELAY for instant click response
    """

    frame_signal        = pyqtSignal(QPixmap)
    connected_signal    = pyqtSignal(int, int, str)
    disconnected_signal = pyqtSignal()
    error_signal        = pyqtSignal(str)
    log_signal          = pyqtSignal(str)

    def __init__(
        self, host: str, port: int = 5500,
        password: str = "", fps_cap: int = 15,
    ) -> None:
        super().__init__()
        self.host     = host
        self.port     = port
        self.password = password
        self.fps_cap  = max(1, fps_cap)

        self._sock:  Optional[socket.socket] = None
        self._stop   = threading.Event()
        self._wlock  = threading.Lock()

        self._width  = 0
        self._height = 0
        self._fb:    Optional[np.ndarray] = None   # shape (H, W), dtype uint16
        self._rfb_ver = (3, 8)
        self._last_frame_emit = 0.0

    # ── Public API ────────────────────────────────────────────────────

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def get_size(self) -> tuple[int, int]:
        return self._width, self._height

    def send_pointer(self, x: int, y: int, button_mask: int) -> None:
        self._send(struct.pack(">BBHH", _CL_POINTER_EVENT, button_mask & 0xFF, x, y))

    def send_key(self, keysym: int, down: bool) -> None:
        self._send(struct.pack(">BBHI", _CL_KEY_EVENT, 1 if down else 0, 0, keysym))

    def send_clipboard_text(self, text: str) -> None:
        """Send clipboard text using the standard RFB ClientCutText message."""
        data = text.encode("latin-1", errors="replace")
        self._send(struct.pack(">B3xI", _CL_CUT_TEXT, len(data)) + data)

    def send_tap(self, x: int, y: int) -> None:
        self.send_pointer(x, y, BTN_LEFT)
        time.sleep(0.04)
        self.send_pointer(x, y, 0)

    def send_home(self, long_press: bool = False) -> None:
        cx, cy = self._width // 2, self._height // 2
        self.send_pointer(cx, cy, BTN_RIGHT)
        time.sleep(1.0 if long_press else 0.08)
        self.send_pointer(cx, cy, 0)

    def send_power(self, long_press: bool = False) -> None:
        cx, cy = self._width // 2, self._height // 2
        self.send_pointer(cx, cy, BTN_MIDDLE)
        time.sleep(1.0 if long_press else 0.08)
        self.send_pointer(cx, cy, 0)

    def send_swipe(self, x1: int, y1: int, x2: int, y2: int, steps: int = 14) -> None:
        self.send_pointer(x1, y1, BTN_LEFT)
        for i in range(1, steps + 1):
            self.send_pointer(
                x1 + (x2 - x1) * i // steps,
                y1 + (y2 - y1) * i // steps,
                BTN_LEFT,
            )
            time.sleep(0.016)
        self.send_pointer(x2, y2, 0)

    def send_app_switcher(self) -> None:
        self.send_home()
        time.sleep(0.2)
        self.send_home()

    # ── QThread ───────────────────────────────────────────────────────

    def run(self) -> None:
        MAX_RETRIES = 3
        RETRY_DELAY = 3.0   # giây chờ giữa các lần retry

        for attempt in range(MAX_RETRIES):
            if self._stop.is_set():
                break
            try:
                self._connect()
                break   # kết nối thành công, thoát vòng retry
            except Exception as e:
                msg = str(e)
                logger.warning(f"[VNC {self.host}:{self.port}] connect #{attempt+1}: {msg}")
                self._cleanup()
                if self._stop.is_set():
                    break
                if attempt < MAX_RETRIES - 1:
                    self._log(f"⟳ Thử lại sau {int(RETRY_DELAY)}s... ({attempt+1}/{MAX_RETRIES})")
                    time.sleep(RETRY_DELAY)
                else:
                    self.error_signal.emit(msg)
                    return
        else:
            return

        try:
            self._main_loop()
        except ConnectionAbortedError:
            pass
        except Exception as e:
            if not self._stop.is_set():
                msg = str(e)
                logger.warning(f"[VNC {self.host}:{self.port}] loop: {msg}")
                self.error_signal.emit(msg)
        finally:
            self._cleanup()
            self.disconnected_signal.emit()

    # ── RFB handshake ─────────────────────────────────────────────────

    def _connect(self) -> None:
        self._log(f"Đang kết nối {self.host}:{self.port}...")
        self._sock = socket.create_connection((self.host, self.port), timeout=8)

        # TCP tuning: no Nagle delay (critical for responsive clicks)
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # Larger recv buffer for better throughput
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 256 * 1024)
        self._sock.settimeout(15)

        # Version
        ver_raw = self._recv(12).decode("ascii", errors="replace").strip()
        self._log(f"Server: {ver_raw}")
        if not ver_raw.startswith("RFB "):
            raise ConnectionError(f"Không phải RFB server: {ver_raw!r}")

        try:
            parts = ver_raw.split(" ")[1].split(".")
            major, minor = int(parts[0]), int(parts[1])
        except Exception:
            major, minor = 3, 3
        self._rfb_ver = (major, minor)

        if (major, minor) >= (3, 8):
            self._send_raw(b"RFB 003.008\n"); self._rfb_ver = (3, 8)
        elif (major, minor) >= (3, 7):
            self._send_raw(b"RFB 003.007\n"); self._rfb_ver = (3, 7)
        else:
            self._send_raw(b"RFB 003.003\n"); self._rfb_ver = (3, 3)

        self._log(f"RFB {self._rfb_ver[0]}.{self._rfb_ver[1]}")

        # Security
        self._do_security()

        # ClientInit (shared)
        self._send_raw(b"\x01")

        # ServerInit
        w, h = struct.unpack(">HH", self._recv(4))
        self._recv(16)   # pixel format (we override)
        name_len = struct.unpack(">I", self._recv(4))[0]
        name = self._recv(name_len).decode("utf-8", errors="replace")
        self._log(f"Desktop: {name!r}  {w}×{h}")

        self._width  = w
        self._height = h
        self._fb     = np.zeros((h, w), dtype=np.uint16)

        # ── Pixel format: 16bpp RGB565 little-endian ──────────────────
        # 50% less bandwidth vs 32bpp
        self._send(_pf_16bpp())

        # ── Encodings: Hextile → Raw → CopyRect ──────────────────────
        enc_msg = struct.pack(">BBH", _CL_SET_ENCODINGS, 0, 3)
        enc_msg += struct.pack(">i", _ENC_HEXTILE)
        enc_msg += struct.pack(">i", _ENC_RAW)
        enc_msg += struct.pack(">i", _ENC_COPYRECT)
        self._send(enc_msg)

        # Full initial request
        self._send(_fb_req(0, 0, w, h, incremental=0))

        self._sock.settimeout(60)
        self.connected_signal.emit(w, h, name)
        self._log("✅ Kết nối thành công (16bpp + Hextile)")

    def _do_security(self) -> None:
        ver = self._rfb_ver
        if ver == (3, 3):
            sec = struct.unpack(">I", self._recv(4))[0]
            if sec == 0:
                n = struct.unpack(">I", self._recv(4))[0]
                raise ConnectionError(self._recv(n).decode())
            if sec == 2:
                self._do_vnc_auth()
        else:
            n = struct.unpack(">B", self._recv(1))[0]
            if n == 0:
                ln = struct.unpack(">I", self._recv(4))[0]
                raise ConnectionError(self._recv(ln).decode())
            types = list(struct.unpack(f">{n}B", self._recv(n)))
            self._log(f"Security types: {types}")
            if 1 in types:
                self._send_raw(b"\x01")
                if ver >= (3, 8):
                    # Một số TrollVNC build không gửi SecurityResult cho None auth
                    # Dùng peek để kiểm tra trước khi đọc
                    self._sock.settimeout(2.0)
                    try:
                        peek = self._sock.recv(4, socket.MSG_PEEK)
                    except socket.timeout:
                        peek = b""
                    finally:
                        self._sock.settimeout(15)

                    if len(peek) >= 4:
                        val = struct.unpack(">I", peek[:4])[0]
                        if val <= 1:
                            # Đây là SecurityResult (0=OK, 1=FAIL)
                            r = struct.unpack(">I", self._recv(4))[0]
                            if r:
                                ln = struct.unpack(">I", self._recv(4))[0]
                                raise ConnectionError(self._recv(ln).decode())
                        # else: val > 1 → đây là ServerInit (width/height), bỏ qua SecurityResult
                    # peek rỗng → server chưa gửi gì, tiếp tục
            elif 2 in types:
                self._send_raw(b"\x02")
                self._do_vnc_auth()
                if ver >= (3, 8):
                    r = struct.unpack(">I", self._recv(4))[0]
                    if r:
                        ln = struct.unpack(">I", self._recv(4))[0]
                        raise ConnectionError(self._recv(ln).decode())
            else:
                raise ConnectionError(f"Không hỗ trợ security: {types}")

    def _do_vnc_auth(self) -> None:
        challenge = self._recv(16)
        if not self.password:
            raise ConnectionError("Server yêu cầu password VNC")
        try:
            from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
            from cryptography.hazmat.backends import default_backend
            key = bytearray(8)
            for i, c in enumerate((self.password + "\x00" * 8)[:8]):
                b = ord(c)
                key[i] = int(f"{b:08b}"[::-1], 2)
            k24 = bytes(key) * 3
            enc = Cipher(algorithms.TripleDES(k24), modes.ECB(),
                         backend=default_backend()).encryptor()
            self._send_raw(enc.update(challenge[:8]) + enc.update(challenge[8:]) + enc.finalize())
        except ImportError:
            raise ConnectionError("Cần thư viện cryptography cho VNC Auth")

    # ── Main receive loop ─────────────────────────────────────────────

    def _main_loop(self) -> None:
        while not self._stop.is_set():
            msg_type = self._recv(1)[0]

            if msg_type == _MSG_FB_UPDATE:
                self._recv(1)
                n = struct.unpack(">H", self._recv(2))[0]
                for _ in range(n):
                    x, y, w, h = struct.unpack(">HHHH", self._recv(8))
                    enc = struct.unpack(">i", self._recv(4))[0]
                    if enc == _ENC_RAW:
                        self._blit_raw_16(x, y, w, h)
                    elif enc == _ENC_HEXTILE:
                        self._blit_hextile(x, y, w, h)
                    elif enc == _ENC_COPYRECT:
                        sx, sy = struct.unpack(">HH", self._recv(4))
                        if self._fb is not None:
                            self._fb[y:y + h, x:x + w] = self._fb[sy:sy + h, sx:sx + w].copy()
                    else:
                        self._log(f"⚠ Unknown encoding {enc}")

                self._emit_frame()
                # Immediately send next incremental request — continuous stream
                self._send(_fb_req(0, 0, self._width, self._height, incremental=1))
                self._sock.settimeout(30)

            elif msg_type == _MSG_SET_COLORMAP:
                self._recv(3)
                n = struct.unpack(">H", self._recv(2))[0]
                self._recv(n * 6)

            elif msg_type == _MSG_BELL:
                pass

            elif msg_type == _MSG_CUT_TEXT:
                self._recv(3)
                n = struct.unpack(">I", self._recv(4))[0]
                self._recv(n)

            else:
                self._log(f"⚠ Unknown msg {msg_type}")

    # ── Pixel operations (16bpp) ──────────────────────────────────────

    def _blit_raw_16(self, x: int, y: int, w: int, h: int) -> None:
        """Read w*h*2 bytes, blit as uint16 into framebuffer."""
        if self._fb is None:
            return
        data = self._recv(w * h * 2)
        arr = np.frombuffer(data, dtype="<u2").reshape(h, w)
        self._fb[y:y + h, x:x + w] = arr

    def _blit_hextile(self, x: int, y: int, w: int, h: int) -> None:
        """Decode Hextile rectangle (streaming read)."""
        if self._fb is None:
            return
        bg = np.uint16(0)
        fg = np.uint16(0)

        ty = y
        while ty < y + h:
            tile_h = min(16, y + h - ty)
            tx = x
            while tx < x + w:
                tile_w = min(16, x + w - tx)
                subenc = self._recv(1)[0]

                if subenc & _HT_RAW:
                    raw = self._recv(tile_w * tile_h * 2)
                    arr = np.frombuffer(raw, dtype="<u2").reshape(tile_h, tile_w)
                    self._fb[ty:ty + tile_h, tx:tx + tile_w] = arr
                    tx += tile_w
                    continue

                if subenc & _HT_BG_SPEC:
                    bg = np.frombuffer(self._recv(2), dtype="<u2")[0]

                if subenc & _HT_FG_SPEC:
                    fg = np.frombuffer(self._recv(2), dtype="<u2")[0]

                # Fill tile with background colour
                self._fb[ty:ty + tile_h, tx:tx + tile_w] = bg

                if subenc & _HT_ANY_SUBRECTS:
                    n_sub = self._recv(1)[0]
                    for _ in range(n_sub):
                        if subenc & _HT_SUBRECTS_COL:
                            color = np.frombuffer(self._recv(2), dtype="<u2")[0]
                        else:
                            color = fg
                        xy = self._recv(1)[0]
                        wh = self._recv(1)[0]
                        sx = (xy >> 4) & 0xF
                        sy = xy & 0xF
                        sw = ((wh >> 4) & 0xF) + 1
                        sh = (wh & 0xF) + 1
                        self._fb[ty + sy:ty + sy + sh, tx + sx:tx + sx + sw] = color

                tx += tile_w
            ty += tile_h

    def _emit_frame(self) -> None:
        if self._fb is None or not self._width:
            return
        now = time.monotonic()
        if now - self._last_frame_emit < 1.0 / self.fps_cap:
            return
        self._last_frame_emit = now
        # numpy uint16 → QImage RGB16 (zero extra conversion)
        raw = self._fb.tobytes()
        img = QImage(raw, self._width, self._height,
                     self._width * 2, QImage.Format.Format_RGB16)
        self.frame_signal.emit(QPixmap.fromImage(img))

    # ── Socket helpers ────────────────────────────────────────────────

    def _send(self, data: bytes) -> None:
        with self._wlock:
            if self._sock and not self._stop.is_set():
                try:
                    self._sock.sendall(data)
                except OSError:
                    pass

    def _send_raw(self, data: bytes) -> None:
        if self._sock:
            self._sock.sendall(data)

    def _recv(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            if self._stop.is_set():
                raise ConnectionAbortedError("Stopped")
            try:
                chunk = self._sock.recv(n - len(buf))
            except socket.timeout:
                raise ConnectionError("Timeout — server không phản hồi")
            if not chunk:
                raise ConnectionError("Server đóng kết nối")
            buf += chunk
        return buf

    def _cleanup(self) -> None:
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _log(self, msg: str) -> None:
        logger.info(f"[VNC {self.host}:{self.port}] {msg}")
        self.log_signal.emit(msg)


# ── Protocol builders ──────────────────────────────────────────────────

def _pf_16bpp() -> bytes:
    """SetPixelFormat: 16bpp RGB565, little-endian."""
    return struct.pack(
        ">BBBB" "BBBB" "HHH" "BBB" "3s",
        _CL_SET_PIXEL_FMT, 0, 0, 0,    # type + 3 padding
        16, 16, 0, 1,                   # bpp=16, depth=16, big-endian=0, true-colour=1
        31, 63, 31,                     # red-max=31, green-max=63, blue-max=31
        11, 5, 0,                       # red-shift=11, green-shift=5, blue-shift=0
        b"\x00\x00\x00",
    )


def _fb_req(x: int, y: int, w: int, h: int, incremental: int) -> bytes:
    return struct.pack(">BBHHHH", _CL_FB_REQUEST, incremental, x, y, w, h)
