"""Behavioural tests for the scanner, the report writer and Windows filesystem handling.

These complement test_classifier.py (which covers the headline classification rules)
by pinning the properties the tool's numbers depend on:

* every counted byte lands in exactly one category, and no category key can fall
  outside CATEGORIES (an off-list key would be silently dropped by the HTML report);
* cancellation yields a usable partial result rather than losing data;
* the report is injection-safe for paths coming off the scanned disk;
* Windows reparse points are not followed, and paths past MAX_PATH are still read.

No administrator rights and no real-disk scanning: everything runs in a temp dir.
"""
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

# The classifier and scanner are importable without the UI toolkit.
try:
    import customtkinter  # noqa: F401
except ImportError:
    import types

    fake_ctk = types.ModuleType("customtkinter")
    fake_ctk.CTk = object
    fake_ctk.CTkFont = lambda *args, **kwargs: None
    fake_ctk.set_appearance_mode = lambda *args, **kwargs: None
    fake_ctk.set_default_color_theme = lambda *args, **kwargs: None
    sys.modules["customtkinter"] = fake_ctk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402
from main import (  # noqa: E402
    CATEGORIES, category_for, format_size, scandir_walk, write_html_report,
)

LONG_SEGMENT = "x" * 60
TERMINAL_TYPES = ("finished", "cancelled", "failed")


def _write(path, size=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        if size:
            fh.write(b"\0" * size)
    return path


def _scan(root, cancel_after=None):
    """Run scandir_walk to completion in-process and return its terminal payload."""
    events = queue.Queue(maxsize=4)
    cancel = threading.Event()
    timer = None
    if cancel_after is not None:
        timer = threading.Timer(cancel_after, cancel.set)
        timer.daemon = True
        timer.start()
    thread = threading.Thread(target=scandir_walk, args=(root, cancel, events), daemon=True)
    thread.start()
    try:
        while True:
            try:
                event = events.get(timeout=30)
            except queue.Empty:
                raise AssertionError("scanner produced no terminal event")
            if event.get("type") in TERMINAL_TYPES:
                return event
    finally:
        if timer:
            timer.cancel()
        thread.join(timeout=30)
        assert not thread.is_alive(), "scanner thread did not exit"


class TempTreeTestCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="lda_test_")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)


class ClassifierBranchTests(unittest.TestCase):
    """Branches of category_for that the headline tests in test_classifier.py miss."""

    def test_recycle_bin_is_system(self):
        self.assertEqual(
            category_for(r"C:\$Recycle.Bin\S-1-5-21\$RABC.txt", "C:\\"), "系统文件"
        )

    def test_system_volume_information_is_system(self):
        self.assertEqual(
            category_for(r"C:\System Volume Information\tracking.log", "C:\\"),
            "系统文件",
        )

    def test_cache_wins_over_appdata(self):
        # Temp lives under AppData, but the cache rule must take precedence.
        self.assertEqual(
            category_for(r"C:\Users\A\AppData\Local\Temp\x.dat", "C:\\"),
            "缓存与临时文件",
        )

    def test_appdata_without_cache_is_application(self):
        self.assertEqual(
            category_for(r"C:\Users\A\AppData\Roaming\SomeApp\config.ini", "C:\\"),
            "应用软件",
        )

    def test_installer_extension_is_application(self):
        self.assertEqual(category_for(r"C:\X\setup.msi", "C:\\"), "应用软件")

    def test_dll_extension_is_application(self):
        self.assertEqual(category_for(r"C:\X\libfoo.dll", "C:\\"), "应用软件")

    def test_chinese_user_folder_is_user_file(self):
        self.assertEqual(
            category_for(r"C:\Users\A\下载\a.bin", "C:\\"), "用户文件"
        )

    def test_is_dir_flag_suppresses_extension_match(self):
        # A directory named like an archive is not a user *file*.
        self.assertEqual(
            category_for(r"C:\data\archive.zip", "C:\\", is_dir=True), "其他"
        )
        self.assertEqual(
            category_for(r"C:\data\archive.zip", "C:\\", is_dir=False), "用户文件"
        )

    def test_off_drive_path_with_unknown_extension_is_other(self):
        self.assertEqual(category_for(r"D:\misc\thing.blob", "C:\\"), "其他")

    def test_nested_windows_folder_is_not_a_system_dir(self):
        """Only the top level below the scanned root may be a system directory."""
        self.assertEqual(category_for(r"D:\dev\windows\src\main.c", "D:\\"), "其他")
        self.assertEqual(
            category_for(r"C:\Users\Alice\Documents\boot\notes.txt", "C:\\"), "用户文件"
        )

    def test_microsoft_cache_under_appdata_is_cache_not_system(self):
        # %LOCALAPPDATA%\Microsoft\Windows\... must reach the cache rule; the
        # "windows" component is nested, so it is not a system directory.
        for path in (
            r"C:\Users\A\AppData\Local\Microsoft\Windows\INetCache\IE\a.js",
            r"C:\Users\A\AppData\Local\Microsoft\Windows\WebCache\V01.log",
        ):
            self.assertEqual(category_for(path, "C:\\"), "缓存与临时文件", path)

    def test_root_level_system_dirs_are_still_system(self):
        for path in (
            r"C:\Windows\System32\kernel32.dll",
            r"C:\boot\bcd",
            r"C:\PerfLogs\Admin\x.etl",
            r"C:\System Volume Information\db.edb",
            r"C:\Windows.old\Windows\System32\kernel32.dll",
        ):
            self.assertEqual(category_for(path, "C:\\"), "系统文件", path)


