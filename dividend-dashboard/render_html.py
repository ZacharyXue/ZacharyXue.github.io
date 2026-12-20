#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""红利资产看板 · HTML 渲染
用法: cd dividend-dashboard && python3 render_html.py
输入: cache/dividend_data.json
输出: ../public/exports/dividend-dashboard.html
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "cache", "dividend_data.json")
TEMPLATE = os.path.join(HERE, "template.html")
OUT = os.environ.get("DIVIDEND_OUT") or os.path.normpath(
    os.path.join(HERE, "..", "public", "exports", "dividend-dashboard.html")
)


def main():
    with open(DATA, encoding="utf-8") as f:
        data = json.load(f)
    with open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    # 防止 JSON 里的 </script> 破坏页面（数据里一般没有，仍转义）
    payload = payload.replace("</", "<\\/")
    html = html.replace("/*__DATA__*/", payload)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"rendered -> {OUT} ({os.path.getsize(OUT)/1024:.0f} KB)")


if __name__ == "__main__":
    main()
