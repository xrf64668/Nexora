"""Nexora's programmer calculator workspace."""

import sys
import tkinter as tk

import customtkinter as ctk

from clearable_input import ClearableEntry
from programmer import BASES, DIGITS, OPERATIONS, WIDTHS, ProgrammerCalculator, parse_value


PANEL = ("#FFFFFF", "#26262B")
KEY = ("#EEF0F4", "#35353D")
BORDER = ("#DDE1E8", "#44444D")
TEXT = ("#20232B", "#F5F5F7")
MUTED = ("#5C6574", "#A6A7B1")
BLUE = ("#006BC9", "#0A75DC")
SELECTED = ("#DCEEFF", "#253E5A")
ACTIVE_TEXT = ("#084D8A", "#A9D6FF")
ORANGE = ("#AA5A10", "#FFBB70")
RADIX_LABELS = ("十六进制", "有符号十进制", "无符号十进制", "八进制", "二进制", "三进制", "三十二进制", "三十六进制")
COMPUTE_MODES = ("HEX", "DEC", "OCT", "BIN")
KEY_ROWS = (
    (("AND", "AND"), ("OR", "OR"), ("XOR", "XOR"), ("NOT", "NOT"), ("LSH", "LSH"), ("RSH", "RSH")),
    (("NAND", "NAND"), ("NOR", "NOR"), ("MOD", "MOD"), ("CE", "clear_entry"), ("C", "clear"), ("⌫", "backspace")),
    (("A", "A"), ("B", "B"), ("7", "7"), ("8", "8"), ("9", "9"), ("÷", "÷")),
    (("C", "C"), ("D", "D"), ("4", "4"), ("5", "5"), ("6", "6"), ("×", "×")),
    (("E", "E"), ("F", "F"), ("1", "1"), ("2", "2"), ("3", "3"), ("−", "−")),
    (("±", "sign"), ("0", "0"), ("=", "="), ("+", "+")),
)
KEY_ACTIONS = {"Return": "=", "KP_Enter": "=", "BackSpace": "backspace", "Delete": "clear_entry", "Escape": "clear"}
OPERATORS = {"+": "+", "-": "−", "*": "×", "/": "÷", "%": "MOD", "&": "AND", "|": "OR",
             "^": "XOR", "~": "NOT", "<": "LSH", ">": "RSH", "=": "="}


def group_binary(value):
    first = len(value) % 4 or 4
    groups = [value[:first]]
    groups.extend(value[i:i + 4] for i in range(first, len(value), 4))
    return " ".join(groups)


