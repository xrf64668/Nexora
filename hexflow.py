"""Nexora's read-only Hex and BinDiff workspace."""

import queue
import threading
import tkinter as tk
from tkinter import filedialog, font, ttk

import customtkinter as ctk
from clearable_input import ClearableEntry
from tkinterdnd2 import DND_FILES, TkinterDnD

from binary_tools import BinaryFile, count_differences, find_bytes, find_difference, inspect_bytes, utf8_cells
from engine import human

ROW_BYTES = 16
ASCII = bytes(i if 32 <= i < 127 else 46 for i in range(256))
PALETTES = {
    "light": ("#FDFEFF", "#EAF0F7", "#25374A", "#557597", "#28786C", "#FFDEB5", "#FBDDE7", "#CBEDE5", "#007AFF"),
    "dark": ("#1C2430", "#263241", "#DCE5F0", "#83A8CD", "#91CDBF", "#684A2C", "#643B4F", "#285449", "#69ADFF"),
}
SECONDARY_BUTTON = {
    "fg_color": ("#E9EDF2", "#343C48"),
    "hover_color": ("#DFE6EF", "#404B5B"),
    "text_color": ("#25374A", "#DCE5F0"),
}


class HexPage(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent", corner_radius=0)
        self.app = app
        self.files = ()
        self.cursor = None
        self.side = 0
        self.top_row = 0
        self.bytes_per_row = ROW_BYTES
        self.operations = {}
        self.results = queue.Queue()
        self.poll_id = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=1)
        self.font = font.nametofont("TkFixedFont").copy()
        self.font.configure(size=-12)
        self.cell = self.font.measure("0")
        self.row_height = max(19, self.font.metrics("linespace") + 5)
        self.header_height = self.row_height + 8
        self.build()
        self.sync_controls()

    def build(self):
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 8))
        ctk.CTkLabel(header, text="Hex", font=ctk.CTkFont(size=26, weight="bold")).pack(side="left")
        self.clear_button = ctk.CTkButton(header, text="退出对比", width=80, command=self.close_compare,
                                          **SECONDARY_BUTTON)
        self.compare_button = ctk.CTkButton(header, text="对比文件", width=84, command=self.open_compare,
                                            **SECONDARY_BUTTON)
        self.compare_button.pack(side="right", padx=(6, 0))
        ctk.CTkButton(header, text="打开文件", width=84, command=self.open_file).pack(side="right", padx=(6, 0))

        self.file_line = ctk.CTkLabel(self, text="", anchor="w", justify="left")
        self.file_line.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 5))

        tools = ctk.CTkFrame(self, fg_color="transparent")
        tools.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 7))
        tools.grid_columnconfigure(3, weight=1)
        self.offset = ClearableEntry(tools, width=108, placeholder_text="偏移 (Hex)")
        self.offset.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.offset.bind("<Return>", lambda _: self.goto_offset())
        ctk.CTkButton(tools, text="跳转", width=52, command=self.goto_offset,
                      **SECONDARY_BUTTON).grid(row=0, column=1, padx=(0, 12))
        self.view_mode = ctk.CTkSegmentedButton(tools, values=["Hex", "文本"], command=self.change_view)
        self.view_mode.set("Hex")
        self.view_mode.grid(row=0, column=2, padx=(0, 5))
        self.query = ClearableEntry(tools, width=90, placeholder_text="搜索 Hex，如 4D 5A")
        self.query.grid(row=0, column=3, sticky="ew", padx=(0, 5))
        self.query.bind("<Return>", lambda _: self.search(False))
        for column, title, backwards in ((4, "上一个", True), (5, "下一个", False)):
            button = ctk.CTkButton(tools, text=title, width=55,
                                   command=lambda reverse=backwards: self.search(reverse), **SECONDARY_BUTTON)
            button.grid(row=0, column=column, padx=(0, 4 if backwards else 0))

        self.diff_bar = ctk.CTkFrame(self, fg_color="transparent")
        self.diff_bar.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 7))
        self.diff_bar.grid_columnconfigure(0, weight=1)
        self.diff_status = ctk.CTkLabel(self.diff_bar, text="", anchor="w")
        self.diff_status.grid(row=0, column=0, sticky="ew")
        for column, title, backwards in ((1, "上一处差异", True), (2, "下一处差异", False)):
            ctk.CTkButton(self.diff_bar, text=title, width=86,
                          command=lambda reverse=backwards: self.jump_difference(reverse), **SECONDARY_BUTTON
                          ).grid(row=0, column=column, padx=(5, 0))
        self.diff_bar.grid_remove()

        view = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        view.grid(row=4, column=0, sticky="nsew", padx=18)
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(view, height=220, width=480, highlightthickness=0, takefocus=True)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vscroll = ttk.Scrollbar(view, orient="vertical", command=self.scroll)
        self.vscroll.grid(row=0, column=1, sticky="ns")
        self.hscroll = ttk.Scrollbar(view, orient="horizontal", command=self.canvas.xview)
        self.hscroll.grid(row=1, column=0, sticky="ew")
        self.canvas.configure(xscrollcommand=self.hscroll.set)
        self.canvas.bind("<Configure>", lambda _: self.render())
        self.canvas.bind("<Button-1>", self.select_at)
        self.canvas.bind("<MouseWheel>", self.mouse_wheel)
        self.canvas.bind("<Button-4>", self.mouse_wheel)
        self.canvas.bind("<Button-5>", self.mouse_wheel)
        for key, amount in (("Left", -1), ("Right", 1)):
            self.canvas.bind(f"<{key}>", lambda _, delta=amount: self.move_cursor(delta))
        self.canvas.bind("<Up>", lambda _: self.move_cursor(-self.bytes_per_row))
        self.canvas.bind("<Down>", lambda _: self.move_cursor(self.bytes_per_row))
        self.canvas.bind("<Prior>", lambda _: self.move_cursor(-self.visible_rows * self.bytes_per_row))
        self.canvas.bind("<Next>", lambda _: self.move_cursor(self.visible_rows * self.bytes_per_row))
        self.canvas.bind("<Control-c>", self.copy_byte)
        self.canvas.bind("<Command-c>", self.copy_byte)
        try:
            TkinterDnD.require(self.app.root)
            self.canvas.drop_target_register(DND_FILES)
            self.canvas.dnd_bind("<<Drop>>", self.drop)
            self.drop_enabled = True
        except (RuntimeError, tk.TclError):
            self.drop_enabled = False

        inspector = ctk.CTkFrame(self, fg_color="transparent")
        inspector.grid(row=5, column=0, sticky="ew", padx=18, pady=(7, 0))
        inspector.grid_columnconfigure(0, weight=1)
        self.inspector_heading = ctk.CTkLabel(inspector, text="", anchor="w")
        self.inspector_heading.grid(row=0, column=0, sticky="ew")
        self.endian = ctk.CTkSegmentedButton(inspector, values=["小端", "大端"],
                                             command=lambda _: self.update_inspector())
        self.endian.set("小端")
        self.endian.grid(row=0, column=1, sticky="e")
        self.inspector_values = ctk.CTkLabel(inspector, text="", font=(self.font.actual("family"), 11),
                                             anchor="w", justify="left")
        self.inspector_values.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.note = ctk.CTkLabel(self, text="", anchor="w", text_color=("gray36", "gray68"))
        self.note.grid(row=6, column=0, sticky="ew", padx=18, pady=(0, 8))

    @property
    def size(self):
        return max((doc.size for doc in self.files), default=0)

    @property
    def row_count(self):
        return (self.size + self.bytes_per_row - 1) // self.bytes_per_row

    @property
    def visible_rows(self):
        height = self.canvas.winfo_height() - self.header_height
        return max(1, height // self.row_height)

    def sync_controls(self):
        self.compare_button.configure(state="normal" if self.files else "disabled")
        if len(self.files) == 2:
            self.clear_button.pack(side="right", before=self.compare_button, padx=(6, 0))
            self.diff_bar.grid()
            self.file_line.grid_remove()
        else:
            self.clear_button.pack_forget()
            self.diff_bar.grid_remove()
            self.file_line.grid()
            caption = self.file_caption(self.files[0], max(self.winfo_width() - 50, 400)) if self.files else ""
            self.file_line.configure(text=caption)
        self.render()
        self.update_inspector()

    def choose_file(self, title):
        return self.app.native_dialog(filedialog.askopenfilename, parent=self.app.root, title=title)

    def open_file(self):
        path = self.choose_file("打开二进制文件")
        if path:
            self.load((path,))

    def open_compare(self):
        path = self.choose_file("选择对比文件")
        if path and self.files:
            self.load((self.files[0].path, path))

    def close_compare(self):
        if self.files:
            self.set_files(self.files[:1])

    def drop(self, event):
        try:
            paths = self.tk.splitlist(event.data)
        except tk.TclError:
            self.note.configure(text="无法读取拖入的文件路径")
            return "refuse_drop"
        if len(paths) == 1 and self.files:
            paths = (self.files[0].path, paths[0])
        return "copy" if self.load(paths) else "refuse_drop"

    def load(self, paths):
        if not 1 <= len(paths) <= 2:
            self.note.configure(text="请拖入一个文件查看，或两个文件对比")
            return False
        try:
            files = tuple(BinaryFile.from_path(path) for path in paths)
            for doc in files:
                with doc.open():
                    pass
        except (OSError, ValueError) as exc:
            self.app.log.warning("Hex：打开文件失败：%s", exc)
            self.note.configure(text=f"打开文件失败 · {exc}")
            return False
        self.app.log.info("Hex：打开 %s 个文件（%s 字节）", len(files),
                          " / ".join(str(doc.size) for doc in files))
        self.set_files(files)
        return True

    def set_files(self, files):
        for signal in self.operations.values():
            signal.set()
        self.operations.clear()
        self.files = files
        self.top_row = self.side = 0
        self.cursor = None
        self.canvas.xview_moveto(0)
        self.note.configure(text="")
        self.sync_controls()
        if len(files) == 2:
            self.diff_status.configure(text="按偏移比较中…")
            self.run("compare", lambda cancel: count_differences(*files, cancel), self.show_difference_count)

    def show_difference_count(self, result):
        changed, only_a, only_b = result
        self.app.log.info("Hex：对比完成，不同 %s 字节，仅 A %s 字节，仅 B %s 字节", changed, only_a, only_b)
        text = "文件内容相同" if not any(result) else f"不同 {changed:,} B   ·   仅 A {only_a:,} B   ·   仅 B {only_b:,} B"
        self.diff_status.configure(text=text)

    def file_caption(self, doc, width, prefix=""):
        name = doc.path.name
        suffix = f"   {human(doc.size)}"
        if self.font.measure(prefix + name + suffix) <= width:
            return prefix + name + suffix
        tail = name[-10:]
        start = name[:-10]
        while start and self.font.measure(prefix + start + "…" + tail + suffix) > width:
            start = start[:-2]
        return prefix + start + "…" + tail + suffix

    def change_view(self, mode):
        pending = self.operations.pop("jump", None)
        if pending is not None:
            pending.set()
            self.note.configure(text="")
        self.query.configure(placeholder_text="搜索 UTF-8 文本" if mode == "文本" else "搜索 Hex，如 4D 5A")
        self.render()
        if self.cursor is not None:
            row = self.cursor // self.bytes_per_row
            if not self.top_row <= row < self.top_row + self.visible_rows:
                self.select_offset(self.cursor)

    def render(self):
        palette = PALETTES[ctk.get_appearance_mode().lower()]
        bg, header, text, offset_color, ascii_color, changed, only_a, only_b, accent = palette
        c = self.canvas
        c.configure(background=bg)
        c.delete("all")
        if not self.files:
            message = "拖入文件，或同时拖入两个文件对比" if self.drop_enabled else "点击「打开文件」选择二进制文件"
            c.create_text(max(c.winfo_width(), 1) / 2, max(c.winfo_height(), 1) / 2,
                          text=message, fill=offset_color, font=("TkDefaultFont", 14))
            c.configure(scrollregion=(0, 0, c.winfo_width(), c.winfo_height()))
            self.vscroll.set(0, 1)
            return
        compare = len(self.files) == 2
        text_view = self.view_mode.get() == "文本"
        digits = max(8, len(f"{max(self.size - 1, 0):X}"))
        self.hex_x = 10 + (digits + 1) * self.cell
        row_limit = 2 * ROW_BYTES if text_view else ROW_BYTES
        cells_per_byte = 1 if text_view else 4
        full_width = self.hex_x + (row_limit * cells_per_byte + 2) * self.cell
        old_top = self.top_row * self.bytes_per_row
        self.bytes_per_row = row_limit // 2 if compare and c.winfo_width() < full_width * 2 else row_limit
        self.header_height = self.row_height * (2 if compare else 1) + 8
        self.top_row = min(old_top // self.bytes_per_row, max(0, self.row_count - self.visible_rows))
        self.ascii_x = self.hex_x + (self.bytes_per_row * 3 + 1) * self.cell
        content_width = self.hex_x + (self.bytes_per_row * cells_per_byte + 2) * self.cell
        self.pane_width = max(content_width, c.winfo_width() // len(self.files))
        width = self.pane_width * len(self.files)
        start = self.top_row * self.bytes_per_row
        length = self.visible_rows * self.bytes_per_row
        try:
            context = min(start, 3) if text_view else 0
            read_length = context + length + (3 if text_view else 0)
            raw_chunks = [doc.read(start - context, read_length) for doc in self.files]
        except OSError as exc:
            self.app.log.warning("Hex：读取显示内容失败：%s", exc)
            self.note.configure(text=str(exc))
            return
        chunks = [raw[context:context + length] for raw in raw_chunks]
        if text_view:
            decoded = [utf8_cells(raw)[context:context + length] for raw in raw_chunks]
        c.configure(scrollregion=(0, 0, width, c.winfo_height()))
        c.create_rectangle(0, 0, width, self.header_height, fill=header, width=0)
        y = self.header_height - self.row_height / 2 - 3
        for side, doc in enumerate(self.files):
            origin = side * self.pane_width
            if compare:
                title = self.file_caption(doc, self.pane_width - 20, prefix=f"{'AB'[side]}  ")
                self.draw_text(origin + 10, self.row_height / 2 + 3, title, text)
            self.draw_text(origin + 10, y, "偏移", offset_color)
            if text_view:
                self.draw_text(origin + self.hex_x, y, "UTF-8 文本", offset_color)
            else:
                for i in range(self.bytes_per_row):
                    self.draw_text(origin + self.hex_x + i * self.cell * 3, y, f"{i:02X}", offset_color)
                self.draw_text(origin + self.ascii_x, y, "ASCII", offset_color)
                ascii_divider = origin + self.ascii_x - self.cell
                c.create_line(ascii_divider, self.header_height, ascii_divider, c.winfo_height(), fill=header)
        if compare:
            c.create_line(self.pane_width, 0, self.pane_width, c.winfo_height(), fill=offset_color)
        if not self.row_count:
            for side in range(len(self.files)):
                self.draw_text(side * self.pane_width + 10, self.header_height + self.row_height, "空文件", offset_color)
            self.vscroll.set(0, 1)
            return
        for row in range(min(self.visible_rows, self.row_count - self.top_row)):
            base = row * self.bytes_per_row
            y = self.header_height + row * self.row_height + self.row_height / 2
            for side, data in enumerate(chunks):
                origin = side * self.pane_width
                self.draw_text(origin + 10, y, f"{start + base:0{digits}X}", offset_color)
                values = data[base:base + self.bytes_per_row]
                for col, value in enumerate(values):
                    index = base + col
                    fill = ""
                    if compare:
                        other = chunks[1 - side]
                        if index >= len(other):
                            fill = only_a if side == 0 else only_b
                        elif value != other[index]:
                            fill = changed
                    selected = self.cursor == start + index
                    if fill or selected:
                        if text_view:
                            boxes = ((origin + self.hex_x + col * self.cell, 1),)
                        else:
                            boxes = ((origin + self.hex_x + col * self.cell * 3, 2),
                                     (origin + self.ascii_x + col * self.cell, 1))
                        for left, cells in boxes:
                            c.create_rectangle(left - 1, y - self.row_height / 2 + 1, left + cells * self.cell,
                                               y + self.row_height / 2 - 1,
                                               fill=fill, outline=accent if selected else "")
                if text_view:
                    cells = decoded[side][base:base + self.bytes_per_row]
                    self.draw_utf8_row(origin + self.hex_x, y, cells, ascii_color)
                else:
                    self.draw_text(origin + self.hex_x, y, values.hex(" ").upper(), text)
                    self.draw_text(origin + self.ascii_x, y, values.translate(ASCII).decode("ascii"), ascii_color)
        self.vscroll.set(self.top_row / self.row_count, min(1, (self.top_row + self.visible_rows) / self.row_count))

    def draw_text(self, x, y, value, color):
        self.canvas.create_text(x, y, text=value, fill=color, font=self.font, anchor="w")

    def draw_utf8_row(self, x, y, cells, color):
        if all(char.isascii() or char == "·" for char in cells):
            self.draw_text(x, y, "".join(char or " " for char in cells), color)
        else:
            for column, char in enumerate(cells):
                if char:
                    self.draw_text(x + column * self.cell, y, char, color)

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        if hasattr(self, "drop_enabled"):
            self.render()

    def scroll(self, action, amount, units=None):
        if action == "moveto":
            self.top_row = round(float(amount) * self.row_count)
        else:
            step = self.visible_rows if units == "pages" else 1
            self.top_row = max(0, self.top_row + int(amount) * step)
        self.render()

    def mouse_wheel(self, event):
        if event.num in (4, 5):
            step = -3 if event.num == 4 else 3
        else:
            delta = event.delta
            step = -int(delta / 120) * 3 if abs(delta) >= 120 else (-1 if delta > 0 else 1)
        self.scroll("scroll", step, "units")
        return "break"

    def select_at(self, event):
        self.canvas.focus_set()
        if not self.size or event.y < self.header_height:
            return
        row = (event.y - self.header_height) // self.row_height
        if row >= self.visible_rows:
            return
        side, x = divmod(self.canvas.canvasx(event.x), self.pane_width)
        side = int(side)
        if not 0 <= side < len(self.files):
            return
        if self.view_mode.get() == "文本":
            col = int((x - self.hex_x) // self.cell)
        elif x >= self.ascii_x:
            col = int((x - self.ascii_x) // self.cell)
        else:
            col = int((x - self.hex_x) // (3 * self.cell))
        offset = (self.top_row + row) * self.bytes_per_row + col
        if 0 <= col < self.bytes_per_row and 0 <= offset < self.files[side].size:
            self.select_offset(offset, side)

    def select_offset(self, offset, side=None):
        if not 0 <= offset < self.size:
            return
        self.cursor = offset
        if side is not None:
            self.side = side
        if offset >= self.files[self.side].size and len(self.files) == 2:
            self.side = 1 - self.side
        row = offset // self.bytes_per_row
        if row < self.top_row:
            self.top_row = row
        elif row >= self.top_row + self.visible_rows:
            self.top_row = row - self.visible_rows + 1
        self.render()
        self.update_inspector()

    def move_cursor(self, delta):
        if self.size:
            start = self.cursor if self.cursor is not None else self.top_row * self.bytes_per_row
            self.select_offset(min(self.size - 1, max(0, start + delta)))
        return "break"

    def goto_offset(self):
        try:
            offset = int(self.offset.get().strip(), 16)
            if not 0 <= offset < self.size:
                raise ValueError
        except ValueError:
            self.note.configure(text="请输入文件范围内的十六进制偏移")
            return
        self.note.configure(text="")
        self.select_offset(offset)
        self.canvas.focus_set()

    def update_inspector(self):
        if self.cursor is None or not self.files:
            self.inspector_heading.configure(text="数据检查器")
            self.inspector_values.configure(text="")
            return
        try:
            raw = self.files[self.side].read(self.cursor, 8)
        except OSError as exc:
            self.app.log.warning("Hex：读取选中字节失败：%s", exc)
            self.note.configure(text=str(exc))
            return
        which = f"    {'AB'[self.side]}" if len(self.files) == 2 else ""
        self.inspector_heading.configure(text=f"偏移 0x{self.cursor:X} ({self.cursor:,}){which}    字节 {raw[:1].hex().upper()}")
        endian = "little" if self.endian.get() == "小端" else "big"
        values = inspect_bytes(raw, endian)
        groups = (("u8", "i8", "u16", "i16", "u32", "i32"), ("u64", "i64"), ("f32", "f64"))
        lines = ["    ".join(f"{key} {values[key]}" for key in group if key in values) for group in groups]
        self.inspector_values.configure(text="\n".join(line for line in lines if line))

    def copy_byte(self, _):
        if self.cursor is not None:
            try:
                data = self.files[self.side].read(self.cursor, 1)
                self.clipboard_clear()
                self.clipboard_append(data.hex().upper())
                self.note.configure(text="已复制字节")
            except OSError as exc:
                self.app.log.warning("Hex：复制字节失败：%s", exc)
                self.note.configure(text=str(exc))
        return "break"

    def search(self, backwards):
        if not self.files:
            self.note.configure(text="先打开二进制文件")
            return
        try:
            term = self.query.get()
            needle = bytes.fromhex(term) if self.view_mode.get() == "Hex" else term.encode("utf-8")
            if not needle:
                raise ValueError
        except ValueError:
            self.note.configure(text="输入有效的完整字节（如 4D 5A）或文本")
            return
        side = self.side
        doc = self.files[side]
        offset = (doc.size - 1 if backwards else 0) if self.cursor is None else self.cursor + (-1 if backwards else 1)
        self.note.configure(text="正在搜索…")
        self.run("jump", lambda cancel: find_bytes(doc, needle, offset, backwards, cancel),
                 lambda found: self.show_match(found, "此方向没有匹配", side))

    def jump_difference(self, backwards):
        files = self.files
        if len(files) != 2:
            return
        offset = (self.size - 1 if backwards else 0) if self.cursor is None else self.cursor + (-1 if backwards else 1)
        self.note.configure(text="正在查找差异…")
        self.run("jump", lambda cancel: find_difference(*files, offset, backwards, cancel),
                 lambda found: self.show_match(found, "此方向没有差异"))

    def show_match(self, offset, no_match, side=None):
        if offset is None:
            self.note.configure(text=no_match)
        else:
            self.select_offset(offset, side)
            self.note.configure(text=f"定位到 0x{offset:X}")

    def run(self, kind, work, complete):
        if kind in self.operations:
            self.operations[kind].set()
        cancel = threading.Event()
        self.operations[kind] = cancel

        def worker():
            try:
                value = work(cancel)
            except Exception as exc:
                value = exc
            self.results.put((kind, cancel, value, complete))

        threading.Thread(target=worker, name="HexFileScan", daemon=True).start()
        if self.poll_id is None:
            self.poll_id = self.after(60, self.poll)

    def poll(self):
        self.poll_id = None
        while True:
            try:
                kind, cancel, value, complete = self.results.get_nowait()
            except queue.Empty:
                break
            if self.operations.get(kind) is cancel:
                del self.operations[kind]
                if isinstance(value, Exception):
                    target = self.diff_status if kind == "compare" else self.note
                    self.app.log.warning("Hex：%s失败：%s", "对比" if kind == "compare" else "查找", value)
                    target.configure(text=str(value))
                else:
                    complete(value)
        if self.operations:
            self.poll_id = self.after(60, self.poll)

    def shutdown(self):
        for cancel in self.operations.values():
            cancel.set()
        self.operations.clear()
        if self.poll_id is not None:
            self.after_cancel(self.poll_id)
            self.poll_id = None
