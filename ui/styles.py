"""FileGo 的共享桌面色板、字体和原生 ttk 状态样式。"""

import tkinter.font as tkfont
from tkinter import ttk as native_ttk

import ttkbootstrap as ttk
from ttkbootstrap.utility import scale_size

BG = "#222222"
NAV = "#181B20"
SURFACE = "#2A2D32"
FIELD = "#202328"
BORDER = "#414750"
TEXT = "#F1F4F8"
MUTED = "#ADB8C7"
ACCENT = "#8AB9FF"
SUCCESS = "#75D6B0"
DANGER = "#FFAAA3"
FONT_FAMILY = "Microsoft YaHei UI"


def install_styles(root):
    """幂等安装；也支持独立 TaskRow 和 Toplevel 使用的 Tk 根窗口。"""
    owner = root._root()
    if getattr(owner, "_filego_styles_installed", False):
        return ttk.Style()
    base = native_ttk.Style(master=owner)
    style = ttk.Style()
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        tkfont.nametofont(name, root=owner).configure(family=FONT_FAMILY, size=10)
    owner.configure(background=BG)
    base.configure(".", font=(FONT_FAMILY, 10), background=BG, foreground=TEXT)
    style.configure("TLabel", background=BG, foreground=TEXT)
    style.configure("TFrame", background=BG)
    style.configure("TLabelframe", background=BG, bordercolor=BORDER)
    style.configure("TLabelframe.Label", background=BG, foreground=MUTED)
    for name, background in (("FG.Surface.TFrame", SURFACE), ("FG.Nav.TFrame", NAV)):
        style.configure(name, background=background)
    for name, foreground, background, size, weight in (
        ("FG.Surface.TLabel", TEXT, SURFACE, 10, "normal"),
        ("FG.Muted.TLabel", MUTED, BG, 9, "normal"),
        ("FG.CardMuted.TLabel", MUTED, SURFACE, 9, "normal"),
        ("FG.Title.TLabel", TEXT, BG, 18, "bold"),
        ("FG.CardTitle.TLabel", TEXT, SURFACE, 11, "bold"),
        ("FG.Nav.TLabel", MUTED, NAV, 9, "normal"),
        ("FG.Brand.TLabel", TEXT, NAV, 18, "bold"),
    ):
        style.configure(name, foreground=foreground, background=background,
                        font=(FONT_FAMILY, size, weight))
    style.configure("FG.Surface.TFrame", borderwidth=0, relief="flat")
    style.configure("FG.Card.TFrame", background=SURFACE, bordercolor=BORDER, borderwidth=1, relief="solid")
    for name, color in (("Idle", MUTED), ("Running", ACCENT),
                        ("Success", SUCCESS), ("Error", DANGER)):
        style.configure(f"FG.{name}.TLabel", background=SURFACE, foreground=color,
                        font=(FONT_FAMILY, 9, "bold"), padding=scale_size(root, (8, 3)))
    padding = scale_size(root, (12, 7))
    for name, foreground, background, hover, border in (
        ("FG.Primary.TButton", NAV, ACCENT, "#A7CCFF", ACCENT),
        ("FG.Secondary.TButton", TEXT, SURFACE, "#383E47", BORDER),
        ("FG.Link.TButton", MUTED, BG, "#30343B", BG),
        ("FG.Danger.TButton", DANGER, SURFACE, "#4B3032", SURFACE),
        ("FG.Nav.TButton", MUTED, NAV, "#252C36", NAV),
        ("FG.NavSelected.TButton", TEXT, "#2D405B", "#334C6A", "#2D405B"),
        ("FG.CardLink.TButton", MUTED, SURFACE, "#383E47", SURFACE),
    ):
        style.configure(name, font=(FONT_FAMILY, 10), foreground=foreground,
                        background=background, bordercolor=border, lightcolor=border,
                        darkcolor=border, borderwidth=1, focusthickness=1,
                        focuscolor=ACCENT, padding=padding, relief="flat", anchor="center")
        style.map(name,
                  foreground=[("disabled", "#7E8794")],
                  background=[("disabled", "#2A2D32"), ("pressed", hover), ("active", hover)],
                  bordercolor=[("focus", ACCENT), ("active", hover)],
                  lightcolor=[("focus", ACCENT)], darkcolor=[("focus", ACCENT)])
    for name in ("FG.Nav.TButton", "FG.NavSelected.TButton"):
        style.configure(name, anchor="w", padding=scale_size(root, (12, 10)))
    for name in ("FG.TEntry", "FG.Path.TEntry", "FG.TCombobox", "FG.TSpinbox"):
        style.configure(name, foreground=TEXT, fieldbackground=FIELD, background=FIELD,
                        insertcolor=TEXT, bordercolor=BORDER, lightcolor=BORDER,
                        darkcolor=BORDER, borderwidth=1, padding=scale_size(root, (8, 5)),
                        selectbackground="#395B84", selectforeground=TEXT)
        style.map(name, foreground=[("disabled", "#7E8794"), ("readonly", TEXT)],
                  fieldbackground=[("readonly", FIELD), ("disabled", SURFACE)],
                  bordercolor=[("invalid", DANGER), ("focus", ACCENT)],
                  lightcolor=[("invalid", DANGER), ("focus", ACCENT)],
                  darkcolor=[("invalid", DANGER), ("focus", ACCENT)])
    for name in ("FG.TCombobox", "FG.TSpinbox"):
        style.configure(name, arrowcolor=MUTED, background=SURFACE)
        style.map(name, arrowcolor=[("disabled", "#7E8794"), ("active", ACCENT)],
                  background=[("disabled", SURFACE), ("active", "#383E47")])
    # ttkbootstrap 1.20 的默认下拉箭头贴底；仅调整本应用的布局。
    combo_layout = style.layout("FG.TCombobox")

    def center_combo_arrow(elements):
        for element, options in elements:
            if element == "Combobox.downarrow":
                options["sticky"] = ""
            center_combo_arrow(options.get("children", []))

    center_combo_arrow(combo_layout)
    style.layout("FG.TCombobox", combo_layout)
    style.configure("FG.Path.TEntry", font=("Consolas", 10), padding=scale_size(root, (8, 3)))
    style.configure("FG.Surface.TCheckbutton", background=SURFACE, foreground=TEXT,
                    font=(FONT_FAMILY, 10), focuscolor=ACCENT, padding=scale_size(root, 4))
    style.map("FG.Surface.TCheckbutton", background=[("active", SURFACE), ("disabled", SURFACE)],
              foreground=[("disabled", "#7E8794")], focuscolor=[("focus", ACCENT)])
    style.configure("FG.Surface.Round.Toggle", background=SURFACE, foreground=MUTED,
                    font=(FONT_FAMILY, 9), focuscolor=ACCENT, padding=scale_size(root, (0, 4)))
    style.map("FG.Surface.Round.Toggle", background=[("active", SURFACE), ("disabled", SURFACE)],
              foreground=[("disabled", "#7E8794")])
    for name, foreground in (
        ("primary.TLabel", "#8ab4e8"), ("secondary.TLabel", "#adb5bd"),
        ("primary.Outline.TButton", "#8ab4e8"),
        ("secondary.Outline.TButton", "#adb5bd"),
        ("secondary.Link.TButton", "#adb5bd"),
    ):
        style.configure(name, foreground=foreground)
    owner._filego_styles_installed = True
    return style
