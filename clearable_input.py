"""Text inputs with a clear button inside the field border."""

import tkinter as tk

import customtkinter as ctk


def _clear_button(field, command):
    return ctk.CTkButton(
        field, text="×", width=18, height=18, corner_radius=4,
        bg_color=field.cget("fg_color"), fg_color="transparent",
        text_color=("#5C6574", "#BBC2CC"), hover_color=("#D7DCE5", "#474751"),
        command=command,
    )


class ClearableEntry(ctk.CTkEntry):
    def __init__(self, master, *, textvariable=None, on_clear=None, **kwargs):
        super().__init__(master, textvariable=textvariable, **kwargs)
        self.on_clear = on_clear
        self.clear_button = _clear_button(self, self.clear)
        self._value = textvariable
        if self._value is None:
            # Observe the native text, including edits from the system clipboard.
            # Keep CTk's placeholder handling attached to the entry itself.
            self._value = tk.StringVar(self, value=self._entry.get())
            self._entry.configure(textvariable=self._value)
        self._value_trace = self._value.trace_add("write", self._update_clear_button)
        self._update_clear_button()

    def _create_grid(self):
        super()._create_grid()
        self._canvas.grid_configure(columnspan=2)

    def _update_font(self):
        super()._update_font()
        self._canvas.grid_configure(columnspan=2)

    def _update_clear_button(self, *_):
        if self._value.get() and not self._placeholder_text_active and self.cget("state") == "normal":
            self.clear_button.grid(row=0, column=1, sticky="e", padx=(0, 5))
        else:
            self.clear_button.grid_forget()

    def configure(self, require_redraw=False, **kwargs):
        super().configure(require_redraw=require_redraw, **kwargs)
        if "state" in kwargs:
            self._update_clear_button()

    def clear(self):
        if self.cget("state") != "normal" or not self.get():
            return
        self.delete(0, "end")
        self.focus_set()
        if self.on_clear is not None:
            self.on_clear()

    def destroy(self):
        self._value.trace_remove("write", self._value_trace)
        super().destroy()


class ClearableTextbox(ctk.CTkTextbox):
    def __init__(self, master, *, on_change=None, **kwargs):
        super().__init__(master, **kwargs)
        self.on_change = on_change
        self.clear_button = _clear_button(self, self.clear)
        self._canvas.grid_configure(columnspan=3)
        self.bind("<<Modified>>", self._text_changed)

    def _create_grid_for_text_and_scrollbars(self, *args, **kwargs):
        super()._create_grid_for_text_and_scrollbars(*args, **kwargs)
        # Keep the vertical scrollbar to the right of the clear button.
        border_inset = self._border_width + self._border_spacing
        inset = max(self._corner_radius, border_inset)
        self.grid_columnconfigure(1, minsize=0)
        self.grid_columnconfigure(2, minsize=self._apply_widget_scaling(inset))
        if self._y_scrollbar.grid_info():
            self._y_scrollbar.grid(row=0, column=2, sticky="nsw", padx=(3, border_inset), pady=(inset, 0))

    def _update_font(self):
        super()._update_font()
        self._canvas.grid_configure(columnspan=3)

    def _text_changed(self, _event):
        if not self._textbox.edit_modified():
            return
        self._textbox.edit_modified(False)
        if self.get("1.0", "end-1c"):
            self.clear_button.grid(row=0, column=1, sticky="ne", padx=(0, 5), pady=(5, 0))
        else:
            self.clear_button.grid_forget()
        if self.on_change is not None:
            self.on_change()

    def clear(self):
        self.delete("1.0", "end")
        self.focus_set()
