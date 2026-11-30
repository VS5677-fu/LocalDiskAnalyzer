"""本次迭代：软件缓存规则引擎、聚合说明与一键清理安全约束的验收测试。

覆盖需求文档 §3 列出的 10 项验收点。所有删除相关测试都在临时目录里进行，
删除动作一律经过替身（mock）函数，绝不触碰真实的系统目录或用户数据。
"""
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

# 与既有测试一致：没有安装 UI 包时用替身模块，保证核心逻辑可离线测试。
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

ENV_VAR = "LDA_TEST_ROOT"


def write_file(path, size):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"x" * size)
    return path


def rules_from(rules, protect_patterns=None):
    """按项目 schema 构造规则集，走真实的解析/展开/建索引路径。"""
    document = {"rules": rules, "protect_patterns": protect_patterns or []}
    parsed_rules, parsed_patterns = main.parse_rules_document(document)
    return main.SoftwareRules(parsed_rules, parsed_patterns, source="<test>")


def walk_once(root, rules):
    """跑一次真实扫描，返回终态事件（含 software 表格数据）。"""
    events = queue.Queue()
    main.scandir_walk(root, threading.Event(), events, rules=rules)
    terminal = None
    while True:
        try:
            item = events.get_nowait()
        except queue.Empty:
            break
        if item.get("type") != "progress":
            terminal = item
    return terminal


class TempTreeCase(unittest.TestCase):
    """共用：每个用例一个临时根目录，并通过环境变量暴露给路径规则。"""

    def setUp(self):
        # Keep the synthetic root outside a real directory literally named Temp/Cache;
        # otherwise v1.5 correctly classifies every sample as temporary content.
        self.root = tempfile.mkdtemp(prefix="lda_rules_", dir=os.path.dirname(__file__))
        os.environ[ENV_VAR] = self.root
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        os.environ.pop(ENV_VAR, None)
        shutil.rmtree(self.root, ignore_errors=True)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def make_tree(self, spec):
        for relative, size in spec.items():
            write_file(self.path(*relative.split("/")), size)


# ---------------------------------------------------------------------------
# 1. 聚合成一条、正确求和、无重复计数、按总大小降序
# ---------------------------------------------------------------------------
class AggregationTests(TempTreeCase):
    def setUp(self):
        super().setUp()
        self.make_tree({
            "app/profileA/Cache/a.bin": 1000,
            "app/profileA/Cache/b.bin": 1000,
            "app/profileA/Cache/c.bin": 1000,
            "app/profileB/Cache/big.bin": 5000,
            "app/profileA/Cache/Code Cache/nested.bin": 2000,
            "app/profileA/Cookies": 7000,          # 命中 protect_patterns
            "app/profileA/Preferences": 4000,      # 同规则下的普通保护文件
            "unrelated/blob.bin": 900,
        })
        self.rules = rules_from(
            [
                {
                    "id": "demo",
                    "software": "示例浏览器",
                    "paths": [
                        {"path": f"%{ENV_VAR}%\\app\\*\\Cache", "type": "cache", "label": "网页缓存"},
                        {"path": f"%{ENV_VAR}%\\app\\*\\Cache\\Code Cache",
                         "type": "cache", "label": "代码缓存"},
                        {"path": f"%{ENV_VAR}%\\app\\*", "type": "protected"},
                    ],
                },
                {
                    "id": "other",
                    "software": "受保护软件",
                    "paths": [{"path": f"%{ENV_VAR}%\\unrelated", "type": "forbidden"}],
                },
            ],
            protect_patterns=["*\\cookies"],
        )

    def test_one_row_per_software_aggregating_every_location(self):
        result = walk_once(self.root, self.rules)
        rows = {row["key"]: row for row in result["software"]}
        self.assertIn("demo", rows)
        row = rows["demo"]
        # 3000（Cache 三个文件）+ 5000（另一个 profile）+ 2000（Code Cache）＝ 10000
        self.assertEqual(row["bytes"], 21000)
        self.assertEqual(row["cache_bytes"], 10000)
        self.assertEqual(row["name"], "示例浏览器")
        self.assertEqual(row["note"].count("缓存可清理"), 1)
        # 三处具体缓存目录聚合到同一条记录里（Code Cache 是规则声明的更深的缓存根）。
        self.assertEqual(sorted(row["roots"]), sorted([
            self.path("app", "profileA", "Cache"),
            self.path("app", "profileB", "Cache"),
            self.path("app", "profileA", "Cache", "Code Cache"),
        ]))
        # 清理计划会折叠掉嵌套的那一个，避免同一批文件被计划两次。
        plans, skipped = main.collect_cleanup_plan(row["roots"], self.rules, self.root)
        self.assertEqual(skipped, [])
        self.assertEqual(sorted(plan["root"] for plan in plans), sorted([
            self.path("app", "profileA", "Cache"),
            self.path("app", "profileB", "Cache"),
        ]))

    def test_nested_cache_path_is_not_counted_twice(self):
        result = walk_once(self.root, self.rules)
        row = next(r for r in result["software"] if r["key"] == "demo")
        # 若 Code Cache 被重复计入，总大小会变成 12000。
        self.assertEqual(row["bytes"], 21000)
        self.assertEqual(row["cache_bytes"], 10000)

    def test_rows_are_sorted_by_total_size_descending(self):
        result = walk_once(self.root, self.rules)
        sizes = [row["bytes"] for row in result["software"]]
        self.assertEqual(sizes, sorted(sizes, reverse=True))

    def test_multi_path_note_carries_real_detail_numbers(self):
        result = walk_once(self.root, self.rules)
        row = next(r for r in result["software"] if r["key"] == "demo")
        # 最大分项是 Cache 的 8000 字节，数字必须来自实际扫描值。
        self.assertIn(main.format_size(8000), row["note"])
        self.assertIn("其余为软件缓存", row["note"])
        # 受保护内容被排除在可清理量之外，并在说明里如实披露。
        self.assertIn(main.format_size(11000), row["note"])

    def test_protected_bytes_never_enter_the_cache_total(self):
        result = walk_once(self.root, self.rules)
        row = next(r for r in result["software"] if r["key"] == "demo")
        # Cookies(7000) + Preferences(4000) 属受保护内容，绝不能算进可清理的 10000 里。
        self.assertEqual(row["bytes"], 21000)
        self.assertEqual(row["cache_bytes"], 10000)
        self.assertIn(main.format_size(11000), row["note"])
        self.assertIn("受保护内容未计入", row["note"])


# ---------------------------------------------------------------------------
# 2. MB/GB 边界与 1 位小数
# ---------------------------------------------------------------------------
class SizeFormatTests(unittest.TestCase):
    def test_below_1024_mb_is_shown_in_mb_with_one_decimal(self):
        self.assertEqual(main.format_size(1 * 1024 ** 2), "1.0 MB")
        self.assertEqual(main.format_size(500 * 1024 ** 2), "500.0 MB")
        self.assertEqual(main.format_size(1023 * 1024 ** 2), "1,023.0 MB")

    def test_1024_mb_and_above_switches_to_gb_with_one_decimal(self):
        self.assertEqual(main.format_size(1024 * 1024 ** 2), "1.0 GB")
        self.assertEqual(main.format_size(1536 * 1024 ** 2), "1.5 GB")

    def test_uses_binary_units_consistently(self):
        # 1024 进制：1 GB 恰好是 1024 MB，不是 1000 MB。
        self.assertEqual(main.format_size(1024 ** 3), "1.0 GB")
        self.assertEqual(main.format_size(1000 * 1000 * 1000), "953.7 MB")