class SizeFormatTests(unittest.TestCase):
    def test_boundaries(self):
        for value, expected in [
            (0, "0 B"), (1, "1 B"), (1023, "1,023 B"), (1024, "1.0 KB"),
            (1536, "1.5 KB"), (1024 ** 2, "1.0 MB"), (1024 ** 3, "1.0 GB"),
            (1024 ** 4, "1.0 TB"),
        ]:
            self.assertEqual(format_size(value), expected, f"format_size({value})")

    def test_negative_is_clamped(self):
        self.assertEqual(format_size(-1), "0 B")

    def test_value_rounding_to_1024_carries_into_the_next_unit(self):
        """1,048,575 B is 1023.999 KB, which must print as 1.0 MB, not 1,024.0 KB."""
        for value, expected in [
            (1048575, "1.0 MB"), (1024 ** 2 - 1, "1.0 MB"),
            (1024 ** 3 - 1, "1.0 GB"), (1024 ** 4 - 1, "1.0 TB"),
            (1024 ** 5 - 1, "1.0 PB"), (1024 ** 6 - 1, "1.0 EB"),
            (1024 - 1, "1,023 B"),
        ]:
            self.assertEqual(format_size(value), expected, f"format_size({value})")

    def test_no_unit_below_the_last_ever_prints_1024(self):
        # EB is the top unit, so sizes at or above 1,024 EB have nowhere to
        # carry and legitimately stay in EB.
        for power in range(1, 7):
            self.assertNotIn("1,024.0", format_size(1024 ** power - 1),
                             f"format_size(1024**{power} - 1)")


