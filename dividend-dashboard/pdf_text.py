#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 PyMuPDF 提取 PDF 文本（供 fetch.py 通过 /root/pdfenv/bin/python 调用）"""
import sys
import fitz  # noqa

if __name__ == "__main__":
    doc = fitz.open(sys.argv[1])
    for p in doc:
        print(p.get_text())