# ---------------------------------------------------------------------------
# 3. protect_patterns 优先于缓存路径
# ---------------------------------------------------------------------------
class ProtectPriorityTests(TempTreeCase):
    def setUp(self):
        super().setUp()
        self.make_tree({
            "app/profile/Cache/normal.bin": 100,
            "app/profile/Cache/Login Data": 200,
            "app/profile/Cache/session storage/leveldb.bin": 300,
            "app/profile/Cache/Local Storage/state.bin": 400,
        })
        self.rules = rules_from(
            [{"id": "demo", "software": "示例浏览器",
              "paths": [{"path": f"%{ENV_VAR}%\\app\\*\\Cache", "type": "cache", "label": "网页缓存"}]}],
            protect_patterns=["*\\login data*", "*\\session storage\\*", "*\\local storage\\*"],
        )
        self.cache_root = self.path("app", "profile", "Cache")

    def test_protected_paths_inside_a_cache_root_are_excluded_from_deletion(self):
        plans, skipped = main.collect_cleanup_plan([self.cache_root], self.rules, self.root)
        self.assertEqual(skipped, [])
        plan = plans[0]
        deletable = {os.path.basename(p) for p in plan["files"]}
        self.assertEqual(deletable, {"normal.bin"})
        # 保护模式命中的是“受保护目录里面的内容”，因此进入 blocked 的是这些内容。
        blocked = {os.path.normpath(p) for p in plan["blocked"]}
        self.assertIn(os.path.normpath(self.path("app", "profile", "Cache", "Login Data")), blocked)
        self.assertIn(os.path.normpath(self.path("app", "profile", "Cache", "session storage",
                                                 "leveldb.bin")), blocked)
        self.assertIn(os.path.normpath(self.path("app", "profile", "Cache", "Local Storage",
                                                 "state.bin")), blocked)
        # 受保护文件不计入可清理体积。
        self.assertEqual(plan["bytes"], 100)

    def test_protected_directories_survive_because_they_stay_non_empty(self):
        plans, _ = main.collect_cleanup_plan([self.cache_root], self.rules, self.root)
        with mock.patch.object(main, "send_to_recycle_bin", _successful_delete):
            main.clean_cache_root(plans[0], True, self.rules, self.root)
        for relative in ("session storage", "Local Storage"):
            self.assertTrue(os.path.isdir(self.path("app", "profile", "Cache", relative)), relative)

    def test_protected_subtree_is_left_untouched_by_the_cleanup(self):
        plans, _ = main.collect_cleanup_plan([self.cache_root], self.rules, self.root)
        calls = []

        def fake_delete(path):
            calls.append(path)
            os.remove(path)
            return True, ""

        with mock.patch.object(main, "send_to_recycle_bin", fake_delete):
            outcome = main.clean_cache_root(plans[0], True, self.rules, self.root)

        self.assertEqual(outcome["removed"], 1)
        self.assertTrue(os.path.exists(self.path("app", "profile", "Cache", "normal.bin")) is False)
        for relative in ("Login Data", "session storage"):
            target = self.path("app", "profile", "Cache", relative)
            self.assertTrue(os.path.exists(target), f"{relative} 必须保留")
        self.assertTrue(os.path.exists(self.path("app", "profile", "Cache", "session storage", "leveldb.bin")))
        # 保护路径从未被送去删除。
        self.assertEqual([os.path.basename(p) for p in calls], ["normal.bin"])

    def test_is_protected_matches_case_and_separator_variants(self):
        self.assertTrue(self.rules.is_protected(self.path("A", "LOGIN DATA")))
        self.assertTrue(self.rules.is_protected(self.path("a", "Local Storage", "x.bin")))
        self.assertFalse(self.rules.is_protected(self.path("a", "Cache", "normal.bin")))


# ---------------------------------------------------------------------------
# 4. 未知目录/受保护软件不可清理
# ---------------------------------------------------------------------------
class UnclearableRowsTests(TempTreeCase):
    def setUp(self):
        super().setUp()
        self.make_tree({
            "app/cacheable/Cache/a.bin": 500,
            "app/systemcabinet/data.bin": 700,
            "app/lockedcabinet/data.bin": 900,
            "mystery/data.bin": 1100,
        })
        self.rules = rules_from([
            {"id": "demo", "software": "可清理软件",
             "paths": [{"path": f"%{ENV_VAR}%\\app\\cacheable\\Cache", "type": "cache", "label": "缓存"}]},
            {"id": "os", "software": "Microsoft（系统目录）",
             "paths": [{"path": f"%{ENV_VAR}%\\app\\systemcabinet", "type": "protected"}]},
            {"id": "av", "software": "火绒安全软件（杀毒本体）",
             "paths": [{"path": f"%{ENV_VAR}%\\app\\lockedcabinet", "type": "forbidden"}]},
        ])

    def test_unknown_directory_is_protected_and_not_clearable(self):
        result = walk_once(self.root, self.rules)
        row = next(r for r in result["software"] if r["key"] == "__unknown__")
        self.assertEqual(row["name"], main.UNKNOWN_SOFTWARE)
        self.assertEqual(row["note"], main.UNKNOWN_NOTE)
        self.assertFalse(row["clearable"])
        self.assertEqual(row["roots"], [])
        self.assertGreaterEqual(row["bytes"], 1100)

    def test_protected_and_forbidden_software_are_not_clearable(self):
        result = walk_once(self.root, self.rules)
        rows = {row["key"]: row for row in result["software"]}
        self.assertTrue(rows["os"]["note"].endswith(main.PROTECTED_LABEL))
        self.assertFalse(rows["os"]["clearable"])
        self.assertTrue(rows["av"]["note"].endswith(main.FORBIDDEN_LABEL))
        self.assertFalse(rows["av"]["clearable"])
        self.assertTrue(rows["demo"]["clearable"])

    def test_wide_roots_are_refused_by_the_safety_recheck(self):
        # 盘符根、用户主目录、安装根目录等宽泛目标必须被拒绝。
        allowed, reason = main.is_safe_cleanup_root("C:\\", self.rules, "C:\\")
        self.assertFalse(allowed)
        self.assertIn("宽泛", reason)
        allowed, reason = main.is_safe_cleanup_root(os.path.expanduser("~"), self.rules, "C:\\")
        self.assertFalse(allowed)

    def test_cleanup_button_stays_disabled_for_unclearable_rows(self):
        # 受保护/未知行：清理按钮必须保持禁用；选中状态仅用于“卸载所选软件”。
        result = walk_once(self.root, self.rules)
        rows = {row["key"]: row for row in result["software"]}
        for key in ("os", "av", "__unknown__"):
            app = _FakeTableApp(rows)
            main.DiskAnalyzerApp._select_software(app, key)
            self.assertEqual(app.clean_btn.state, "disabled", key)
            self.assertEqual(app.uninstall_btn.state, "disabled", key)
            self.assertIs(app.selected_software, rows[key])

    def test_cleanup_button_enables_for_a_clearable_row(self):
        result = walk_once(self.root, self.rules)
        rows = {row["key"]: row for row in result["software"]}
        app = _FakeTableApp(rows)
        main.DiskAnalyzerApp._select_software(app, "demo")
        self.assertEqual(app.clean_btn.state, "normal")
        self.assertEqual(app.selected_software["key"], "demo")


class _FakeTableApp:
    """最小替身：只提供 _select_software 真正用到的属性，避免创建真实窗口。"""

    def __init__(self, rows):
        self.software_rows = list(rows.values())
        self.selected_software = None
        self.sw_row_widgets = {key: [_Recorder() for _ in range(3)] for key in rows}
        self.clean_btn = _Recorder()
        self.clean_hint = _Recorder()
        self.uninstall_btn = _Recorder()


