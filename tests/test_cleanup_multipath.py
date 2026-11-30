"""《修复3.md》§1.3 验收测试：同一软件分散在多个目录时，一次清理覆盖全部合格缓存。

场景（全部在临时目录里，绝不触碰真实用户数据）：
  * 示例软件有 3 个分散的缓存位置（其中一个模拟“扫描时没被记录到”）；
  * 1 个受保护的用户配置目录；
  * 1 个删除必定失败的文件（模拟被占用/权限不足）。

验收点：
  * 一次清理处理全部合格缓存，而不是只处理第一条路径；
  * 保护目录与其内容完整保留；
  * 缓存根目录本身保留（只清空内容）；
  * 单个失败不阻断其他路径，且如实记录；
  * 清理后按重算结果更新该条目的占用（不是对旧数字做减法）；
  * 确认弹窗列出的清单与实际执行的删除目标完全一致。
"""
import os
import queue
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

try:
    import customtkinter  # noqa: F401
except ImportError:                                    # pragma: no cover
    import types
    fake_ctk = types.ModuleType("customtkinter")
    fake_ctk.CTk = object
    fake_ctk.CTkFont = lambda *args, **kwargs: None
    fake_ctk.set_appearance_mode = lambda *args, **kwargs: None
    fake_ctk.set_default_color_theme = lambda *args, **kwargs: None
    sys.modules["customtkinter"] = fake_ctk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402

ENV_VAR = "LDA_MULTIPATH_ROOT"
CACHE_DIRS = ("CacheA", "CacheB", "CacheC")
CONFIG_BYTES = 500
LOCKED_NAME = "locked.bin"
LOCKED_BYTES = 700


def write_file(path, size):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"x" * size)
    return path


class MultiLocationCleanupTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="lda_multipath_")
        os.environ[ENV_VAR] = self.root
        self.addCleanup(self._cleanup)
        # 所有消息框都必须拦下：真实弹窗是模态的，会把无人值守的测试运行卡死。
        self.messages = {}
        for name in ("showinfo", "showwarning", "showerror"):
            patcher = mock.patch.object(main.messagebox, name)
            self.messages[name] = patcher.start()
            self.addCleanup(patcher.stop)
        for name, size in (("CacheA", 3000), ("CacheB", 2000), ("CacheC", 1000)):
            write_file(self.path(name, f"{name}.bin"), size)
        write_file(self.path("Config", "Config.bin"), CONFIG_BYTES)
        # 被占用/删不掉的文件：删除时必然失败，用于验证单点失败不阻断其余路径。
        self.locked = write_file(self.path("CacheA", LOCKED_NAME), LOCKED_BYTES)
        self.rules = self._rules()

    def _cleanup(self):
        os.environ.pop(ENV_VAR, None)
        shutil.rmtree(self.root, ignore_errors=True)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def _rules(self):
        document = {"rules": [{
            "id": "demo_sw", "software": "演示软件（多缓存位置）",
            "note": "演示用的多目录缓存软件；用户配置目录受保护",
            "paths": [
                {"path": self.path("CacheA"), "type": "cache", "label": "缓存 A"},
                {"path": self.path("CacheB"), "type": "cache", "label": "缓存 B"},
                {"path": self.path("CacheC"), "type": "cache", "label": "缓存 C"},
                {"path": self.path("Config"), "type": "protected", "label": "用户配置"},
            ]}], "protect_patterns": []}
        parsed, patterns = main.parse_rules_document(document)
        return main.SoftwareRules(parsed, patterns, source="<test>")

    def _scan(self):
        events = queue.Queue()
        main.scandir_walk(self.root, threading.Event(), events, rules=self.rules)
        terminal = None
        while True:
            try:
                item = events.get_nowait()
            except queue.Empty:
                break
            if item.get("type") != "progress":
                terminal = item
        return terminal

    def _row(self, drop_cache_c=False):
        """跑一次真实扫描取该软件的表格行；可模拟“扫描时漏掉一处缓存”。"""
        terminal = self._scan()
        rows = main.build_software_rows(self.rules, terminal["software_entries"],
                                       terminal["software_protected"],
                                       terminal["software_roots"], 0)
        row = next(item for item in rows if item["key"] == "demo_sw")
        # 三个缓存目录都归集到同一条记录；受保护的配置目录不计入可清理量。
        self.assertEqual(row["bytes"], sum(int(os.path.getsize(self.path(name, f"{name}.bin")))
                                          for name in CACHE_DIRS)
                         + (LOCKED_BYTES if os.path.exists(self.locked) else 0) + CONFIG_BYTES)
        self.assertEqual(row["blocked_bytes"], CONFIG_BYTES)
        self.assertEqual(row["clearable"], True)
        if drop_cache_c:
            dropped = os.path.normpath(self.path("CacheC"))
            row = dict(row, roots=[item for item in row["roots"]
                                   if os.path.normpath(item) != dropped])
        return row

    def _app(self, row):
        return _MultiPathApp(self.rules, row, self.root)

    def _planned_roots(self, app):
        return {os.path.normpath(plan["root"]) for plan in app.plans}

    # --- 核心：一次清理覆盖该软件的全部合格缓存 -------------------------------
    def test_one_click_cleans_every_cache_location_not_only_the_first(self):
        app = self._app(self._row())                       # 三处都在扫描结果里
        main.DiskAnalyzerApp.one_click_clean(app)
        self.assertEqual(self._planned_roots(app),
                         {os.path.normpath(self.path(name)) for name in CACHE_DIRS})
        for name in ("CacheB", "CacheC"):
            self.assertFalse(os.path.exists(self.path(name, f"{name}.bin")), name)
        self.assertFalse(os.path.exists(self.path("CacheA", "CacheA.bin")))
        self.assertEqual(self.messages["showwarning"].call_count, 0)

    def test_a_cache_location_missing_from_the_scan_is_still_cleaned(self):
        # 扫描结果里少了 CacheC，但规则声明过、磁盘上也存在 → 必须补进本次清理。
        row = self._row(drop_cache_c=True)
        self.assertNotIn(os.path.normpath(self.path("CacheC")),
                         {os.path.normpath(item) for item in row["roots"]})
        app = self._app(row)
        main.DiskAnalyzerApp.one_click_clean(app)
        self.assertIn(os.path.normpath(self.path("CacheC")), self._planned_roots(app))
        self.assertFalse(os.path.exists(self.path("CacheC", "CacheC.bin")))
        self.assertTrue(os.path.isdir(self.path("CacheC")))      # 缓存根目录保留

    def test_protected_config_directory_survives_completely(self):
        app = self._app(self._row(drop_cache_c=True))
        main.DiskAnalyzerApp.one_click_clean(app)
        self.assertTrue(os.path.isfile(self.path("Config", "Config.bin")))
        self.assertNotIn(os.path.normpath(self.path("Config", "Config.bin")), app.deleted)
        self.assertNotIn(os.path.normpath(self.path("Config", "Config.bin")), app.manifest)

    def test_cache_root_folders_themselves_are_preserved(self):
        app = self._app(self._row(drop_cache_c=True))
        main.DiskAnalyzerApp.one_click_clean(app)
        for name in CACHE_DIRS + ("Config",):
            self.assertTrue(os.path.isdir(self.path(name)), name)

    def test_one_failing_file_does_not_block_the_other_paths(self):
        app = self._app(self._row(drop_cache_c=True))
        main.DiskAnalyzerApp.one_click_clean(app)
        # 失败的那个文件仍在磁盘上，且被如实记入失败清单。
        self.assertTrue(os.path.isfile(self.locked))
        self.assertEqual([os.path.basename(item.split("：")[0]) for item in app.failed],
                         [LOCKED_NAME])
        # 其余两个缓存位置照常清空，失败的目标只剩那一个删不掉的文件。
        self.assertEqual(sorted(os.listdir(self.path("CacheB"))), [])
        self.assertEqual(sorted(os.listdir(self.path("CacheC"))), [])
        self.assertEqual(sorted(os.listdir(self.path("CacheA"))), [LOCKED_NAME])

    def test_refresh_recomputes_the_row_by_key_instead_of_subtracting(self):
        app = self._app(self._row(drop_cache_c=True))
        main.DiskAnalyzerApp.one_click_clean(app)
        rows = [item for item in app.software_rows if item["key"] == "demo_sw"]
        self.assertEqual(len(rows), 1, "重算后该软件必须仍然只有一条记录")
        row = rows[0]
        # 清理后只剩“删不掉的那个文件”700 B；受保护配置 500 B 完整保留且不计入缓存。
        self.assertEqual(row["bytes"], LOCKED_BYTES + CONFIG_BYTES)
        self.assertEqual(row["cache_bytes"], LOCKED_BYTES)
        self.assertEqual(row["blocked_bytes"], CONFIG_BYTES)
        self.assertEqual(row["name"], "演示软件（多缓存位置）")
        self.assertIn(main.format_size(LOCKED_BYTES), app.summary)

    def test_row_is_disabled_when_no_cleanable_cache_is_left(self):
        os.remove(self.locked)                             # 这次没有删不掉的文件
        app = self._app(self._row(drop_cache_c=True))
        main.DiskAnalyzerApp.one_click_clean(app)
        row = next(item for item in app.software_rows if item["key"] == "demo_sw")
        # 缓存已清空：这一行只剩受保护的配置（500 B），安全等级随之变成受保护（只读）。
        self.assertEqual(row["bytes"], CONFIG_BYTES)
        self.assertEqual(row["kind"], "protected")
        self.assertEqual(row["safety"], main.SAFETY_LABELS["protected"])
        self.assertEqual(row["blocked_bytes"], CONFIG_BYTES)
        self.assertFalse(row["clearable"])
        self.assertEqual(app.clean_btn.state, "disabled")
        self.assertIn("未发现可安全清理的缓存", app.clean_hint.text)

    def test_dialog_manifest_matches_the_paths_that_are_actually_deleted(self):
        app = self._app(self._row(drop_cache_c=True))
        main.DiskAnalyzerApp.one_click_clean(app)
        self.assertTrue(app.deleted, "测试必须先真的删掉文件")
        for path in app.deleted:
            self.assertIn(os.path.normpath(path), app.manifest, f"执行了却没列进清单：{path}")
        # 每个计划目标都出现在清单里，且清单里没有被列为“保留”的目标。
        for plan in app.plans:
            self.assertIn(os.path.normpath(plan["root"]), app.manifest)
        self.assertNotIn("[保留]", app.manifest)
        # 弹窗清单与实际计划来自同一份数据：文件数一致。
        self.assertEqual(app.manifest.count("          - "), app.planned_files)

    def test_no_valid_cache_path_at_all_is_refused_with_a_clear_hint(self):
        row = dict(self._row(), roots=[])
        # 规则声明过但磁盘上确实不存在（且扫描也没命中）→ 不得凭空加入删除清单。
        for name in CACHE_DIRS:
            shutil.rmtree(self.path(name))
        app = self._app(row)
        main.DiskAnalyzerApp.one_click_clean(app)
        self.assertEqual(app.plans, [])
        self.assertEqual(app.deleted, [])
        self.assertIn("未发现可安全清理的缓存", app.clean_hint.text)
        self.assertEqual(self.messages["showwarning"].call_count, 1)
        self.assertTrue(os.path.isfile(self.path("Config", "Config.bin")))


