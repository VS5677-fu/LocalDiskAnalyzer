"""本机安装记录 / 软件足迹（evidence.py、footprint.py）的针对性测试。

覆盖三件事：

1. **跨位置归并**：注册表安装目录 + 同名数据目录会归到同一个软件；
   32/64 位注册表视图里的重复条目只保留一条。
2. **安全底线**：自动识别出来的路径一律是 ``protected``，永不产生 ``cache``；
   盘符根、ProgramData、AppData\\Local 等共用容器不会被当成某个软件的位置。
3. **跨位置补扫与清理范围**：只有“扫描根内确实有该软件”时才补扫其外部位置，
   且清理范围按实际扫描过的多个根判断。

所有测试只读注册表/文件系统的元数据，不写注册表、不删除真实文件；
文件系统部分全部在 %TEMP% 的临时目录里完成。
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

import evidence                                                     # noqa: E402
import footprint                                                    # noqa: E402
import main                                                         # noqa: E402
import software_db                                                  # noqa: E402


def touch_dir(path):
    os.makedirs(path, exist_ok=True)
    return path


class TempFootprintCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="lda_fp_")
        self.addCleanup(shutil.rmtree, self.root, True)
        # 让“按软件名推导数据目录”落在临时目录里，绝不碰真实的 AppData。
        self.local = touch_dir(os.path.join(self.root, "LocalAppData"))
        self.roaming = touch_dir(os.path.join(self.root, "Roaming"))
        self.programdata = touch_dir(os.path.join(self.root, "ProgramData"))
        patcher = mock.patch.dict(os.environ, {
            "LOCALAPPDATA": self.local,
            "APPDATA": self.roaming,
            "PROGRAMDATA": self.programdata,
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    @staticmethod
    def uninstall(name, install="", **extra):
        entry = {"name": name, "install_location": install,
                 "display_icon": "", "uninstall_string": "", "quiet_uninstall_string": "",
                 "publisher": "", "version": "", "scope": "machine"}
        entry.update(extra)
        return entry


class NormalizeTests(unittest.TestCase):
    def test_version_and_architecture_suffixes_are_stripped(self):
        self.assertEqual(footprint.normalize_token("Foo App 12.3 (x64)"),
                         footprint.normalize_token("Foo App"))
        self.assertEqual(footprint.normalize_token("Foo™ App"),
                         footprint.normalize_token("foo app"))

    def test_different_products_do_not_collide(self):
        self.assertNotEqual(footprint.normalize_token("Foo App"),
                            footprint.normalize_token("Foo App Pro"))

    def test_clean_name_drops_only_the_tail(self):
        self.assertEqual(footprint._clean_name("Foo App 12.3 (x64)"), "Foo App")


class SharedRootTests(unittest.TestCase):
    def test_shared_containers_are_rejected(self):
        for path in ("C:\\", "C:\\ProgramData", "C:\\Users\\某人\\AppData\\Local",
                     "C:\\Windows\\System32", "C:\\Program Files"):
            self.assertTrue(footprint._is_shared_root(path), path)

    def test_a_real_product_directory_is_accepted(self):
        self.assertFalse(footprint._is_shared_root("C:\\Program Files\\Foo App"))
        self.assertFalse(footprint._is_shared_root("C:\\Users\\某人\\AppData\\Local\\FooApp"))


class BuildEntitiesTests(TempFootprintCase):
    def test_duplicate_32_and_64_bit_entries_merge_into_one_entity(self):
        install = touch_dir(self.path("Programs", "FooApp"))
        collected = {"uninstall": [
            self.uninstall("Foo App", install, uninstall_string="unins000.exe"),
            self.uninstall("FooApp", install),
        ], "appx": []}
        entities = footprint.build_entities(collected)
        self.assertEqual(len(entities), 1)
        self.assertEqual(entities[0]["install_location"], install)
        self.assertEqual(entities[0]["uninstall_string"], "unins000.exe")

    def test_appx_packages_become_entities_with_their_data_dir(self):
        package = touch_dir(self.path("LocalAppData", "Packages", "Foo.Bar_abc"))
        collected = {"uninstall": [],
                     "appx": [{"family": "Foo.Bar_abc", "path": package}]}
        entities = footprint.build_entities(collected)
        self.assertEqual(len(entities), 1)
        self.assertEqual(entities[0]["appx_family"], "Foo.Bar_abc")
        self.assertEqual(entities[0]["data_dirs"], [package])

    def test_data_dir_is_derived_from_the_product_name(self):
        install = touch_dir(self.path("Programs", "FooApp"))
        touch_dir(os.path.join(self.local, "FooApp"))
        entities = footprint.build_entities(
            {"uninstall": [self.uninstall("FooApp", install)], "appx": []})
        self.assertEqual(entities[0]["data_dirs"],
                         [os.path.join(self.local, "FooApp")])

    def test_generic_names_never_derive_a_data_dir(self):
        install = touch_dir(self.path("Programs", "Microsoft"))
        touch_dir(os.path.join(self.local, "Microsoft"))
        entities = footprint.build_entities(
            {"uninstall": [self.uninstall("Microsoft", install)], "appx": []})
        self.assertEqual(entities[0]["data_dirs"], [])


class ApplyTests(TempFootprintCase):
    def test_auto_rule_paths_are_protected_and_never_cache(self):
        install = touch_dir(self.path("Programs", "FooApp"))
        data = touch_dir(os.path.join(self.local, "FooApp"))
        collected = {"uninstall": [self.uninstall("FooApp", install)], "appx": []}
        rules, manifest = footprint.apply([], collected)
        self.assertEqual(len(rules), 1)
        self.assertTrue(rules[0]["id"].startswith("auto_"))
        self.assertEqual({entry["type"] for entry in rules[0]["paths"]}, {"protected"})
        self.assertEqual({entry["path"] for entry in rules[0]["paths"]}, {install, data})
        self.assertEqual(manifest["summary"]["created_rules"], 1)

    def test_existing_software_receives_the_extra_location(self):
        install = touch_dir(self.path("Programs", "FooApp"))
        data = touch_dir(os.path.join(self.local, "FooApp"))
        existing = {"id": "foo", "software": "FooApp", "display_name_zh": "",
                    "aliases": [], "paths": [{"path": install, "type": "protected"}]}
        collected = {"uninstall": [self.uninstall("FooApp", install)], "appx": []}
        rules, manifest = footprint.apply([existing], collected)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["id"], "foo")
        self.assertEqual([entry["path"] for entry in rules[0]["paths"]], [install, data])
        self.assertEqual(rules[0]["paths"][1]["type"], "protected")
        self.assertEqual(manifest["summary"]["created_rules"], 0)

    def test_shared_container_is_never_added_as_a_software_location(self):
        collected = {"uninstall": [self.uninstall("Everything", "C:\\ProgramData")],
                     "appx": []}
        rules, manifest = footprint.apply([], collected)
        self.assertEqual(manifest["summary"]["paths"], 0)
        self.assertEqual(rules, [])          # 不建空规则

    def test_entity_without_location_is_ignored(self):
        collected = {"uninstall": [self.uninstall("Something Without Path")],
                     "appx": []}
        rules, manifest = footprint.apply([], collected)
        self.assertEqual(rules, [])
        self.assertEqual(manifest["summary"]["entities"], 0)


class ExternalRootsTests(TempFootprintCase):
    def _manifest(self):
        primary_install = touch_dir(self.path("Programs", "FooApp"))
        inside_data = touch_dir(self.path("Programs", "FooApp", "data"))
        outside_data = touch_dir(os.path.join(self.roaming, "FooApp"))
        return {
            "paths": {
                "foo": [
                    {"path": primary_install, "exists": True},
                    {"path": inside_data, "exists": True},
                    {"path": outside_data, "exists": True},
                ],
                "bar": [{"path": touch_dir(self.path("Elsewhere", "Bar")), "exists": True}],
            },
            "entities": {},
        }, primary_install, inside_data, outside_data

    def test_only_locations_outside_the_primary_root_are_returned(self):
        manifest, install, inside, outside = self._manifest()
        roots = footprint.external_roots(manifest, self.path("Programs"))
        self.assertEqual(roots, [outside])
        self.assertNotIn(install, roots)
        self.assertNotIn(inside, roots)

    def test_software_not_installed_inside_the_primary_root_is_skipped(self):
        manifest, _install, _inside, _outside = self._manifest()
        roots = footprint.external_roots(manifest, self.path("NoSuchRoot"))
        self.assertEqual(roots, [])

    def test_nested_roots_are_collapsed(self):
        outer = touch_dir(self.path("Other", "Outer"))
        inner = touch_dir(os.path.join(outer, "Inner"))
        primary = touch_dir(self.path("Programs", "FooApp"))
        manifest = {"paths": {"foo": [{"path": primary, "exists": True},
                                      {"path": outer, "exists": True},
                                      {"path": inner, "exists": True}]}}
        self.assertEqual(footprint.external_roots(manifest, self.path("Programs")), [outer])

    def test_limit_is_respected(self):
        primary = touch_dir(self.path("Programs", "FooApp"))
        paths = [{"path": primary, "exists": True}]
        for index in range(5):
            paths.append({"path": touch_dir(self.path("Other", f"P{index}")),
                          "exists": True})
        manifest = {"paths": {"foo": paths}}
        self.assertEqual(len(footprint.external_roots(manifest, self.path("Programs"),
                                                      limit=2)), 2)

    def test_rule_paths_are_used_when_the_manifest_does_not_list_them(self):
        # 数据库规则里本来就写着“同一软件在别处也有目录”，单根扫描也要补扫到。
        primary_install = touch_dir(self.path("Programs", "FooApp"))
        elsewhere = touch_dir(os.path.join(self.roaming, "FooApp"))
        rule_paths = {"foo": [{"path": primary_install, "type": "protected"},
                              {"path": elsewhere, "type": "protected"}]}
        roots = footprint.external_roots({}, self.path("Programs"), rule_paths=rule_paths)
        self.assertEqual(roots, [elsewhere])

    def test_rule_paths_with_wildcards_or_missing_dirs_are_skipped(self):
        primary = touch_dir(self.path("Programs", "FooApp"))
        rule_paths = {"foo": [{"path": primary},
                              {"path": os.path.join(primary, "*", "Cache")},
                              {"path": os.path.join(self.roaming, "Gone")}]}
        self.assertEqual(footprint.external_roots(
            {}, self.path("Programs"), rule_paths=rule_paths), [])


class ToDbRowsTests(TempFootprintCase):
    def test_rows_never_mark_a_path_as_cleanable(self):
        install = touch_dir(self.path("Programs", "FooApp"))
        _rules, manifest = footprint.apply(
            [], {"uninstall": [self.uninstall("FooApp", install)], "appx": []})
        software_rows, footprint_rows, evidence_rows = footprint.to_db_rows(manifest, "now")
        self.assertEqual(len(software_rows), 1)
        self.assertEqual(software_rows[0]["source"], "discovered")
        self.assertEqual({row["policy"] for row in footprint_rows}, {"readonly"})
        self.assertTrue(all(row["path"] for row in footprint_rows))
        self.assertTrue(evidence_rows)

    def test_empty_manifest_yields_empty_rows(self):
        self.assertEqual(footprint.to_db_rows({}), ([], [], []))


class EvidenceSafetyTests(unittest.TestCase):
    def test_registry_collection_never_raises(self):
        # 只读枚举本机卸载信息；即使某个键无权限也必须是“少一条”，不是崩溃。
        if evidence.winreg is None:
            self.skipTest("非 Windows 环境")
        entries = evidence.collect_uninstall_entries()
        self.assertIsInstance(entries, list)
        for entry in entries:
            self.assertTrue(entry.get("name"))
            self.assertIn("install_location", entry)

    def test_find_executables_ignores_installers_and_uninstallers(self):
        root = tempfile.mkdtemp(prefix="lda_exe_")
        self.addCleanup(shutil.rmtree, root, True)
        for name in ("App.exe", "setup.exe", "unins000.exe", "helper.exe", "update.exe"):
            with open(os.path.join(root, name), "wb") as handle:
                handle.write(b"MZ")
        found = [os.path.basename(item) for item in evidence.find_executables(root)]
        self.assertEqual(found, ["App.exe"])

    def test_probe_of_a_garbage_file_returns_empty_instead_of_crashing(self):
        root = tempfile.mkdtemp(prefix="lda_pe_")
        self.addCleanup(shutil.rmtree, root, True)
        garbage = os.path.join(root, "Bad.exe")
        with open(garbage, "wb") as handle:
            handle.write(b"not a portable executable")
        self.assertEqual(evidence.read_pe_version(garbage), {})
        self.assertEqual(evidence.probe_directory(root), {})


class SplitUninstallCommandTests(unittest.TestCase):
    def test_quoted_path_with_arguments_is_split_without_a_shell(self):
        self.assertEqual(
            main.split_uninstall_command('"C:\\Program Files\\Foo\\unins000.exe" /SILENT'),
            ["C:\\Program Files\\Foo\\unins000.exe", "/SILENT"])

    def test_empty_command_yields_no_arguments(self):
        self.assertEqual(main.split_uninstall_command(""), [])
        self.assertEqual(main.split_uninstall_command("   "), [])


class MultiRootCleanupTests(TempFootprintCase):
    def test_cleanup_range_accepts_any_scanned_root(self):
        primary = touch_dir(self.path("Programs"))
        extra = touch_dir(self.path("LocalAppData", "FooApp", "Cache"))
        rules = main.SoftwareRules(
            [{"id": "foo", "software": "FooApp",
              "paths": [{"path": extra, "type": "cache"}]}], [])
        allowed, _reason = main.is_safe_cleanup_root(
            extra, rules, [primary, self.local])
        self.assertTrue(allowed)

    def test_cleanup_range_still_rejects_a_path_outside_every_root(self):
        primary = touch_dir(self.path("Programs"))
        outside = touch_dir(self.path("Unrelated", "Cache"))
        rules = main.SoftwareRules(
            [{"id": "foo", "software": "FooApp",
              "paths": [{"path": outside, "type": "cache"}]}], [])
        allowed, _reason = main.is_safe_cleanup_root(outside, rules, [primary, self.local])
        self.assertFalse(allowed)


class ContainerRuleTests(TempFootprintCase):
    """“程序安装目录（保护）”这类容器规则不能被当成软件身份。"""

    def test_install_under_a_protected_container_gets_its_own_rule(self):
        container = touch_dir(self.path("Program Files"))
        install = touch_dir(os.path.join(container, "FooApp"))
        rules = main.SoftwareRules(
            [{"id": "program_files", "software": "程序安装目录（保护）",
              "paths": [{"path": container, "type": "forbidden"}]}], [])
        entity = footprint.build_entities(
            {"uninstall": [self.uninstall("FooApp", install)], "appx": []})[0]
        self.assertEqual(footprint.match_rule(entity, [], rules.match_dir), "")
        merged, manifest = footprint.apply(
            [{"id": "program_files", "software": "程序安装目录（保护）",
              "paths": [{"path": container, "type": "forbidden"}]}],
            {"uninstall": [self.uninstall("FooApp", install)], "appx": []},
            rules.match_dir)
        self.assertEqual(manifest["summary"]["created_rules"], 1)
        self.assertNotIn("program_files", manifest["entities"])
        self.assertEqual(merged[0]["paths"][0]["path"], container)   # 容器规则保持原样


class SupplementRootsTests(TempFootprintCase):
    def test_rules_declared_locations_are_scanned_too(self):
        install = touch_dir(self.path("Programs", "FooApp"))
        elsewhere = touch_dir(os.path.join(self.roaming, "FooApp"))
        rules = main.SoftwareRules([
            {"id": "foo", "software": "FooApp",
             "paths": [{"path": install, "type": "protected"},
                       {"path": elsewhere, "type": "protected"}]}], [])
        self.assertEqual(main.supplement_scan_roots(rules, self.path("Programs")),
                         [elsewhere])

    def test_software_not_present_under_the_scan_root_is_not_supplemented(self):
        elsewhere = touch_dir(os.path.join(self.roaming, "FooApp"))
        rules = main.SoftwareRules([
            {"id": "foo", "software": "FooApp",
             "paths": [{"path": elsewhere, "type": "protected"}]}], [])
        self.assertEqual(main.supplement_scan_roots(rules, self.path("Programs")), [])


class FootprintDatabaseTests(TempFootprintCase):
    """足迹库必须与随程序分发的识别库分开：前者是“这台机器”的快照。"""

    def _save(self, target, manifest):
        rows = footprint.to_db_rows(manifest, "2026-01-01T00:00:00")
        ok, reason = software_db.save_footprint(str(target), *rows, create=True)
        self.assertTrue(ok, reason)
        return software_db.load_footprint(str(target))

    def test_footprint_db_lives_in_user_data_not_next_to_the_program(self):
        target = software_db.footprint_database_path()
        self.assertTrue(str(target).startswith(self.local), target)
        self.assertNotEqual(target.name, software_db.DB_FILENAME)

    def test_first_save_creates_the_database_with_the_current_schema(self):
        target = software_db.footprint_database_path()
        self.assertFalse(target.exists())
        install = touch_dir(self.path("Programs", "FooApp"))
        _rules, manifest = footprint.apply(
            [], {"uninstall": [self.uninstall("FooApp", install)], "appx": []})
        loaded = self._save(target, manifest)
        self.assertTrue(target.exists())
        # 足迹库只需要 v2 表结构；它没有种子软件/保护模式，不走分发包的完整性校验。
        conn = software_db.connect(str(target), readonly=True)
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],
                         software_db.SCHEMA_VERSION)
        software_id = next(iter(manifest["entities"]))
        self.assertIn(software_id, loaded)
        self.assertEqual(loaded[software_id]["install_location"], install)
        self.assertEqual({item["policy"] for item in loaded[software_id]["paths"]},
                         {"readonly"})

    def test_rescanning_replaces_paths_instead_of_accumulating_them(self):
        target = software_db.footprint_database_path()
        install = touch_dir(self.path("Programs", "FooApp"))
        _rules, manifest = footprint.apply(
            [], {"uninstall": [self.uninstall("FooApp", install)], "appx": []})
        self._save(target, manifest)
        loaded = self._save(target, manifest)
        software_id = next(iter(manifest["entities"]))
        self.assertEqual(len(loaded[software_id]["paths"]), 1)

    def test_ensure_schema_can_create_an_explicit_database(self):
        target = os.path.join(self.root, "new", "custom.db")
        self.assertTrue(software_db.ensure_schema(target, create=True))
        self.assertTrue(os.path.isfile(target))

    def test_ensure_schema_does_not_create_a_file_when_not_asked_to(self):
        target = os.path.join(self.root, "new", "missing.db")
        self.assertFalse(software_db.ensure_schema(target))
        self.assertFalse(os.path.exists(target))


if __name__ == "__main__":
    unittest.main()