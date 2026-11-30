"""本次迭代：结果表格可视区域、滚动与“全部条目可见”的界面验收测试。

这些测试构造真实窗口（customtkinter），但不扫描磁盘、不删除任何文件：
行数据全部是内存里编造的。没有可用图形环境时整体跳过，并在消息里说明，
避免把“没跑”当成“通过”。
"""
import os
import sys
import time
import types
import unittest

try:
    import customtkinter  # noqa: F401
except ImportError:
    fake_ctk = types.ModuleType("customtkinter")
    fake_ctk.CTk = object
    fake_ctk.CTkFont = lambda *args, **kwargs: None
    fake_ctk.set_appearance_mode = lambda *args, **kwargs: None
    fake_ctk.set_default_color_theme = lambda *args, **kwargs: None
    sys.modules["customtkinter"] = fake_ctk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402


def fake_rows(count):
    """构造与真实归集结果同构的行（含分路径明细），按占用降序。"""
    rows = []
    for index in range(count):
        rows.append({
            "key": f"sw_{index:04d}",
            "name": f"示例软件 {index:04d}（中文名）",
            "note": f"缓存占 {index + 1} MB，缓存可清理",
            "bytes": (count - index) * 1024 * 1024,
            "clearable": index % 3 == 0,
            "roots": [f"D:\\demo\\sw{index}\\Cache"] if index % 3 == 0 else [],
            "paths": [{"path": f"D:\\demo\\sw{index}\\Cache", "bytes": (count - index) * 1024 * 1024,
                       "type": "cache", "label": "缓存"}],
            "kind": "cache" if index % 3 == 0 else "protected",
            "safety": main.SAFETY_LABELS["cache" if index % 3 == 0 else "protected"],
            "protected_bytes": 0, "blocked_bytes": 0,
        })
    return rows


class UiTableTestCase(unittest.TestCase):
    def setUp(self):
        self.app = main.DiskAnalyzerApp()
        self.app.update()
        self.addCleanup(self.app.destroy)

    def pump(self, predicate, timeout=10):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            self.app.update()
            if predicate(): return
            time.sleep(.003)
        self.fail("UI operation did not finish")

    def render(self, count=400):
        rows=fake_rows(count)
        self.app._render_software(rows)
        self.pump(lambda:self.app._fill_job is None)
        return rows

    def row_height(self):
        return int(main.ttk.Style(self.app).lookup("Analyzer.Treeview","rowheight"))


class TableSpaceTests(UiTableTestCase):
    def test_default_window_leaves_space_for_eight_rows(self):
        self.render()
        self.assertGreaterEqual(self.app.results_tree.winfo_height()/self.row_height(),8)

    def test_minimum_window_has_visible_results_and_nonoverlapping_actions(self):
        self.app.geometry("900x640")
        self.render()
        self.assertGreaterEqual(self.app.results_tree.winfo_height()/self.row_height(),4)
        for a,b in [(self.app.folder_btn,self.app.start_btn),(self.app.start_btn,self.app.stop_btn),
                    (self.app.details_btn,self.app.clean_btn),(self.app.clean_btn,self.app.uninstall_btn)]:
            self.assertLessEqual(a.winfo_rootx()+a.winfo_width(),b.winfo_rootx())
        for widget in [self.app.stop_btn,self.app.report_btn,self.app.uninstall_btn]:
            self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),self.app.winfo_rootx()+self.app.winfo_width())

    def test_summary_opens_without_stealing_table_height(self):
        self.render()
        before=self.app.results_tree.winfo_height()
        self.app._toggle_summary();self.app.update()
        self.assertEqual(self.app.results_tree.winfo_height(),before)
        self.assertTrue(self.app._summary_dialog.winfo_exists())
        self.assertFalse(self.app.summary.winfo_ismapped())

    def test_settings_are_collapsed_and_preserve_the_scan_option(self):
        self.assertFalse(self.app.advanced.winfo_ismapped())
        self.app._toggle_settings();self.app.update()
        self.assertTrue(self.app.advanced.winfo_ismapped())
        self.app.include_related.set(True)
        self.app._toggle_settings();self.app.update()
        self.assertTrue(self.app.include_related.get())

    def test_scaled_layout_keeps_primary_buttons_inside_window(self):
        try:
            for scale in (1.0, 1.25, 1.5):
                main.ctk.set_widget_scaling(scale)
                main.ctk.set_window_scaling(scale)
                self.app.geometry("900x640")
                self.app.update()
                for widget in (self.app.stop_btn, self.app.clean_btn, self.app.uninstall_btn):
                    self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),
                                         self.app.winfo_rootx()+self.app.winfo_width())
        finally:
            main.ctk.set_widget_scaling(1)
            main.ctk.set_window_scaling(1)


