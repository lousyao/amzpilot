"""生成 AmzPilot 全套品牌图标（与前端 logo.svg 同一套图形）。

矢量源在前端 src/assets/images/logo.svg：深色圆角底 + 罗盘环 + 橙色上升箭头 + 亚马逊微笑。
这里用 Pillow 按同一比例（192 → 1024）复刻，导出各尺寸 PNG / ICO，
保证启动器 exe、浏览器标签、PWA 图标三处是同一个标志。

用法：python scripts/gen_logo.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
FRONTEND_PUBLIC = ROOT / "frontend" / "public"
FRONTEND_IMAGES = ROOT / "frontend" / "src" / "assets" / "images"
FRONTEND_SCRIPTS_ASSETS = ROOT / "frontend" / "scripts" / "assets"
LAUNCHER = ROOT / "launcher"
BACKEND = ROOT / "backend"

# 设计稿坐标系（与 logo.svg 的 viewBox 192 一致）
BASE = 192
SCALE = 5.3333  # 192 -> 1024

DARK_TOP = (0x23, 0x2F, 0x3E)
DARK_BOTTOM = (0x37, 0x47, 0x5A)
ORANGE = (0xFF, 0x99, 0x00)
ORANGE_LIGHT = (0xFF, 0xB8, 0x4D)


def s(v: float) -> int:
    return int(round(v * SCALE))


def make_logo(size: int = 1024, padding_ratio: float = 0.0, mono: str | None = None,
              with_bg: bool = True) -> Image.Image:
    """绘制标志。padding_ratio 用于 PWA maskable（内容缩进安全区）。

    mono: None = 彩色版；'white' / 'black' = 单色版（透明底，用于深/浅背景）。
    with_bg: False 时只画图形、不加圆角底，交给前端 MP 的 PWA 生成器套品牌底。
    """
    canvas = int(size * (1 + padding_ratio * 2))
    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))

    inner = size

    # 渐变圆角底
    if mono is None and with_bg:
        grad = Image.new("RGB", (1, inner), DARK_TOP)
        for y in range(inner):
            t = y / max(1, inner - 1)
            grad.putpixel((0, y), (
                int(DARK_TOP[0] + (DARK_BOTTOM[0] - DARK_TOP[0]) * t),
                int(DARK_TOP[1] + (DARK_BOTTOM[1] - DARK_TOP[1]) * t),
                int(DARK_TOP[2] + (DARK_BOTTOM[2] - DARK_TOP[2]) * t),
            ))
        grad = grad.resize((inner, inner))
        mask = Image.new("L", (inner, inner), 0)
        md = ImageDraw.Draw(mask)
        radius = int(40 / BASE * inner)
        margin = int(8 / BASE * inner)
        md.rounded_rectangle([margin, margin, inner - margin - 1, inner - margin - 1], radius=radius, fill=255)
        img.paste(grad, (int(size * padding_ratio), int(size * padding_ratio)), mask)

    offset = int(size * padding_ratio)
    k = inner / 1024.0

    def P(x: float, y: float) -> tuple[float, float]:
        # 设计坐标（192 基准）→ 目标像素
        return (offset + x * (inner / BASE), offset + y * (inner / BASE))

    d = ImageDraw.Draw(img)
    ring = (255, 255, 255, 41) if mono is None else ((255, 255, 255, 90) if mono == "white" else (0, 0, 0, 60))
    if mono is None and not with_bg:
        ring = (255, 255, 255, 60)

    # 罗盘环
    for r, width, alpha in ((64, 4, 41), (52, 2, 26)):
        col = (255, 255, 255, alpha) if mono is None else ring
        d.ellipse(
            [P(96 - r, 96 - r), P(96 + r, 96 + r)],
            outline=col,
            width=max(1, int(width * k * (inner / 1024) * 1024 / BASE * BASE / 1024 * (inner / inner))),
        )

    # 刻度
    tick_col = (255, 255, 255, 90) if mono is None else ring
    tw = max(1, int(3 / BASE * inner))
    for (x1, y1, x2, y2) in ((96, 32, 96, 42), (96, 150, 96, 160), (32, 96, 42, 96), (150, 96, 160, 96)):
        d.line([P(x1, y1), P(x2, y2)], fill=tick_col, width=tw)

    # 上升折线 + 三角箭头
    arrow_col = ORANGE if mono is None else ((255, 255, 255, 235) if mono == "white" else (17, 24, 39, 235))
    aw = max(2, int(11 / BASE * inner))
    pts = [P(56, 128), P(88, 96), P(108, 116), P(134, 74)]
    d.line(pts, fill=arrow_col, width=aw, joint="curve")
    r = aw / 2
    d.ellipse([pts[0][0] - r, pts[0][1] - r, pts[0][0] + r, pts[0][1] + r], fill=arrow_col)
    d.polygon([P(150, 58), P(116, 62), P(146, 92)], fill=arrow_col)

    # 亚马逊微笑
    smile_col = (255, 153, 0, 204) if mono is None else ((255, 255, 255, 180) if mono == "white" else (17, 24, 39, 180))
    box = [P(64, 128), P(128, 168)]
    d.arc(box, start=20, end=160, fill=smile_col, width=max(1, int(4 / BASE * inner)))

    return img


def save_png(img: Image.Image, path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.resize((size, size), Image.LANCZOS).save(path, "PNG", optimize=True)


def main() -> None:
    master = make_logo(1024)
    mono_white = make_logo(1024, mono="white")
    mono_black = make_logo(1024, mono="black")

    # 前端 MP 构建链的源图：透明底标志（npm run build 的 prebuild 会用它生成
    # 全套 PWA 图标 / 启动图，并套上品牌深色底），必须与启动器 ico 同源。
    transparent_src = make_logo(1024, with_bg=False)
    transparent_src.save(FRONTEND_SCRIPTS_ASSETS / "moviepilot-logo-image2.png", "PNG", optimize=True)
    transparent_src.save(FRONTEND_SCRIPTS_ASSETS / "moviepilot-logo-master.png", "PNG", optimize=True)

    # 浏览器标签 / PWA / iOS
    for name, size in {
        "favicon-16x16.png": 16,
        "favicon-32x32.png": 32,
        "apple-touch-icon-152x152.png": 152,
        "apple-touch-icon-167x167.png": 167,
        "apple-touch-icon-180x180.png": 180,
        "apple-touch-icon.png": 180,
        "apple-touch-icon-precomposed.png": 180,
        "android-chrome-192x192.png": 192,
        "android-chrome-512x512.png": 512,
        "mstile-150x150.png": 150,
        "logo.png": 512,
        "pwa-1024x1024.png": 1024,
        "icon.png": 1024,
    }.items():
        save_png(master, FRONTEND_PUBLIC / name, size)

    # maskable：内容缩进 10% 安全区
    maskable_master = make_logo(1024, padding_ratio=0.1)
    save_png(maskable_master, FRONTEND_PUBLIC / "android-chrome-192x192_maskable.png", 192)
    save_png(maskable_master, FRONTEND_PUBLIC / "android-chrome-512x512_maskable.png", 512)
    save_png(maskable_master, FRONTEND_PUBLIC / "pwa-1024x1024_maskable.png", 1024)

    # 单色版（前端用于深浅主题）
    save_png(mono_white, FRONTEND_PUBLIC / "icon-white.png", 512)
    save_png(mono_black, FRONTEND_PUBLIC / "icon-black.png", 512)

    # 前端源码内引用的 logo.png（@images/logo.png）
    save_png(master, FRONTEND_IMAGES / "logo.png", 512)

    # ico：浏览器标签 + 启动器 exe + 后端
    ico_sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(FRONTEND_PUBLIC / "favicon.ico", format="ICO", sizes=ico_sizes)
    master.save(LAUNCHER / "app.ico", format="ICO", sizes=ico_sizes)
    master.save(BACKEND / "app.ico", format="ICO", sizes=ico_sizes)

    print("图标生成完成：")
    for p in (FRONTEND_PUBLIC / "favicon.ico", LAUNCHER / "app.ico", BACKEND / "app.ico", FRONTEND_PUBLIC / "logo.png"):
        print(f"  {p} ({p.stat().st_size} B)")


if __name__ == "__main__":
    main()