class ScannerInvariantTests(TempTreeTestCase):
    """The properties that make the reported totals trustworthy."""

    def _tree(self):
        files = {
            r"Windows\System32\kernel32.dll": 1000,
            r"Users\Bob\Documents\report.pdf": 2000,
            r"Users\Bob\AppData\Local\Temp\a.tmp": 3000,
            r"Program Files\App\app.exe": 4000,
            r"data\unknown.blob": 5000,
        }
        for rel, size in files.items():
            _write(os.path.join(self.root, rel), size)
        return files

    def test_totals_and_category_invariant(self):
        files = self._tree()
        result = _scan(self.root)
        self.assertEqual(result["type"], "finished")
        self.assertEqual(result["files"], len(files))
        self.assertEqual(result["total_bytes"], sum(files.values()))
        # No byte may be counted twice, and none may go uncategorised.
        self.assertEqual(sum(result["categories"].values()), result["total_bytes"])

    def test_no_category_key_outside_the_known_list(self):
        self._tree()
        result = _scan(self.root)
        self.assertEqual(
            [k for k in result["categories"] if k not in CATEGORIES],
            [],
            "a category outside CATEGORIES would be silently dropped from the report",
        )

    def test_category_totals_do_not_depend_on_selected_folder(self):
        self._tree()
        whole = _scan(self.root)
        leaf = _scan(os.path.join(self.root, "Windows"))
        # A fixture below TEMP is not an actual Windows installation.
        self.assertEqual(leaf["categories"].get("系统文件", 0), 0)
        self.assertEqual(leaf["total_bytes"], 1000)
        category = next(key for key, value in leaf["categories"].items() if value)
        self.assertGreaterEqual(whole["categories"][category], 1000)

    def test_extension_totals_agree_with_file_bytes(self):
        self._tree()
        result = _scan(self.root)
        self.assertEqual(sum(result["extensions"].values()), result["total_bytes"])
        self.assertEqual(result["extensions"].get(".dll"), 1000)

    def test_empty_directory(self):
        result = _scan(self.root)
        self.assertEqual(result["type"], "finished")
        self.assertEqual(result["files"], 0)
        self.assertEqual(result["total_bytes"], 0)
        self.assertEqual(sum(result["categories"].values()), 0)

    def test_unreadable_root_is_a_failure_not_an_empty_success(self):
        """A drive that was never read must not be shown as an empty drive."""
        result = _scan(os.path.join(self.root, "no_such_dir"))
        self.assertEqual(result["type"], "failed")
        self.assertTrue(result["error"], "the root failure must be carried in the result")
        self.assertTrue(result["errors"], "an unreadable root should be recorded")
        self.assertEqual(result["total_bytes"], 0)

    def test_root_that_opens_but_cannot_be_listed_is_a_failure(self):
        """scandir() can succeed and the listing still fail; that is not an empty drive."""
        real_scandir = main.os.scandir

        class Unlistable:
            def __init__(self, *_args, **_kwargs):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *_exc):
                return False
            def __iter__(self):
                raise PermissionError(13, "拒绝访问")

        main.os.scandir = Unlistable
        try:
            result = _scan(self.root)
        finally:
            main.os.scandir = real_scandir
        self.assertEqual(result["type"], "failed")
        self.assertTrue(result["error"])

    def test_a_root_whose_listing_aborts_keeps_what_it_already_reached(self):
        """A root that dies part-way must not throw away the work it queued.

        Subdirectories are pushed onto the stack as they are met, so a root whose
        listing aborts mid-iteration still leaves real work behind it. Condemning
        the run at the moment of the failure discards everything the walk went on
        to find, and shows the user a failed scan of an empty drive instead.
        """
        _write(os.path.join(self.root, "sub", "deep.bin"), 4096)
        real_scandir = main.os.scandir
        wanted = os.path.normcase(os.path.abspath(self.root))

        def is_the_root(path):
            text = os.path.normcase(os.path.abspath(str(path)))
            if text.startswith("\\\\?\\"):
                text = text[4:]
            return text == wanted

        class ListingDiesAfterItsEntries:
            """Yields the real entries, then fails the way a damaged root does."""
            def __init__(self, path):
                self._inner = real_scandir(path)
                self._aborts = is_the_root(path)
            def __enter__(self):
                self._inner.__enter__()
                return self
            def __exit__(self, *exc):
                return self._inner.__exit__(*exc)
            def __iter__(self):
                for entry in self._inner:
                    yield entry
                if self._aborts:
                    raise PermissionError(13, "列出根目录时失败")

        main.os.scandir = ListingDiesAfterItsEntries
        try:
            result = _scan(self.root)
        finally:
            main.os.scandir = real_scandir

        self.assertEqual(result["type"], "finished",
                         "the queued subdirectory was scanned, so the run is not a failure")
        self.assertEqual(result["files"], 1)
        self.assertEqual(result["total_bytes"], 4096)
        self.assertEqual(result["error"], "",
                         "a run that collected data must not be reported as a total failure")
        self.assertIn("PermissionError", result["errors"],
                      "the root listing failure must still be disclosed in the report")

    def test_an_unreadable_root_is_a_failure_even_if_the_user_stopped(self):
        """A stop request must not relabel an unreadable drive as a partial scan.

        Nothing was read, so there are no partial results to offer, and reporting
        "cancelled" would hide the real fault behind the user's own stop request.
        """
        real_scandir = main.os.scandir

        def slow_denial(_path):
            # Long enough for the stop request to land while the open is in flight.
            time.sleep(0.3)
            raise PermissionError(13, "拒绝访问")

        main.os.scandir = slow_denial
        try:
            result = _scan(self.root, cancel_after=0.05)
        finally:
            main.os.scandir = real_scandir

        self.assertEqual(result["type"], "failed")
        self.assertEqual(result["files"], 0)
        self.assertEqual(result["total_bytes"], 0)
        self.assertTrue(result["error"], "the unreadable root must still be reported")

    def test_a_denied_entry_inside_a_readable_root_is_not_a_total_failure(self):
        """One unreadable entry must not turn a readable root into a failure."""
        _write(os.path.join(self.root, "ok.bin"), 10)
        real_scandir = main.os.scandir

        class BadEntry:
            """A directory entry whose stat fails, as an ACL-denied file does."""
            def __init__(self, entry):
                self._entry = entry
            def __getattr__(self, name):
                return getattr(self._entry, name)
            def is_dir(self, *args, **kwargs):
                raise PermissionError(13, "拒绝访问")

        class WrappingScandir:
            def __init__(self, path):
                self._inner = real_scandir(path)
            def __enter__(self):
                self._inner.__enter__()
                return self
            def __exit__(self, *exc):
                return self._inner.__exit__(*exc)
            def __iter__(self):
                for entry in self._inner:
                    yield BadEntry(entry)

        main.os.scandir = WrappingScandir
        try:
            result = _scan(self.root)
        finally:
            main.os.scandir = real_scandir
        # The root opened and was listed, so this stays a normal scan that
        # happens to have recorded an error.
        self.assertEqual(result["type"], "finished")
        self.assertTrue(result["errors"])

    def test_file_used_as_root_is_a_failure(self):
        target = _write(os.path.join(self.root, "plain.bin"), 10)
        result = _scan(target)
        self.assertEqual(result["type"], "failed")
        self.assertTrue(result["error"])

    def test_failed_scan_is_labelled_in_the_report(self):
        result = _scan(os.path.join(self.root, "no_such_dir"))
        target = os.path.join(self.root, "failed.html")
        write_html_report(result, target)
        with open(target, encoding="utf-8") as fh:
            doc = fh.read()
        self.assertIn("扫描失败", doc)
        self.assertNotIn("已完成", doc)

    def test_cancel_returns_partial_result(self):
        for i in range(40):
            for j in range(25):
                _write(os.path.join(self.root, f"d{i}", f"s{j}", "f.bin"), 256)
        result = _scan(self.root, cancel_after=0.03)
        self.assertEqual(result["type"], "cancelled")
        self.assertEqual(sum(result["categories"].values()), result["total_bytes"])

    def test_cancel_before_start_yields_no_files(self):
        _write(os.path.join(self.root, "a.bin"), 10)
        result = _scan(self.root, cancel_after=0)
        self.assertEqual(result["type"], "cancelled")
        self.assertEqual(result["files"], 0)

    def test_second_scan_after_cancel_is_independent(self):
        _write(os.path.join(self.root, "a.bin"), 10)
        first = _scan(self.root, cancel_after=0)
        second = _scan(self.root)
        self.assertEqual(first["type"], "cancelled")
        self.assertEqual(second["type"], "finished")
        self.assertEqual(second["total_bytes"], 10)


