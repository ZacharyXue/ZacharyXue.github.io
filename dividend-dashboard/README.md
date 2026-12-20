# 红利资产看板（初版）

单文件自包含 HTML，挂博客 `public/exports/dividend-dashboard.html`。

## 更新

```bash
cd /root/ZacharyXue.github.io/dividend-dashboard
python3 update.py        # fetch.py + render_html.py（约 5 分钟，源多）
```

## 覆盖标的

| 分类 | 标的 | 跟踪指数 / 载体 |
|---|---|---|
| A股红利 | 中证红利 | 000922 / ETF 515180 |
| A股红利 | 中证红利低波 | H30269 / ETF 563020 |
| A股红利 | 东证红利低波 | 931446 / 012708 |
| 港股红利 | 港股通红利低波 | 恒生港股通红利低波动 HSHYLV / ETF 159545 |
| 港股红利 | 港股央企红利 | 931722 / ETF 520900 / 联接 022719 |
| 美股 | 标普500 | ^GSPC |
| 美股 | 纳斯达克100 | ^NDX |
| 美股 | 标普100等权 | 519981 累计净值（标普100等权无稳定长历史） |

## 数据口径（重要）

- **PE 主口径**：中证官网 `index-perf` 的 `peg`（TTM）；分位由官网历史序列自算，页面标注窗口（近10年/成立以来）。
- **PB / PB 分位**：天天基金 `TTFUND_INDEX_INFO`（10 年分位）。
- **股息率**：中证系用中证官网 `indicator.xls` 的 D/P1（总股本）；HSHYLV 用恒生月报 factsheet。
- **HSHYLV 技术面**：用 ETF 159545 价格口径（2024-03 起）。
- **519981**：累计净值口径，无成交量。
- **标普500**：Yahoo `^GSPC`，无稳定免费估值源 → 估值显示 —。
- **行业估值（方案A）**：行业指数整体估值——A股用中证一级行业指数 000928–000937；港股用中证港股通行业综合指数 930960–930969（PB 缺失显示 —）。**不是该指数持仓加权**。
- **10Y 国债**：中债收益率曲线（`yield.chinabond.com.cn`）。
- **HSHYLV 行业权重**：恒生月报 factsheet（HSICS 分类），映射到中证一级用于行业估值。
- 数据正确性：拿不到显示“—/获取失败 + 原因”，不用旧值冒充当前值。

## 文件

- `fetch.py`：取数 + 技术面/估值/行业组装 → `cache/dividend_data.json`
- `render_html.py`：把 `template.html` + 数据 → `public/exports/dividend-dashboard.html`
- `template.html`：自包含 CSS/JS（tabs、SVG 图表、排序、tooltip）
- `pdf_text.py`：用 `/root/pdfenv/bin/python` 提取恒生 factsheet PDF 文本
- `update.py`：一键更新
