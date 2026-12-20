#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键更新红利看板：fetch.py -> render_html.py"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def run(script):
    r = subprocess.run([sys.executable, os.path.join(HERE, script)], cwd=HERE)
    if r.returncode != 0:
        raise SystemExit(f"{script} failed: {r.returncode}")


if __name__ == "__main__":
    run("fetch.py")
    run("render_html.py")