class LargeFileTrackingTests(TempTreeTestCase):
    """The 'largest files' heap, exercised with a lowered threshold to stay fast."""

    def setUp(self):
        super().setUp()
        self._saved = (main.LARGE_FILE_BYTES, main.REPORT_TOP_N)
        main.LARGE_FILE_BYTES = 1024
        main.REPORT_TOP_N = 3

    def tearDown(self):
        main.LARGE_FILE_BYTES, main.REPORT_TOP_N = self._saved
        super().tearDown()

    def test_keeps_only_the_largest_and_sorts_descending(self):
        for name, size in [("a", 2048), ("b", 4096), ("c", 1024), ("d", 8192), ("e", 10)]:
            _write(os.path.join(self.root, f"{name}.bin"), size)
        result = _scan(self.root)
        kept = [os.path.basename(path) for _size, path, _cat in result["top_files"]]
        self.assertEqual(kept, ["d.bin", "b.bin", "a.bin"])
        self.assertNotIn("e.bin", kept, "a file below the threshold must not be listed")

    def test_large_files_still_count_toward_the_total(self):
        for name, size in [("a", 2048), ("b", 4096), ("small", 10)]:
            _write(os.path.join(self.root, f"{name}.bin"), size)
        result = _scan(self.root)
        self.assertEqual(result["total_bytes"], 2048 + 4096 + 10)

    def test_top_file_entry_shape_is_unpackable(self):
        _write(os.path.join(self.root, "a.bin"), 2048)
        result = _scan(self.root)
        for size, path, category in result["top_files"]:
            self.assertIsInstance(size, int)
            self.assertIsInstance(path, str)
            self.assertIn(category, CATEGORIES)

    def test_large_file_count_is_not_capped_by_the_retained_sample(self):
        """REPORT_TOP_N limits what is *listed*, not what is *counted*."""
        for name in "abcde":
            _write(os.path.join(self.root, f"{name}.bin"), 2048)
        result = _scan(self.root)
        self.assertEqual(len(result["top_files"]), 3, "only REPORT_TOP_N should be retained")
        self.assertEqual(result["large_files"], 5, "all five large files must be counted")

    def test_report_states_the_true_large_file_count(self):
        import re
        for name in "abcde":
            _write(os.path.join(self.root, f"{name}.bin"), 2048)
        target = os.path.join(self.root, "large.html")
        write_html_report(_scan(self.root), target)
        with open(target, encoding="utf-8") as fh:
            doc = fh.read()
        metric = re.search(r"大文件（≥100 MB）</div><div class=\"metric\">([\d,]+)</div>", doc)
        self.assertIsNotNone(metric, "the large-file card is missing from the report")
        self.assertEqual(metric.group(1), "5", "the card must not report the capped sample size")