class _MultiPathApp:
    """替身：只拦截弹窗与 Shell 删除；计划、执行、复核、重算都走真实代码。"""

    def __init__(self, rules, row, scan_root):
        self.rules = rules
        self.selected_software = row
        self.worker = None
        self.last_result = {"root": scan_root, "software": [row]}
        self.cancel_event = threading.Event()
        self.plans = []
        self.planned_files = 0
        self.manifest = ""
        self.deleted = []
        self.failed = []
        self.software_rows = [row]
        self.sw_row_widgets = {row["key"]: [_Recorder() for _ in range(3)]}
        self.clean_btn = _Recorder()
        self.clean_hint = _Recorder()
        self.summary = ""

    def _submit_job(self, work, done, text):
        # Deterministic executor; production uses the background thread + queue.
        done(work())

    def _finish_scan(self, result):
        self.last_result = result
        self._render_software(result["software"])
        self._set_headline(main.build_aggregate_view(result))
        row = next((r for r in result["software"] if r.get("clearable")), None)
        self._select_software(row["key"] if row else None)
        self.summary = main.format_size(main.build_aggregate_view(result)["clearable_bytes"])

    # 弹窗：记录真实的清单文本，直接返回“移入回收站”。
    def _show_cleanup_dialog(self, row, plans, skipped):
        self.plans = list(plans)
        self.planned_files = sum(len(plan["files"]) for plan in plans)
        self.manifest = main._cleanup_manifest(plans, skipped)
        return "recycle"

    # 执行：走真实的 _execute_cleanup，只把 Shell 删除换成替身，便于记录与制造失败。
    def _execute_cleanup(self, row, plans, use_recycle_bin, targets=None):
        real_clean = main.clean_cache_root

        def recorded(plan, recycle, rules, scan_root, logger=None):
            outcome = real_clean(plan, recycle, rules, scan_root, logger)
            self.failed.extend(outcome["failed"])
            return outcome

        def fake_delete(path):
            if os.path.basename(path) == LOCKED_NAME:
                return False, "被占用：演示用的必然失败"
            os.remove(path)
            self.deleted.append(os.path.normpath(path))
            return True, ""

        with mock.patch.object(main, "clean_cache_root", recorded), \
                mock.patch.object(main, "send_to_recycle_bin", fake_delete):
            main.DiskAnalyzerApp._execute_cleanup(self, row, plans, use_recycle_bin, targets)

    # 真实类里的界面方法：替身只记录，不建窗口。
    def _render_software(self, rows):
        self.software_rows = list(rows)

    def _refresh_after_cleanup(self, row, mode, targets=None):
        return main.DiskAnalyzerApp._refresh_after_cleanup(self, row, mode, targets)

    def _set_headline(self, view):
        self.headline = view

    def _set_summary(self, text):
        self.summary = text

    def _select_software(self, key):
        row = next((item for item in self.software_rows if item["key"] == key), None)
        self.selected_software = row
        name = row["name"] if row else ""
        if row is not None and row["clearable"] and row["roots"]:
            self.clean_btn.configure(state="normal")
            self.clean_hint.configure(text=f"已选择：{name}｜命中 {len(row['roots'])} 处缓存根目录")
        else:
            self.clean_btn.configure(state="disabled")
            self.clean_hint.configure(text=f"已选择：{name}｜未发现可安全清理的缓存（清理按钮已禁用）。")


class _Recorder:
    def __init__(self):
        self.state = None
        self.text = None
        self.fg_color = None

    def configure(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


if __name__ == "__main__":
    unittest.main()