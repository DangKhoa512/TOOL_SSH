"""
create_icon.py — Tạo icon.ico cho iPhone SSH Manager
Chạy: python create_icon.py
Yêu cầu: pip install Pillow
"""
from PIL import Image, ImageDraw


def _draw_phone(draw: ImageDraw.ImageDraw, s: int) -> None:
    """Vẽ hình điện thoại + màn hình terminal lên canvas size s×s."""

    # ── Nền tròn ────────────────────────────────────────────────────
    bg = (30, 30, 46, 255)          # #1e1e2e  Catppuccin Mocha base
    draw.ellipse([0, 0, s - 1, s - 1], fill=bg)

    # ── Thân điện thoại ─────────────────────────────────────────────
    blue  = (137, 180, 250, 255)    # #89b4fa
    dark  = (24,  24,  37,  255)    # #181825

    pw = int(s * 0.52)              # phone width
    ph = int(s * 0.78)              # phone height
    px = (s - pw) // 2
    py = (s - ph) // 2
    r  = max(2, int(pw * 0.18))

    draw.rounded_rectangle([px, py, px + pw, py + ph], radius=r, fill=blue)

    # ── Màn hình ────────────────────────────────────────────────────
    sm = max(1, int(pw * 0.08))
    sx = px + sm
    sy = py + int(ph * 0.13)
    sw = pw - sm * 2
    sh = int(ph * 0.62)
    draw.rounded_rectangle([sx, sy, sx + sw, sy + sh], radius=max(1, r - 2), fill=dark)

    # ── Dấu nhắc terminal  "> _"  trên màn hình ────────────────────
    if s >= 32:
        tc  = (137, 180, 250, 255)  # blue text
        cx  = sx + sw // 2
        cy  = sy + sh // 2
        ts  = max(3, sh // 4)
        lw  = max(1, ts // 5)

        # ">" — hai nét chéo
        gx = cx - int(ts * 0.55)
        gy = cy - ts // 2
        mid_y = cy
        draw.line([(gx, gy),       (gx + ts // 2, mid_y)], fill=tc, width=lw)
        draw.line([(gx + ts // 2,  mid_y), (gx, gy + ts)],  fill=tc, width=lw)

        # "_"  cursor
        ux = cx - ts // 8
        uy = cy + int(ts * 0.55)
        draw.line([(ux, uy), (ux + int(ts * 0.55), uy)], fill=tc, width=lw)

    # ── Loa trên ────────────────────────────────────────────────────
    if s >= 32:
        spw = max(2, int(pw * 0.28))
        sph = max(1, int(ph * 0.025))
        spx = px + (pw - spw) // 2
        spy = py + int(ph * 0.05)
        draw.rounded_rectangle([spx, spy, spx + spw, spy + sph], radius=1, fill=dark)

    # ── Nút Home ────────────────────────────────────────────────────
    hbr = max(1, int(pw * 0.1))
    hbx = px + pw // 2
    hby = py + ph - int(ph * 0.06)
    draw.ellipse([hbx - hbr, hby - hbr, hbx + hbr, hby + hbr], fill=dark)


def create_icon(output: str = "icon.ico") -> None:
    sizes = [256, 128, 64, 48, 32, 16]
    images = []

    for s in sizes:
        img  = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        _draw_phone(draw, s)
        images.append(img)

    images[0].save(
        output,
        format="ICO",
        sizes=[(s, s) for s in sizes],
        append_images=images[1:],
    )
    print(f"[OK] {output} da duoc tao  ({len(sizes)} kich thuoc: {sizes})")


if __name__ == "__main__":
    import sys

    try:
        from PIL import Image, ImageDraw  # noqa: F811
    except ImportError:
        print("Đang cài Pillow...")
        import subprocess
        subprocess.check_call([sys.executable, "-m", "pip", "install", "Pillow", "-q"])
        from PIL import Image, ImageDraw  # noqa: F811

    create_icon()
