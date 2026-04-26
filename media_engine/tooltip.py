import tkinter as tk
from tkinter import ttk

from typing import Callable


class HoverTooltip:
    def __init__(self, widget: tk.Misc, text_provider: Callable[[], str] | str, delay_ms: int = 3000):
        self.widget = widget
        self.text_provider = text_provider
        self.delay_ms = delay_ms
        self.tipwindow = None
        self.after_id = None
        self._suspend_once = False
        widget.bind("<Enter>", self._schedule)
        widget.bind("<Leave>", self._hide)
        widget.bind("<ButtonPress>", self._hide)
        widget.bind("<Button-1>", self._suspend)
        if isinstance(widget, ttk.Combobox):
            widget.bind("<<ComboboxSelected>>", self._resume)
            widget.bind("<FocusOut>", self._resume)

    def _suspend(self, _event=None):
        self._suspend_once = True
        self._cancel()

    def _resume(self, _event=None):
        self._suspend_once = False

    def _schedule(self, _event=None):
        self._cancel()
        self.after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel(self):
        if self.after_id:
            self.widget.after_cancel(self.after_id)
            self.after_id = None

    def _show(self):
        if self._suspend_once:
            return
        if callable(self.text_provider):
            text = str(self.text_provider())
        else:
            text = str(self.text_provider)
        if not text:
            return
        if self.tipwindow:
            return
        x = self.widget.winfo_rootx() + 18
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 10
        tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        label = tk.Label(
            tw,
            text=text,
            justify=tk.LEFT,
            bg="#1A1A1A",
            fg="#F4F4F4",
            relief=tk.SOLID,
            borderwidth=1,
            padx=8,
            pady=6,
            wraplength=360,
            font=("Segoe UI", 9),
        )
        label.pack()
        self.tipwindow = tw

    def _hide(self, _event=None):
        self._cancel()
        if self.tipwindow:
            self.tipwindow.destroy()
            self.tipwindow = None