class CalculatorPage(ctk.CTkFrame):
    def __init__(self, parent):
        super().__init__(parent, fg_color="transparent", corner_radius=0)
        self.calculator = ProgrammerCalculator()
        self.mono = "Menlo" if sys.platform == "darwin" else "Consolas"
        self.output = tk.StringVar(self)
        self.values = {}
        self.entries = {}
        self.keys = {}
        self.bit_buttons = {}
        self.rendering = False
        self.invalid_field = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=26, pady=(22, 10))
        ctk.CTkLabel(header, text="程序员计算器", font=ctk.CTkFont(size=26, weight="bold")).pack(side="left")
        self.examples_button = ctk.CTkButton(header, text="位运算示例", width=96, height=30,
                                             fg_color=KEY, text_color=TEXT, hover_color=BORDER,
                                             command=self.toggle_examples)
        self.examples_button.pack(side="right")

        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        self.body.grid(row=1, column=0, sticky="nsew", padx=(20, 14), pady=(0, 14))
        for column in range(2):
            self.body.grid_columnconfigure(column, weight=1, uniform="calculator")
        self.build_keypad()
        self.build_converter()
        self.build_bits()
        self.build_examples()
        self.refresh()

    def build_keypad(self):
        keypad = ctk.CTkFrame(self.body, fg_color=PANEL, border_width=1, border_color=BORDER, corner_radius=12)
        keypad.grid(row=0, column=0, sticky="nsew", padx=(2, 7), pady=(1, 0))
        keypad.grid_columnconfigure(0, weight=1)
        display = ctk.CTkFrame(keypad, fg_color=KEY, corner_radius=8)
        display.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 6))
        display.grid_columnconfigure(0, weight=1)
        self.mode_note = ctk.CTkLabel(display, text="", text_color=MUTED, font=ctk.CTkFont(size=12))
        self.mode_note.grid(row=0, column=0, sticky="e", padx=8, pady=(5, 0))
        self.display_font = ctk.CTkFont(family=self.mono, size=24, weight="bold")
        self.display = ctk.CTkLabel(display, height=44, text_color=TEXT, justify="right", anchor="e",
                                    textvariable=self.output, font=self.display_font)
        self.display.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 4))
        modes = ctk.CTkSegmentedButton(keypad, values=list(COMPUTE_MODES), command=self.change_mode)
        modes.grid(row=1, column=0, sticky="ew", padx=10, pady=4)
        modes.set(self.calculator.mode)
        widths = ctk.CTkSegmentedButton(keypad, values=list(WIDTHS), command=self.change_width)
        widths.grid(row=2, column=0, sticky="ew", padx=10, pady=(4, 7))
        widths.set("DWORD")

        keys = ctk.CTkFrame(keypad, fg_color="transparent")
        keys.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 8))
        for column in range(6):
            keys.grid_columnconfigure(column, weight=1, uniform="key")
        for row, items in enumerate(KEY_ROWS):
            column = 0
            for title, action in items:
                span = 2 if row == 5 and action in ("0", "=") else 1
                button = ctk.CTkButton(keys, text=title, width=0, height=32, corner_radius=7,
                                       fg_color=BLUE if action == "=" else KEY,
                                       text_color="#FFFFFF" if action == "=" else TEXT,
                                       hover_color=BLUE if action == "=" else BORDER,
                                       font=ctk.CTkFont(family=self.mono, size=13),
                                       command=lambda key=action: self.press(key))
                button.grid(row=row, column=column, columnspan=span, sticky="ew", padx=2, pady=2)
                self.keys[action] = button
                column += span

    def build_converter(self):
        panel = ctk.CTkFrame(self.body, fg_color=PANEL, border_width=1, border_color=BORDER, corner_radius=12)
        panel.grid(row=0, column=1, sticky="nsew", padx=(7, 2), pady=(1, 0))
        panel.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(panel, text="进制转换", font=ctk.CTkFont(size=15, weight="bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(9, 5))
        for row, (mode, name) in enumerate(zip(BASES, RADIX_LABELS), start=1):
            caption = ctk.CTkFrame(panel, fg_color="transparent")
            caption.grid(row=row, column=0, sticky="w", padx=(12, 8))
            ctk.CTkLabel(caption, text=mode, height=14, font=ctk.CTkFont(family=self.mono, size=11, weight="bold")).pack(anchor="w")
            ctk.CTkLabel(caption, text=name, height=14, text_color=MUTED, font=ctk.CTkFont(size=10)).pack(anchor="w")
            value = tk.StringVar(self)
            field = ClearableEntry(panel, textvariable=value, width=1, height=31, fg_color=KEY,
                                   border_color=BORDER, border_width=1, text_color=TEXT,
                                   font=ctk.CTkFont(family=self.mono, size=13))
            field.grid(row=row, column=1, sticky="ew", pady=3)
            self.values[mode] = value
            self.entries[mode] = field
            value.trace_add("write", lambda *_, key=mode: self.edit(key))
            field.bind("<FocusOut>", lambda _, key=mode: self.finish_edit(key))
            ctk.CTkButton(panel, text="复制", width=44, height=29, fg_color=KEY,
                          text_color=TEXT, hover_color=BORDER, command=lambda key=mode: self.copy(key)).grid(
                row=row, column=2, padx=(6, 10))
        self.notice = ctk.CTkLabel(panel, text="", height=25, text_color=MUTED, font=ctk.CTkFont(size=11))
        self.notice.grid(row=9, column=0, columnspan=3, sticky="w", padx=12, pady=(2, 5))

    def build_bits(self):
        panel = ctk.CTkFrame(self.body, fg_color=PANEL, border_width=1, border_color=BORDER, corner_radius=12)
        panel.grid(row=1, column=0, columnspan=2, sticky="ew", padx=2, pady=(12, 1))
        panel.grid_columnconfigure(0, weight=1)
        header = ctk.CTkFrame(panel, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 0))
        self.bit_title = ctk.CTkLabel(header, text="", font=ctk.CTkFont(size=15, weight="bold"))
        self.bit_title.pack(side="left")
        ctk.CTkLabel(header, text="点击翻转 · 橙框为符号位", text_color=MUTED, font=ctk.CTkFont(size=11)).pack(side="right")
        self.bit_grid = ctk.CTkFrame(panel, fg_color="transparent")
        self.bit_grid.grid(row=1, column=0, sticky="ew", padx=10, pady=(3, 10))
        # Keep the font objects alive when a word-size change destroys the old buttons.
        self.bit_index_font = ctk.CTkFont(family=self.mono, size=11)
        self.bit_font = ctk.CTkFont(family=self.mono, size=12)
        self.layout_bits()

    def layout_bits(self):
        for widget in self.bit_grid.winfo_children():
            widget.destroy()
        self.bit_buttons.clear()
        bits = self.calculator.bits
        self.bit_title.configure(text=f"{bits} 位")
        columns = min(16, bits)
        for column in range(16):
            self.bit_grid.grid_columnconfigure(column + 1, weight=int(column < columns), uniform="bit")
        for row, high in enumerate(range(bits - 1, -1, -columns)):
            low = high - columns + 1
            ctk.CTkLabel(self.bit_grid, text=f"{high}–{low}", width=48, text_color=MUTED,
                         font=self.bit_index_font).grid(row=row, column=0, sticky="w", padx=(0, 5))
            for column, bit in enumerate(range(high, low - 1, -1), start=1):
                button = ctk.CTkButton(self.bit_grid, text="0", width=0, height=25, corner_radius=5,
                                       border_width=1, border_color=ORANGE if bit == bits - 1 else BORDER,
                                       fg_color=KEY, text_color=MUTED, hover_color=BORDER,
                                       font=self.bit_font,
                                       command=lambda index=bit: self.flip_bit(index))
                button.grid(row=row, column=column, sticky="ew", padx=(5 if column % 4 == 1 else 2, 2), pady=2)
                self.bit_buttons[bit] = button

    def build_examples(self):
        self.examples = ctk.CTkFrame(self.body, fg_color=PANEL, border_width=1, border_color=BORDER, corner_radius=12)
        self.examples.grid_columnconfigure(2, weight=1)
        rows = (
            ("用途", "写法", "示例"),
            ("取低 8 位", "x & 0xFF", "0x1234 & 0xFF = 0x34"),
            ("判断奇偶", "x & 1", "结果为 1 表示奇数"),
            ("第 n 位置 1", "x | (1 << n)", "0b1000 | (1 << 1) = 0b1010"),
            ("第 n 位清 0", "x & ~(1 << n)", "0b1010 & ~(1 << 3) = 0b0010"),
            ("第 n 位取反", "x ^ (1 << n)", "0b1010 ^ (1 << 0) = 0b1011"),
            ("左移乘以 2 的幂", "x << n", "5 << 3 = 40"),
            ("算术右移", "x >> n", "−5 >> 1 = −3"),
            ("判断是否是 2 的幂", "x > 0 && (x & (x - 1)) == 0", "64 & 63 = 0"),
        )
        for row, items in enumerate(rows):
            for column, text in enumerate(items):
                style = ctk.CTkFont(size=12, weight="bold" if row == 0 else "normal")
                if row and column == 1:
                    style.configure(family=self.mono)
                ctk.CTkLabel(self.examples, text=text, font=style, anchor="w").grid(
                    row=row, column=column, sticky="ew", padx=10, pady=(5, 1))
        ctk.CTkLabel(self.examples, text="RSH 保留符号。扩宽时扩展符号位，缩窄时保留低位。",
                     text_color=MUTED, font=ctk.CTkFont(size=11)).grid(row=len(rows), column=0, columnspan=3, sticky="w", padx=10, pady=(5, 0))
        ctk.CTkLabel(self.examples, text="键盘支持数字、A–F、& | ^ ~ < >。Enter 计算，Esc 清除。",
                     text_color=MUTED, font=ctk.CTkFont(size=11)).grid(row=len(rows) + 1, column=0, columnspan=3, sticky="w", padx=10, pady=(0, 8))

    def toggle_examples(self):
        if self.examples.grid_info():
            self.examples.grid_remove()
            self.examples_button.configure(text="位运算示例")
            self.body._parent_canvas.yview_moveto(0)
        else:
            self.examples.grid(row=2, column=0, columnspan=2, sticky="ew", padx=2, pady=(12, 1))
            self.examples_button.configure(text="收起示例")
            self.update_idletasks()
            self.body._parent_canvas.yview_moveto(1)

    def change_mode(self, mode):
        self.calculator.set_mode(mode)
        self.focus_set()
        self.refresh()

    def change_width(self, width):
        self.calculator.set_width(WIDTHS[width])
        self.focus_set()
        self.layout_bits()
        self.refresh()

    def notice_text(self, text="", *, error=False):
        self.notice.configure(text=text, text_color=ORANGE if error else MUTED)

    def edit(self, mode):
        if self.rendering:
            return
        try:
            value = parse_value(self.values[mode].get(), mode)
        except ValueError as exc:
            self.invalid_field = mode
            self.entries[mode].configure(border_color=ORANGE)
            if self.values[mode].get().strip():
                self.notice_text(str(exc), error=True)
            else:
                self.notice_text()
            return
        self.calculator.enter(value)
        self.refresh(keep=mode)

    def finish_edit(self, mode):
        self.rendering = True
        try:
            self.set_conversion(mode)
        finally:
            self.rendering = False
        if self.invalid_field == mode:
            self.invalid_field = None
            self.notice_text()
        self.entries[mode].configure(border_color=BORDER)

    def copy(self, mode):
        self.clipboard_clear()
        self.clipboard_append(self.calculator.format(mode))
        self.notice_text(f"已复制 {mode}")

    def press(self, key):
        calc = self.calculator
        self.focus_set()
        commands = {
            "=": calc.equals, "clear": calc.clear, "clear_entry": lambda: calc.enter(0),
            "backspace": calc.backspace, "sign": calc.negate, "NOT": lambda: calc.enter(~calc.value),
        }
        try:
            if key in commands:
                commands[key]()
            elif len(key) == 1 and key in DIGITS[:16]:
                calc.input_digit(key)
            else:
                calc.choose_operator(key)
        except ValueError as exc:
            self.notice_text(str(exc), error=True)
            return
        self.refresh()

    def flip_bit(self, bit):
        self.focus_set()
        self.calculator.flip_bit(bit)
        self.refresh()

    def key_pressed(self, event):
        if isinstance(event.widget, tk.Entry):
            if event.keysym not in ("Return", "KP_Enter", "Escape"):
                return None
            if self.invalid_field and event.keysym != "Escape":
                return "break"
        if event.state & (0x04 | 0x08 | 0x20000):
            return None
        key = KEY_ACTIONS.get(event.keysym) or OPERATORS.get(event.char)
        if key is None and event.char and event.char.upper() in DIGITS[:BASES[self.calculator.mode]]:
            key = event.char.upper()
        if key is not None:
            self.press(key)
            return "break"
        return None

    def set_conversion(self, mode):
        value = self.calculator.format(mode)
        if mode == "BIN":
            value = group_binary(value)
        if self.values[mode].get() != value:
            self.values[mode].set(value)

    def refresh(self, keep=None):
        calc = self.calculator
        self.rendering = True
        try:
            self.invalid_field = None
            value = calc.format(calc.mode)
            if calc.mode == "BIN" and len(value) > 16:
                first = len(value) % 32 or 32
                lines = [group_binary(value[:first])]
                lines.extend(group_binary(value[i:i + 32]) for i in range(first, len(value), 32))
                self.display_font.configure(size=11)
                self.output.set("\n".join(lines))
            else:
                self.display_font.configure(size=20 if len(value) > 16 else 24)
                self.output.set(value)
            pending = f" · {calc.pending[1]}" if calc.pending is not None else ""
            self.mode_note.configure(text=f"{calc.mode} · {calc.bits} 位有符号{pending}")
            self.notice_text()
            for mode, field in self.entries.items():
                if mode != keep:
                    self.set_conversion(mode)
                field.configure(border_color=BORDER)
            active = calc.pending[1] if calc.pending is not None else None
            for action, button in self.keys.items():
                if len(action) == 1 and action in DIGITS[:16]:
                    button.configure(state="normal" if action in DIGITS[:BASES[calc.mode]] else "disabled")
                if action in OPERATIONS or action in ("LSH", "RSH", "MOD", "÷"):
                    button.configure(fg_color=SELECTED if active == action else KEY)
            for bit, button in self.bit_buttons.items():
                enabled = bool(calc.value & (1 << bit))
                digit = "1" if enabled else "0"
                if button.cget("text") != digit:
                    button.configure(text=digit, fg_color=SELECTED if enabled else KEY,
                                     text_color=ACTIVE_TEXT if enabled else MUTED)
        finally:
            self.rendering = False
