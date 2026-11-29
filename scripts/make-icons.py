#!/usr/bin/env python3
"""一键生成站点图标全套（PWA + iOS 添加到主屏幕）。

用法：
    python3 scripts/make-icons.py                           # 用 public/favicon.svg 重新生成
    python3 scripts/make-icons.py <源图>                     # png/jpg/webp/svg
    python3 scripts/make-icons.py <源图> --crop 8,5,1323,1320 --key-white --gradient "#3498db,#2c3e50"

产物（写进 public/）：
    apple-touch-icon.png   180×180  iOS 添加到主屏幕（必须不透明）
    icon-192.png           192×192  Android / PWA
    icon-512.png           512×512  PWA
    icon-maskable-512.png  512×512  Android 自适应图标（主体缩到 80%，避免裁切）
    favicon-32.png          32×32   传统 favicon 位图兜底
    site.webmanifest                 PWA 清单

常用参数：
    --crop L,T,R,B       源图像素坐标裁切（不裁则居中取正方形）
    --key-white          从四角泛洪去掉白底（源图有粗描边时才安全），得到透明背景
    --gradient "#a,#b"   用对角渐变做背景色（替代默认的均值纯色）
    --bg "#rrggbb"       纯色背景
    --pad 0.06           主体四周留白比例（maskable 固定用 0.10）
    --display browser|standalone|minimal-ui

规范要点（改之前先读）：
  - iOS 自己加圆角遮罩，**源图必须满幅方形**，别自己画圆角、别留透明边。
  - maskable 会被系统裁成圆/水滴，主体必须落在中间 80% 圆内。
  - 源图 ≥1024×1024，主体居中、四周留 8–10%。
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLIC = os.path.join(ROOT, 'public')

CHROME_CANDIDATES = [
    '/root/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell',
    '/root/.trash-slim/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell',
]


def find_chrome():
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
    return Image.open(out).convert('RGBA')


def load_source(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == '.svg':
        return rasterize_svg(path)
    im = Image.open(path)
    return im.convert('RGBA')


def key_white(im, thresh=72):
    """从四角泛洪去白底。

    只在源图主体有闭合描边时安全：泛洪碰到黑色轮廓就停，白色机身不会被误删。
    白色机身没有描边包裹的图（如照片）不要用。
    """
    cp = im.copy()
    px = cp.load()
    w, h = cp.size
    # 四角不是近白色就没有白底可去，直接返回
    for sx, sy in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
        r, g, b, a = px[sx, sy]
        if min(r, g, b) < 200:
            return cp
    for seed in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
        ImageDraw.floodfill(cp, seed, (0, 0, 0, 0), thresh=thresh)
    return cp


def center_square(im):
    w, h = im.size
    side = min(w, h)
    left, top = (w - side) // 2, (h - side) // 2
    return im.crop((left, top, left + side, top + side))


def mean_color(im):
    """均值色。别用角落像素（透明/白边取到白色）、别用出现最多的颜色（渐变图每像素都不同）。"""
    rgb = im.convert('RGB')
    return rgb.resize((1, 1), Image.LANCZOS).getpixel((0, 0))


def make_bg(size, solid, gradient=None):
    if not gradient:
        return Image.new('RGB', (size, size), solid)
    c1, c2 = gradient
    g = Image.new('RGB', (size, size))
    d = ImageDraw.Draw(g)
    for i in range(size * 2):
        t = i / (size * 2 - 1)
        col = tuple(int(c1[k] + (c2[k] - c1[k]) * t) for k in range(3))
        d.line([(0, size - i), (i, size)], fill=col)
        d.line([(i, size), (size, size - i)], fill=col)
    return g


def fit(im, size, bg_img, pad=0.0, shift_y=0.0):
    """把 im 按最长边缩到 size*(1-2*pad) 内，居中贴到 size 的画布上。"""
    box = int(size * (1 - pad * 2))
    w, h = im.size
    s = min(box / w, box / h)
    nw, nh = max(1, int(w * s)), max(1, int(h * s))
    pic = im.resize((nw, nh), Image.LANCZOS)
    canvas = bg_img.copy()
    # shift_y < 0 让主体整体上移（构图偏下时用，如底部被裁的半身像）
    pos = ((size - nw) // 2, (size - nh) // 2 + int(size * shift_y))
    if pic.mode == 'RGBA':
        canvas.paste(pic, pos, pic)
    else:
        canvas.paste(pic, pos)
    return canvas


def parse_gradient(spec):
    if not spec:
        return None
    parts = [p.strip() for p in spec.split(',') if p.strip()]
    if len(parts) != 2:
        sys.exit('--gradient 需要两个颜色，如 "#3498db,#2c3e50"')
    from PIL import ImageColor
    return [ImageColor.getrgb(p) for p in parts]


def main():
    ap = argparse.ArgumentParser()
    # 默认源图：仓库里留档的图标原图（public/favicon.svg 已删除，图标统一走位图）
    ap.add_argument('source', nargs='?', default=os.path.join(ROOT, 'assets', 'icon-source.jpg'))
    ap.add_argument('--crop', default=None, help='源图像素裁切 "L,T,R,B"')
    ap.add_argument('--key-white', action='store_true', help='泛洪去白底（源图主体需有闭合描边）')
    ap.add_argument('--bg', default=None, help='纯色底，默认取主色均值')
    ap.add_argument('--gradient', default=None, help='对角渐变底 "#c1,#c2"，优先于 --bg')
    ap.add_argument('--pad', type=float, default=0.04, help='常规图标四周留白比例')
    ap.add_argument('--shift-y', type=float, default=0.0, help='主体垂直微调，-0.03 = 上移 3%%（构图偏下时用）')
    ap.add_argument('--favicon-crop', default=None,
                    help='标签页图标专用裁切 "L,T,R,B"（16/32px 下全身图会糊，可用头部特写）；不填则同 --crop')
    ap.add_argument('--name', default='Zachary Xue · 技术笔记')
    ap.add_argument('--short-name', default='Zachary Xue')
    ap.add_argument('--theme', default='#3498db')
    ap.add_argument('--display', default='browser', choices=['browser', 'minimal-ui', 'standalone'])
    args = ap.parse_args()

    src = load_source(args.source)
    if args.crop:
        try:
            l, t, r, b = [int(x) for x in args.crop.split(',')]
        except ValueError:
            sys.exit('--crop 需要四个整数 "L,T,R,B"')
        src = src.crop((l, t, r, b))
        print(f'  裁切 {args.source} → {(r - l, b - t)}')
    else:
        src = center_square(src)
    if args.key_white:
        src = key_white(src)
        print('  去白底（四角泛洪）')

    fav_src = src
    if args.favicon_crop:
        l, t, r, b = [int(x) for x in args.favicon_crop.split(',')]
        # 从原始（未裁切的）图重新取，避免二次裁切坐标混淆
        raw = load_source(args.source)
        if args.key_white:
            raw = key_white(raw)
        fav_src = raw.crop((l, t, r, b))
        print(f'  标签页图标单独裁切 → {(r - l, b - t)}')

    solid = args.bg or '#%02x%02x%02x' % mean_color(src)
    gradient = parse_gradient(args.gradient)

    def build(size, pad, shift=None, source=None):
        # 32px 兜底图标不做垂直微调：那里没有留白，上移会把头顶顶到边
        sy = args.shift_y if shift is None else shift
        out = fit(source or src, size, make_bg(size, solid, gradient), pad, sy)
        if size <= 48:
            # 小尺寸缩下去必糊，轻微锐化能救回一点边缘（32px 只用于老浏览器兜底）
            from PIL import ImageFilter
            out = out.filter(ImageFilter.UnsharpMask(radius=0.6, percent=130, threshold=2))
        return out

    outputs = {
        'apple-touch-icon.png': build(180, args.pad),
        'icon-192.png': build(192, args.pad),
        'icon-512.png': build(512, args.pad),
        # maskable：主体只占 72%，稳稳落在 80% 安全圆内（贴边会被系统裁掉）
        'icon-maskable-512.png': build(512, 0.14),
        'favicon-32.png': build(32, 0.0, shift=0.0, source=fav_src),
    }
    for name, im in outputs.items():
        path = os.path.join(PUBLIC, name)
        # iOS 不吃 alpha，统一拍平成 RGB
        im.convert('RGB').save(path, 'PNG', optimize=True)
        print(f'  写出 {name:26s} {im.size[0]}×{im.size[1]}')

    # 根目录 favicon.ico 兜底：没写 icon link 的页面（如 public/exports/ 里的自包含看板）
    # 浏览器会自动请求它，否则显示默认地球图标
    ico = build(64, 0.0, shift=0.0, source=fav_src).convert('RGB')
    ico.save(os.path.join(PUBLIC, 'favicon.ico'), format='ICO',
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48)])
    print('  写出 favicon.ico                16/24/32/48 多尺寸')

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
    with open(os.path.join(PUBLIC, 'site.webmanifest'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(f'  写出 site.webmanifest       （bg={solid}{" + 渐变 " + str(gradient) if gradient else ""}, display={args.display}）')
    print('  提示：源图记得留档（如 public/icon-source.png），否则以后没法用同一套参数重跑。')


if __name__ == '__main__':
    main()
