"""待办清单渲染: 把待办列表画成适合墨水屏的黑/白/红三色图像"""

from __future__ import annotations

import os
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# 常规字重候选 (路径, ttc index)
_FONT_CANDIDATES = [
    # macOS
    ("/System/Library/Fonts/PingFang.ttc", 0),
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0),
    ("/System/Library/Fonts/STHeiti Light.ttc", 0),
    # Linux
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
    ("/usr/share/fonts/wqy-microhei/wqy-microhei.ttc", 0),
    # Windows
    ("C:/Windows/Fonts/msyh.ttc", 0),      # 微软雅黑
    ("C:/Windows/Fonts/simhei.ttf", 0),    # 黑体
]

# 粗体候选
_BOLD_CANDIDATES = [
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2),   # W6
    ("/System/Library/Fonts/STHeiti Medium.ttc", 1),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
    ("C:/Windows/Fonts/msyhbd.ttc", 0),
    ("C:/Windows/Fonts/simhei.ttf", 0),
]

_font_cache: dict[tuple, ImageFont.FreeTypeFont] = {}


def _find_cjk(candidates: list[tuple[str, int]]) -> tuple[str, int] | None:
    """探测可用的中文字体, 返回 (路径, ttc index)"""
    for path, idx in candidates:
        if not os.path.exists(path):
            continue
        indices = [idx, 0, 1, 2] if path.lower().endswith(".ttc") else [0]
        for i in dict.fromkeys(indices):
            try:
                ImageFont.truetype(path, 20, index=i)
                return path, i
            except Exception:
                continue
    return None


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    key = (size, bold)
    if key in _font_cache:
        return _font_cache[key]
    found = _find_cjk(_BOLD_CANDIDATES if bold else _FONT_CANDIDATES)
    if found is None:
        found = _find_cjk(_FONT_CANDIDATES)  # 粗体缺失时退回常规
    if found is None:
        raise RuntimeError(
            "未找到可用的中文字体。请安装 CJK 字体, 例如:\n"
            "  macOS  : 系统自带, 请检查 /System/Library/Fonts/\n"
            "  Debian : sudo apt install fonts-noto-cjk\n"
            "  Windows: 系统自带微软雅黑 (msyh.ttc)")
    path, idx = found
    font = ImageFont.truetype(path, size, index=idx)
    _font_cache[key] = font
    return font


def render(items: list[dict], width: int, height: int) -> Image.Image:
    """把待办清单渲染成 RGB 图 (黑/白/红三色, 高对比排版)。

    items: [{"id": int, "text": str, "done": bool}, ...]
    """
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)

    # 布局参数随屏幕尺寸缩放 (以 400x300 为基准)
    s = min(width / 400, height / 300)
    pad = int(16 * s)
    now = datetime.now()
    pending = [it for it in items if not it["done"]]
    done_n = len(items) - len(pending)

    # ---- 头部: 红色竖条 + 粗黑标题, 右侧大号日期 ----
    head_h = int(64 * s)
    title_font = load_font(int(26 * s), bold=True)
    date_num_font = load_font(int(32 * s), bold=True)
    date_sub_font = load_font(int(14 * s))

    draw.rectangle([pad, int(14 * s), pad + int(5 * s), head_h - int(14 * s)], fill="red")
    tx0 = pad + int(13 * s)
    draw.text((tx0, int(10 * s)), "待办清单", font=title_font, fill="black")
    draw.text((tx0, int(38 * s)), f"未完成 {len(pending)} · 已完成 {done_n}",
              font=date_sub_font, fill="black")
    day_str = str(now.day)
    mon_str = f"{now.month}月 · {WEEKDAYS[now.weekday()]}"
    draw.text((width - pad - date_num_font.getlength(day_str), int(6 * s)),
              day_str, font=date_num_font, fill="red")
    draw.text((width - pad - date_sub_font.getlength(mon_str), int(40 * s)),
              mon_str, font=date_sub_font, fill="black")
    draw.line([(0, head_h), (width, head_h)], fill="black", width=max(2, int(3 * s)))

    # ---- 列表区 (行高随条数自适应, 尽量一屏放全) ----
    foot_h = int(34 * s)
    list_top = head_h + int(3 * s) + int(4 * s)
    list_bottom = height - foot_h
    avail = list_bottom - list_top
    n = max(1, len(items))
    row_h = min(int(44 * s), max(int(28 * s), avail // n))
    max_rows = max(1, avail // row_h)
    shown = items[:max_rows]
    overflow = len(items) - len(shown)

    num_font = load_font(int(17 * s), bold=True)
    item_font = load_font(int(19 * s), bold=True)
    y = list_top

    for i, it in enumerate(shown):
        cy = y + row_h // 2
        if i > 0:
            draw.line([(pad, y), (width - pad, y)], fill="black", width=1)
        num_x = pad
        if it["done"]:
            # 手绘红色对勾 (字体不含 ✓ 字形)
            draw.line([(num_x, cy), (num_x + int(6 * s), cy + int(6 * s)),
                       (num_x + int(16 * s), cy - int(7 * s))],
                      fill="red", width=max(2, int(2.5 * s)))
        else:
            draw.text((num_x, cy - int(17 * s) // 2 - int(2 * s)), str(it["id"]),
                      font=num_font, fill="red")
        tx = pad + int(26 * s)
        text = it["text"]
        while item_font.getlength(text) > width - tx - pad and len(text) > 1:
            text = text[:-1]
        if text != it["text"]:
            text += "…"
        draw.text((tx, cy - int(19 * s) // 2), text, font=item_font, fill="black")
        if it["done"]:
            tw = item_font.getlength(text)
            draw.line([(tx, cy), (tx + tw, cy)], fill="black", width=max(1, int(2 * s)))
        y += row_h

    if overflow > 0:
        more_font = load_font(int(14 * s))
        draw.text((pad, min(y + int(4 * s), list_bottom - int(18 * s))),
                  f"… 还有 {overflow} 项未显示", font=more_font, fill="red")

    if not items:
        empty_font = load_font(int(22 * s), bold=True)
        msg = "暂无待办，享受清闲"
        draw.text(((width - empty_font.getlength(msg)) / 2, height / 2),
                  msg, font=empty_font, fill="black")

    # ---- 底部进度条 ----
    draw.line([(0, list_bottom), (width, list_bottom)], fill="black",
              width=max(2, int(2 * s)))
    bar_y = list_bottom + int(12 * s)
    bar_h = int(9 * s)
    pct_font = load_font(int(13 * s))
    pct = f"{int(done_n / len(items) * 100)}%" if items else "0%"
    pct_w = pct_font.getlength(pct)
    bar_x0 = pad
    bar_x1 = width - pad - int(pct_w + 8 * s)
    draw.rectangle([bar_x0, bar_y, bar_x1, bar_y + bar_h], outline="black", width=2)
    if items and done_n > 0 and bar_h >= 6:
        ratio = done_n / len(items)
        fx1 = max(bar_x0 + 2, bar_x0 + int((bar_x1 - bar_x0) * ratio) - 2)
        draw.rectangle([bar_x0 + 2, bar_y + 2, fx1, bar_y + bar_h - 2], fill="red")
    draw.text((bar_x1 + int(8 * s), bar_y - int(2 * s)), pct, font=pct_font, fill="black")

    return img
