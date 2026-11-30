"""Review regressions: independent fixtures, never touch user caches/uninstallers."""
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main


class ReviewRegressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="lda_review_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, size):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return str(path)

    def rules(self, entries, patterns=()):
        return main.SoftwareRules([{"id": "demo", "software": "Demo", "paths": [
            {"path": str(self.root / path), "type": kind, "label": kind}
            for path, kind in entries]}], list(patterns))

    def scan(self, rules, primary=None, extras=()):
        primary = str(primary or self.root)
        return main.rescan_snapshot(primary, [primary, *extras], rules)

    def test_protected_and_forbidden_children_excluded_from_plan_and_execution(self):
        cache = self.write("App/Cache/ok.bin", 100)
        kept = self.write("App/Cache/Keep/important.dat", 200)
        forbidden = self.write("App/Cache/Forbidden/important.dat", 300)
        rules = self.rules([("App/Cache", "cache"), ("App/Cache/Keep", "protected"),
                            ("App/Cache/Forbidden", "forbidden")])
        result = self.scan(rules)
        self.assertEqual(result["software"][0]["bytes"], 600)
        self.assertEqual(result["software"][0]["cache_bytes"], 100)
        plans, _ = main.collect_cleanup_plan([str(self.root / "App/Cache")], rules, str(self.root))
        self.assertEqual(plans[0]["files"], [cache])
        self.assertEqual(plans[0]["bytes"], 100)
        # Inject stale/invalid plan entries; execution must re-check them too.
        plans[0]["files"] = [kept, forbidden]
        with patch.object(main, "send_to_recycle_bin") as remove:
            outcome = main.clean_cache_root(plans[0], True, rules, str(self.root))
        remove.assert_not_called()
        self.assertEqual(len(outcome["skipped"]), 4)  # 2 plan files + 2 blocked directories

    def test_other_software_protection_also_blocks_parent_cache(self):
        self.write("Cache/Other/data.bin", 200)
        rules = main.SoftwareRules([
            {"id": "a", "software": "A", "paths": [{"path": str(self.root/"Cache"), "type": "cache"}]},
            {"id": "b", "software": "B", "paths": [{"path": str(self.root/"Cache/Other"), "type": "protected"}]}], [])
        plans, _ = main.collect_cleanup_plan([str(self.root/"Cache")], rules, str(self.root))
        self.assertEqual(plans[0]["files"], [])

    def test_reparse_ancestor_blocks_stale_plan_without_deletion(self):
        self.write("App/Cache/data.bin", 100)
        rules = self.rules([("App/Cache", "cache")])
        plans, _ = main.collect_cleanup_plan([str(self.root/"App/Cache")], rules, str(self.root))
        original = os.lstat
        def changed(path, *args, **kwargs):
            value = original(path, *args, **kwargs)
            if str(path).rstrip("\\").endswith("App"):
                return types.SimpleNamespace(st_mode=value.st_mode, st_file_attributes=0x400)
            return value
        with patch.object(main.os, "lstat", side_effect=changed), patch.object(main, "send_to_recycle_bin") as remove:
            outcome = main.clean_cache_root(plans[0], True, rules, str(self.root))
        remove.assert_not_called()
        self.assertTrue(outcome["failed"])

    def test_plan_cannot_delete_file_outside_approved_root(self):
        self.write("App/Cache/data.bin", 100)
        outsider = self.write("Personal/important.txt", 200)
        rules = self.rules([("App/Cache", "cache")])
        plans, _ = main.collect_cleanup_plan([str(self.root/"App/Cache")], rules, str(self.root))
        plans[0]["files"] = [outsider]
        with patch.object(main, "send_to_recycle_bin") as remove:
            main.clean_cache_root(plans[0], True, rules, str(self.root))
        remove.assert_not_called()

    def test_parent_supplement_does_not_duplicate_child(self):
        self.write("App/GPUCache/a.bin", 100)
        self.write("App/app.bin", 200)
        rules = self.rules([("App", "protected"), ("App/GPUCache", "cache")])
        primary = str(self.root/"App/GPUCache")
        extras = main.supplement_scan_roots(rules, primary)
        self.assertEqual(extras, [str(self.root/"App")])
        result = self.scan(rules, primary, extras)
        self.assertEqual((result["files"], result["total_bytes"]), (2, 300))
        self.assertEqual(result["root"], primary)
        self.assertEqual(result["traversal_roots"], extras)
        self.assertEqual(result["directory_sizes"][str(self.root/"App")], 300)

    def test_protected_only_cache_row_survives_and_balances(self):
        self.write("App/Cache/History", 1234)
        rules = self.rules([("App/Cache", "cache")], ["*\\History"])
        result = self.scan(rules)
        row = result["software"][0]
        self.assertEqual((row["bytes"], row["cache_bytes"], row["blocked_bytes"]), (1234, 0, 1234))
        self.assertFalse(row["clearable"])
        self.assertEqual(main.build_aggregate_view(result)["accounted_bytes"], 1234)
        self.assertEqual(row["paths"][0]["bytes"], 1234)
        self.assertTrue(row["paths"][0]["scanned"])

    def test_directory_protection_pattern_also_protects_descendants_during_scan(self):
        self.write("App/Cache/Vault/keep.bin", 700)
        self.write("App/Cache/ok.bin", 100)
        rules = self.rules([("App/Cache", "cache")], ["*\\Vault"])
        row = self.scan(rules)["software"][0]
        self.assertEqual((row["bytes"], row["cache_bytes"]), (800, 100))
        plans, _ = main.collect_cleanup_plan([str(self.root/"App/Cache")], rules, str(self.root))
        self.assertEqual(plans[0]["bytes"], row["cache_bytes"])

    def test_total_sort_and_three_way_accounting(self):
        self.write("App/app.bin", 9000)
        self.write("App/GPUCache/a.bin", 1000)
        self.write("Unknown/other.bin", 5000)
        rules = self.rules([("App", "protected"), ("App/GPUCache", "cache")])
        result = self.scan(rules)
        self.assertEqual(result["software"][0]["key"], "demo")
        self.assertEqual(result["software"][0]["bytes"], 10000)
        view = main.build_aggregate_view(result)
        # 测试根位于系统临时目录，未归属软件的 5000 字节会正确归为受保护的临时数据。
        self.assertEqual((view["clearable_bytes"], view["protected_bytes"], view["unknown_bytes"]),
                         (1000, 14000, 0))
        self.assertEqual(view["accounted_bytes"], 15000)

    def test_full_reconciliation_refreshes_counts_categories_and_directory_totals(self):
        cache = self.write("App/Cache/a.bin", 1000)
        self.write("App/install.bin", 9000)
        rules = self.rules([("App", "protected"), ("App/Cache", "cache")])
        before = self.scan(rules)
        os.remove(cache)  # only this fixture
        after = self.scan(rules)
        self.assertEqual((before["files"], after["files"]), (2, 1))
        self.assertEqual(after["total_bytes"], 9000)
        self.assertEqual(sum(after["categories"].values()), 9000)
        self.assertEqual(after["directory_sizes"][str(self.root)], 9000)
        self.assertEqual(main.build_aggregate_view(after)["accounted_bytes"], 9000)

    def test_failed_primary_is_not_hidden_by_successful_extra(self):
        self.write("Extra/data.bin", 100)
        result = self.scan(self.rules([]), self.root/"Missing", [str(self.root/"Extra")])
        self.assertEqual(result["type"], "failed")
        self.assertIn("FileNotFoundError", result["error"])

    def test_classification_is_independent_of_selected_folder(self):
        path = r"C:\Windows\System32\sample.bin"
        for root in ["C:\\", r"C:\Windows", r"C:\Windows\System32"]:
            self.assertEqual(main.category_for(path, root), "系统文件")
        self.assertEqual(main.category_for(r"D:\projects\Windows\sample.bin", r"D:\projects"), "其他")
        self.assertEqual(main.category_for(r"D:\projects\pagefile.sys", r"D:\projects"), "应用软件")

    def test_report_equation_contains_all_protected_bytes_and_scope(self):
        self.write("App/a.bin", 9000)
        result = self.scan(self.rules([("App", "protected")]))
        path = str(self.root/"report.html")
        main.write_html_report(result, path)
        text = Path(path).read_text(encoding="utf8")
        self.assertIn("可清理 0 B + 已识别受保护 8.8 KB + 未识别 0 B = 8.8 KB", text)
        self.assertIn("实际扫描范围", text)


