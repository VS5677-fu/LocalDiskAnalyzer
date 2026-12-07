"""Presentation only: compact desktop layout and lightweight native result table.

Colour system: warm white / warm charcoal with a single rose accent. Every
colour is defined once in PALETTE as a (light, dark) pair so the whole window
can switch appearance without touching behaviour.
"""
import time
import tkinter as tk
from tkinter import ttk
import customtkinter as ctk

TABLE_BATCH = 250

# (light, dark) pairs — customtkinter resolves the tuple by appearance mode.
PALETTE = {
    "window":       ("#FFFCFC", "#151015"),
    "panel":        ("#FFFFFF", "#21191F"),
    "panel_border": ("#F3E8EA", "#2E232A"),
    "text":         ("#21191C", "#FFF7F9"),
    "muted":        ("#5B5056", "#CDBDC6"),
    "faint":        ("#7A6E73", "#A999A2"),
    "accent":       ("#AA2348", "#FFA9BA"),
    "accent_hover": ("#931E3E", "#FFC0CD"),
    "accent_text":  ("#FFFCFC", "#1B1116"),
    "soft":         ("#FFDADF", "#3A2630"),
    "soft_text":    ("#7A1832", "#FFD9E1"),
    "hairline":     ("#EFE3E6", "#2E232A"),
    "input":        ("#FFFDFD", "#241B21"),
    "input_border": ("#EBDDE1", "#3A2C34"),
    "row_odd":      ("#FDF9FA", "#251C22"),
    "row_even":     ("#FFFFFF", "#21191F"),
    "select_bg":    ("#FFDADF", "#3D2A34"),
    "select_fg":    ("#7A1832", "#FFD9E1"),
    "scroll":       ("#E8DADF", "#3A2C34"),
    "scroll_hover": ("#D8C2C8", "#4A3843"),
    "ok":           ("#2C7A5B", "#8FD9B6"),
    "ok_dot":       ("#34A878", "#6FD3A5"),
}


def C(key):
    """Colour token as a customtkinter (light, dark) tuple."""
    return PALETTE[key]


