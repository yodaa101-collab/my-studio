"""Display preset chips, library management controls and prompt previews."""

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from prompt_library import HOTKEYS, STARTER_PACK

JSON_TYPES = (("Prompt library", "*.json"),)


class PresetBar(ttk.Frame):
    """Compact chips (favourites + selected) with combinations, Manage, Preview and Clear."""

    def __init__(self, parent, library, get_user_text, get_engine):
        super().__init__(parent)
        self.library = library
        self.get_user_text = get_user_text
        self.get_engine = get_engine
        self.enabled = True
        self.chips = []
        self.listeners = []
        self.manager = None
        self.preview = None
        ttk.Style(self).configure("Chip.Toolbutton", padding=(5, 1), font=("Segoe UI", 9))

        self.flow = ttk.Frame(self)   # controls and chips are placed here and wrap to the available width
        self.flow.pack(fill="x")
        self.summary = tk.StringVar()
        summary = ttk.Label(self.flow, textvariable=self.summary)
        self.combo_button = ttk.Menubutton(self.flow, text="Combinations")
        self.combo_menu = tk.Menu(self.combo_button, tearoff=False, postcommand=self._fill_combo_menu)
        self.combo_button.configure(menu=self.combo_menu)
        self.manage_button = ttk.Button(self.flow, text="Manage…", command=self.open_manager)
        self.preview_button = ttk.Button(self.flow, text="Preview prompt", command=self.open_preview)
        self.clear_button = ttk.Button(self.flow, text="Clear", command=self.clear)
        self.mode = tk.StringVar(value=library.mode)
        mode_box = ttk.Frame(self.flow)
        for value, text in (("compiled", "Compiled"), ("raw", "Raw")):
            ttk.Radiobutton(mode_box, text=text, value=value, variable=self.mode, style="Chip.Toolbutton",
                            command=self._mode_changed).pack(side="left")
        self.mode_box = mode_box
        self.controls = [summary, self.combo_button, self.manage_button, self.preview_button, self.clear_button,
                         mode_box]
        self.bind("<Configure>", lambda _e: self._layout_chips())
        self.refresh()

    # ---- chips ----------------------------------------------------------------------------------
    def refresh(self):
        for chip, _var, _pid in self.chips:
            chip.destroy()
        self.chips = []
        for preset in self.library.presets:
            if not (preset["favorite"] or self.library.is_selected(preset["id"])):
                continue
            var = tk.BooleanVar(value=self.library.is_selected(preset["id"]))
            label = preset["name"] + (f"  ({preset['hotkey']})" if preset["hotkey"] else "")
            chip = ttk.Checkbutton(self.flow, text=label, variable=var, style="Chip.Toolbutton",
                                   command=lambda pid=preset["id"], v=var: self._chip_changed(pid, v))
            if not self.enabled:
                chip.state(["disabled"])
            self.chips.append((chip, var, preset["id"]))
        count = len(self.library.selected_presets())
        if not self.enabled:
            self.summary.set("Presets unavailable for upscaling")
        elif not self.library.presets:
            self.summary.set("Add your own presets, or import the starter pack")
        elif count:
            self.summary.set(f"Presets: {count} added")
        else:
            self.summary.set("Presets: none added")
        self._layout_chips()
        if self.mode.get() != self.library.mode:
            self.mode.set(self.library.mode)
        for listener in self.listeners:
            listener()

    def _layout_chips(self):
        """Wrap controls, then chips, to the width the bar actually has; the bar never asks for more width."""
        width = max(self.winfo_width(), 200)
        x = y = row_height = 0
        groups = (self.controls, [chip for chip, _v, _p in self.chips])
        for number, group in enumerate(groups):
            if number and group and x:
                x, y, row_height = 0, y + row_height + 6, 0
            for widget in group:
                w, h = widget.winfo_reqwidth(), widget.winfo_reqheight()
                if x and x + w > width:
                    x, y, row_height = 0, y + row_height + 4, 0
                widget.place(x=x, y=y)
                x += w + 4
                row_height = max(row_height, h)
        self.flow.configure(width=1, height=y + row_height)
    def _chip_changed(self, preset_id, var):
        self.library.set_selected(preset_id, var.get())
        self.refresh()

    def toggle(self, preset_id):
        if self.enabled:
            self.library.toggle(preset_id)
            self.refresh()

    def clear(self):
        self.library.clear_selection()
        self.refresh()

    def set_enabled(self, enabled):
        self.enabled = enabled
        for widget in (self.combo_button, self.clear_button):
            widget.state(["!disabled"] if enabled else ["disabled"])
        self.refresh()

    def bind_hotkeys(self, root):
        for number, hotkey in enumerate(HOTKEYS, start=1):
            root.bind(f"<Control-Key-{number}>", lambda _e, key=hotkey: self._hotkey(key))

    def _hotkey(self, hotkey):
        preset = next((p for p in self.library.presets if p["hotkey"] == hotkey), None)
        if preset is not None:
            self.toggle(preset["id"])
        return "break"

    def _fill_combo_menu(self):
        menu = self.combo_menu
        menu.delete(0, "end")
        for combo in self.library.combinations:
            names = ", ".join(p["id"] for p in map(self.library.get, combo["presets"]) if p)
            menu.add_command(label=f"{combo['name']}   ({names})",
                             command=lambda cid=combo["id"]: self.apply_combination(cid))
        menu.add_separator()
        menu.add_command(label="Save current selection as a combination…", command=self.save_combination)

    def apply_combination(self, combo_id):
        combo = self.library.apply_combination(combo_id)
        self.refresh()
        if combo and combo.get("note"):
            messagebox.showinfo("Combination", f"{combo['name']}: {combo['note']}", parent=self)

    def save_combination(self):
        if not self.library.selected_presets():
            messagebox.showinfo("Combination", "Tick some presets first.", parent=self)
            return
        name = simpledialog.askstring("Save combination", "Name for this combination:", parent=self)
        if name:
            self.library.save_combination(name)
            self.refresh()

    def composed(self):
        return self.library.compose(self.get_user_text(), self.get_engine())

    def _mode_changed(self):
        self.library.set_mode(self.mode.get())
        self.refresh()

    # ---- windows --------------------------------------------------------------------------------
    def open_manager(self):
        if self.manager is not None and self.manager.window.winfo_exists():
            self.manager.window.lift()
            return
        self.manager = PresetManager(self)

    def open_preview(self):
        if self.preview is not None and self.preview.winfo_exists():
            self.preview.lift()
            return
        window = self.preview = tk.Toplevel(self)
        window.title("Prompt sent to the model")
        window.geometry("720x560")
        engines = {"Current tool": None, "Mage (edit)": "mage", "Klein (new image)": "klein",
                   "Qwen (Advanced Edit, preview only)": "qwen"}
        top = ttk.Frame(window, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="Text for").pack(side="left")
        choice = tk.StringVar(value="Current tool")
        ttk.Combobox(top, textvariable=choice, values=tuple(engines), state="readonly", width=34).pack(side="left", padx=6)
        counts = tk.StringVar()
        ttk.Label(top, textvariable=counts, foreground="#555555").pack(side="left", padx=8)
        ttk.Label(window, text="Exact text My Studio sends. Your own words always come first, unchanged.",
                  padding=(10, 0)).pack(anchor="w")
        text = self.preview_text = tk.Text(window, wrap="word", font=("Segoe UI", 10), padx=8, pady=6, height=12)
        text.pack(fill="both", expand=True, padx=10, pady=(4, 6))
        ttk.Label(window, text="What the compiler did", padding=(10, 0)).pack(anchor="w")
        notes = self.preview_notes = tk.Text(window, wrap="word", font=("Segoe UI", 9), padx=8, pady=4, height=8,
                                             background="#f6f6f6")
        notes.pack(fill="both", padx=10, pady=(2, 10))

        def put(widget, value):
            if widget.get("1.0", "end-1c") != value:
                widget.configure(state="normal")
                widget.delete("1.0", "end")
                widget.insert("1.0", value)
                widget.configure(state="disabled")

        def update():
            if not window.winfo_exists():
                return
            engine = engines[choice.get()] or self.get_engine()
            user = self.get_user_text()
            plan = self.library.plan(user, engine)
            put(text, plan.text or "(Nothing is sent: upscaling has no prompt.)")
            raw = self.library.plan(user, engine, "raw").text
            counts.set(f"{len(plan.text.split())} words ({self.library.mode}); raw would be {len(raw.split())}")
            put(notes, "\n".join(plan.summary_lines()))
            window.after(400, update)

        update()