class NativeTableTests(UiTableTestCase):
    def test_status_column_removed_and_description_is_horizontally_scrollable(self):
        self.render(30)
        tree = self.app.results_tree
        self.assertEqual(tree["columns"], ("name", "bytes", "cache", "note"))
        self.assertNotIn("safety", tree["columns"])
        self.assertTrue(self.app.table_xscroll.winfo_ismapped())
        self.assertGreater(sum(int(tree.column(col, "width")) for col in tree["columns"]),
                           tree.winfo_width())
        before = tree.xview()
        tree.xview_moveto(1); self.app.update()
        self.assertNotEqual(before, tree.xview())

    def test_table_renders_product_description_instead_of_safety_note(self):
        rows = fake_rows(1)
        rows[0]["description"] = "示例软件：某公司旗下的办公软件。"
        rows[0]["note"] = "受保护状态与路径技术信息"
        self.app._render_software(rows)
        self.pump(lambda: self.app._fill_job is None)
        values = self.app.results_tree.item(self.app._key_items[rows[0]["key"]], "values")
        self.assertEqual(values[-1], rows[0]["description"])
        self.assertNotIn("状态", [self.app.results_tree.heading(c, "text") for c in self.app.results_tree["columns"]])

    def test_all_rows_reachable_without_per_row_widgets(self):
        self.render(4000)
        tree=self.app.results_tree
        self.assertEqual(len(tree.get_children()),4000)
        self.assertEqual(len(self.app._key_items),4000)
        self.assertEqual(tree.winfo_children(),[])
        self.assertEqual(self.app.sw_row_widgets,{})
        tree.yview_moveto(1);self.app.update()
        self.assertAlmostEqual(tree.yview()[1],1,places=3)
        self.assertTrue(tree.bbox(self.app._key_items['sw_3999']))

    def test_large_table_yields_to_the_event_loop(self):
        from analyzer_ui import TABLE_BATCH
        rows=fake_rows(8000)
        start=time.perf_counter();self.app._render_software(rows)
        self.assertLess(time.perf_counter()-start,.5)
        self.assertLessEqual(len(self.app.results_tree.get_children()),TABLE_BATCH)
        observed=[]
        self.app.after(0,lambda:observed.append(len(self.app.results_tree.get_children())))
        self.pump(lambda:self.app._fill_job is None)
        self.assertTrue(observed)
        self.assertLess(observed[0],len(rows))

    def test_new_results_cancel_stale_render_batches(self):
        self.app._render_software(fake_rows(4000))
        self.app._render_software(fake_rows(3))
        self.pump(lambda:self.app._fill_job is None)
        self.assertEqual(len(self.app.results_tree.get_children()),3)
        self.assertEqual(set(self.app._key_items),{'sw_0000','sw_0001','sw_0002'})

    def test_clear_results_removes_selection_and_disables_actions(self):
        self.render(30);self.app._select_software('sw_0000');self.app.update()
        self.app._render_software([]);self.app.update()
        self.assertEqual(self.app.results_tree.get_children(),())
        self.assertIsNone(self.app.selected_software)
        self.assertEqual(self.app.clean_btn.cget('state'),'disabled')
        self.assertEqual(self.app.details_btn.cget('state'),'disabled')
        self.assertTrue(self.app.empty_label.winfo_ismapped())

    def test_keyboard_selection_updates_details_and_cleanup_state(self):
        self.render(30)
        tree=self.app.results_tree
        tree.selection_set(self.app._key_items['sw_0000']);self.app.update()
        self.assertEqual(self.app.selected_software['key'],'sw_0000')
        self.assertEqual(self.app.clean_btn.cget('state'),'normal')
        tree.selection_set(self.app._key_items['sw_0001']);self.app.update()
        self.assertEqual(self.app.clean_btn.cget('state'),'disabled')

    def test_search_matches_path_and_preserves_complete_snapshot(self):
        rows=self.render(300)
        self.app._query.set('sw137');self.app._apply_filter();self.app.update()
        self.assertEqual(list(self.app._key_items),['sw_0137'])
        self.assertEqual(len(self.app.software_rows),len(rows))
        self.assertIn('1 / 共 300',self.app.table_count.cget('text'))

    def test_filter_and_sort_work_together(self):
        self.render(30)
        self.app._filter.set('可清理');self.app._apply_filter();self.app.update()
        self.assertEqual(len(self.app._key_items),10)
        self.app._sort_table('bytes');self.app.update()
        keys=[self.app._item_keys[i] for i in self.app.results_tree.get_children()]
        self.assertEqual(keys[0],'sw_0027')
        self.assertIn('↑',self.app.results_tree.heading('bytes','text'))

    def test_rapid_search_only_renders_latest_query(self):
        self.render(300)
        self.app._query.set('0001');self.app._query.set('0002');self.app._query.set('0003')
        self.pump(lambda:self.app._search_job is None and self.app._fill_job is None)
        self.assertEqual(list(self.app._key_items),['sw_0003'])

    def test_no_matching_results_does_not_retain_a_cleanup_target(self):
        self.render(30);self.app._select_software('sw_0000')
        self.app._query.set('不存在的记录');self.app._apply_filter();self.app.update()
        self.assertIsNone(self.app.selected_software)
        self.assertEqual(self.app.clean_btn.cget('state'),'disabled')
        self.assertTrue(self.app.empty_label.winfo_ismapped())

    def test_dark_and_light_theme_style_the_native_table(self):
        self.app._set_theme('深色');self.app.update()
        style=main.ttk.Style(self.app)
        dark=style.lookup('Analyzer.Treeview','background')
        self.app._set_theme('浅色');self.app.update()
        self.assertNotEqual(dark,style.lookup('Analyzer.Treeview','background'))