class ReportTests(TempTreeTestCase):
    def _render(self, result, name="r.html"):
        target = os.path.join(self.root, name)
        write_html_report(result, target)
        with open(target, encoding="utf-8") as fh:
            return fh.read()

    def test_all_categories_are_listed(self):
        doc = self._render({"type": "finished", "categories": {"系统文件": 10}})
        for category in CATEGORIES:
            self.assertIn(category, doc)

    def test_cancelled_result_is_labelled(self):
        doc = self._render({"type": "cancelled", "categories": {}})
        self.assertIn("已取消", doc)

    def test_empty_result_does_not_raise(self):
        self.assertTrue(self._render({}, "empty.html"))

    def test_hostile_paths_are_escaped(self):
        hostile = '"><script>alert(1)</script><img src=x onerror=alert(2)>&\''
        doc = self._render({
            "type": "finished", "root": hostile, "files": 1, "dirs": 1,
            "total_bytes": 10, "categories": {"其他": 10}, "extensions": {hostile: 10},
            "errors": {hostile: 1}, "top_files": [(10, hostile, hostile)],
            "finished_at": hostile, "elapsed": 1.0,
        })
        self.assertNotIn("<script>alert", doc, "a live script tag was injected")
        self.assertIn("&lt;script&gt;", doc, "the payload should survive as escaped text")
        # Every ampersand must begin a real entity.
        import re
        stray = re.findall(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", doc)
        self.assertEqual(stray, [], "unescaped ampersand in report output")
        # Nothing outside real markup may contain an angle bracket.
        text_only = re.sub(r"<[^>]*>", "", doc)
        self.assertEqual(re.findall(r"[<>]", text_only), [])

    def test_declares_utf8(self):
        self.assertIn('charset="utf-8"', self._render({"type": "finished"}))

    def test_a_file_the_user_already_has_is_never_touched(self):
        """The export temp file must be one this call created, never a user's file."""
        target = os.path.join(self.root, "r.html")
        bystander = target + ".tmp"
        with open(bystander, "w", encoding="utf-8") as fh:
            fh.write("user data that must survive")
        write_html_report({"type": "finished", "categories": {"其他": 1}}, target)
        with open(bystander, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "user data that must survive")
        self.assertTrue(os.path.exists(target))

    def test_no_temp_files_are_left_behind(self):
        write_html_report({"type": "finished", "categories": {}}, os.path.join(self.root, "a.html"))
        leftovers = [n for n in os.listdir(self.root) if n.endswith(".tmp")]
        self.assertEqual(leftovers, [], "a temp file escaped cleanup")

    def test_the_temp_name_is_owned_by_this_call(self):
        """The writer must use a name it created, not a predictable '<target>.tmp'.

        A fixed name can belong to a file the user already has; mkstemp hands back
        a name that nothing else can be holding. Observed through the rename, which
        is the only place the temp path becomes visible.
        """
        target = os.path.join(self.root, "r.html")
        moved = []
        real_replace = main.os.replace

        def spy(src, dst):
            moved.append(str(src))
            return real_replace(src, dst)

        main.os.replace = spy
        try:
            write_html_report({"type": "finished", "categories": {"其他": 1}}, target)
        finally:
            main.os.replace = real_replace

        self.assertEqual(len(moved), 1, "the report should be renamed into place once")
        self.assertNotEqual(
            os.path.normcase(moved[0]), os.path.normcase(target + ".tmp"),
            "a fixed '<target>.tmp' name is not a file this call can claim",
        )
        # Still recognisable as belonging to this report, for anyone tidying up.
        self.assertTrue(os.path.basename(moved[0]).startswith("r.html"), moved[0])

    def test_an_existing_report_survives_a_failed_write(self):
        target = os.path.join(self.root, "keep.html")
        write_html_report({"type": "finished", "categories": {"其他": 1}}, target)
        with open(target, encoding="utf-8") as fh:
            good = fh.read()
        real_replace = main.os.replace

        def boom(*_args, **_kwargs):
            raise OSError(28, "No space left on device")

        main.os.replace = boom
        try:
            # The rename fails, so the writer falls back to a direct write.
            with self.assertLogs(level="WARNING") as captured:
                write_html_report({"type": "finished", "categories": {"其他": 2}}, target)
        finally:
            main.os.replace = real_replace
        self.assertTrue(any("直接写入" in line for line in captured.output),
                        "the fallback should say why it stopped being atomic")
        with open(target, encoding="utf-8") as fh:
            self.assertIn("2 B", fh.read())
        self.assertNotEqual(good, "")
        self.assertEqual([n for n in os.listdir(self.root) if n.endswith(".tmp")], [],
                         "the temp file must not survive the fallback")

    def test_a_failed_write_leaves_no_temp_file(self):
        # A target inside a directory that does not exist cannot be written.
        gone = os.path.join(self.root, "gone", "r.html")
        # assertLogs has to be the OUTER manager. Nested the other way round it is
        # exited first, sees the exception still propagating, and skips its record
        # check entirely - which would make every assertion below dead.
        with self.assertLogs(level="WARNING") as captured, self.assertRaises(Exception):
            write_html_report({"type": "finished"}, gone)
        self.assertTrue(any("临时报告文件" in line for line in captured.output),
                        "the writer should say why it fell back to a direct write")
        self.assertFalse(os.path.exists(gone))
        self.assertEqual([n for n in os.listdir(self.root) if n.endswith(".tmp")], [])

    def test_denied_new_files_fall_back_without_retrying(self):
        """Folders that deny new files still allow overwriting an existing one.

        This is the case tempfile.mkstemp cannot handle: on Windows it treats a
        permission error as a name collision and retries until TMP_MAX (2**31 - 1
        attempts), so the fallback below would never be reached and the UI would
        freeze instead. The create attempt has to stay bounded.
        """
        target = os.path.join(self.root, "existing.html")
        write_html_report({"type": "finished", "categories": {"其他": 1}}, target)

        real_open = main.os.open
        attempts = []

        def deny_creating_new_files(path, flags, *args, **kwargs):
            # An ACL that denies "create files" still lets an existing file be
            # opened for writing, so only reject names that do not exist yet.
            if (flags & os.O_CREAT) and not os.path.exists(path):
                attempts.append(str(path))
                if len(attempts) > 50:
                    raise AssertionError(
                        "creating a temp file was retried in a loop - this is the "
                        "mkstemp spin that freezes the UI"
                    )
                raise PermissionError(13, "拒绝访问")
            return real_open(path, flags, *args, **kwargs)

        main.os.open = deny_creating_new_files
        try:
            with self.assertLogs(level="WARNING") as captured:
                write_html_report({"type": "finished", "categories": {"其他": 2}}, target)
        finally:
            main.os.open = real_open

        self.assertLessEqual(len(attempts), main.TEMP_NAME_ATTEMPTS,
                             "create attempts must stay bounded")
        self.assertTrue(any("临时报告文件" in line for line in captured.output))
        with open(target, encoding="utf-8") as fh:
            self.assertIn("2 B", fh.read(), "the in-place fallback did not run")
        self.assertEqual([n for n in os.listdir(self.root) if n.endswith(".tmp")], [])

    def test_a_failed_write_does_not_destroy_the_old_report(self):
        """A write that fails must leave the previous report, not an empty file.

        The rename is refused while another program holds the report open; if the
        in-place write then also fails - a byte-range lock is the usual reason -
        the old report has to survive. Opening with mode "w" would have truncated
        it to nothing before the failure.
        """
        import msvcrt

        target = os.path.join(self.root, "locked.html")
        write_html_report({"type": "finished", "categories": {"其他": 1}}, target)
        with open(target, encoding="utf-8") as fh:
            before = fh.read()
        self.assertNotEqual(before, "")

        holder = open(target, "r+b")
        try:
            msvcrt.locking(holder.fileno(), msvcrt.LK_NBLCK, len(before))
        except OSError:
            holder.close()
            self.skipTest("this filesystem does not support byte-range locks")

        real_replace = main.os.replace

        def refuse_rename(*_args, **_kwargs):
            raise OSError(5, "拒绝访问")

        main.os.replace = refuse_rename
        try:
            with self.assertLogs(level="WARNING"), self.assertRaises(OSError):
                write_html_report({"type": "finished", "categories": {"其他": 2}}, target)
        finally:
            main.os.replace = real_replace
            try:
                msvcrt.locking(holder.fileno(), msvcrt.LK_UNLCK, len(before))
            finally:
                holder.close()

        with open(target, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before,
                             "a failed write must not destroy the report already there")

    def test_the_in_place_path_never_truncates_the_destination(self):
        """It must open without O_TRUNC, which is what makes the test above hold."""
        target = os.path.join(self.root, "opened.html")
        write_html_report({"type": "finished", "categories": {"其他": 1}}, target)
        real_open = main.os.open
        real_replace = main.os.replace
        flags_seen = []

        def spy(path, flags, *args, **kwargs):
            if os.path.normcase(str(path)) == os.path.normcase(target):
                flags_seen.append(flags)
            return real_open(path, flags, *args, **kwargs)

        def refuse_rename(*_args, **_kwargs):
            raise OSError(5, "拒绝访问")

        main.os.replace = refuse_rename
        main.os.open = spy
        try:
            with self.assertLogs(level="WARNING"):
                write_html_report({"type": "finished", "categories": {"其他": 2}}, target)
        finally:
            main.os.replace = real_replace
            main.os.open = real_open

        self.assertTrue(flags_seen, "the target should have been opened for writing")
        for flags in flags_seen:
            self.assertFalse(
                flags & os.O_TRUNC,
                "truncating on open means a failed write destroys the old report",
            )


@unittest.skipUnless(os.name == "nt", "Windows-only filesystem behaviour")
class WindowsFilesystemTests(TempTreeTestCase):
    def test_junction_is_not_followed(self):
        """A directory junction must not be traversed (double counting / cycles)."""
        target = os.path.join(self.root, "target")
        _write(os.path.join(target, "inner.bin"), 222)
        tree = os.path.join(self.root, "tree")
        _write(os.path.join(tree, "real.bin"), 111)
        link = os.path.join(tree, "link")

        made = subprocess.run(
            f'mklink /J "{link}" "{target}"', shell=True, capture_output=True, text=True
        )
        if made.returncode != 0 or not os.path.exists(link):
            self.skipTest(f"could not create a junction: {made.stderr.strip()}")

        result = _scan(tree)
        self.assertEqual(
            result["total_bytes"], 111,
            "junction target was traversed, so its bytes were counted twice",
        )

    def test_path_longer_than_max_path_is_read(self):
        deep = os.path.join(self.root, "deep")
        path = deep
        for _ in range(6):
            path = os.path.join(path, LONG_SEGMENT)
        try:
            _write(os.path.join(path, "leaf.bin"), 777)
        except OSError as exc:
            self.skipTest(f"this machine refused a >MAX_PATH path: {exc}")
        self.assertGreater(len(os.path.join(path, "leaf.bin")), 260)
        result = _scan(deep)
        self.assertEqual(result["total_bytes"], 777)


if __name__ == "__main__":
    unittest.main()