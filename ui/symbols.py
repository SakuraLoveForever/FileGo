"""少量原生线形功能图标；使用项目已有 Pillow，不依赖外部资源。"""

import math
from PIL import Image, ImageDraw, ImageTk
from ttkbootstrap.utility import scale_size


def symbol(master, name, color, size=16):
    """返回随 Tk 根窗口持有的 PhotoImage，避免切换组时图标被回收。"""
    root = master._root()
    size = scale_size(master, size)
    cache = getattr(root, "_filego_symbols", None)
    if cache is None:
        root._filego_symbols = cache = {}
    key = name, color, size
    if key in cache:
        return cache[key]
    factor = 4
    image = Image.new("RGBA", (size * factor, size * factor))
    draw = ImageDraw.Draw(image)
    ratio = size * factor / 20

    def line(points, width=1.6):
        draw.line([(round(x * ratio), round(y * ratio)) for x, y in points],
                  fill=color, width=max(1, round(width * ratio)), joint="curve")

    if name == "add":
        line([(4, 10), (16, 10)])
        line([(10, 4), (10, 16)])
    elif name == "run":
        line([(6, 3), (16, 10), (6, 17), (6, 3)])
    elif name == "settings":
        draw.ellipse([6 * ratio, 6 * ratio, 14 * ratio, 14 * ratio],
                     outline=color, width=round(1.5 * ratio))
        for angle in range(0, 360, 45):
            radians = math.radians(angle)
            line([(10 + math.cos(radians) * 6, 10 + math.sin(radians) * 6),
                  (10 + math.cos(radians) * 8, 10 + math.sin(radians) * 8)])
    elif name == "log":
        line([(4, 3), (16, 3), (16, 17), (4, 17), (4, 3)])
        for y in (7, 10, 13):
            line([(7, y), (13, y)])
    elif name == "expand":
        line([(5, 7), (10, 12), (15, 7)])
    elif name == "collapse":
        line([(5, 12), (10, 7), (15, 12)])
    else:
        raise ValueError(f"未知功能图标：{name}")
    photo = ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=root)
    cache[key] = photo
    return photo
