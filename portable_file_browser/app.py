"""Portable file browser; runtime dependencies are Python's standard library."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tkinter as tk
try:
    import winreg
except ImportError:  # Non-Windows development environments
    winreg = None
from pathlib import Path
from tkinter import messagebox, ttk

from file_store import FileChangedError, FileStore, TEXT_EXTENSIONS

EDITOR_LIMIT_BYTES = 8 * 1024 * 1024


def application_directory() -> Path:
    """Use the EXE's parent when frozen, not PyInstaller's temporary directory."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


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


def open_with_system(path: Path) -> None:
    """Open a file or folder using the operating system's default handler."""
    path = path.resolve(strict=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)], close_fds=True)
    else:
        subprocess.Popen(["xdg-open", str(path)], close_fds=True)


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
                        foreground=self.TEXT, rowheight=50, borderwidth=0,
                        font=("Segoe UI", 10))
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
        ttk.Label(heading, text="Your files, in order.", style="Header.TLabel").pack(anchor="w")
        ttk.Label(heading, text="Search, organise and track your work from one place.",
                  style="Subtitle.TLabel").pack(anchor="w", pady=(3, 0))
        ttk.Label(header, text="●  LOCAL LIBRARY", style="Pulse.TLabel").pack(side="right", anchor="center")

        search_panel = ttk.Frame(outer, style="Panel.TFrame", padding=22)
        search_panel.pack(fill="x", pady=(0, 22))
        ttk.Label(search_panel, text="SEARCH YOUR LIBRARY", style="Section.TLabel").pack(anchor="w", pady=(0, 14))
        search_row = ttk.Frame(search_panel, style="Panel.TFrame")
        search_row.pack(fill="x")
        self.query = tk.StringVar()
        self.search_entry = ttk.Entry(search_row, textvariable=self.query)
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.search_entry.bind("<Return>", lambda _event: self.refresh())
        ttk.Button(search_row, text="Search", style="Primary.TButton",
                   command=self.refresh).pack(side="left", padx=(9, 0))
        ttk.Button(search_row, text="Refresh", style="Quiet.TButton",
                   command=self.refresh).pack(side="left", padx=(7, 0))
        self.completed_button = ttk.Button(search_row, text="Completed",
                                           command=self.toggle_completed_view)
        self.completed_button.pack(side="left", padx=(7, 0))

        list_header = ttk.Frame(outer, style="App.TFrame")
        list_header.pack(fill="x", pady=(5, 13))
        ttk.Label(list_header, text="FILE LIBRARY", style="Subtitle.TLabel").pack(side="left")
        self.count_label = ttk.Label(list_header, text="0 files", style="Subtitle.TLabel")
        self.count_label.pack(side="right")

        list_panel = ttk.Frame(outer, style="Panel.TFrame", padding=1)
        list_panel.pack(fill="both", expand=True)
        columns = ("name", "path", "size", "completed", "ratings")
        self.results = ttk.Treeview(list_panel, columns=columns, show="headings",
                                    selectmode="browse")
        self.results.heading("name", text="FILE")
        self.results.heading("path", text="LOCATION")
        self.results.heading("size", text="SIZE", anchor="e")
        self.results.heading("completed", text="DONE", anchor="center")
        self.results.heading("ratings", text="DIFFICULTY  /  PERFORMANCE", anchor="center")
        self.results.column("name", width=300, minwidth=210, anchor="w")
        self.results.column("path", width=500, minwidth=250, anchor="w")
        self.results.column("size", width=110, minwidth=85, anchor="e")
        self.results.column("completed", width=105, minwidth=85, anchor="center")
        self.results.column("ratings", width=260, minwidth=210, anchor="center")
        self.results.tag_configure("odd", background="#1b293d")
        self.results.tag_configure("even", background="#172235")
        self.results.tag_configure("word", foreground="#a9c2ff")
        self.results.tag_configure("pdf", foreground="#ff9d9d")
        self.results.tag_configure("completed", foreground=self.GREEN)
        scrollbar = ttk.Scrollbar(list_panel, orient="vertical", command=self.results.yview)
        self.results.configure(yscrollcommand=scrollbar.set)
        self.results.pack(side="left", fill="both", expand=True, padx=(12, 0), pady=12)
        scrollbar.pack(side="right", fill="y", padx=(0, 8), pady=12)
        self.results.bind("<Button-1>", self.on_results_click)
        self.results.bind("<Double-1>", lambda _event: self.open_selected())

        actions_panel = ttk.Frame(outer, style="App.TFrame")
        actions_panel.pack(fill="x", pady=(22, 0))
        ttk.Button(actions_panel, text="Open file", style="Primary.TButton",
                   command=self.open_selected).pack(side="left")
        ttk.Button(actions_panel, text="Open with Word", style="Quiet.TButton",
                   command=self.open_with_word).pack(side="left", padx=(7, 0))
        ttk.Button(actions_panel, text="Open with Journal", style="Quiet.TButton",
                   command=self.open_with_journal).pack(side="left", padx=(7, 0))
        ttk.Button(actions_panel, text="Edit text", style="Quiet.TButton",
                   command=self.edit_selected).pack(side="left", padx=(7, 0))
        ttk.Button(actions_panel, text="Open folder", style="Quiet.TButton",
                   command=self.open_data_folder).pack(side="right")

        footer = ttk.Frame(outer, style="App.TFrame")
        footer.pack(fill="x", pady=(20, 0))
        self.status = tk.StringVar(value="Ready")
        ttk.Label(footer, textvariable=self.status, style="Status.TLabel").pack(side="left")
        ttk.Label(footer, text="Double-click a file to open it",
                  style="Status.TLabel").pack(side="right")

        self.refresh()
        self.search_entry.focus_set()
        self._animate_indicator()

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
        self._refresh_generation += 1
        generation = self._refresh_generation
        for item in self.results.get_children():
            self.results.delete(item)
        self._visible_paths.clear()
        files = self.store.completed_files() if self._show_completed else self.store.search(self.query.get())
        self.count_label.configure(text=f"{len(files):,} {'completed' if self._show_completed else 'files'}")
        for index, path in enumerate(files):
            relative = path.relative_to(self.store.root)
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            item_id = str(index)
            self._visible_paths[item_id] = path
            extension = path.suffix.casefold()
            state = self.store.file_state(path)
            done = "✓  Done" if state.get("completed") is True else "○  Mark"
            difficulty = state.get("difficulty", "—")
            performance = state.get("performance", "—")
            ratings = f"{difficulty}     /     {performance}"
            tags = ["odd" if index % 2 else "even"]
            if extension in {".doc", ".docx"}:
                tags.append("word")
            elif extension == ".pdf":
                tags.append("pdf")
            if state.get("completed") is True:
                tags.append("completed")
            values = (path.name, relative.as_posix(), self._format_size(size), done, ratings)

            def add_row(i=item_id, v=values, t=tuple(tags), g=generation, delay=index) -> None:
                if g != self._refresh_generation:
                    return
                self.results.insert("", "end", iid=i, values=v, tags=t)

            # A short stagger gives the list a gentle entrance without delaying large folders.
            if index < 18:
                self.root.after(index * 12, add_row)
            elif index == 18:
                self.root.after(18 * 12, add_row)
            else:
                self.root.after(18 * 12, add_row)
        view = "completed" if self._show_completed else "searchable"
        self.status.set(
            f"{len(files):,} {view} file(s)  ·  Click Done to toggle completion, or ratings to edit."
        )

    def toggle_completed_view(self) -> None:
        self._show_completed = not self._show_completed
        self.completed_button.configure(
            text="Back to search" if self._show_completed else "Completed"
        )
        self.refresh()

    def on_results_click(self, event: tk.Event) -> None:
        item = self.results.identify_row(event.y)
        column = self.results.identify_column(event.x)
        if not item:
            return
        path = self._visible_paths.get(item)
        if path is None:
            return
        if column == "#4":
            state = self.store.file_state(path)
            self.store.set_file_state(path, completed=state.get("completed") is not True)
            self.refresh()
        elif column == "#5":
            self.edit_ratings(path)

    def edit_ratings(self, path: Path) -> None:
        state = self.store.file_state(path)
        dialog = tk.Toplevel(self.root)
        dialog.title("File ratings")
        dialog.configure(background=self.BG)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.geometry("520x420")
        frame = ttk.Frame(dialog, style="Panel.TFrame", padding=30)
        frame.pack(fill="both", expand=True, padx=16, pady=16)
        ttk.Label(frame, text="Rate this file", style="DialogHeader.TLabel").pack(anchor="w")
        ttk.Label(frame, text=path.name, style="Muted.TLabel").pack(anchor="w", pady=(4, 20))
        difficulty = tk.IntVar(value=int(state.get("difficulty", 5)))
        performance = tk.IntVar(value=int(state.get("performance", 5)))
        ttk.Label(frame, text="DIFFICULTY", style="Section.TLabel").pack(anchor="w")
        ttk.Label(frame, text="1 = easy     ·     10 = hard", style="Muted.TLabel").pack(anchor="w", pady=(3, 4))
        difficulty_row = ttk.Frame(frame, style="Panel.TFrame")
        difficulty_row.pack(fill="x")
        ttk.Scale(difficulty_row, from_=1, to=10, variable=difficulty,
                  orient="horizontal").pack(side="left", fill="x", expand=True)
        ttk.Label(difficulty_row, textvariable=difficulty, style="Section.TLabel",
                  width=3, anchor="e").pack(side="right", padx=(10, 0))
        ttk.Label(frame, text="PERFORMANCE", style="Section.TLabel").pack(anchor="w", pady=(18, 0))
        ttk.Label(frame, text="1 = poor     ·     10 = excellent", style="Muted.TLabel").pack(anchor="w", pady=(3, 4))
        performance_row = ttk.Frame(frame, style="Panel.TFrame")
        performance_row.pack(fill="x")
        ttk.Scale(performance_row, from_=1, to=10, variable=performance,
                  orient="horizontal").pack(side="left", fill="x", expand=True)
        ttk.Label(performance_row, textvariable=performance, style="Section.TLabel",
                  width=3, anchor="e").pack(side="right", padx=(10, 0))

        def save_ratings() -> None:
            self.store.set_file_state(path, difficulty=difficulty.get(), performance=performance.get())
            dialog.destroy()
            self.refresh()

        buttons = ttk.Frame(frame, style="Panel.TFrame")
        buttons.pack(fill="x", pady=(22, 0))
        ttk.Button(buttons, text="Cancel", style="Quiet.TButton",
                   command=dialog.destroy).pack(side="right")
        ttk.Button(buttons, text="Save ratings", style="Primary.TButton",
                   command=save_ratings).pack(side="right", padx=(0, 8))

        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_height()) // 2
        dialog.geometry(f"+{x}+{y}")

    def selected_path(self) -> Path | None:
        selection = self.results.selection()
        return self._visible_paths.get(selection[0]) if selection else None

    def open_selected(self) -> None:
        path = self.selected_path()
        if path is None:
            messagebox.showinfo("Open file", "Select a file first.", parent=self.root)
            return
        try:
            open_with_system(path)
        except Exception as error:
            messagebox.showerror("Could not open file", str(error), parent=self.root)

    def open_with_word(self) -> None:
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
        except OSError as error:
            messagebox.showerror("Could not open with Word", str(error), parent=self.root)

    def open_with_journal(self) -> None:
        path = self.selected_path()
        if path is None:
            messagebox.showinfo("Microsoft Journal", "Select a file first.", parent=self.root)
            return
        if sys.platform != "win32":
            messagebox.showerror("Microsoft Journal", "Microsoft Journal is available as a Windows app.", parent=self.root)
            return
        # Journal is a Store app; its packaged activation is not a conventional EXE.
        try:
            subprocess.Popen(
                ["explorer.exe", r"shell:AppsFolder\\Microsoft.MicrosoftJournal_8wekyb3d8bbwe!App"],
                close_fds=True,
            )
            messagebox.showinfo(
                "Microsoft Journal",
                "Journal has been launched. Import the selected file from Journal (PDF import is supported).",
                parent=self.root,
            )
        except OSError as error:
            messagebox.showerror("Could not launch Journal", str(error), parent=self.root)

    def open_data_folder(self) -> None:
        try:
            open_with_system(self.store.root)
        except Exception as error:
            messagebox.showerror("Could not open folder", str(error), parent=self.root)

    def edit_selected(self) -> None:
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

        buttons = ttk.Frame(frame)
        buttons.grid(row=3, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(buttons, text="Save changes", style="Primary.TButton", command=save).pack(side="right")
        ttk.Button(buttons, text="Cancel", style="Quiet.TButton", command=editor.destroy).pack(side="right", padx=(0, 7))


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
    if system_dpi:
        # Tk uses points for fonts/padding; match its scaling to the native display DPI.
        root.tk.call("tk", "scaling", system_dpi / 72.0)
    FileBrowserApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