class ReviewUiRegressions(unittest.TestCase):
    def setUp(self):
        self.app = main.DiskAnalyzerApp()
        self.addCleanup(self.app.destroy)
        self.app.update()

    def pump(self, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.update()
            if predicate():
                return
            time.sleep(.005)
        self.fail("GUI operation timed out")

    def test_minimum_size_keeps_folder_and_cleanup_separate(self):
        self.app.geometry("940x720")
        self.app.update()
        a,b=self.app.folder_btn,self.app.clean_btn
        # Folder selection and cleanup now occupy different toolbar rows.
        self.assertLessEqual(a.winfo_rooty()+a.winfo_height(), b.winfo_rooty())
        for widget in [a,b,self.app.start_btn,self.app.uninstall_btn]:
            self.assertGreaterEqual(widget.winfo_rootx(),self.app.winfo_rootx())
            self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),self.app.winfo_rootx()+self.app.winfo_width())

    def test_supplement_is_explicit_and_off_by_default(self):
        self.assertFalse(self.app.include_related.get())

    def test_preparation_is_background_and_stop_works(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root,"sample.bin").write_bytes(b"x")
            self.app.drive_menu.set(root)
            entered,release=threading.Event(),threading.Event()
            def collect(rules,*args,**kwargs):
                entered.set()
                release.wait(6)
                return rules
            with patch.object(main,"augment_software_rules",side_effect=collect):
                self.app.start_scan()
                # Full GUI suites can briefly delay worker startup while Tcl destroys
                # windows from earlier cases; this still verifies that work is off-thread.
                self.assertTrue(entered.wait(5))
                self.app.update()
                self.assertTrue(self.app.operation_busy)
                self.app.stop_scan()
                release.set()
                self.pump(lambda:self.app.last_result is not None)
            self.assertEqual(self.app.last_result["type"],"cancelled")
            self.assertFalse(self.app.operation_busy)

    def test_worker_callback_is_delivered_on_ui_thread_and_unlocks_controls(self):
        main_thread=threading.get_ident();observed=[]
        self.app._submit_job(lambda:threading.get_ident(),lambda value:observed.append((value,threading.get_ident())),"test")
        self.pump(lambda:bool(observed))
        self.assertNotEqual(observed[0][0],main_thread)
        self.assertEqual(observed[0][1],main_thread)
        self.assertFalse(self.app.operation_busy)

    def test_path_views_open_without_rescanning(self):
        self.app.last_result={"top_files":[],"directory_sizes":{},"directory_truncated":False}
        self.app.show_directory_usage()
        self.app.show_large_files()
        self.app.update()
        self.assertEqual(len([w for w in self.app.winfo_children() if isinstance(w,main.ctk.CTkToplevel)]),2)


if __name__ == "__main__":
    unittest.main()