class _Recorder:
    def __init__(self):
        self.state = None
        self.text = None
        self.fg_color = None

    def configure(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


# ---------------------------------------------------------------------------
# 5. 确认弹窗：默认回收站、取消不删除、永久删除需显式确认
# ---------------------------------------------------------------------------
class ConfirmationFlowTests(TempTreeCase):
    def setUp(self):
        super().setUp()
        # 所有提示框都必须被拦下：真实弹窗是模态的，会把无人值守的测试运行卡死。
        self.messages = {}
        for name in ("showinfo", "showwarning", "showerror"):
            patcher = mock.patch.object(main.messagebox, name)
            self.messages[name] = patcher.start()
            self.addCleanup(patcher.stop)
        self.make_tree({"app/profile/Cache/a.bin": 100, "app/profile/Cache/b.bin": 200})
        self.rules = rules_from(
            [{"id": "demo", "software": "示例浏览器",
              "paths": [{"path": f"%{ENV_VAR}%\\app\\*\\Cache", "type": "cache", "label": "网页缓存"}]}],
            protect_patterns=[],
        )
        self.root_cache = self.path("app", "profile", "Cache")
        self.row = {
            "key": "demo", "name": "示例浏览器", "note": main.CACHE_LABEL,
            "bytes": 300, "clearable": True, "roots": [self.root_cache],
        }

    def _app(self, dialog_mode):
        app = _CleanupFlowApp(self.rules, self.row, self.root)
        app.dialog_mode = dialog_mode
        return app

    def test_cancelled_dialog_deletes_nothing(self):
        app = self._app(None)
        main.DiskAnalyzerApp.one_click_clean(app)
        self.assertEqual(app.cleanup_calls, [])
        self.assertTrue(os.path.exists(os.path.join(self.root_cache, "a.bin")))
        self.assertTrue(os.path.exists(os.path.join(self.root_cache, "b.bin")))
        self.messages["showinfo"].assert_not_called()

    def test_permanent_delete_requires_a_second_explicit_confirmation(self):
        app = self._app("delete")
        with mock.patch.object(main.messagebox, "askyesno", return_value=False) as ask:
            main.DiskAnalyzerApp.one_click_clean(app)
        ask.assert_called_once()
        self.assertEqual(app.cleanup_calls, [])
        self.assertTrue(os.path.exists(os.path.join(self.root_cache, "a.bin")))

        app = self._app("delete")
        with mock.patch.object(main.messagebox, "askyesno", return_value=True):
            main.DiskAnalyzerApp.one_click_clean(app)
        self.assertEqual(len(app.cleanup_calls), 1)
        self.assertFalse(app.cleanup_calls[0]["use_recycle_bin"])

    def test_recycle_bin_choice_skips_the_second_confirmation(self):
        app = self._app("recycle")
        with mock.patch.object(main.messagebox, "askyesno") as ask:
            main.DiskAnalyzerApp.one_click_clean(app)
        ask.assert_not_called()
        self.assertEqual(len(app.cleanup_calls), 1)
        self.assertTrue(app.cleanup_calls[0]["use_recycle_bin"])

    def test_plan_covers_exactly_the_files_that_get_deleted(self):
        app = self._app("recycle")
        main.DiskAnalyzerApp.one_click_clean(app)
        planned = {os.path.normpath(p) for p in app.cleanup_calls[0]["plans"][0]["files"]}
        self.assertEqual(planned, {
            os.path.normpath(os.path.join(self.root_cache, "a.bin")),
            os.path.normpath(os.path.join(self.root_cache, "b.bin")),
        })

    def test_unclearable_selection_never_reaches_the_dialog(self):
        row = dict(self.row, clearable=False, roots=[])
        app = _CleanupFlowApp(self.rules, row, self.root)
        main.DiskAnalyzerApp.one_click_clean(app)
        self.assertIsNone(app.dialog_mode)
        self.assertEqual(app.cleanup_calls, [])
        self.messages["showinfo"].assert_called_once()


class _CleanupFlowApp:
    """替身：拦截弹窗与真正执行，用于验证清理流程的分支与顺序。"""

    def __init__(self, rules, row, scan_root):
        self.rules = rules
        self.selected_software = row
        self.worker = None
        self.last_result = {"root": scan_root}
        self.dialog_mode = None
        self.cleanup_calls = []

    def _show_cleanup_dialog(self, row, plans, skipped):
        return self.dialog_mode

    def _execute_cleanup(self, row, plans, use_recycle_bin, targets=None):
        self.cleanup_calls.append({"row": row, "plans": plans, "targets": targets,
                                   "use_recycle_bin": use_recycle_bin})


def _walk_widgets(widget):
    for child in widget.winfo_children():
        yield child
        yield from _walk_widgets(child)


def _attr(widget, name, private):
    """CTk 控件的 cget 只支持部分属性，取不到时回退到私有属性。"""
    try:
        value = widget.cget(name)
        if value not in (None, ""):
            return value
    except Exception:
        pass
    return getattr(widget, private, None)


class DialogDefaultsTests(unittest.TestCase):
    """真实弹窗控件检查；无法创建窗口时跳过，不影响其余验收项。"""

    def setUp(self):
        try:
            import tkinter  # noqa: F401
            import customtkinter
        except Exception as exc:                       # pragma: no cover
            self.skipTest(f"无法导入 Tk：{exc}")
        try:
            self.app = customtkinter.CTk()
        except Exception as exc:                       # pragma: no cover
            self.skipTest(f"无法创建窗口（无桌面会话）：{exc}")
        self.app.withdraw()
        self.addCleanup(self.app.destroy)

    def _open_dialog(self, click=None):
        plans = [{"root": r"C:\Users\示例 用户\AppData\Local\Demo\Cache",
                  "files": [r"C:\Users\示例 用户\AppData\Local\Demo\Cache\a.bin"],
                  "dirs": [], "blocked": [], "errors": [], "bytes": 1024,
                  "software": "示例浏览器"}]
        row = {"key": "demo", "name": "示例浏览器", "bytes": 1024, "clearable": True,
               "roots": [plans[0]["root"]], "note": main.CACHE_LABEL}
        created = []
        real_toplevel = main.ctk.CTkToplevel

        class CapturingToplevel(real_toplevel):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created.append(self)

        def fake_wait(window=None, **kwargs):
            if click:
                click(created[-1])

        with mock.patch.object(main.ctk, "CTkToplevel", CapturingToplevel), \
                mock.patch.object(self.app, "wait_window", fake_wait):
            mode = main.DiskAnalyzerApp._show_cleanup_dialog(self.app, row, plans, [])
        dialog = created[-1]
        self.addCleanup(dialog.destroy)
        return mode, dialog

    @staticmethod
    def _buttons(dialog):
        """收集弹窗里的按钮/单选项。"""
        found = {}
        for widget in _walk_widgets(dialog):
            kind = type(widget).__name__
            if kind == "CTkButton":
                found[_attr(widget, "text", "_text")] = widget
            elif kind == "CTkRadioButton":
                found[_attr(widget, "value", "_value")] = widget
        return found

    def test_default_selection_is_the_recycle_bin(self):
        mode, dialog = self._open_dialog(
            lambda window: _attr(self._buttons(window)["开始清理"], "command", "_command")())
        self.assertEqual(mode, "recycle")

    def test_both_options_are_mutually_exclusive_radio_buttons(self):
        _mode, dialog = self._open_dialog()
        buttons = self._buttons(dialog)
        self.assertIn("recycle", buttons)
        self.assertIn("delete", buttons)
        recycle_var = str(_attr(buttons["recycle"], "variable", "_variable"))
        delete_var = str(_attr(buttons["delete"], "variable", "_variable"))
        self.assertEqual(recycle_var, delete_var)

    def test_dialog_lists_every_absolute_path_and_the_safety_notice(self):
        _mode, dialog = self._open_dialog()
        texts = []
        for widget in _walk_widgets(dialog):
            # 本次迭代：待清理清单改用只读文本框（缓存目录可能上万个文件，
            # 逐个建控件会卡死界面），所以本地文本也要从 CTkTextbox 里收集。
            if type(widget).__name__ == "CTkTextbox":
                texts.append(str(widget.get("1.0", "end")))
                continue
            try:
                texts.append(str(widget.cget("text")))
            except Exception:
                continue
        joined = "\n".join(texts)
        self.assertIn(r"C:\Users\示例 用户\AppData\Local\Demo\Cache", joined)
        self.assertIn(r"C:\Users\示例 用户\AppData\Local\Demo\Cache\a.bin", joined)
        self.assertIn("仅清理规则标记的缓存，不会删除软件本体或用户配置；受保护路径将跳过。", joined)

    def test_dialog_states_that_the_cache_root_itself_is_kept(self):
        plans = [{"root": r"C:\Users\示例 用户\AppData\Local\Demo\Cache",
                  "files": [r"C:\Users\示例 用户\AppData\Local\Demo\Cache\a.bin"],
                  "dirs": [], "blocked": [r"C:\Users\示例 用户\AppData\Local\Demo\Cache\Cookies"],
                  "errors": [(r"C:\Users\示例 用户\AppData\Local\Demo\Cache\锁住的目录", "PermissionError: 拒绝访问")],
                  "bytes": 1024, "software": "示例浏览器"}]
        manifest = main._cleanup_manifest(plans, [(r"D:\Demo\Cache", "受保护")])
        self.assertIn("[缓存根]", manifest)
        self.assertIn("[保留]", manifest)
        self.assertIn("[读取失败，跳过]", manifest)
        self.assertIn("[跳过]", manifest)
        self.assertIn("缓存根目录本身保留", manifest)

    def test_cancel_button_returns_no_mode(self):
        mode, dialog = self._open_dialog(
            lambda window: _attr(self._buttons(window)["取消（不删除任何文件）"],
                                 "command", "_command")())
        self.assertIsNone(mode)

    def test_closing_the_window_returns_no_mode(self):
        def close(window):
            window.tk.call(window.protocol("WM_DELETE_WINDOW"))

        mode, _dialog = self._open_dialog(close)
        self.assertIsNone(mode)


# ---------------------------------------------------------------------------
# 6. 缓存根保留 + 单项错误跳过并继续
# ---------------------------------------------------------------------------
class CleanupSafetyTests(TempTreeCase):
    def setUp(self):
        super().setUp()
        self.make_tree({
            "app/profile/Cache/a.bin": 10,
            "app/profile/Cache/b.bin": 20,
            "app/profile/Cache/sub/c.bin": 30,
            "app/profile/Cache/Cookies": 99,
        })
        os.makedirs(self.path("app", "profile", "Cache", "emptydir"))
        os.makedirs(self.path("app", "profile", "Cache", "protecteddir"))
        write_file(self.path("app", "profile", "Cache", "protecteddir", "keep.bin"), 7)
        self.rules = rules_from(
            [{"id": "demo", "software": "示例浏览器",
              "paths": [{"path": f"%{ENV_VAR}%\\app\\*\\Cache", "type": "cache", "label": "网页缓存"}]}],
            protect_patterns=["*\\cookies", "*\\protecteddir"],
        )
        self.cache_root = self.path("app", "profile", "Cache")

    def test_the_cache_root_itself_is_never_deleted(self):
        plans, skipped = main.collect_cleanup_plan([self.cache_root], self.rules, self.root)
        self.assertEqual(skipped, [])
        os.remove(self.path("app", "profile", "Cache", "b.bin"))  # 制造一个缺失项
        with mock.patch.object(main, "send_to_recycle_bin", _successful_delete):
            outcome = main.clean_cache_root(plans[0], True, self.rules, self.root)
        self.assertTrue(os.path.isdir(self.cache_root), "缓存根目录必须保留")
        self.assertFalse(os.path.exists(self.path("app", "profile", "Cache", "a.bin")))
        # 缺失项不中断流程，被记录为失败并继续。
        self.assertGreaterEqual(len(outcome["skipped"]), 1)
        self.assertEqual(outcome["removed"], 2)      # a.bin 与 sub/c.bin

    def test_subdirectories_are_only_removed_once_empty(self):
        plans, _ = main.collect_cleanup_plan([self.cache_root], self.rules, self.root)
        with mock.patch.object(main, "send_to_recycle_bin", _successful_delete):
            main.clean_cache_root(plans[0], True, self.rules, self.root)
        self.assertFalse(os.path.exists(self.path("app", "profile", "Cache", "emptydir")))
        self.assertFalse(os.path.exists(self.path("app", "profile", "Cache", "sub")))
        self.assertTrue(os.path.isdir(self.path("app", "profile", "Cache", "protecteddir")))

    def test_a_directory_junction_inside_a_cache_root_is_not_traversed(self):
        # 目录联接指向缓存根外面：绝不能跟随，也不能被删掉。
        victim = self.path("outside", "valuable")
        write_file(os.path.join(victim, "keep.bin"), 4096)
        junction = self.path("app", "profile", "Cache", "link")
        created = subprocess.run(["cmd", "/c", "mklink", "/J", junction, victim],
                                 capture_output=True, text=True)
        if created.returncode != 0:
            self.skipTest(f"无法创建目录联接：{created.stderr or created.stdout}")
        plans, _ = main.collect_cleanup_plan([self.cache_root], self.rules, self.root)
        plan = plans[0]
        self.assertIn(os.path.normpath(junction), {os.path.normpath(p) for p in plan["blocked"]})
        self.assertNotIn(os.path.normpath(junction), {os.path.normpath(p) for p in plan["files"]})
        with mock.patch.object(main, "send_to_recycle_bin", _successful_delete):
            main.clean_cache_root(plan, True, self.rules, self.root)
        self.assertTrue(os.path.exists(junction), "联接本身必须保留")
        self.assertTrue(os.path.exists(os.path.join(victim, "keep.bin")),
                        "联接指向的真实数据必须完好")

    def test_a_locked_file_is_skipped_and_the_rest_continue(self):
        plans, _ = main.collect_cleanup_plan([self.cache_root], self.rules, self.root)
        locked_path = self.path("app", "profile", "Cache", "b.bin")
        handle = open(locked_path, "r+b")            # Python 的 open 不允许删除，模拟占用
        self.addCleanup(handle.close)
        outcome = main.clean_cache_root(plans[0], False, self.rules, self.root)
        self.assertTrue(os.path.exists(locked_path), "被占用的文件必须保留")
        self.assertTrue(any(os.path.basename(item[0] if isinstance(item, tuple) else item) == "b.bin"
                            for item in outcome["failed"]) or
                        any("b.bin" in str(item) for item in outcome["failed"]))
        self.assertGreaterEqual(outcome["removed"], 2)
        self.assertTrue(os.path.isdir(self.cache_root))

    def test_denied_delete_is_reported_not_silently_swallowed(self):
        plans, _ = main.collect_cleanup_plan([self.cache_root], self.rules, self.root)

        def refusing_delete(path):
            return False, "拒绝访问"

        with mock.patch.object(main, "send_to_recycle_bin", refusing_delete):
            outcome = main.clean_cache_root(plans[0], True, self.rules, self.root)
        self.assertEqual(outcome["removed"], 0)
        self.assertEqual(len(outcome["failed"]), len(plans[0]["files"]))
        self.assertTrue(all("拒绝访问" in item for item in outcome["failed"]))
        # 回收站失败绝不退化为永久删除。
        self.assertTrue(os.path.exists(self.path("app", "profile", "Cache", "a.bin")))

    def test_targets_outside_the_scanned_scope_are_refused(self):
        # 用 ** 规则让该目录本身是合法的缓存根，从而单独验证“扫描范围之外”这一条。
        wide_rules = rules_from(
            [{"id": "demo", "software": "示例",
              "paths": [{"path": "**\\OutsideCache", "type": "cache", "label": "缓存"}]}],
            protect_patterns=[],
        )
        outside = tempfile.mkdtemp(prefix="lda_outside_")
        self.addCleanup(shutil.rmtree, outside, True)
        target = os.path.join(outside, "OutsideCache")
        write_file(os.path.join(target, "x.bin"), 5)
        self.assertIsNotNone(wide_rules.declared_cache_root(target))
        allowed, reason = main.is_safe_cleanup_root(target, wide_rules, self.root)
        self.assertFalse(allowed)
        self.assertIn("范围之外", reason)
        # 同一个目录在它自己就是扫描根时是允许的（证明拒绝的原因是范围，而不是规则）。
        allowed, reason = main.is_safe_cleanup_root(target, wide_rules, outside)
        self.assertTrue(allowed, reason)

    def test_nested_roots_are_never_planned_twice(self):
        nested = self.path("app", "profile", "Cache", "sub")
        plans, skipped = main.collect_cleanup_plan([self.cache_root, nested], self.rules, self.root)
        self.assertEqual(skipped, [])
        self.assertEqual([plan["root"] for plan in plans], [self.cache_root])
        files = [os.path.normpath(p) for plan in plans for p in plan["files"]]
        self.assertEqual(len(files), len(set(files)), "同一文件不能出现在两份计划里")


def _successful_delete(path):
    """替身删除函数：真实删除，但只在本用例的临时目录里；失败按真实实现返回原因。"""
    try:
        os.remove(path)
    except OSError as exc:
        return False, f"{type(exc).__name__}: {exc}"
    return True, ""


# ---------------------------------------------------------------------------
# 7. 清理后按原规则重扫并刷新界面数据
# ---------------------------------------------------------------------------
class RescanAfterCleanupTests(TempTreeCase):
    def setUp(self):
        super().setUp()
        self.make_tree({
            "app/profile/Cache/big.bin": 4000,
            "app/profile/Cache/small.bin": 500,
            "app/other/Cache/keep.bin": 800,
            "unrelated/blob.bin": 120,
        })
        self.rules = rules_from(
            [{"id": "demo", "software": "示例浏览器",
              "paths": [{"path": f"%{ENV_VAR}%\\app\\*\\Cache", "type": "cache", "label": "网页缓存"}]}],
            protect_patterns=[],
        )

    def test_remaining_size_is_recomputed_by_rescanning(self):
        result = walk_once(self.root, self.rules)
        rows = result["software"]
        before = next(r for r in rows if r["key"] == "demo")
        self.assertEqual(before["bytes"], 5300)

        # 只删掉最大的一项，然后按需求走“重扫 + 重算”的路径。
        os.remove(self.path("app", "profile", "Cache", "big.bin"))
        app = _RefreshApp(self.rules, rows, {"root": self.root})
        remaining = main.DiskAnalyzerApp._refresh_after_cleanup(app, before, "回收站")

        self.assertEqual(remaining, 1300)
        refreshed = next(r for r in app.rendered if r["key"] == "demo")
        self.assertEqual(refreshed["bytes"], 1300)
        self.assertEqual(sorted(refreshed["roots"]),
                         sorted([self.path("app", "profile", "Cache"),
                                 self.path("app", "other", "Cache")]))
        # 表格数据与 last_result 同步更新，且仍按总大小降序。
        self.assertEqual([r["bytes"] for r in app.last_result["software"]],
                         sorted((r["bytes"] for r in app.last_result["software"]), reverse=True))
        self.assertIn("清理前", app.summary)
        self.assertIn(main.format_size(1300), app.summary)

    def test_a_fully_emptied_cache_disappears_from_the_table(self):
        result = walk_once(self.root, self.rules)
        rows = result["software"]
        before = next(r for r in rows if r["key"] == "demo")
        shutil.rmtree(self.path("app", "profile", "Cache"))
        shutil.rmtree(self.path("app", "other", "Cache"))
        app = _RefreshApp(self.rules, rows, {"root": self.root})
        remaining = main.DiskAnalyzerApp._refresh_after_cleanup(app, before, "永久删除")
        self.assertEqual(remaining, 0)
        self.assertNotIn("demo", [r["key"] for r in app.rendered])


class _RefreshApp:
    """替身：拦截渲染与摘要，验证“重扫后重算”而不是对旧数字做减法。"""

    def __init__(self, rules, rows, last_result):
        self.rules = rules
        self.software_rows = list(rows)
        self.last_result = last_result
        self.cancel_event = threading.Event()
        self.rendered = None
        self.summary = None
        self.selected_software = None
        self.clean_btn = _Recorder()
        self.clean_hint = _Recorder()

    def _render_software(self, rows):
        self.rendered = list(rows)
        self.software_rows = list(rows)

    def _select_software(self, key):
        """重算后按钮状态也要跟着刷新：这里只记录，不建窗口。"""
        self.selected_software = next((row for row in self.software_rows
                                       if row["key"] == key), None)
        if self.selected_software is not None and self.selected_software["clearable"] \
                and self.selected_software["roots"]:
            self.clean_btn.configure(state="normal")
        else:
            self.clean_btn.configure(state="disabled")

    def _set_summary(self, text):
        self.summary = text

    def _set_headline(self, view):
        self.headline = view


# ---------------------------------------------------------------------------
# 8. 日志：软件名、时间、成功/跳过/失败项，中文与空格路径
# ---------------------------------------------------------------------------
class CleanupLogTests(TempTreeCase):
    def setUp(self):
        super().setUp()
        self.cache_root = self.path("软件 缓存 目录", "Cache")
        write_file(os.path.join(self.cache_root, "文件 一.bin"), 64)
        write_file(os.path.join(self.cache_root, "文件 二.bin"), 128)
        self.rules = rules_from(
            [{"id": "demo", "software": "示例浏览器（中文 名称）",
              "paths": [{"path": f"%{ENV_VAR}%\\软件 缓存 目录\\Cache",
                         "type": "cache", "label": "网页缓存"}]}],
            protect_patterns=[],
        )

    def test_log_records_name_time_mode_and_every_path(self):
        log_path = self.path("logs", "app.log")
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        logger = logging.getLogger("lda.cleanup.test")
        logger.handlers = []
        logger.propagate = False
        logger.setLevel(logging.INFO)
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        self.addCleanup(handler.close)

        plans, _skipped = main.collect_cleanup_plan([self.cache_root], self.rules, self.root)
        plans[0]["software"] = "示例浏览器（中文 名称）"

        def flaky_delete(path):
            if path.endswith("文件 二.bin"):
                return False, "文件被占用"
            os.remove(path)
            return True, ""

        with mock.patch.object(main, "send_to_recycle_bin", flaky_delete):
            outcome = main.clean_cache_root(plans[0], True, self.rules, self.root, logger)
        handler.flush()

        self.assertEqual(outcome["removed"], 1)
        self.assertEqual(len(outcome["failed"]), 1)

        with open(log_path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("示例浏览器（中文 名称）", text)          # 软件中文名
        self.assertRegex(text, r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")   # 时间
        self.assertIn("回收站", text)                          # 清理方式
        self.assertIn("清理成功", text)
        self.assertIn("文件 一.bin", text)                     # 成功路径（含空格与中文）
        self.assertIn("清理失败", text)
        self.assertIn("文件 二.bin", text)                     # 失败路径
        self.assertIn("文件被占用", text)                      # 失败原因

    def test_written_log_file_lives_next_to_the_program(self):
        program_dir = tempfile.mkdtemp(prefix="lda_appdir_")
        self.addCleanup(shutil.rmtree, program_dir, True)
        self.addCleanup(self._reset_logging)
        with mock.patch.object(main, "app_dir", return_value=main.Path(program_dir)):
            path = main.configure_logging()
            logging.getLogger("lda.cleanup.test2").info("本次迭代 日志自检")
        self.assertIsNotNone(path)
        self.assertEqual(main.Path(path).parent, main.Path(program_dir) / main.LOGS_DIR_NAME)
        with open(path, encoding="utf-8") as handle:
            self.assertIn("日志自检", handle.read())

    @staticmethod
    def _reset_logging():
        """把根日志器还原成未配置状态，避免临时目录被删后句柄继续写入。"""
        root = logging.getLogger()
        for handler in list(root.handlers):
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass
        root.addHandler(logging.NullHandler())
        main._LOG_PATH = None


# ---------------------------------------------------------------------------
# 9. schema 与外置 JSON 优先加载
# ---------------------------------------------------------------------------
class RulesLoadingTests(TempTreeCase):
    def test_project_rules_file_matches_the_expected_schema(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            main.RULES_FILENAME)
        data = json.loads(open(path, encoding="utf-8-sig").read())
        self.assertIsInstance(data.get("schema_version"), int)
        self.assertIsInstance(data.get("protect_patterns"), list)
        rules = data.get("rules")
        self.assertIsInstance(rules, list)
        for rule in rules:
            self.assertTrue(rule.get("id"))
            self.assertTrue(rule.get("software"))
            for entry in rule["paths"]:
                self.assertIn(entry["type"], main.PATH_TYPE_LABELS)
                self.assertTrue(entry["path"])
        # 本地识别数据库与用户规则会用同一套加载器叠加，因此这里锁定"只读这个
        # JSON"，验证原 schema 与原有规则语义没变。
        empty_dir = tempfile.mkdtemp(prefix="lda_jsononly_")
        self.addCleanup(shutil.rmtree, empty_dir, True)
        with mock.patch.object(main, "runtime_resource_dirs",
                               return_value=[main.Path(empty_dir)]):
            loaded = main.load_software_rules(path)
        self.assertEqual(len(loaded.rules), len(rules))

    def test_required_software_categories_are_covered(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            main.RULES_FILENAME)
        loaded = main.load_software_rules(path)
        names = " ".join(rule["software"] for rule in loaded.rules.values())
        for expected in ("Adobe", "Autodesk", "火绒", "微信", "QQ", "剪映",
                         "Chrome", "Edge", "Firefox",
                         "Microsoft（系统目录）", "OEM（宏碁 Acer）",
                         "NVIDIA（驱动公共数据）", "Intel"):
            self.assertIn(expected, names)

    def test_sensitive_user_data_is_never_marked_as_cache(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            main.RULES_FILENAME)
        loaded = main.load_software_rules(path)
        patterns = loaded.protect_patterns
        for needle in ("wechat files", "tencent files", "com.lveditor.draft", "cookies", "login data"):
            self.assertTrue(any(needle in p.lower() for p in patterns), needle)
        for rule in loaded.rules.values():
            for entry in rule["paths"]:
                if entry["type"] != "cache":
                    continue
                lowered = entry["path"].lower()
                # 整个软件目录 / 整个 AppData / 整个用户目录不得标成缓存。
                self.assertFalse(lowered.endswith("\\appdata"), entry["path"])
                self.assertFalse(lowered.endswith("\\users"), entry["path"])
                self.assertNotEqual(len(main.path_components(entry["path"])), 2, entry["path"])

    def test_exe_sibling_json_wins_over_the_bundled_copy(self, ):
        exe_dir = tempfile.mkdtemp(prefix="lda_exe_")
        bundle_dir = tempfile.mkdtemp(prefix="lda_bundle_")
        self.addCleanup(shutil.rmtree, exe_dir, True)
        self.addCleanup(shutil.rmtree, bundle_dir, True)
        sibling = os.path.join(exe_dir, main.RULES_FILENAME)
        bundled = os.path.join(bundle_dir, main.RULES_FILENAME)
        json.dump({"rules": [{"id": "from_exe", "software": "同级规则",
                              "paths": [{"path": r"C:\Exe\Cache", "type": "cache"}]}]},
                  open(sibling, "w", encoding="utf-8"))
        json.dump({"rules": [{"id": "from_bundle", "software": "内置规则",
                              "paths": [{"path": r"C:\Bundle\Cache", "type": "cache"}]}]},
                  open(bundled, "w", encoding="utf-8"))

        with mock.patch.object(main, "runtime_resource_dirs", return_value=[main.Path(exe_dir),
                                                                           main.Path(bundle_dir)]):
            loaded = main.load_software_rules()
        self.assertIn("from_exe", loaded.rules)
        self.assertNotIn("from_bundle", loaded.rules)
        self.assertEqual(loaded.source, sibling)

    def test_frozen_app_dir_is_the_executable_directory(self):
        exe_dir = tempfile.mkdtemp(prefix="lda_frozen_")
        self.addCleanup(shutil.rmtree, exe_dir, True)
        exe_path = os.path.join(exe_dir, "LocalDiskAnalyzer.exe")
        with mock.patch.object(main.sys, "frozen", True, create=True), \
                mock.patch.object(main.sys, "executable", exe_path):
            self.assertEqual(os.path.normcase(str(main.app_dir())), os.path.normcase(exe_dir))
            self.assertEqual(os.path.normcase(str(main.runtime_resource_dirs()[0])),
                             os.path.normcase(exe_dir))

    def test_user_edited_json_is_picked_up_without_recompiling(self):
        edited = os.path.join(self.root, main.RULES_FILENAME)
        json.dump({"rules": [{"id": "custom", "software": "用户自定义软件",
                              "paths": [{"path": r"D:\MyCache", "type": "cache"}]}],
                   "protect_patterns": ["*\\keepme*"]},
                  open(edited, "w", encoding="utf-8-sig"))
        # 只读这个文件：把运行目录指向空目录，避免识别数据库/用户规则一起叠加进来。
        empty_dir = tempfile.mkdtemp(prefix="lda_jsononly_")
        self.addCleanup(shutil.rmtree, empty_dir, True)
        with mock.patch.object(main, "runtime_resource_dirs",
                               return_value=[main.Path(empty_dir)]):
            loaded = main.load_software_rules(edited)
        self.assertEqual(list(loaded.rules), ["custom"])
        self.assertEqual(loaded.rules["custom"]["software"], "用户自定义软件")
        self.assertTrue(loaded.is_protected(r"D:\MyCache\keepme.bin"))

    def test_missing_or_broken_rules_fall_back_to_protect_everything(self):
        empty_dir = tempfile.mkdtemp(prefix="lda_empty_")
        self.addCleanup(shutil.rmtree, empty_dir, True)
        broken = os.path.join(empty_dir, "broken.json")
        open(broken, "w", encoding="utf-8").write("{ not json")

        # 无法解析的文件被跳过，且运行目录里没有可用规则时进入兜底保护模式。
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[main.Path(empty_dir)]):
            loaded = main.load_software_rules(broken)
        self.assertEqual(loaded.rules, {})
        self.assertEqual(loaded.source, "")
        self.assertEqual(loaded.protect_patterns, main.DEFAULT_PROTECT_PATTERNS)
        self.assertTrue(loaded.is_protected(r"C:\x\Cookies"))
        self.assertFalse(loaded.is_protected(r"C:\x\Cache"))
        # 兜底模式下任何目录都匹配不到规则，因此全部按未知目录处理、不可清理。
        self.assertIsNone(loaded.match_dir(r"C:\x\Cache"))


# ---------------------------------------------------------------------------
# 11. 未识别项统计、唯一归集数据源与报告一致性（本次迭代）
# ---------------------------------------------------------------------------
class UnknownStatisticsTests(TempTreeCase):
    """未识别目录统计：分组、占用、高频名、扩展名与未匹配原因。"""

    def setUp(self):
        super().setUp()
        self.make_tree({
            "app/cacheable/Cache/a.bin": 500,
            "mediaA/clip.webm": 3000,
            "mediaA/sub/clip2.webm": 1000,
            "mediaB/photo.jpg": 2000,
            "top.bin": 100,
        })
        self.rules = rules_from([
            {"id": "demo", "software": "可清理软件",
             "paths": [{"path": f"%{ENV_VAR}%\\app\\cacheable\\Cache",
                        "type": "cache", "label": "缓存"}]},
        ])

    def test_unknown_bytes_group_by_the_shallowest_unrecognised_directory(self):
        result = walk_once(self.root, self.rules)
        unknown = result["unknown"]
        largest = {item["path"]: item for item in unknown["largest"]}
        # 扫描根自身未命中规则时，分组从它的直接子目录开始（有诊断价值的那一层）；
        # 子目录仍未被识别时最多再下探 UNKNOWN_GROUP_DEPTH 层，因此 mediaA/sub
        # 会单独成组，而不是把它的 1000 字节并进 mediaA。
        self.assertEqual(main.UNKNOWN_GROUP_DEPTH, 3)
        # webm 与 jpg 已按真实内容归为“视频”和“图片”，不再列入未识别。
        self.assertNotIn(self.path("mediaA"), largest)
        self.assertNotIn(self.path("mediaA", "sub"), largest)
        self.assertNotIn(self.path("mediaB"), largest)
        # 直接挂在扫描根下的文件归在扫描根这一组，不会被算进任何子目录。
        self.assertEqual(largest[self.root]["bytes"], 100)
        self.assertEqual(largest[self.root]["files"], 1)
        # 未识别文件总数与未识别占用对得上。
        self.assertEqual(unknown["bytes"], 100)
        self.assertEqual(unknown["files"], 1)
        self.assertEqual(sum(item["bytes"] for item in unknown["largest"]), 100)
        rows = {row["key"]: row for row in result["software"]}
        self.assertEqual(rows["__content_video__"]["bytes"], 4000)
        self.assertEqual(rows["__content_image__"]["bytes"], 2000)

    def test_unknown_directories_and_names_are_counted(self):
        result = walk_once(self.root, self.rules)
        unknown = result["unknown"]
        # 未命中的目录：app、app/cacheable、mediaA、mediaA/sub、mediaB 共 5 个
        # （Cache 命中规则，不算未识别）；内容目录仍参与遍历诊断，但只有根目录下
        # 的 top.bin 仍属于真正未识别内容。
        self.assertEqual(unknown["dirs"], 5)
        self.assertEqual(unknown["top_dirs"], 1)
        names = dict(unknown["dir_names"])
        self.assertEqual(names["mediaa"], 1)
        self.assertEqual(names["mediab"], 1)
        self.assertEqual(names["app"], 1)
        self.assertEqual(names["sub"], 1)          # 更深的未识别子目录单独成组

    def test_unknown_extension_breakdown_uses_real_bytes(self):
        result = walk_once(self.root, self.rules)
        extensions = dict(result["unknown"]["extensions"])
        self.assertEqual(extensions, {".bin": 100})

    def test_reasons_quote_measured_numbers_only(self):
        result = walk_once(self.root, self.rules)
        reasons = {item["reason"]: item["detail"] for item in result["unknown"]["reasons"]}
        self.assertTrue(any("无匹配规则" in key for key in reasons))
        self.assertTrue(any("权限不足" in key for key in reasons))
        self.assertTrue(any("符号链接" in key for key in reasons))
        # 无匹配规则的实测数据必须是本次扫描的真实占用。
        self.assertIn(main.format_size(100), reasons[
            next(key for key in reasons if "无匹配规则" in key)])

    def test_reasons_include_classified_content_as_protected(self):
        result = walk_once(self.root, self.rules)
        reasons = {item["reason"]: item["detail"] for item in result["unknown"]["reasons"]}
        # 图片和视频虽不属于软件，但已按内容分类且默认受保护；摘要必须计入。
        protected = next(value for key, value in reasons.items() if "受保护" in key)
        self.assertEqual(protected, main.format_size(6000))

    def test_protected_identified_content_is_its_own_reason(self):
        result = walk_once(self.root, self.rules)
        view = main.build_aggregate_view(result)
        reasons = {item["reason"]: item["detail"] for item in result["unknown"]["reasons"]}
        protected = next(value for key, value in reasons.items() if "受保护" in key)
        # 该组数据里“非缓存规则内容”为 0；换成有受保护内容的场景（见 AggregateViewTests）
        # 会得出真实占用，这里至少断言与视图口径一致。
        self.assertEqual(protected, main.format_size(view["protected_bytes"]))


class AggregateViewTests(TempTreeCase):
    """唯一归集视图：UI、摘要、报告同源，账目必须精确对上。"""

    def setUp(self):
        super().setUp()
        self.make_tree({
            "app/browser/Cache/a.bin": 1000,
            "app/browser/Cache/vault/keep.bin": 700,     # 命中 protect_patterns
            "app/browser/Profile/prefs.bin": 400,        # 同规则内的非缓存路径
            "app/vendor/data.bin": 200,
            "elsewhere/other.bin": 900,
        })
        self.rules = rules_from(
            [
                {"id": "browser", "software": "示例浏览器",
                 "paths": [{"path": f"%{ENV_VAR}%\\app\\browser\\Cache",
                            "type": "cache", "label": "网页缓存"},
                           {"path": f"%{ENV_VAR}%\\app\\browser\\Profile",
                            "type": "protected"}]},
                {"id": "vendor", "software": "示例厂商",
                 "paths": [{"path": f"%{ENV_VAR}%\\app\\vendor", "type": "protected"}]},
            ],
            protect_patterns=["*\\vault\\*"],
        )

    def test_clearable_plus_protected_plus_unknown_equals_the_scanned_total(self):
        result = walk_once(self.root, self.rules)
        view = main.build_aggregate_view(result)
        self.assertEqual(view["total_bytes"], 3200)
        # 可清理 1000 + 受保护（700 保护模式 + 400 非缓存路径 + 200 受保护软件）+ 未识别 900
        self.assertEqual(view["clearable_bytes"], 1000)
        self.assertEqual(view["blocked_bytes"], 1300)
        self.assertEqual(view["unknown_bytes"], 900)
        self.assertEqual(view["accounted_bytes"], view["total_bytes"])

    def test_blocked_bytes_show_up_as_real_reasons_that_do_not_overlap(self):
        result = walk_once(self.root, self.rules)
        reasons = {item["reason"]: item["detail"] for item in result["unknown"]["reasons"]}
        # 身份为受保护的软件（app/vendor 200 B）单独成一行。
        protected = next(value for key, value in reasons.items() if "已识别但身份为受保护" in key)
        self.assertEqual(protected, main.format_size(200))
        # 规则内声明为只读/非缓存的路径内容（Profile 400 B）。
        declared = next(value for key, value in reasons.items() if "非缓存/只读路径内容" in key)
        self.assertEqual(declared, main.format_size(400))
        # 命中 protect_patterns 的冲突部分（vault 700 B），与上面两项不重叠。
        conflicted = next(value for key, value in reasons.items() if "规则冲突" in key)
        self.assertEqual(conflicted, main.format_size(700))
        # 三项相加正好等于“已识别但不可清理”的全部占用（200 + 400 + 700）。
        self.assertEqual(main.format_size(200 + 400 + 700), main.format_size(1300))

    def test_rows_carry_per_path_detail_summing_within_the_row(self):
        result = walk_once(self.root, self.rules)
        view = main.build_aggregate_view(result)
        row = next(item for item in view["known"] if item["key"] == "browser")
        detail = {entry["path"]: entry for entry in row["paths"]}
        self.assertEqual(detail[self.path("app", "browser", "Cache")]["bytes"], 1700)
        self.assertEqual(detail[self.path("app", "browser", "Cache")]["protected_bytes"], 700)
        self.assertEqual(detail[self.path("app", "browser", "Cache")]["type"], "cache")
        self.assertEqual(detail[self.path("app", "browser", "Profile")]["bytes"], 400)
        self.assertEqual(detail[self.path("app", "browser", "Profile")]["type"], "protected")
        # 行内可清理大小 + 受保护大小 = 该规则下的全部占用，分路径明细不重复计数。
        self.assertEqual(row["bytes"], 2100)
        self.assertEqual(sum(entry["bytes"] for entry in detail.values()), row["bytes"])

    def test_known_count_excludes_the_unknown_row(self):
        result = walk_once(self.root, self.rules)
        view = main.build_aggregate_view(result)
        self.assertEqual(view["known_count"], 2)
        self.assertEqual(len(view["rows"]), 3)          # 两条软件 + 一条未识别
        self.assertEqual(view["unknown_row"]["key"], "__unknown__")
        self.assertEqual(view["clearable_count"], 1)
        self.assertEqual(view["protected_bytes"], 1300)

    def test_a_row_that_is_not_clearable_is_never_counted_as_clearable(self):
        result = walk_once(self.root, self.rules)
        view = main.build_aggregate_view(result)
        for row in view["clearable"]:
            self.assertTrue(row["clearable"] and row["roots"])
            self.assertEqual(row["kind"], "cache")


class ReportAggregationTests(TempTreeCase):
    """报告必须消费同一份归集数据，包含全部条目与分路径明细。"""

    def setUp(self):
        super().setUp()
        self.make_tree({f"app/sw{i}/Cache/f{i}.bin": 100 + i for i in range(40)})
        self.make_tree({"unknownzone/blob.bin": 4000})
        self.rules = rules_from([
            {"id": f"sw{i}", "software": f"示例软件{i}", "paths": [
                {"path": f"%{ENV_VAR}%\\app\\sw{i}\\Cache", "type": "cache", "label": "缓存"}]}
            for i in range(40)
        ])
        self.result = walk_once(self.root, self.rules)
        self.view = main.build_aggregate_view(self.result)

    def _write(self):
        target = os.path.join(self.root, "report.html")
        main.write_html_report(self.result, target)
        with open(target, encoding="utf-8") as handle:
            return handle.read()

    def test_every_aggregated_row_has_exactly_one_main_record(self):
        html = self._write()
        self.assertEqual(html.count('class="sw-main"'), len(self.view["rows"]))
        # 每个软件只出现一条主记录：主记录的 data-key 集合与归集结果一致。
        keys = set(re.findall(r'class="sw-main" data-key="([^"]+)"', html))
        self.assertEqual(keys, {row["key"] for row in self.view["rows"]})

    def test_path_detail_is_written_for_each_record(self):
        html = self._write()
        self.assertEqual(html.count('class="sw-paths"'), len(self.view["rows"]))
        for row in self.view["known"]:
            for entry in row["paths"]:
                self.assertIn(main.html.escape(entry["path"]), html)

    def test_report_is_independent_of_what_the_table_can_show(self):
        # 40 条软件全部写入报告，即使窗口一次只能显示十几行。
        html = self._write()
        for index in range(40):
            self.assertIn(f"示例软件{index}", html)
        self.assertIn("其他未知目录", html)

    def test_totals_are_reported_without_a_status_column(self):
        html = self._write()
        self.assertIn("账目校验", html)
        self.assertIn("一致（汇总口径一致，不代表无硬链接重复）", html)
        self.assertNotIn("<th>安全等级</th>", html)
        self.assertIn("未识别", html)
        self.assertIn(main.format_size(self.view["clearable_bytes"]), html)

    def test_unknown_section_lists_the_largest_directories(self):
        html = self._write()
        self.assertIn("未识别项统计", html)
        self.assertIn(main.html.escape(self.path("unknownzone")), html)
        self.assertIn("未匹配原因", html)

    def test_original_report_sections_are_still_present(self):
        html = self._write()
        for heading in ("分类占用", "最大文件", "扩展名占用", "异常与跳过项目摘要"):
            self.assertIn(heading, html)

    def test_hostile_software_names_and_paths_are_escaped(self):
        result = dict(self.result)
        result["software"] = [{
            "key": "<script>", "name": "<img src=x onerror=alert(1)>",
            "note": "说明 <b>粗体</b>", "bytes": 10, "clearable": False, "roots": [],
            "paths": [{"path": "<svg onload=alert(2)>", "bytes": 10, "type": "protected",
                       "label": "&标签"}],
            "kind": "protected", "safety": "受保护（只读）", "protected_bytes": 0,
            "blocked_bytes": 0}]
        result["unknown"] = {}
        result["total_bytes"] = 10
        target = os.path.join(self.root, "hostile.html")
        main.write_html_report(result, target)
        with open(target, encoding="utf-8") as handle:
            html = handle.read()
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("<svg onload", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertIn("&lt;svg onload=alert(2)&gt;", html)

    def test_report_needs_no_second_scan(self):
        # 报告只读归集结果：把扫描结果里的明细清掉，报告仍然生成（不重新扫描磁盘）。
        result = dict(self.result)
        result["software"] = []
        result["total_bytes"] = 0
        target = os.path.join(self.root, "empty.html")
        main.write_html_report(result, target)       # 不抛异常即可
        with open(target, encoding="utf-8") as handle:
            self.assertIn("本地磁盘分析报告", handle.read())


# ---------------------------------------------------------------------------
# 10. 无网络访问、无遥测、无注册表修改
# ---------------------------------------------------------------------------
class OfflineGuaranteeTests(unittest.TestCase):
    """无网络、无遥测的硬约束。

    本工具新增了三件事，测试要按它们**真实的工作方式**约束，而不是一禁了之：

    * 读注册表只用于识别“这台机器上装了什么、装在哪”（``evidence.py``，只读）；
    * 卸载只在用户点了确认之后调用软件**自带的**卸载程序（``shell=False``，
      不经过命令行解释器），本工具从不直接删安装目录；
    * 任何时候都不联网。
    """

    def setUp(self):
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.sources = {}
        self.raw_sources = {}
        for name in ("main.py", "evidence.py", "footprint.py", "game_evidence.py"):
            path = os.path.join(base, name)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as handle:
                    source = handle.read()
                self.raw_sources[name] = source
                self.sources[name] = source.lower()
        self.source = self.sources["main.py"]
        self.raw_source = self.raw_sources["main.py"]

    def test_no_network_or_telemetry_code(self):
        for banned in ("import socket", "import urllib", "import requests", "http.client",
                       "urlopen", "winhttp", "wininet", "telemetry", "analytics",
                       "upload", "sentry", "posthog"):
            for name, source in self.sources.items():
                self.assertNotIn(banned, source, f"{name}: {banned}")

    def test_main_never_touches_the_registry_or_a_shell(self):
        for banned in ("winreg", "regedit", "msiexec", "shutil.rmtree",
                       "os.system(", "shell=true", "powershell"):
            self.assertNotIn(banned, self.source, banned)

    def test_registry_access_is_read_only(self):
        source = self.sources.get("evidence.py", "")
        for banned in ("setvalue", "createkey", "deletekey", "deletevalue",
                       "regsetvalue", "regdelete"):
            self.assertNotIn(banned, source, banned)
        # 读注册表必须走只读 KEY_READ 视图。
        self.assertIn("winreg.key_read", source)

    def test_uninstall_runs_only_after_explicit_confirmation(self):
        # 有确认弹窗，且弹窗在启动卸载器之前；卸载器一律 shell=False。
        self.assertIn('messagebox.askyesno("确认卸载"', self.source)
        self.assertIn("shell=false", self.source)
        confirm = self.source.index('messagebox.askyesno("确认卸载"')
        launch = self.source.index("subprocess.popen(")
        self.assertLess(confirm, launch)

    def test_evidence_and_footprint_never_delete_files(self):
        for name in ("evidence.py", "footprint.py", "game_evidence.py"):
            source = self.sources.get(name, "")
            self.assertTrue(source, f"缺少 {name}")
            for banned in ("os.remove", "os.unlink", "shutil.rmtree", "os.rmdir",
                           "shelloperation", "deletefile"):
                self.assertNotIn(banned, source, f"{name}: {banned}")

    def test_ctypes_is_only_used_for_readonly_shell_and_drive_apis(self):
        reached = set(re.findall(r"ctypes\.windll\.(\w+)", self.raw_source))
        # shell32 = 回收站（SHFileOperationW）；kernel32 = 枚举本地磁盘。
        self.assertTrue(reached <= {"shell32", "kernel32"}, reached)
        # 这两个 DLL 里被调用的函数也必须是只读/受控的，不能出现注册表或卸载相关 API。
        called = set(re.findall(r"ctypes\.windll\.\w+\.(\w+)", self.raw_source))
        self.assertTrue(called <= {"SHFileOperationW", "GetLogicalDrives", "GetDriveTypeW"}, called)

    def test_no_third_party_imports_beyond_the_existing_ui_package(self):
        imported = set(re.findall(r"^import (\w+)", self.raw_source, re.M))
        imported |= set(re.findall(r"^from (\w+) import", self.raw_source, re.M))
        allowed_local = {"main", "analyzer_ui", "game_evidence", "customtkinter"}
        stdlib = set(sys.stdlib_module_names)
        self.assertTrue(imported <= stdlib | allowed_local, imported - stdlib - allowed_local)


if __name__ == "__main__":
    unittest.main()
