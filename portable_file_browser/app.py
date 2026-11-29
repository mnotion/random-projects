"""Portable file browser; runtime dependencies are Python's standard library."""
from __future__ import annotations

import ctypes
import json
from datetime import datetime
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import queue
import tkinter as tk
try:
    import winreg
except ImportError:  # Non-Windows development environments
    winreg = None
from pathlib import Path
from tkinter import messagebox, ttk
import tkinter.font as tkfont

from file_store import FileChangedError, FileStore, TEXT_EXTENSIONS

EDITOR_LIMIT_BYTES = 8 * 1024 * 1024


def application_directory() -> Path:
    """Use the EXE's parent when frozen, not PyInstaller's temporary directory."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundled_resource(name: str) -> Path:
    """Locate a resource bundled by PyInstaller, or beside the source file."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name


def find_word_executable() -> Path | None:
    """Find Word through Windows registration and common Office paths."""
    if sys.platform != "win32":
        return None
    keys = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\WINWORD.EXE"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\WINWORD.EXE"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\WINWORD.EXE"),
    )
    for hive, key in keys:
        try:
            with winreg.OpenKey(hive, key) as reg:
                value, _ = winreg.QueryValueEx(reg, "")
                exe = Path(value.strip('"'))
                if exe.is_file():
                    return exe
        except OSError:
            pass
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if root:
            for rel in (r"Microsoft Office\root\Office16\WINWORD.EXE", r"Microsoft Office\Office16\WINWORD.EXE"):
                exe = Path(root) / rel
                if exe.is_file():
                    return exe
    return None


def find_onenote_executable() -> Path | None:
    """Find the desktop OneNote executable through registration and Office paths."""
    if sys.platform != "win32":
        return None
    keys = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\ONENOTE.EXE"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\App Paths\\ONENOTE.EXE"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\ONENOTE.EXE"),
    )
    for hive, key in keys:
        try:
            with winreg.OpenKey(hive, key) as reg:
                value, _ = winreg.QueryValueEx(reg, "")
                exe = Path(value.strip('"'))
                if exe.is_file():
                    return exe
        except OSError:
            pass
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if root:
            for rel in (
                r"Microsoft Office\\root\\Office16\\ONENOTE.EXE",
                r"Microsoft Office\\Office16\\ONENOTE.EXE",
            ):
                exe = Path(root) / rel
                if exe.is_file():
                    return exe
    return None


def is_pdf_file(path: Path) -> bool:
    """Check the PDF signature instead of trusting the filename extension."""
    try:
        with path.open("rb") as source:
            header = source.read(1024)
        return b"%PDF-" in header
    except OSError:
        return False


def find_pdf_viewer() -> Path | None:
    """Find a real PDF viewer without relying on the Windows .pdf file association."""
    if sys.platform != "win32":
        return None

    executable_names = (
        "msedge.exe", "chrome.exe", "Acrobat.exe", "AcroRd32.exe",
        "SumatraPDF.exe", "FoxitPDFReader.exe", "PDFXEdit.exe",
    )
    # App Paths covers Office-style installations outside the usual folders.
    if winreg is not None:
        for executable in executable_names:
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for key in (
                    rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{executable}",
                    rf"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\{executable}",
                ):
                    try:
                        with winreg.OpenKey(hive, key) as registry_key:
                            value, _ = winreg.QueryValueEx(registry_key, "")
                        candidate = Path(value.strip('"'))
                        if candidate.is_file():
                            return candidate
                    except (OSError, ValueError):
                        pass

    roots = tuple(
        Path(value) for value in (
            os.environ.get("ProgramFiles"),
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("LOCALAPPDATA"),
        ) if value
    )
    relative_paths = (
        Path("Microsoft/Edge/Application/msedge.exe"),
        Path("Google/Chrome/Application/chrome.exe"),
        Path("Adobe/Acrobat DC/Acrobat/Acrobat.exe"),
        Path("Adobe/Acrobat Reader DC/Reader/AcroRd32.exe"),
        Path("Adobe/Acrobat Reader/Reader/AcroRd32.exe"),
        Path("SumatraPDF/SumatraPDF.exe"),
        Path("Programs/SumatraPDF/SumatraPDF.exe"),
        Path("Foxit Software/Foxit PDF Reader/FoxitPDFReader.exe"),
        Path("Tracker Software/PDF Editor/PDFXEdit.exe"),
    )
    for root in roots:
        for relative in relative_paths:
            candidate = root / relative
            if candidate.is_file():
                return candidate

    for executable in executable_names:
        candidate = shutil.which(executable)
        if candidate:
            return Path(candidate)
    return None


def open_pdf_file(path: Path) -> None:
    """Open a genuine PDF in an installed viewer, bypassing Word's file association."""
    path = path.resolve(strict=True)
    if path.suffix.casefold() != ".pdf":
        raise ValueError("The selected file does not have a .pdf extension.")
    if not is_pdf_file(path):
        raise ValueError(
            "This file has a .pdf extension, but its contents are not a valid PDF. "
            "It has not been opened or overwritten."
        )
    if sys.platform == "win32":
        viewer = find_pdf_viewer()
        if viewer is None:
            raise FileNotFoundError(
                "No PDF viewer was found. Install Microsoft Edge, Google Chrome, "
                "Adobe Acrobat Reader, or SumatraPDF."
            )
        if viewer.name.casefold() in {"msedge.exe", "chrome.exe"}:
            arguments = [str(viewer), "--new-window", path.as_uri()]
        else:
            arguments = [str(viewer), str(path)]
        subprocess.Popen(arguments, close_fds=True)
    else:
        open_with_system(path)


def find_valid_pdf_backup(store: FileStore, path: Path) -> Path | None:
    """Find the newest valid backup of a PDF that may have been overwritten."""
    try:
        relative = path.relative_to(store.root)
    except ValueError:
        return None
    folder = store.backup_dir / relative.parent
    if not folder.is_dir():
        return None
    candidates = []
    for backup in folder.glob(f"{path.name}.*.bak"):
        try:
            if backup.is_file() and not backup.is_symlink() and is_pdf_file(backup):
                candidates.append(backup)
        except OSError:
            continue
    return max(candidates, key=lambda item: item.stat().st_mtime_ns, default=None)