class AnalyzerUiMixin:
    def _build_ui(self):
        self.configure(fg_color=C("window"))
        self._search_job = None
        self._rows_by_key = {}
        self._key_items = {}
        self._item_keys = {}
        self._visible_rows = []
        self._sort_key, self._sort_reverse = "bytes", True
        self._summary_dialog = None
        self._advanced_open = False
        self._query = tk.StringVar()
        self._filter = tk.StringVar(value="全部")
        muted = C("muted")
        panel = C("panel")

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=28, pady=(12, 8), sticky="ew")
        header.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(header, text="磁盘空间", font=ctk.CTkFont(size=25, weight="bold"),
                     text_color=C("text")).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(header, text="本地扫描  /  离线分析", text_color=muted,
                     font=ctk.CTkFont(size=12)).grid(row=0, column=1, padx=16, sticky="w")
        self.settings_btn = self._quiet_button(header, "设置", self._toggle_settings, 64)
        self.settings_btn.grid(row=0, column=2, padx=(0, 8))
        self.report_btn = self._quiet_button(header, "导出报告", self.export_report, 94)
        self.report_btn.configure(state="disabled")
        self.report_btn.grid(row=0, column=3)

        scan = self._glass_panel(self, panel)
        scan.grid(row=1, column=0, padx=28, pady=(0, 10), sticky="ew")
        scan.grid_columnconfigure(0, weight=1)
        self.drive_menu = ctk.CTkOptionMenu(scan, values=self.drives, width=280, height=38,
                                           fg_color=C("panel"), button_color=C("panel"),
                                           button_hover_color=C("soft"), text_color=C("text"),
                                           font=ctk.CTkFont(size=13))
        self._glass_menu(self.drive_menu)
        self.drive_menu.grid(row=0, column=0, padx=(14, 8), pady=11, sticky="ew")
        self.folder_btn = self._quiet_button(scan, "选择文件夹", self.choose_folder, 108)
        self.folder_btn.grid(row=0, column=1, padx=(0, 16))
        self.start_btn = ctk.CTkButton(scan, text="开始扫描", command=self.start_scan,
                                      width=116, height=38, corner_radius=11,
                                      fg_color=C("accent"), hover_color=C("accent_hover"),
                                      text_color=C("accent_text"),
                                      font=ctk.CTkFont(size=13, weight="bold"))
        self.start_btn.grid(row=0, column=2, padx=(0, 8))
        self.stop_btn = self._quiet_button(scan, "停止", self.stop_scan, 62)
        self.stop_btn.configure(state="disabled")
        self.stop_btn.grid(row=0, column=3, padx=(0, 14))

        self.advanced = ctk.CTkFrame(scan, fg_color="transparent")
        self.advanced.grid(row=1, column=0, columnspan=4, padx=14, pady=(0, 12), sticky="ew")
        self.advanced.grid_columnconfigure(1, weight=1)
        self.include_related = tk.BooleanVar(value=False)
        self.related_check = ctk.CTkCheckBox(self.advanced, text="补扫软件其他位置（可能跨盘）",
                                            variable=self.include_related, font=ctk.CTkFont(size=12),
                                            text_color=C("muted"), fg_color=C("accent"),
                                            hover_color=C("accent_hover"),
                                            checkmark_color=C("accent_text"),
                                            border_color=C("input_border"))
        self.related_check.grid(row=0, column=0, sticky="w")
        self.theme_menu = ctk.CTkOptionMenu(self.advanced, values=["跟随系统", "浅色", "深色"],
                                           command=self._set_theme, width=110, height=28,
                                           font=ctk.CTkFont(size=12))
        self.theme_menu.set("浅色")
        self._glass_menu(self.theme_menu)
        self.theme_menu.grid(row=0, column=2, padx=8)
        self.log_btn = self._quiet_button(self.advanced, "打开日志", self.open_log, 88)
        self.log_btn.grid(row=0, column=3)
        self.advanced.grid_remove()

        status = ctk.CTkFrame(self, fg_color="transparent")
        status.grid(row=2, column=0, padx=30, pady=(0, 8), sticky="ew")
        status.grid_columnconfigure(1, weight=1)
        self.status_dot = ctk.CTkLabel(status, text="●", width=12, height=22,
                                       text_color=C("muted"), font=ctk.CTkFont(size=10))
        self.status_dot.grid(row=0, column=0, sticky="w")
        self.status_label = ctk.CTkLabel(status, text="准备就绪", anchor="w", height=22,
                                         text_color=C("text"))
        self.status_label.grid(row=0, column=1, sticky="w")
        self.count_label = ctk.CTkLabel(status, text="文件 0 · 目录 0 · 已统计 0 B",
                                       anchor="e", text_color=muted, height=22)
        self.count_label.grid(row=0, column=2, sticky="e")
        self.path_label = ctk.CTkLabel(status, text="选择磁盘或文件夹，开始查看空间占用", width=1,
                                      height=22, anchor="w", text_color=C("faint"), font=ctk.CTkFont(size=11))
        self.path_label.grid(row=1, column=0, columnspan=3, sticky="ew")
        self.progress = ctk.CTkProgressBar(status, height=2, mode="determinate",
                                          fg_color=C("hairline"), progress_color=C("accent"))
        self.progress.grid(row=2, column=0, columnspan=3, pady=(6, 0), sticky="ew")
        self.progress.set(0)

        # Five metrics as one grouped strip with hairline dividers (not five cards).
        metrics = self._glass_panel(self, panel, radius=14)
        metrics.grid(row=3, column=0, padx=28, pady=(0, 8), sticky="ew")
        self.category_widgets = {}
        for index, category in enumerate(self.category_names):
            if index:
                divider = ctk.CTkFrame(metrics, width=1, height=1, fg_color=C("hairline"))
                divider.grid(row=0, column=index * 2 - 1, sticky="ns", pady=12)
            column = ctk.CTkFrame(metrics, fg_color="transparent")
            column.grid(row=0, column=index * 2, padx=(18, 18), pady=(8, 9), sticky="ew")
            metrics.grid_columnconfigure(index * 2, weight=1, uniform="metrics")
            ctk.CTkLabel(column, text=category, height=16, text_color=C("faint"),
                         font=ctk.CTkFont(size=11)).grid(row=0, column=0, sticky="w")
            size = ctk.CTkLabel(column, text="0 B", height=23, text_color=C("text"),
                                font=ctk.CTkFont(size=21, weight="bold"))
            size.grid(row=1, column=0, sticky="w", pady=(3, 0))
            percent = ctk.CTkLabel(column, text="0.0%", height=16, text_color=C("faint"),
                                   font=ctk.CTkFont(size=11))
            percent.grid(row=2, column=0, sticky="w")
            self.category_widgets[category] = (size, percent)

        table = self._glass_panel(self, panel)
        table.grid(row=4, column=0, padx=28, pady=(0, 10), sticky="nsew")
        table.grid_columnconfigure(0, weight=1)
        table.grid_rowconfigure(1, weight=1)
        toolbar = ctk.CTkFrame(table, fg_color="transparent")
        toolbar.grid(row=0, column=0, padx=16, pady=11, sticky="ew")
        toolbar.grid_columnconfigure(2, weight=1)
        ctk.CTkLabel(toolbar, text="软件与内容占用", font=ctk.CTkFont(size=15, weight="bold"),
                     text_color=C("text")).grid(row=0, column=0, padx=(0, 16))
        ctk.CTkLabel(toolbar, text="搜索", text_color=C("faint"), font=ctk.CTkFont(size=12)).grid(row=0, column=1, padx=(0, 8))
        self.search_entry = ctk.CTkEntry(toolbar, textvariable=self._query,
                                        width=210, height=34, border_width=1, corner_radius=9,
                                        fg_color=C("input"), border_color=C("input_border"),
                                        text_color=C("text"), placeholder_text_color=C("faint"))
        self.search_entry.grid(row=0, column=2, padx=(0, 8), sticky="ew")
        self.filter_menu = ctk.CTkOptionMenu(toolbar, values=["全部", "可清理", "受保护", "未识别"],
                                            variable=self._filter, width=95, height=34,
                                            command=lambda _: self._apply_filter(),
                                            font=ctk.CTkFont(size=12))
        self._glass_menu(self.filter_menu)
        self.filter_menu.grid(row=0, column=3, padx=(0, 10))
        self.directory_btn = self._quiet_button(toolbar, "目录占用", self.show_directory_usage, 88)
        self.directory_btn.grid(row=0, column=4, padx=(0, 4))
        self.large_btn = self._quiet_button(toolbar, "大文件", self.show_large_files, 72)
        self.large_btn.grid(row=0, column=5)

        body = tk.Frame(table, borderwidth=0, highlightthickness=0)
        body.grid(row=1, column=0, padx=16, sticky="nsew")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.results_tree = ttk.Treeview(body, columns=("name", "bytes", "cache", "note"),
                                         show="headings", selectmode="browse", style="Analyzer.Treeview")
        self._heading_labels = {}
        for column, label, width in [("name", "软件 / 目录", 240), ("bytes", "总占用", 110),
                                     ("cache", "可清理", 110), ("note", "说明", 900)]:
            self._heading_labels[column] = label
            self.results_tree.heading(column, text=label + (" ↓" if column == "bytes" else ""), anchor="w",
                                      command=lambda col=column: self._sort_table(col))
            self.results_tree.column(column, width=width, minwidth=70, stretch=False,
                                     anchor="e" if column in ("bytes", "cache") else "w")
        self.results_tree.grid(row=0, column=0, sticky="nsew")
        self.table_scroll = ctk.CTkScrollbar(body, orientation="vertical", command=self.results_tree.yview,
                                            width=12, button_color=C("scroll"),
                                            button_hover_color=C("scroll_hover"))
        self.table_scroll.grid(row=0, column=1, sticky="ns")
        self.table_xscroll = ctk.CTkScrollbar(body, orientation="horizontal", command=self.results_tree.xview,
                                             height=12, button_color=C("scroll"),
                                             button_hover_color=C("scroll_hover"))
        self.table_xscroll.grid(row=1, column=0, sticky="ew")
        self.results_tree.configure(yscrollcommand=self.table_scroll.set,
                                    xscrollcommand=self.table_xscroll.set)
        self.empty_label = ctk.CTkLabel(body, text="还没有扫描结果\n选择一个位置，点击「开始扫描」", justify="center",
                                       font=ctk.CTkFont(size=14), text_color=C("faint"), fg_color=panel)
        self.empty_label.place(relx=.5, rely=.45, anchor="center")
        self.results_tree.bind("<<TreeviewSelect>>", self._table_selected)
        self.results_tree.bind("<Double-1>", self._table_activate)
        self.results_tree.bind("<Return>", self._table_activate)
        self.results_tree.bind("<MouseWheel>", self._wheel_table)
        self.results_tree.bind("<Shift-MouseWheel>", self._wheel_table_horizontal)
        bottom = ctk.CTkFrame(table, fg_color="transparent")
        bottom.grid(row=2, column=0, padx=16, pady=(6, 9), sticky="ew")
        bottom.grid_columnconfigure(0, weight=1)
        self.table_count = ctk.CTkLabel(bottom, text="共 0 条", text_color=C("faint"), height=20,
                                        font=ctk.CTkFont(size=11))
        self.table_count.grid(row=0, column=0, sticky="w")
        self.unknown_btn = self._quiet_button(bottom, "未识别详情", self.show_unknown_summary, 94)
        self.unknown_btn.configure(state="disabled", height=24)
        self.unknown_btn.grid(row=0, column=1)

        footer = self._glass_panel(self, panel, radius=14)
        footer.grid(row=5, column=0, padx=28, pady=(0, 8), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)
        self.selected_title = ctk.CTkLabel(footer, text="选择一项查看详情", anchor="w", height=22,
                                          font=ctk.CTkFont(size=14, weight="bold"),
                                          text_color=C("text"))
        self.selected_title.grid(row=0, column=0, padx=16, pady=(9, 0), sticky="ew")
        self.clean_hint = ctk.CTkLabel(footer, text="扫描不会修改文件", anchor="w", width=1, height=22,
                                      text_color=C("faint"), font=ctk.CTkFont(size=11))
        self.clean_hint.grid(row=1, column=0, padx=16, pady=(0, 9), sticky="ew")
        self.details_btn = self._quiet_button(footer, "查看路径", self.show_selected_paths, 88)
        self.details_btn.grid(row=0, column=1, rowspan=2, padx=4)
        self.clean_btn = ctk.CTkButton(footer, text="清理缓存", command=self.begin_cleanup,
                                       width=96, height=34, corner_radius=9,
                                       fg_color=C("soft"), hover_color=C("select_bg"),
                                       text_color=C("soft_text"),
                                       text_color_disabled=C("faint"),
                                       font=ctk.CTkFont(size=12, weight="bold"))
        self.clean_btn.grid(row=0, column=2, rowspan=2, padx=4)
        self.uninstall_btn = self._quiet_button(footer, "卸载…", self.uninstall_selected, 70)
        self.uninstall_btn.grid(row=0, column=3, rowspan=2, padx=(4, 16))
        for button in (self.details_btn, self.clean_btn, self.uninstall_btn):
            button.configure(state="disabled")

        tail = ctk.CTkFrame(self, fg_color="transparent")
        tail.grid(row=6, column=0, padx=30, pady=(0, 8), sticky="ew")
        tail.grid_columnconfigure(0, weight=1)
        self.summary_headline = ctk.CTkLabel(tail, text="就绪 · 所有分析均在本机完成", height=20,
                                            text_color=C("faint"), font=ctk.CTkFont(size=11),
                                            anchor="w", width=1)
        self.summary_headline.grid(row=0, column=0, sticky="ew")
        self.summary_toggle = self._quiet_button(tail, "扫描摘要", self._toggle_summary, 84)
        self.summary_toggle.configure(height=24)
        self.summary_toggle.grid(row=0, column=1)
        # Retain the canonical summary text without reserving any layout height.
        self.summary = ctk.CTkTextbox(self, height=120, fg_color=C("panel"),
                                      border_color=C("panel_border"), text_color=C("muted"),
                                      border_width=1)
        self.summary.insert("1.0", "选择磁盘或文件夹后点击开始扫描。\n扫描只读，清理与卸载需要单独确认。")
        self.summary.configure(state="disabled")
        self._query.trace_add("write", self._queue_filter)
        self.bind("<Control-f>", lambda _event: (self.search_entry.focus_set(), "break")[1])
        self.search_entry.bind("<Escape>", lambda _event: self._query.set(""))
        self._style_table()
        self._render_software([])

    @staticmethod
    def _glass_panel(parent, color, radius=14):
        # Static surface: no window alpha, blur loop or per-row widgets.
        return ctk.CTkFrame(parent, fg_color=color, corner_radius=radius,
                            border_width=1, border_color=C("panel_border"))

    @staticmethod
    def _glass_menu(menu):
        menu.configure(corner_radius=9, fg_color=C("input"), button_color=C("input"),
                       button_hover_color=C("soft"), text_color=C("text"),
                       dropdown_fg_color=C("panel"), dropdown_text_color=C("text"),
                       dropdown_hover_color=C("soft"))

    @staticmethod
    def _quiet_button(parent, text, command, width):
        return ctk.CTkButton(parent, text=text, command=command, width=width, height=34, corner_radius=9,
                             border_width=1, border_color=C("input_border"),
                             fg_color=C("panel"), hover_color=C("soft"),
                             text_color=C("muted"), text_color_disabled=C("faint"),
                             font=ctk.CTkFont(size=12))

    def _status_dot(self, mode):
        """Green only for a real finished state; muted otherwise."""
        if not hasattr(self, "status_dot"):
            return
        color = {"ok": C("ok_dot"), "busy": C("accent"), "idle": C("faint")}.get(mode, C("muted"))
        self.status_dot.configure(text_color=color)

    def _style_table(self):
        if not hasattr(self, "results_tree"):
            return
        dark = ctk.get_appearance_mode() == "Dark"
        index = 1 if dark else 0
        def pick(key):
            return PALETTE[key][index]
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Analyzer.Treeview", background=pick("panel"), fieldbackground=pick("panel"),
                        foreground=pick("text"), borderwidth=0, relief="flat",
                        font=("Microsoft YaHei UI", 10),
                        rowheight=round(36 * self._get_window_scaling()))
        style.configure("Analyzer.Treeview.Heading", background=pick("panel"),
                        foreground=pick("faint"), borderwidth=0, relief="flat",
                        padding=(12, 11), font=("Microsoft YaHei UI", 9))
        style.map("Analyzer.Treeview",
                  background=[("selected", pick("select_bg"))],
                  foreground=[("selected", pick("select_fg"))])
        style.map("Analyzer.Treeview.Heading", background=[("active", pick("soft"))])
        self.results_tree.tag_configure("odd", background=pick("row_odd"))
        self.results_tree.tag_configure("even", background=pick("row_even"))
        self.results_tree.master.configure(bg=pick("panel"))

    def _set_theme(self, value):
        ctk.set_appearance_mode({"跟随系统": "System", "浅色": "Light", "深色": "Dark"}.get(value, "System"))
        self._style_table()

    def _set_appearance_mode(self, mode):
        super()._set_appearance_mode(mode)
        self._style_table()

    def _set_scaling(self, new_widget_scaling, new_window_scaling):
        super()._set_scaling(new_widget_scaling, new_window_scaling)
        self._style_table()

    def _toggle_settings(self):
        self._advanced_open = not self._advanced_open
        if self._advanced_open:
            self.advanced.grid()
        else:
            self.advanced.grid_remove()

    def _toggle_summary(self):
        if self._summary_dialog is not None and self._summary_dialog.winfo_exists():
            self._summary_dialog.lift()
            return
        dialog = self._summary_dialog = ctk.CTkToplevel(self)
        dialog.title("扫描摘要")
        dialog.geometry("760x560")
        dialog.transient(self)
        box = ctk.CTkTextbox(dialog, wrap="word", fg_color=C("panel"),
                             border_color=C("panel_border"), text_color=C("muted"), border_width=1)
        box.pack(fill="both", expand=True, padx=16, pady=16)
        box.insert("1.0", self.summary.get("1.0", "end"))
        box.configure(state="disabled")
        self._quiet_button(dialog, "关闭", dialog.destroy, 96).pack(pady=(0, 14))

    def _render_software(self, rows):
        self.software_rows = list(rows)
        self._rows_by_key = {row["key"]: row for row in rows}
        self._search_text = {row["key"]: (row["name"] + " " + row.get("description", "") + " " +
                             row.get("note", "") + " " +
                             " ".join(p["path"] for p in row.get("paths", []))).casefold() for row in rows}
        self.selected_software = None
        self._apply_filter()

    def _queue_filter(self, *_):
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(150, self._apply_filter)

    def _apply_filter(self):
        if self._search_job:
            self.after_cancel(self._search_job)
            self._search_job = None
        query, kind = self._query.get().strip().casefold(), self._filter.get()
        rows = [row for row in self.software_rows
                if (not query or query in self._search_text[row["key"]]) and
                (kind == "全部" or (kind == "可清理" and row["clearable"]) or
                 (kind == "受保护" and not row["clearable"] and row["key"] != "__unknown__") or
                 (kind == "未识别" and row["key"] == "__unknown__"))]
        def sort_value(row):
            if self._sort_key == "cache":
                return row.get("cache_bytes", row["bytes"] if row["clearable"] else 0)
            return row.get(self._sort_key, "")
        rows.sort(key=sort_value, reverse=self._sort_reverse)
        self._visible_rows = rows
        self._fill_table(rows)

    def _fill_table(self, rows):
        if self._fill_job:
            self.after_cancel(self._fill_job)
            self._fill_job = None
        token = self.sw_render_token = self.sw_render_token + 1
        items = self.results_tree.get_children()
        if items:
            self.results_tree.delete(*items)
        self._key_items.clear()
        self._item_keys.clear()
        self.selected_software = None
        self._sync_selection(None)
        self.clean_btn.configure(state="disabled")
        self.uninstall_btn.configure(state="disabled")
        if rows:
            self.empty_label.place_forget()
        else:
            self.empty_label.configure(text="没有匹配的结果\n试试其他关键词或筛选条件" if self.software_rows
                                        else "还没有扫描结果\n选择一个位置，点击「开始扫描」")
            self.empty_label.place(relx=.5, rely=.45, anchor="center")
        self._render_chunk(rows, 0, token)

    def _render_chunk(self, rows, start, token):
        if token != self.sw_render_token:
            return len(rows)
        stop = min(start + TABLE_BATCH, len(rows))
        deadline = time.perf_counter() + .008
        end = start
        while end < stop:
            row = rows[end]
            key = row["key"]
            cache = row.get("cache_bytes", row["bytes"] if row["clearable"] else 0)
            item = self.results_tree.insert("", "end", values=(row["name"], self.format_bytes(row["bytes"]),
                                            self.format_bytes(cache) if cache else "—",
                                            row.get("description") or row.get("note", "")),
                                            tags=("odd" if end % 2 else "even",))
            self._key_items[key] = item
            self._item_keys[item] = key
            end += 1
            if time.perf_counter() >= deadline:
                break
        self._set_table_count(end, len(rows))
        if end < len(rows):
            self._fill_job = self.after(1, lambda: self._render_chunk(rows, end, token))
        else:
            self._fill_job = None
        return end

    def _set_table_count(self, shown, total):
        count = len(self.software_rows)
        text = f"共 {count:,} 条" if total == count else f"显示 {total:,} / 共 {count:,} 条"
        if shown < total:
            text += f" · 已填充 {shown:,}"
        else:
            text += " · 点击表头排序"
        self.table_count.configure(text=text)

    def _sort_table(self, key):
        self._sort_reverse = not self._sort_reverse if self._sort_key == key else key in ("bytes", "cache")
        self._sort_key = key
        for column, label in self._heading_labels.items():
            arrow = (" ↓" if self._sort_reverse else " ↑") if column == key else ""
            self.results_tree.heading(column, text=label + arrow)
        self._apply_filter()

    def _table_selected(self, _event=None):
        selection = self.results_tree.selection()
        self._select_software(self._item_keys.get(selection[0]) if selection else None)

    def _table_activate(self, event=None):
        if event is not None and getattr(event, "keysym", "") != "Return":
            if self.results_tree.identify_region(event.x, event.y) not in ("cell", "tree"):
                return
        if self.selected_software:
            self.show_selected_paths()

    def _wheel_table(self, event):
        delta = int(event.delta / 120)
        if not delta and event.delta:
            delta = 1 if event.delta > 0 else -1
        self.results_tree.yview_scroll(-delta * 3, "units")
        return "break"

    def _wheel_table_horizontal(self, event):
        delta = int(event.delta / 120)
        if not delta and event.delta:
            delta = 1 if event.delta > 0 else -1
        self.results_tree.xview_scroll(-delta * 3, "units")
        return "break"

    def _sync_selection(self, row):
        if row is None:
            self.selected_title.configure(text="选择一项查看详情")
            self.clean_hint.configure(text="双击一行查看完整路径 · 清理前需确认")
            self.details_btn.configure(state="disabled")
            return
        item = self._key_items.get(row["key"])
        if item and self.results_tree.selection() != (item,):
            self.results_tree.selection_set(item)
        self.details_btn.configure(state="normal")
        name = row["name"] if len(row["name"]) <= 48 else row["name"][:45] + "…"
        self.selected_title.configure(text=name)
        cache = row.get("cache_bytes", row["bytes"] if row["clearable"] else 0)
        self.clean_hint.configure(text=f"总占用 {self.format_bytes(row['bytes'])}   ·   "
                                   f"可清理 {self.format_bytes(cache)}   ·   受保护 {self.format_bytes(row['bytes'] - cache)}")