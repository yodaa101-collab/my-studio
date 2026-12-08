"""Local My Studio character references, history and prompt helpers."""
from contextlib import closing
from pathlib import Path
import sqlite3
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from studio_paths import DATA_DIR

DB = DATA_DIR / "studio-library.local.sqlite3"


class StudioLibrary:
    def __init__(self, path=DB):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS characters (name TEXT PRIMARY KEY, path TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS history (
                    output TEXT PRIMARY KEY, source TEXT, engine TEXT NOT NULL, saved REAL NOT NULL);
            """)

    def connect(self):
        return sqlite3.connect(self.path)

    def put_character(self, name, path):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO characters VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET path=excluded.path",
                       (name, str(path)))

    def characters(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT name,path FROM characters ORDER BY name").fetchall()

    def record(self, output, source, engine):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO history VALUES (?, ?, ?, ?)",
                       (str(output), str(source) if source else None, engine, time.time()))

    def history(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT output,source,engine FROM history ORDER BY saved DESC LIMIT 100").fetchall()


def show_comparison(parent, source, output):
    window = tk.Toplevel(parent)
    window.title("Before and after")
    for column, (label, path) in enumerate((("Before", source), ("After", output))):
        panel = ttk.Frame(window, padding=10)
        panel.grid(row=0, column=column, sticky="n")
        ttk.Label(panel, text=label).pack()
        if not path:
            ttk.Label(panel, text="No source image").pack()
            continue
        try:
            photo = tk.PhotoImage(file=path)
        except tk.TclError:
            ttk.Label(panel, text=f"{Path(path).name}\nPreview supports PNG and GIF.",
                      wraplength=240).pack()
            continue
        factor = max(1, (photo.width() + 449) // 450, (photo.height() + 499) // 500)
        preview = photo.subsample(factor, factor)
        widget = ttk.Label(panel, image=preview)
        widget.image = preview
        widget.pack()
        ttk.Label(panel, text=f"{photo.width()} × {photo.height()}").pack()


def show_history(parent, library):
    rows = library.history()
    window = tk.Toplevel(parent)
    window.title("My Studio image history")
    items = tk.Listbox(window, width=68, height=12)
    items.pack(fill="both", expand=True, padx=12, pady=10)
    for output, _source, engine in rows:
        items.insert("end", f"{engine}   {Path(output).name}")

    def compare():
        selected = items.curselection()
        if selected:
            output, source, _engine = rows[selected[0]]
            show_comparison(window, source, output)

    ttk.Button(window, text="Compare selected", command=compare).pack(pady=(0, 12))


def show_characters(parent, library, source, reference):
    window = tk.Toplevel(parent)
    window.title("Character references")
    items = tk.Listbox(window, width=50, height=10)
    items.pack(fill="both", expand=True, padx=12, pady=10)
    rows = []

    def refresh():
        rows[:] = library.characters()
        items.delete(0, "end")
        for name, _path in rows:
            items.insert("end", name)

    def save():
        path = Path(source.get().strip())
        if not path.is_file():
            messagebox.showerror("Character reference", "Choose a source image first.", parent=window)
            return
        name = simpledialog.askstring("Character reference", "Save this source as", parent=window)
        if name and name.strip():
            library.put_character(name.strip(), path.resolve())
            refresh()

    def use(field):
        selected = items.curselection()
        if not selected:
            return
        _name, path = rows[selected[0]]
        if not Path(path).is_file():
            messagebox.showerror("Character reference", "The saved image is unavailable.", parent=window)
            return
        field.set(path)
        window.destroy()

    row = ttk.Frame(window)
    row.pack(pady=(0, 12), padx=12)
    ttk.Button(row, text="Save current source", command=save).pack(side="left")
    ttk.Button(row, text="Use as source", command=lambda: use(source)).pack(side="left", padx=6)
    ttk.Button(row, text="Use as Reference 2", command=lambda: use(reference)).pack(side="left")
    refresh()
