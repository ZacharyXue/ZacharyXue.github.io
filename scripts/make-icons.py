#!/usr/bin/env python3
"""一键生成站点图标全套（PWA + iOS 添加到主屏幕）。

用法：
    python3 scripts/make-icons.py <源图>                # 源图可为 png/jpg/webp/svg
    python3 scripts/make-icons.py <源图> --bg "#2c3e50" # 指定底色（不透明铺底用）
    python3 scripts/make-icons.py public/favicon.svg    # 用现有 SVG 重生成（默认路径）

产物（都写进 public/）：
    apple-touch-icon.png   180×180  iOS 添加到主屏幕（必须不透明，iOS 不支持透明）
    icon-192.png           192×192  Android / PWA
    icon-512.png           512×512  PWA / 商店
    icon-maskable-512.png  512×512  Android 自适应图标（内容缩到 80% 安全区内）
    favicon-32.png          32×32   传统 favicon 位图兜底
    site.webmanifest                 PWA 清单（name / short_name / icons / theme-color）

规范要点（改之前先读）：
  - iOS 自己会加圆角遮罩，所以**源图必须是满幅方形**，不要自己画圆角、不要留透明边。
  - maskable 图标会被系统裁成圆形/水滴形，主体必须落在中间 80% 圆内，否则会被切掉。
  - 源图建议 ≥1024×1024，主体居中、四周留 8% 左右留白。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageColor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLIC = os.path.join(ROOT, 'public')

CHROME_CANDIDATES = [
    '/root/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell',
    '/root/.trash-slim/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell',
]


def find_chrome():
    import glob
    for pat in CHROME_CANDIDATES:
        hits = glob.glob(pat)
        if hits:
            return hits[0]
    return shutil.which('chromium') or shutil.which('google-chrome')


def rasterize_svg(path, size=1024):
    """用 headless chrome 把 SVG 渲染成 PNG（PIL 不认 SVG）。"""
    chrome = find_chrome()
    if not chrome:
        sys.exit('需要 chrome/chromium 才能栅格化 SVG；也可以直接给 PNG')
    out = os.path.join(tempfile.mkdtemp(), 'svg.png')
    subprocess.run(
        [chrome, '--no-sandbox', '--disable-gpu', '--hide-scrollbars',
         f'--window-size={size},{size}', f'--screenshot={out}', f'file://{os.path.abspath(path)}'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return Image.open(out).convert('RGB')


def load_source(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == '.svg':
        im = rasterize_svg(path)
    else:
        im = Image.open(path)
        # 透明图铺白底，交给后面按需再铺主题色
        if im.mode in ('RGBA', 'LA', 'P'):
            im = im.convert('RGBA')
            bg = Image.new('RGBA', im.size, (255, 255, 255, 255))
            im = Image.alpha_composite(bg, im)
        im = im.convert('RGB')
    return im


def center_square(im):
    """居中裁成正方形（不拉伸变形）。"""
    w, h = im.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    return im.crop((left, top, left + side, top + side))


def fit_canvas(im, size, bg, scale=1.0):
    """把图缩到 size*scale，居中贴到 size 的纯色画布上（用于 maskable 安全区）。"""
    canvas = Image.new('RGB', (size, size), bg)
    inner = max(1, int(size * scale))
    pic = im.resize((inner, inner), Image.LANCZOS)
    off = (size - inner) // 2
    canvas.paste(pic, (off, off))
    return canvas


def fill_color(im):
    """铺底色：取缩略图均值。

    别用「角落像素」（透明底/白边会取到白色）也别用「出现最多的颜色」（渐变图每像素都不同，
    反而白色边框胜出）。均值对渐变和照片都稳定。
    """
    # 缩到 1×1 再取像素，就是整图均值（避免 getdata 的弃用警告）
    return im.resize((1, 1), Image.LANCZOS).getpixel((0, 0))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('source', nargs='?', default=os.path.join(PUBLIC, 'favicon.svg'))
    ap.add_argument('--bg', default=None, help='铺底色，默认取源图左上角像素')
    ap.add_argument('--name', default='Zachary Xue · 技术笔记')
    ap.add_argument('--short-name', default='Zachary Xue')
    ap.add_argument('--theme', default='#3498db')
    ap.add_argument('--display', default='browser', choices=['browser', 'minimal-ui', 'standalone'])
    args = ap.parse_args()

    src = load_source(args.source)
    src = center_square(src)
    bg = args.bg or '#%02x%02x%02x' % fill_color(src)

    outputs = {
        'apple-touch-icon.png': fit_canvas(src, 180, bg, 1.0),
        'icon-192.png': fit_canvas(src, 192, bg, 1.0),
        'icon-512.png': fit_canvas(src, 512, bg, 1.0),
        # maskable：主体缩到 80%，剩下 20% 是系统裁切的缓冲区
        'icon-maskable-512.png': fit_canvas(src, 512, bg, 0.8),
        'favicon-32.png': fit_canvas(src, 32, bg, 1.0),
    }
    for name, im in outputs.items():
        path = os.path.join(PUBLIC, name)
        im.save(path, 'PNG', optimize=True)
        print(f'  写出 {name:26s} {im.size[0]}×{im.size[1]}')

    manifest = {
        'name': args.name,
        'short_name': args.short_name,
        'start_url': '/',
        'scope': '/',
        'display': args.display,
        'background_color': '#ffffff',
        'theme_color': args.theme,
        'icons': [
            {'src': '/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/icon-maskable-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
    }
    mpath = os.path.join(PUBLIC, 'site.webmanifest')
    with open(mpath, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(f'  写出 site.webmanifest       （name={args.name}, bg={bg}, display={args.display}）')


if __name__ == '__main__':
    main()