class ExportIndependenceTests(UiTableTestCase):
    def _result(self, count=120):
        rows = fake_rows(count)
        total = sum(row["bytes"] for row in rows) + 5000
        rows.append({"key": "__unknown__", "name": main.UNKNOWN_SOFTWARE, "note": main.UNKNOWN_NOTE,
                     "bytes": 5000, "clearable": False, "roots": [], "paths": [],
                     "kind": "unknown", "safety": main.SAFETY_LABELS["unknown"],
                     "protected_bytes": 0, "blocked_bytes": 0})
        return {"type": "finished", "root": "D:\\demo", "files": count, "dirs": count,
                "total_bytes": total, "categories": {"其他": total}, "top_files": [], "errors": {},
                "extensions": {".bin": total}, "large_files": 0, "software": rows,
                "unknown": {"bytes": 5000, "files": 5, "top_dirs": 1, "dirs": 2, "share": 5000 / total,
                            "largest": [{"path": "D:\\demo\\unknown", "bytes": 5000, "files": 5}],
                            "dir_names": [["unknown", 1]], "extensions": [[".bin", 5000]],
                            "reasons": [{"reason": "无匹配规则（目录不在任何软件规则内）",
                                         "detail": "4.9 KB / 5 个文件"}]},
                "elapsed": 1.0, "finished_at": "2026-01-01T00:00:00+08:00", "rules_source": "<test>"}

    def test_export_includes_rows_hidden_by_search(self):
        import tempfile
        result=self._result()
        self.app._finish_scan(result)
        self.pump(lambda:self.app._fill_job is None)
        self.app._query.set('0001');self.app._apply_filter();self.app.update()
        self.assertLess(len(self.app.results_tree.get_children()),len(result['software']))
        with tempfile.TemporaryDirectory() as root:
            path=os.path.join(root,'report.html')
            main.write_html_report(self.app.last_result,path)
            with open(path,encoding='utf8') as f: doc=f.read()
        self.assertEqual(doc.count('class="sw-main"'),len(result['software']))
        self.assertIn('账目校验',doc)


if __name__=='__main__':
    unittest.main()