def open_with_system(path: Path) -> None:
    """Open a file or folder using the operating system's default handler."""
    path = path.resolve(strict=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)], close_fds=True)
    else:
        subprocess.Popen(["xdg-open", str(path)], close_fds=True)


class RoundedButton(tk.Canvas):
    """Rounded canvas button with hover and press feedback."""
    def __init__(self, parent, text, command, primary=False):
        self.label, self.command = text, command
        self.base = "#7c9cff" if primary else "#273449"
        self.hover = "#91aaff" if primary else "#3a4b65"
        self.pressed = "#6886df" if primary else "#1b293d"
        self.foreground = "#101827" if primary else "#e5edf7"
        self.button_width = max(112, len(text) * 9 + 42)
        parent_style = parent.cget("style") if isinstance(parent, ttk.Widget) else ""
        canvas_bg = ttk.Style().lookup(parent_style, "background") or "#111827"
        super().__init__(parent, width=self.button_width, height=46,
                         bg=canvas_bg, highlightthickness=0, bd=0,
                         relief="flat", cursor="hand2")
        self.shape = self.create_polygon(12, 0, self.button_width-12, 0,
            self.button_width, 12, self.button_width, 34, self.button_width-12, 46,
            12, 46, 0, 34, 0, 12, smooth=True, splinesteps=24,
            fill=self.base, outline="")
        self.caption = self.create_text(self.button_width/2, 23, text=text,
            fill=self.foreground, font=("Segoe UI Semibold", 10))
        self.bind("<Enter>", lambda _e: self.itemconfigure(self.shape, fill=self.hover))
        self.bind("<Leave>", lambda _e: self.itemconfigure(self.shape, fill=self.base))
        self.bind("<ButtonPress-1>", lambda _e: self.itemconfigure(self.shape, fill=self.pressed))
        self.bind("<ButtonRelease-1>", self._release)

    def set_text(self, text):
        self.label = text
        self.button_width = max(112, len(text) * 9 + 42)
        self.configure(width=self.button_width)
        self.coords(self.shape, 12, 0, self.button_width-12, 0,
            self.button_width, 12, self.button_width, 34, self.button_width-12, 46,
            12, 46, 0, 34, 0, 12)
        self.coords(self.caption, self.button_width/2, 23)
        self.itemconfigure(self.caption, text=text)

    def _release(self, event):
        inside = 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        self.itemconfigure(self.shape, fill=self.hover if inside else self.base)
        if inside:
            self.after(65, self.command)