class PresetManager:
    """Create, edit, rename, duplicate, delete, reorder, favourite, hotkeys, combinations, import/export, reset."""

    def __init__(self, bar):
        self.bar = bar
        self.library = bar.library
        self.current = None
        window = self.window = tk.Toplevel(bar)
        window.title("My Studio - Prompt presets")
        window.geometry("900x620")
        window.minsize(760, 520)
        outer = ttk.Frame(window, padding=12)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(1, weight=1)
        outer.rowconfigure(0, weight=3)
        outer.rowconfigure(1, weight=2)

        left = ttk.Frame(outer)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.rowconfigure(1, weight=1)
        ttk.Label(left, text="Presets   (★ favourite chip, ✓ ticked)").grid(row=0, column=0, sticky="w")
        self.listbox = tk.Listbox(left, width=42, exportselection=False, font=("Segoe UI", 10), activestyle="none")
        self.listbox.grid(row=1, column=0, sticky="nsew")
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self._select_from_list())
        buttons = ttk.Frame(left)
        buttons.grid(row=2, column=0, sticky="w", pady=(6, 0))
        for text, command in (("Up", lambda: self._move(-1)), ("Down", lambda: self._move(1)), ("New", self._new),
                              ("Duplicate", self._duplicate), ("Delete", self._delete)):
            ttk.Button(buttons, text=text, width=9, command=command).pack(side="left", padx=(0, 4))

        right = ttk.Frame(outer)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(1, weight=1)
        right.rowconfigure(1, weight=1)
        ttk.Label(right, text="Name").grid(row=0, column=0, sticky="w")
        self.name = tk.StringVar()
        ttk.Entry(right, textvariable=self.name).grid(row=0, column=1, columnspan=3, sticky="ew", pady=3)
        ttk.Label(right, text="Text").grid(row=1, column=0, sticky="nw", pady=3)
        self.text = tk.Text(right, wrap="word", height=8, font=("Segoe UI", 10))
        self.text.grid(row=1, column=1, columnspan=3, sticky="nsew", pady=3)
        options = ttk.Frame(right)
        options.grid(row=2, column=1, columnspan=3, sticky="w", pady=4)
        self.favorite = tk.BooleanVar()
        self.ticked = tk.BooleanVar()
        ttk.Checkbutton(options, text="Show as chip (favourite)", variable=self.favorite,
                        command=self._set_flags).pack(side="left")
        ttk.Checkbutton(options, text="Add to my prompt (ticked)", variable=self.ticked,
                        command=self._set_flags).pack(side="left", padx=12)
        ttk.Label(options, text="Hotkey").pack(side="left")
        self.hotkey = tk.StringVar(value="None")
        hotkey = ttk.Combobox(options, textvariable=self.hotkey, values=("None",) + HOTKEYS, width=8, state="readonly")
        hotkey.pack(side="left", padx=4)
        hotkey.bind("<<ComboboxSelected>>", lambda _e: self._set_hotkey())
        save_row = ttk.Frame(right)
        save_row.grid(row=3, column=1, columnspan=3, sticky="w")
        ttk.Button(save_row, text="Save changes", command=self._save_text).pack(side="left")
        self.saved_note = tk.StringVar()
        ttk.Label(save_row, textvariable=self.saved_note, foreground="#2a7a2a").pack(side="left", padx=8)

        combos = ttk.LabelFrame(outer, text="Combinations", padding=8)
        combos.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(12, 0))
        combos.columnconfigure(0, weight=1)
        combos.rowconfigure(0, weight=1)
        self.combo_list = tk.Listbox(combos, height=6, exportselection=False, font=("Segoe UI", 10),
                                     activestyle="none")
        self.combo_list.grid(row=0, column=0, sticky="nsew")
        self.combo_list.bind("<<ListboxSelect>>", lambda _e: self._show_combo_note())
        combo_buttons = ttk.Frame(combos)
        combo_buttons.grid(row=0, column=1, sticky="n", padx=(8, 0))
        for text, command in (("Apply (tick these)", self._apply_combo), ("Save ticked as…", self._save_combo),
                              ("Rename…", self._rename_combo), ("Delete", self._delete_combo)):
            ttk.Button(combo_buttons, text=text, width=18, command=command).pack(pady=(0, 4))
        self.combo_note = tk.StringVar()
        ttk.Label(combos, textvariable=self.combo_note, wraplength=700).grid(row=1, column=0, columnspan=2,
                                                                         sticky="w", pady=(4, 0))

        bottom = ttk.Frame(outer)
        bottom.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        for text, command in (("Import…", self._import), ("Export…", self._export),
                              ("Clear selection", self._clear)):
            ttk.Button(bottom, text=text, command=command).pack(side="left", padx=(0, 6))
        ttk.Button(bottom, text="Close", command=window.destroy).pack(side="right")

        bar.listeners.append(self._reload)
        window.bind("<Destroy>", lambda e: e.widget is window and self._detach())
        self._reload()
        if self.library.presets:
            self._select(self.library.presets[0]["id"])

    # ---- helpers --------------------------------------------------------------------------------
    def _detach(self):
        if self._reload in self.bar.listeners:
            self.bar.listeners.remove(self._reload)

    def _reload(self):
        if not self.window.winfo_exists():
            return
        self.listbox.delete(0, "end")
        for p in self.library.presets:
            mark = ("★" if p["favorite"] else "  ") + ("✓" if self.library.is_selected(p["id"]) else "  ")
            key = f"   [{p['hotkey']}]" if p["hotkey"] else ""
            self.listbox.insert("end", f"{mark}  {p['id'] if p['builtin'] else '•'}  {p['name']}{key}")
        ids = [p["id"] for p in self.library.presets]
        if self.current in ids:
            index = ids.index(self.current)
            self.listbox.selection_set(index)
            self.listbox.see(index)
            preset = self.library.get(self.current)
            self.favorite.set(preset["favorite"])
            self.ticked.set(self.library.is_selected(self.current))
            self.hotkey.set(preset["hotkey"] or "None")
        self.combo_list.delete(0, "end")
        for c in self.library.combinations:
            self.combo_list.insert("end", f"{c['name']}   ({', '.join(c['presets'])})")

    def _select(self, preset_id):
        self.current = preset_id
        preset = self.library.get(preset_id)
        self.name.set(preset["name"])
        self.text.delete("1.0", "end")
        self.text.insert("1.0", preset["text"])
        self.saved_note.set("")
        self._reload()

    def _select_from_list(self):
        selection = self.listbox.curselection()
        if selection:
            self._select(self.library.presets[selection[0]]["id"])

    def _changed(self):
        self.bar.refresh()  # refresh notifies _reload

    # ---- preset actions -------------------------------------------------------------------------
    def _save_text(self):
        if self.current:
            self.library.update(self.current, name=self.name.get(), text=self.text.get("1.0", "end-1c"))
            self.saved_note.set("Saved")
            self._changed()

    def _set_flags(self):
        if self.current:
            self.library.set_favorite(self.current, self.favorite.get())
            self.library.set_selected(self.current, self.ticked.get())
            self._changed()

    def _set_hotkey(self):
        if self.current:
            value = self.hotkey.get()
            self.library.set_hotkey(self.current, None if value == "None" else value)
            self._changed()

    def _move(self, delta):
        if self.current:
            self.library.move(self.current, delta)
            self._changed()

    def _new(self):
        name = simpledialog.askstring("New preset", "Name:", parent=self.window)
        if name:
            self._select(self.library.add(name, ""))
            self._changed()
            self.text.focus_set()

    def _duplicate(self):
        if self.current:
            self._select(self.library.duplicate(self.current))
            self._changed()

    def _delete(self):
        preset = self.library.get(self.current) if self.current else None
        if preset and messagebox.askyesno("Delete preset", f"Delete “{preset['name']}”?",
                                          parent=self.window):
            self.library.delete(self.current)
            self.current = self.library.presets[0]["id"] if self.library.presets else None
            if self.current:
                self._select(self.current)
            self._changed()

    # ---- combinations ---------------------------------------------------------------------------
    def _combo(self):
        selection = self.combo_list.curselection()
        return self.library.combinations[selection[0]] if selection else None

    def _show_combo_note(self):
        combo = self._combo()
        if combo:
            names = ", ".join(p["name"] for p in map(self.library.get, combo["presets"]) if p)
            self.combo_note.set(names + (f"\nNote: {combo['note']}" if combo["note"] else ""))

    def _apply_combo(self):
        combo = self._combo()
        if combo:
            self.bar.apply_combination(combo["id"])

    def _save_combo(self):
        self.bar.save_combination()

    def _rename_combo(self):
        combo = self._combo()
        if combo:
            name = simpledialog.askstring("Rename combination", "New name:", initialvalue=combo["name"],
                                          parent=self.window)
            if name:
                self.library.rename_combination(combo["id"], name)
                self._changed()

    def _delete_combo(self):
        combo = self._combo()
        if combo and messagebox.askyesno("Delete combination", f"Delete “{combo['name']}”?", parent=self.window):
            self.library.delete_combination(combo["id"])
            self._changed()

    # ---- library --------------------------------------------------------------------------------
    def _import(self):
        path = filedialog.askopenfilename(parent=self.window, filetypes=JSON_TYPES,
                                          initialdir=STARTER_PACK.parent)
        if path:
            try:
                added, replaced = self.library.import_file(path)
                messagebox.showinfo("Import", f"Added {added} preset(s), updated {replaced}.", parent=self.window)
            except (OSError, ValueError) as error:
                messagebox.showerror("Import", str(error), parent=self.window)
            self._changed()

    def _export(self):
        path = filedialog.asksaveasfilename(parent=self.window, filetypes=JSON_TYPES, defaultextension=".json",
                                            initialfile="my-studio-prompt-library.json")
        if path:
            try:
                self.library.export(path)
            except OSError as error:
                messagebox.showerror("Export", str(error), parent=self.window)

    def _clear(self):
        self.bar.clear()