class FileBrowserApp:
    BG = "#111827"
    PANEL = "#1f2937"
    PANEL_ALT = "#273449"
    BORDER = "#344256"
    TEXT = "#e5edf7"
    MUTED = "#9aa9bd"
    ACCENT = "#7c9cff"
    ACCENT_HOVER = "#91aaff"
    GREEN = "#55c99a"
    GOLD = "#ffd166"

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        self.root.configure(background=self.BG)
        style.configure(".", font=("Segoe UI", 11), background=self.BG, foreground=self.TEXT)
        style.configure("App.TFrame", background=self.BG)
        style.configure("Panel.TFrame", background=self.PANEL)
        style.configure("Header.TLabel", background=self.BG, foreground=self.TEXT,
                        font=("Segoe UI Semibold", 28))
        style.configure("Subtitle.TLabel", background=self.BG, foreground=self.MUTED,
                        font=("Segoe UI", 11))
        style.configure("Section.TLabel", background=self.PANEL, foreground=self.TEXT,
                        font=("Segoe UI Semibold", 12))
        style.configure("DialogHeader.TLabel", background=self.PANEL, foreground=self.TEXT,
                        font=("Segoe UI Semibold", 21))
        style.configure("Muted.TLabel", background=self.PANEL, foreground=self.MUTED,
                        font=("Segoe UI", 10))
        style.configure("Status.TLabel", background=self.BG, foreground=self.MUTED,
                        font=("Segoe UI", 10))
        style.configure("Pulse.TLabel", background=self.BG, foreground=self.GREEN,
                        font=("Segoe UI", 12, "bold"))
        style.configure("TEntry", fieldbackground="#172235", foreground=self.TEXT,
                        insertcolor=self.TEXT, bordercolor=self.BORDER, lightcolor=self.BORDER,
                        darkcolor=self.BORDER, padding=(15, 12), font=("Segoe UI", 11))
        style.map("TEntry", bordercolor=[("focus", self.ACCENT)])
        style.configure("TButton", background=self.PANEL_ALT, foreground=self.TEXT,
                        bordercolor=self.BORDER, padding=(17, 12), font=("Segoe UI Semibold", 10))
        style.map("TButton", background=[("active", "#35445c"), ("pressed", "#26364e")],
                  foreground=[("disabled", self.MUTED)])
        style.configure("Primary.TButton", background=self.ACCENT, foreground="#101827",
                        bordercolor=self.ACCENT, padding=(20, 13))
        style.map("Primary.TButton", background=[("active", self.ACCENT_HOVER),
                                                  ("pressed", "#6b88df")])
        style.configure("Quiet.TButton", background=self.PANEL, foreground=self.MUTED,
                        bordercolor=self.PANEL, padding=(16, 11))
        style.map("Quiet.TButton", background=[("active", self.PANEL_ALT)],
                  foreground=[("active", self.TEXT)])
        style.configure("Treeview", background="#172235", fieldbackground="#172235",
                        foreground=self.GOLD, rowheight=40, borderwidth=0,
                        font=("Segoe UI", 9))
        style.configure("Treeview.Heading", background=self.PANEL_ALT, foreground="#b8c7dc",
                        borderwidth=0, padding=(14, 15), font=("Segoe UI Semibold", 10))
        style.map("Treeview", background=[("selected", "#334b75")],
                  foreground=[("selected", "#ffffff")])
        style.map("Treeview.Heading", background=[("active", "#3a4b65")])
        style.configure("Vertical.TScrollbar", background=self.PANEL_ALT,
                        troughcolor="#172235", bordercolor="#172235", arrowcolor=self.MUTED)
        style.configure("Horizontal.TScrollbar", background=self.PANEL_ALT,
                        troughcolor="#172235", bordercolor="#172235", arrowcolor=self.MUTED)
        style.configure("TScale", background=self.PANEL, troughcolor="#40516b")

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.store = FileStore(application_directory() / "stuff")
        self.store.ensure_layout()
        self._visible_paths: dict[str, Path] = {}
        self._show_completed = False
        self._refresh_generation = 0
        self._pulse_index = 0

        self._configure_styles()
        root.title("File Browser")
        root.geometry("1280x820")
        root.minsize(1000, 680)

        outer = ttk.Frame(root, style="App.TFrame", padding=(40, 32, 40, 28))
        outer.pack(fill="both", expand=True)

        header = ttk.Frame(outer, style="App.TFrame")
        header.pack(fill="x", pady=(0, 30))
        heading = ttk.Frame(header, style="App.TFrame")
        heading.pack(side="left", fill="x", expand=True)

        search_panel = ttk.Frame(outer, style="Panel.TFrame", padding=22)
        search_panel.pack(fill="x", pady=(0, 22))
        search_row = ttk.Frame(search_panel, style="Panel.TFrame")
        search_row.pack(fill="x")
        self.query = tk.StringVar()
        self.search_entry = ttk.Entry(search_row, textvariable=self.query)
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.search_entry.bind("<Return>", lambda _event: self.refresh())
        RoundedButton(search_row, "Refresh", self.refresh).pack(side="left", padx=(12, 0))
        self.completed_button = RoundedButton(search_row, "Completed", self.toggle_completed_view)
        self.completed_button.pack(side="left", padx=(9, 0))

        list_header = ttk.Frame(outer, style="App.TFrame")
        list_header.pack(fill="x", pady=(5, 13))
        self.count_label = ttk.Label(list_header, text="0 files", style="Subtitle.TLabel")
        self.count_label.pack(side="right")

        list_panel = ttk.Frame(outer, style="Panel.TFrame", padding=1)
        list_panel.pack(fill="both", expand=True)
        table_head = ttk.Frame(list_panel, style="Panel.TFrame")
        table_head.pack(fill="x", padx=12, pady=(8, 4))
        for label, weight, anchor in (("FILE", 3, "w"), ("LOCATION", 5, "w"), ("SIZE", 1, "e"), ("DONE", 1, "center"), ("D  /  F", 2, "center")):
            col = len(table_head.winfo_children())
            table_head.columnconfigure(col, weight=weight, uniform="table-cols")
            ttk.Label(table_head, text=label, style="Subtitle.TLabel", anchor=anchor).grid(row=0, column=col, sticky="ew", padx=8)
        body = ttk.Frame(list_panel, style="Panel.TFrame")
        body.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.results = tk.Canvas(body, bg="#172235", highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=self.results.yview)
        self.results_scrollbar = scrollbar
        self.results.configure(yscrollcommand=self._on_results_scroll)
        self.results.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.results.bind("<Configure>", self._draw_rows)
        self.results.bind("<MouseWheel>", self._smooth_mousewheel)
        self.results.bind("<Button-4>", lambda _e: self._smooth_scroll(-1))
        self.results.bind("<Button-5>", lambda _e: self._smooth_scroll(1))
        self.results.bind("<Motion>", self._table_hover)
        self.results.bind("<Leave>", self._clear_table_hover)
        self.results.bind("<Button-1>", self._table_click)
        self.results.bind("<Double-Button-1>", self._table_double_click)
        self._scroll_after_id = None
        self._hover_row = None
        self._row_bounds = []
        self._row_data = []
        actions_panel = ttk.Frame(outer, style="App.TFrame")
        actions_panel.pack(fill="x", pady=(22, 0))
        RoundedButton(actions_panel, "Open as PDF", self.open_as_pdf).pack(side="left")
        RoundedButton(actions_panel, "Open with Word", self.open_with_word).pack(side="left", padx=(9, 0))
        RoundedButton(actions_panel, "Open with OneNote", self.open_with_onenote).pack(side="left", padx=(9, 0))
        RoundedButton(actions_panel, "Recents", self.show_recents).pack(side="left", padx=(9, 0))
        RoundedButton(actions_panel, "Edit text", self.edit_selected).pack(side="left", padx=(9, 0))
        RoundedButton(actions_panel, "Open folder", self.open_data_folder).pack(side="right")

        self.status = tk.StringVar(value="Ready")
        self._log("application_started", data_folder=str(self.store.root))

        self.refresh()
        self.search_entry.focus_set()

    @staticmethod
    def _format_size(size: int) -> str:
        value = float(size)
        for unit in ("B", "KB", "MB", "GB"):
            if value < 1024 or unit == "GB":
                return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
            value /= 1024
        return f"{size} B"

    def _animate_indicator(self) -> None:
        colours = (self.GREEN, "#43ad91", "#328d7b", "#43ad91")
        colour = colours[self._pulse_index % len(colours)]
        ttk.Style(self.root).configure("Pulse.TLabel", foreground=colour)
        self._pulse_index += 1
        self.root.after(520, self._animate_indicator)

    def refresh(self) -> None:
        self._log("file_list_refreshed", query=self.query.get(), completed_view=self._show_completed)
        self._all_paths = self.store.completed_files() if self._show_completed else self.store.search(self.query.get())
        self._row_data = []
        self._selected_item = None
        self._selected_file_path = None
        self._loaded_count = 0
        self._loading_page = False
        self.results.yview_moveto(0)
        label = "completed" if self._show_completed else "files"
        self.count_label.configure(text=f"{len(self._all_paths):,} {label}")
        self._draw_rows()
        self._load_next_page()
        self.status.set(f"Showing {len(self._row_data):,} of {len(self._all_paths):,} {label}")
        
    def _load_next_page(self) -> None:
        if self._loading_page or self._loaded_count >= len(self._all_paths):
            return
        self._loading_page = True
        try:
            start = self._loaded_count
            end = min(start + 100, len(self._all_paths))
            for path in self._all_paths[start:end]:
                try:
                    size = path.stat().st_size
                except OSError:
                    size = 0
                state = self.store.file_state(path)
                self._row_data.append({"path": path, "name": path.name,
                    "location": path.relative_to(self.store.root).as_posix(),
                    "size": self._format_size(size), "done": state.get("completed") is True,
                    "difficulty": state.get("difficulty", "—"),
                    "performance": state.get("performance", "—"),
                    "extension": path.suffix.casefold()})
            self._loaded_count = end
            self._draw_rows()
            label = "completed" if self._show_completed else "files"
            self.status.set(f"Showing {self._loaded_count:,} of {len(self._all_paths):,} {label}")
            self._log("file_page_loaded", page=(start // 100) + 1, loaded=self._loaded_count, total=len(self._all_paths))
        finally:
            self._loading_page = False

    def _on_results_scroll(self, first: str, last: str) -> None:
        self.results_scrollbar.set(first, last)
        if float(last) >= 0.999 and not self._loading_page and self._loaded_count < len(self._all_paths):
            self._load_next_page()

    def _score_colour(self, value, kind):
        try:
            score = float(value)
        except (TypeError, ValueError):
            return self.MUTED
        if kind == "difficulty":
            return self.GREEN if score <= 3 else ("#ff626b" if score >= 7 else self.GOLD)
        return self.GREEN if score >= 7 else ("#ff626b" if score < 4 else self.GOLD)

    @staticmethod
    def _fit_cell_text(value, font, max_width):
        text = str(value)
        if font.measure(text) <= max_width:
            return text
        ellipsis = "…"
        while text and font.measure(text + ellipsis) > max_width:
            text = text[:-1]
        return text + ellipsis if text else ellipsis

    def _draw_rows(self, _event=None):
        if not hasattr(self, "_row_data"):
            return
        canvas = self.results
        canvas.delete("all")
        width = max(canvas.winfo_width(), 600)
        count = len(self._row_data)
        font_size = 9
        row_height = 36
        self._row_height = row_height
        regular_font = tkfont.Font(family="Segoe UI", size=font_size)
        name_font = tkfont.Font(family="Segoe UI Semibold", size=font_size)
        score_font = tkfont.Font(family="Segoe UI Semibold", size=font_size)
        check_font = tkfont.Font(family="Segoe UI Semibold", size=font_size + 1)
        ratios = (0.25, 0.43, 0.09, 0.10, 0.13)
        edges = [0]
        for ratio in ratios:
            edges.append(edges[-1] + width * ratio)
        self._row_bounds = []
        for index, item in enumerate(self._row_data):
            y0, y1 = index * row_height, (index + 1) * row_height
            tag = "row_" + str(index)
            bg = "#3b5275" if index == self._selected_item else ("#1b293d" if index % 2 else "#172235")
            outline = "#86aaff" if index == self._selected_item else ""
            canvas.create_rectangle(1, y0 + 1, width - 1, y1 - 1, fill=bg, outline=outline, width=2 if index == self._selected_item else 0, tags=(tag,))
            self._row_bounds.append((y0, y1))
            ext = item["extension"]
            name_colour = "#8fb5ff" if ext in {".doc", ".docx"} else ("#ff7777" if ext == ".pdf" else self.GOLD)
            vals = (item["name"], item["location"], item["size"])
            cols = (name_colour, self.MUTED, self.TEXT)
            fonts = (name_font, regular_font, regular_font)
            for col in range(3):
                cell_width = max(12, edges[col + 1] - edges[col] - 18)
                display_text = self._fit_cell_text(vals[col], fonts[col], cell_width)
                anchor = "e" if col == 2 else "w"
                x = edges[col + 1] - 8 if anchor == "e" else edges[col] + 8
                canvas.create_text(x, y0 + row_height/2, text=display_text, fill=cols[col], anchor=anchor,
                    font=fonts[col], tags=(tag,))
            left, right = edges[3], edges[4]
            if item["done"]:
                canvas.create_text((left+right)/2 - 16, y0+row_height/2, text="✓", fill=self.GREEN,
                    font=check_font, tags=(tag,))
                canvas.create_text((left+right)/2 + 5, y0+row_height/2, text="Done", fill=self.GREEN,
                    font=regular_font, tags=(tag,))
            else:
                canvas.create_text((left+right)/2, y0+row_height/2, text="○  Mark", fill=self.TEXT,
                    font=regular_font, tags=(tag,))
            left, right = edges[4], edges[5]
            center = (left + right) / 2
            canvas.create_text(center-24, y0+row_height/2, text=str(item["difficulty"]),
                fill=self._score_colour(item["difficulty"], "difficulty"), font=score_font, tags=(tag,))
            canvas.create_text(center, y0+row_height/2, text="/", fill=self.MUTED, font=("Segoe UI", 9), tags=(tag,))
            canvas.create_text(center+24, y0+row_height/2, text=str(item["performance"]),
                fill=self._score_colour(item["performance"], "performance"), font=score_font, tags=(tag,))
        canvas.configure(scrollregion=(0, 0, width, max(len(self._row_data)*row_height, canvas.winfo_height())))

    def _table_hover(self, event):
        row = int(self.results.canvasy(event.y) // self._row_height)
        if row == self._hover_row:
            return
        self._clear_table_hover()
        if 0 <= row < len(self._row_data) and row != self._selected_item:
            self._hover_row = row
            y0, y1 = self._row_bounds[row]
            self.results.create_rectangle(1, y0 + 1, self.results.winfo_width() - 1, y1 - 1,
                fill="#263750", outline="", tags=("hover_overlay",))
            self.results.tag_lower("hover_overlay")

    def _clear_table_hover(self, _event=None):
        self.results.delete("hover_overlay")
        self._hover_row = None

    def _table_click(self, event):
        row = int(self.results.canvasy(event.y) // self._row_height)
        if not 0 <= row < len(self._row_data):
            return
        self._selected_item = row
        self._selected_file_path = self._row_data[row]["path"]
        selected = self._selected_file_path
        self._log("file_selected", file=str(selected.relative_to(self.store.root)), name=selected.name)
        self._draw_rows()
        x = self.results.canvasx(event.x)
        width = max(self.results.winfo_width(), 600)
        if width * 0.77 <= x < width * 0.87:
            path = self._row_data[row]["path"]
            state = self.store.file_state(path)
            completed_now = state.get("completed") is not True
            self.store.set_file_state(path, completed=completed_now)
            self._log("completion_changed", file=str(path.relative_to(self.store.root)), completed=completed_now)
            self.refresh()
        elif x >= width * 0.87:
            self.edit_ratings(self._row_data[row]["path"])

    def _table_double_click(self, event):
        row = int(self.results.canvasy(event.y) // self._row_height)
        if 0 <= row < len(self._row_data):
            self._selected_item = row
            self._selected_file_path = self._row_data[row]["path"]
            self._draw_rows()
            self.open_selected()

    def _smooth_mousewheel(self, event):
        direction = -1 if event.delta > 0 else 1
        self._smooth_scroll(direction)
        return "break"

    def _smooth_scroll(self, direction):
        if self._scroll_after_id:
            self.root.after_cancel(self._scroll_after_id)
        remaining = {"steps": 5}
        def step():
            if remaining["steps"] <= 0:
                self._scroll_after_id = None
                return
            self.results.yview_scroll(direction, "units")
            remaining["steps"] -= 1
            self._scroll_after_id = self.root.after(12, step)
        step()

    def show_logs(self) -> None:
        self._log("logs_viewed")
        entries = self.store.read_logs()
        dialog = tk.Toplevel(self.root)
        dialog.title("Application logs")
        dialog.geometry("1040x720")
        dialog.minsize(700, 460)
        dialog.configure(background=self.BG)
        dialog.transient(self.root)
        shell = ttk.Frame(dialog, style="App.TFrame", padding=20)
        shell.pack(fill="both", expand=True)
        header = ttk.Frame(shell, style="App.TFrame")
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, text="APPLICATION LOGS", style="DialogHeader.TLabel").pack(side="left")
        ttk.Label(header, text=f"{len(entries):,} events", style="Subtitle.TLabel").pack(side="right")
        panel = ttk.Frame(shell, style="Panel.TFrame", padding=10)
        panel.pack(fill="both", expand=True)
        output = tk.Text(panel, wrap="word", background="#172235", foreground=self.TEXT,
                         insertbackground=self.TEXT, selectbackground="#334b75", relief="flat",
                         borderwidth=0, padx=14, pady=12, font=("Cascadia Code", 9))
        scroll = ttk.Scrollbar(panel, orient="vertical", command=output.yview)
        output.configure(yscrollcommand=scroll.set)
        output.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        if not entries:
            output.insert("end", "No application actions have been logged yet.")
        for entry in entries:
            timestamp = str(entry.get("timestamp", "unknown time"))
            action = str(entry.get("action", "unknown action"))
            details = entry.get("details", {})
            try:
                local_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
            except ValueError:
                local_time = timestamp
            output.insert("end", f"{local_time}  |  {action}\n")
            if isinstance(details, dict):
                for key, value in details.items():
                    output.insert("end", f"    {key}: {json.dumps(value, ensure_ascii=False, default=str)}\n")
            output.insert("end", "\n")
        output.configure(state="disabled")
        output.see("1.0")
    def toggle_completed_view(self) -> None:
        self._show_completed = not self._show_completed
        self._log("completed_view_toggled", enabled=self._show_completed)
        self.completed_button.set_text("Back to search" if self._show_completed else "Completed")
        self.refresh()

    def edit_ratings(self, path: Path) -> None:
        self._log("ratings_dialog_opened", file=str(path.relative_to(self.store.root)), name=path.name)
        state = self.store.file_state(path)
        dialog = tk.Toplevel(self.root)
        dialog.title("File ratings")
        dialog.configure(background=self.BG)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.geometry("540x590")
        frame = ttk.Frame(dialog, style="Panel.TFrame", padding=30)
        frame.pack(fill="both", expand=True, padx=16, pady=16)
        ttk.Label(frame, text="Rate this file", style="DialogHeader.TLabel").pack(anchor="w")
        ttk.Label(frame, text=path.name, style="Muted.TLabel").pack(anchor="w", pady=(4, 20))
        difficulty = tk.DoubleVar(value=float(state.get("difficulty", 5)))
        performance = tk.DoubleVar(value=float(state.get("performance", 5)))
        ttk.Label(frame, text="DIFFICULTY", style="Section.TLabel").pack(anchor="w")
        ttk.Label(frame, text="1 = easy     ·     10 = hard", style="Muted.TLabel").pack(anchor="w", pady=(3, 4))
        difficulty_row = ttk.Frame(frame, style="Panel.TFrame")
        difficulty_row.pack(fill="x")
        difficulty_value = tk.StringVar(value=str(round(difficulty.get())))
        ttk.Scale(difficulty_row, from_=1, to=10, variable=difficulty, orient="horizontal",
                  command=lambda value: difficulty_value.set(str(round(float(value))))).pack(
                      side="left", fill="x", expand=True)
        ttk.Label(difficulty_row, textvariable=difficulty_value, style="Section.TLabel",
                  width=3, anchor="e").pack(side="right", padx=(10, 0))
        ttk.Label(frame, text="PERFORMANCE", style="Section.TLabel").pack(anchor="w", pady=(18, 0))
        ttk.Label(frame, text="1 = poor     ·     10 = excellent", style="Muted.TLabel").pack(anchor="w", pady=(3, 4))
        performance_row = ttk.Frame(frame, style="Panel.TFrame")
        performance_row.pack(fill="x")
        performance_value = tk.StringVar(value=str(round(performance.get())))
        ttk.Scale(performance_row, from_=1, to=10, variable=performance, orient="horizontal",
                  command=lambda value: performance_value.set(str(round(float(value))))).pack(
                      side="left", fill="x", expand=True)
        ttk.Label(performance_row, textvariable=performance_value, style="Section.TLabel",
                  width=3, anchor="e").pack(side="right", padx=(10, 0))

        def save_ratings() -> None:
            difficulty_score = round(difficulty.get())
            performance_score = round(performance.get())
            self.store.set_file_state(path, difficulty=difficulty_score, performance=performance_score)
            self._log("ratings_saved", file=str(path.relative_to(self.store.root)), difficulty=difficulty_score, performance=performance_score)
            dialog.destroy()
            self.refresh()

        def reset_ratings() -> None:
            self.store.clear_file_ratings(path)
            self._log("ratings_reset", file=str(path.relative_to(self.store.root)), name=path.name)
            dialog.destroy()
            self.refresh()

        buttons = ttk.Frame(frame, style="Panel.TFrame")
        buttons.pack(fill="x", pady=(22, 0))
        RoundedButton(buttons, "Reset", reset_ratings).pack(side="left")
        RoundedButton(buttons, "Cancel", dialog.destroy).pack(side="right")
        RoundedButton(buttons, "Save ratings", save_ratings, primary=True).pack(side="right", padx=(0, 10))

        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_height()) // 2
        dialog.geometry(f"+{x}+{y}")

    def selected_path(self) -> Path | None:
        path = getattr(self, "_selected_file_path", None)
        return path if path is not None and path.is_file() else None

    def _log(self, action: str, **details) -> None:
        try:
            self.store.log_action(action, **details)
        except OSError:
            pass

    def _record_open(self, path: Path) -> None:
        try:
            self.store.record_opened(path)
            self._log("file_opened", file=str(path.relative_to(self.store.root)), name=path.name,
                      extension=path.suffix.lower(), size_bytes=path.stat().st_size)
        except (OSError, ValueError):
            pass

    def show_recents(self) -> None:
        self._log("recents_viewed")
        recent = self.store.recent_files()
        dialog = tk.Toplevel(self.root)
        dialog.title("Recently opened")
        dialog.geometry("760x680")
        dialog.minsize(560, 420)
        dialog.configure(background=self.BG)
        dialog.transient(self.root)
        shell = ttk.Frame(dialog, style="App.TFrame", padding=22)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="RECENTS", style="DialogHeader.TLabel").pack(anchor="w", pady=(0, 8))
        RoundedButton(shell, "Logs", self.show_logs).pack(anchor="e", pady=(0, 12))
        if not recent:
            ttk.Label(shell, text="Files opened through this app will appear here.", style="Subtitle.TLabel").pack(anchor="w")
            return
        area = ttk.Frame(shell, style="Panel.TFrame", padding=10)
        area.pack(fill="both", expand=True)
        canvas = tk.Canvas(area, bg=self.PANEL, highlightthickness=0, bd=0)
        scroll = ttk.Scrollbar(area, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        tiles = tk.Frame(canvas, bg=self.PANEL)
        window_id = canvas.create_window((0, 0), window=tiles, anchor="nw")
        tiles.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window_id, width=e.width))
        for path, opened_at in recent:
            tile = tk.Frame(tiles, bg="#172235", padx=14, pady=10, highlightthickness=1, highlightbackground=self.BORDER)
            tile.pack(fill="x", pady=5)
            try:
                stamp = datetime.fromisoformat(opened_at.replace("Z", "+00:00")).astimezone().strftime("%d %b %Y  ·  %H:%M:%S")
            except (ValueError, TypeError):
                stamp = opened_at
            tk.Label(tile, text=stamp, bg="#172235", fg=self.MUTED, font=("Segoe UI", 9)).pack(anchor="w")
            name_label = tk.Label(tile, text=path.name, bg="#172235", fg=self.GOLD, font=("Segoe UI Semibold", 11), cursor="hand2", anchor="w")
            name_label.pack(fill="x", pady=(3, 0))
            location_label = tk.Label(tile, text=path.relative_to(self.store.root).as_posix(), bg="#172235", fg=self.MUTED, font=("Segoe UI", 9), anchor="w")
            location_label.pack(fill="x")
            def select_recent(_event=None, target=path, selected_tile=tile):
                previous = getattr(self, "_selected_recent_tile", None)
                if previous is not None:
                    previous.configure(highlightbackground=self.BORDER, bg="#172235")
                self._selected_recent_tile = selected_tile
                self._selected_file_path = target
                self._log("recent_file_selected", file=str(target.relative_to(self.store.root)), name=target.name)
                selected_tile.configure(highlightbackground=self.ACCENT, bg="#354b6b")
                name_label.configure(bg="#354b6b")
                location_label.configure(bg="#354b6b")
            def open_recent(_event=None, target=path):
                self._selected_file_path = target
                try:
                    open_with_system(target)
                    self._record_open(target)
                    dialog.destroy()
                except Exception as error:
                    messagebox.showerror("Could not open file", str(error), parent=dialog)
            for widget in (tile, name_label, location_label):
                widget.bind("<Button-1>", select_recent)
                widget.bind("<Double-Button-1>", open_recent)
        canvas.bind("<MouseWheel>", lambda e: (canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"), "break"))
        canvas.bind("<Button-4>", lambda _e: canvas.yview_scroll(-1, "units"))
        canvas.bind("<Button-5>", lambda _e: canvas.yview_scroll(1, "units"))
    def open_as_pdf(self) -> None:
        """Convert supported documents to PDF with Word, then open the PDF."""
        self._log("open_as_pdf_button_clicked")
        path = self.selected_path()
        if path is None:
            messagebox.showinfo("Open as PDF", "Select a file first.", parent=self.root)
            return
        if path.suffix.casefold() == ".pdf":
            if not is_pdf_file(path):
                backup = find_valid_pdf_backup(self.store, path)
                if backup is None:
                    messagebox.showerror(
                        "This file is not a valid PDF",
                        "The selected file has a .pdf extension, but its contents are not PDF data. "
                        "No valid PDF backup was found. The file has not been changed.",
                        parent=self.root,
                    )
                    self._log(
                        "invalid_pdf_detected",
                        file=str(path.relative_to(self.store.root)),
                        backup_found=False,
                    )
                    return
                restore = messagebox.askyesno(
                    "Restore previous PDF",
                    f"{path.name} is not currently a valid PDF.\n\n"
                    f"A valid previous version was found in backups:\n{backup.name}\n\n"
                    "Restore that PDF and open it?",
                    parent=self.root,
                )
                if not restore:
                    return
                try:
                    self.store.replace_bytes(path, backup.read_bytes())
                    self._log(
                        "pdf_backup_restored",
                        file=str(path.relative_to(self.store.root)),
                        restored_from=str(backup.relative_to(self.store.root)),
                    )
                except Exception as error:
                    messagebox.showerror("Could not restore PDF", str(error), parent=self.root)
                    return
            try:
                open_pdf_file(path)
                self._record_open(path)
            except Exception as error:
                messagebox.showerror("Could not open PDF", str(error), parent=self.root)
            return
        supported = {".doc", ".docx", ".docm", ".dot", ".dotx", ".rtf", ".txt"}
        if path.suffix.casefold() not in supported:
            messagebox.showerror(
                "Cannot convert this file",
                "Open as PDF supports Word documents, RTF and TXT files. Select a PDF to open it directly.",
                parent=self.root,
            )
            return
        if sys.platform != "win32":
            messagebox.showerror("Microsoft Word required", "PDF conversion requires Microsoft Word on Windows.", parent=self.root)
            return
        word = find_word_executable()
        if word is None:
            messagebox.showerror("Microsoft Word not found", "Install desktop Microsoft Word to convert documents to PDF.", parent=self.root)
            return

        output = path.with_suffix(".pdf")
        if output.exists() and not messagebox.askyesno(
            "PDF already exists",
            f"{output.name} already exists. Replace it?",
            parent=self.root,
        ):
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("Converting to PDF")
        dialog.configure(background=self.PANEL)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.geometry("430x170")
        dialog.grab_set()
        frame = ttk.Frame(dialog, style="Panel.TFrame", padding=24)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="CONVERTING TO PDF", style="DialogHeader.TLabel").pack(anchor="w")
        ttk.Label(frame, text=path.name, style="Muted.TLabel").pack(anchor="w", pady=(6, 14))
        progress = ttk.Progressbar(frame, mode="indeterminate", length=370)
        progress.pack(fill="x")
        progress.start(12)
        status = tk.StringVar(value="Opening Microsoft Word…")
        ttk.Label(frame, textvariable=status, style="Muted.TLabel").pack(anchor="w", pady=(9, 0))

        results: queue.Queue[tuple[bool, str]] = queue.Queue()

        def convert() -> None:
            word_app = None
            document = None
            initialized = False
            temporary_pdf = None
            try:
                import pythoncom
                import win32com.client
                # Create the temporary PDF in the destination directory so the
                # final atomic replacement stays on the same filesystem.
                with tempfile.NamedTemporaryFile(
                    prefix=f".{output.stem}.", suffix=".tmp.pdf",
                    dir=str(output.parent), delete=False
                ) as temporary:
                    temporary_pdf = Path(temporary.name)
                temporary_pdf.unlink()
                pythoncom.CoInitialize()
                initialized = True
                word_app = win32com.client.DispatchEx("Word.Application")
                word_app.Visible = False
                word_app.DisplayAlerts = 0
                document = word_app.Documents.Open(
                    str(path), ReadOnly=True, AddToRecentFiles=False, Visible=False
                )
                # 17 is Word's wdExportFormatPDF constant.
                document.ExportAsFixedFormat(str(temporary_pdf), 17)
                document.Close(False)
                document = None
                word_app.Quit()
                word_app = None
                if not temporary_pdf.is_file() or temporary_pdf.stat().st_size == 0:
                    raise RuntimeError("Word did not create an output file.")
                if not is_pdf_file(temporary_pdf):
                    raise RuntimeError(
                        "Microsoft Word created a file, but it is not a PDF. "
                        "The existing PDF was left unchanged."
                    )
                results.put((True, str(temporary_pdf)))
                temporary_pdf = None
            except Exception as error:
                results.put((False, str(error)))
            finally:
                if temporary_pdf is not None:
                    temporary_pdf.unlink(missing_ok=True)
                try:
                    if document is not None:
                        document.Close(False)
                except Exception:
                    pass
                try:
                    if word_app is not None:
                        word_app.Quit()
                except Exception:
                    pass
                if initialized:
                    try:
                        pythoncom.CoUninitialize()
                    except Exception:
                        pass

        def check_result() -> None:
            try:
                success, value = results.get_nowait()
            except queue.Empty:
                if dialog.winfo_exists():
                    dialog.after(100, check_result)
                return
            progress.stop()
            dialog.grab_release()
            dialog.destroy()
            if not success:
                messagebox.showerror("PDF conversion failed", value, parent=self.root)
                self._log("pdf_conversion_failed", file=str(path.relative_to(self.store.root)), error=value)
                return
            temporary_pdf = Path(value)
            pdf_path = path.with_suffix(".pdf")
            try:
                pdf_data = temporary_pdf.read_bytes()
                if b"%PDF-" not in pdf_data[:1024]:
                    raise RuntimeError(
                        "The converted file is not a valid PDF. "
                        "The existing PDF was left unchanged."
                    )
                backup = self.store.replace_bytes(pdf_path, pdf_data)
                temporary_pdf.unlink(missing_ok=True)
                self._log(
                    "file_converted_to_pdf",
                    source=str(path.relative_to(self.store.root)),
                    output=str(pdf_path.relative_to(self.store.root)),
                    backup=str(backup.relative_to(self.store.root)) if backup else None,
                    atomic_replace=True,
                )
                open_pdf_file(pdf_path)
                self._record_open(pdf_path)
            except Exception as error:
                temporary_pdf.unlink(missing_ok=True)
                messagebox.showerror("Could not save or open PDF", str(error), parent=self.root)

        threading.Thread(target=convert, name="WordPdfConversion", daemon=True).start()
        dialog.after(100, check_result)

    def open_selected(self) -> None:
        self._log("open_file_button_clicked")
        path = self.selected_path()
        if path is None:
            messagebox.showinfo("Open file", "Select a file first.", parent=self.root)
            return
        try:
            open_with_system(path)
            self._record_open(path)
        except Exception as error:
            messagebox.showerror("Could not open file", str(error), parent=self.root)

    def open_with_word(self) -> None:
        self._log("open_with_word_button_clicked")
        path = self.selected_path()
        if path is None:
            messagebox.showinfo("Open with Word", "Select a file first.", parent=self.root)
            return
        if sys.platform != "win32":
            messagebox.showerror("Microsoft Word", "This button requires Microsoft Word on Windows.", parent=self.root)
            return
        word = find_word_executable()
        if word is None:
            messagebox.showerror("Microsoft Word not found", "Could not locate WINWORD.EXE. Word may be installed in a custom location.", parent=self.root)
            return
        try:
            subprocess.Popen([str(word), str(path)], close_fds=True)
            self._record_open(path)
        except OSError as error:
            messagebox.showerror("Could not open with Word", str(error), parent=self.root)

    def open_with_onenote(self) -> None:
        self._log("open_with_onenote_button_clicked")
        path = self.selected_path()
        if path is None:
            messagebox.showinfo("Open with OneNote", "Select a file first.", parent=self.root)
            return
        if sys.platform != "win32":
            messagebox.showerror("Microsoft OneNote", "This button requires OneNote on Windows.", parent=self.root)
            return
        if path.suffix.casefold() != ".pdf":
            messagebox.showinfo(
                "Open with OneNote",
                "This action currently supports PDF files only. Select a PDF and try again.",
                parent=self.root,
            )
            return
        onenote = find_onenote_executable()
        if onenote is None:
            messagebox.showerror(
                "Microsoft OneNote not found",
                "Could not locate the desktop ONENOTE.EXE. The Microsoft Store/new OneNote app may not support this command.",
                parent=self.root,
            )
            return
        try:
            # /insertdoc imports the PDF as a printout on the current OneNote page.
            # This command-line switch is documented for OneNote 2016 / desktop.
            subprocess.Popen([str(onenote), "/insertdoc", str(path)], close_fds=True)
            self._record_open(path)
            self._log("file_inserted_into_onenote", file=str(path.relative_to(self.store.root)), name=path.name, method="insertdoc")
        except OSError as error:
            messagebox.showerror("Could not insert into OneNote", str(error), parent=self.root)

    def open_data_folder(self) -> None:
        self._log("data_folder_open_requested", folder=str(self.store.root))
        try:
            open_with_system(self.store.root)
        except Exception as error:
            messagebox.showerror("Could not open folder", str(error), parent=self.root)

    def edit_selected(self) -> None:
        self._log("edit_text_button_clicked")
        path = self.selected_path()
        if path is None:
            messagebox.showinfo("Edit text file", "Select a file first.", parent=self.root)
            return
        if path.suffix.casefold() not in TEXT_EXTENSIONS:
            messagebox.showinfo(
                "Edit text file",
                "The built-in editor supports common text files only. Use Open for other file types.",
                parent=self.root,
            )
            return
        try:
            original = self.store.read_bytes(path, max_bytes=EDITOR_LIMIT_BYTES)
            content = original.decode("utf-8")
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror("Could not edit file", str(error), parent=self.root)
            return

        original_hash = self.store.sha256(original)
        editor = tk.Toplevel(self.root)
        editor.title(f"Edit - {path.name}")
        editor.geometry("1120x760")
        editor.configure(background=self.BG)
        editor.transient(self.root)
        self._record_open(path)

        frame = ttk.Frame(editor, style="Panel.TFrame", padding=20)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=str(path.relative_to(self.store.root)), style="Muted.TLabel").pack(anchor="w", pady=(0, 10))
        text = tk.Text(frame, wrap="none", undo=True, background="#172235", foreground=self.TEXT,
                       insertbackground=self.TEXT, selectbackground="#334b75",
                       selectforeground="#ffffff", relief="flat", borderwidth=0,
                       padx=16, pady=16, font=("Cascadia Code", 11),
                       highlightthickness=1, highlightbackground=self.BORDER,
                       highlightcolor=self.ACCENT)
        vertical = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        horizontal = ttk.Scrollbar(frame, orient="horizontal", command=text.xview)
        text.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        text.grid(row=1, column=0, sticky="nsew")
        vertical.grid(row=1, column=1, sticky="ns")
        horizontal.grid(row=2, column=0, sticky="ew")
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)
        text.insert("1.0", content)

        def save() -> None:
            new_content = text.get("1.0", "end-1c")
            try:
                backup = self.store.replace_text(
                    path, new_content, expected_sha256=original_hash
                )
            except FileChangedError as error:
                messagebox.showwarning("File changed", str(error), parent=editor)
                return
            except (OSError, ValueError) as error:
                messagebox.showerror("Save failed", str(error), parent=editor)
                return

            self._log("text_file_saved", file=str(path.relative_to(self.store.root)), backup=str(backup) if backup else None, bytes_written=len(new_content.encode("utf-8")))
            if backup is None:
                messagebox.showinfo("Saved", "No changes to save.", parent=editor)
            else:
                messagebox.showinfo(
                    "Saved",
                    f"Saved atomically. Previous version backed up to:\n{backup}",
                    parent=editor,
                )
            editor.destroy()
            self.refresh()

        buttons = ttk.Frame(frame, style="Panel.TFrame")
        buttons.grid(row=3, column=0, columnspan=2, sticky="e", pady=(8, 0))
        RoundedButton(buttons, "Save changes", save, primary=True).pack(side="right")
        RoundedButton(buttons, "Cancel", editor.destroy).pack(side="right", padx=(0, 9))


def enable_windows_dpi_awareness() -> int | None:
    """Opt into native Windows DPI rendering before Tk creates any windows."""
    if sys.platform != "win32":
        return None
    try:
        # PER_MONITOR_AWARE_V2 prevents Windows from bitmap-scaling the whole UI.
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                pass
    try:
        return int(ctypes.windll.user32.GetDpiForSystem())
    except (AttributeError, OSError):
        return None


def main() -> None:
    system_dpi = enable_windows_dpi_awareness()
    root = tk.Tk()
    icon_path = bundled_resource("FileBrowse.ico")
    if sys.platform == "win32" and icon_path.is_file():
        try:
            root.iconbitmap(default=str(icon_path))
        except tk.TclError:
            pass
    if system_dpi:
        # Tk uses points for fonts/padding; match its scaling to the native display DPI.
        root.tk.call("tk", "scaling", system_dpi / 72.0)
    FileBrowserApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
