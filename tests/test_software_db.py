"""本地识别数据库（software_db.py）与主程序接入的针对性测试。

覆盖：建库/导入/幂等/回退/schema 版本、可清理导出的安全降级、
多目录归集与去重、中文与空格与环境变量路径、用户自定义规则、
离线校验，以及"身份识别与可清理性分开判断"这条铁律。

所有测试都只在 %TEMP% 下的临时目录里读写，不触碰真实系统目录，
也不对真实缓存做任何删除。
"""
import json
import os
import queue
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

import main                                                       # noqa: E402
import software_db                                                # noqa: E402

ENV_VAR = "LDA_DBTEST_ROOT"


def write_file(path, size):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"\0" * size)


def walk_once(root, rules):
    """跑一次真实遍历并取回结果事件（复用主程序实现，不做删除）。"""
    out = queue.Queue()
    main.scandir_walk(root, threading.Event(), out, rules=rules)
    result = None
    while True:
        try:
            event = out.get_nowait()
        except queue.Empty:
            break
        if event.get("type") in ("finished", "failed", "cancelled"):
            result = event
    if result is None:
        raise AssertionError("遍历没有返回结果")
    return result


class DatabaseCase(unittest.TestCase):
    """提供临时目录、临时数据库与"伪装成程序目录"的加载环境。"""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="lda_db_")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.runtime = Path(self.root) / "runtime"
        self.runtime.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(self.root) / software_db.DB_FILENAME
        # 规则模板里用到的变量统一指向临时目录，保证模板真的能展开。
        os.environ[ENV_VAR] = self.root
        self.addCleanup(os.environ.pop, ENV_VAR, None)

    # ---------------------------------------------------------------- 工具
    def build(self, rules_doc=None, seed_doc=None):
        """在临时位置建库，返回构建摘要。

        seed_doc 省略时显式传一个空种子：生产环境默认会导入项目里的
        software_seed.json，测试必须与之隔离，否则断言会随预置数据量变化。
        """
        rules_file = seed_file = None
        if rules_doc is not None:
            rules_file = Path(self.root) / "rules_input.json"
            rules_file.write_text(json.dumps(rules_doc, ensure_ascii=False), encoding="utf-8")
        if seed_doc is None:
            seed_doc = {"schema_version": 1, "software": []}
        seed_file = Path(self.root) / "seed_input.json"
        seed_file.write_text(json.dumps(seed_doc, ensure_ascii=False), encoding="utf-8")
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            return software_db.build_database(self.db_path, rules_file, seed_file)

    def load(self, rules_doc):
        """把临时目录伪装成程序目录（含 JSON 与数据库），走真实加载路径。"""
        (self.runtime / main.RULES_FILENAME).write_text(
            json.dumps(rules_doc, ensure_ascii=False), encoding="utf-8")
        if self.db_path.is_file():
            shutil.copy(self.db_path, self.runtime / software_db.DB_FILENAME)
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            return main.load_software_rules()

    def sql(self, statement, params=()):
        conn = sqlite3.connect(str(self.db_path))
        try:
            return conn.execute(statement, params).fetchall()
        finally:
            conn.close()

    def exec_sql(self, statement, params=()):
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(statement, params)
            conn.commit()
        finally:
            conn.close()


BASE_RULES = {
    "schema_version": 1,
    "protect_patterns": ["*\\cookies", "*\\login data"],
    "rules": [
        {"id": "demo_browser", "software": "示例浏览器",
         "paths": [{"path": "%" + ENV_VAR + "%\\DemoBrowser\\User Data\\*\\Cache",
                    "type": "cache", "label": "网页缓存"},
                   {"path": "%" + ENV_VAR + "%\\DemoBrowser\\User Data\\*\\Cookies",
                    "type": "protected", "label": "登录态"},
                   {"path": "%" + ENV_VAR + "%\\DemoBrowser\\Body",
                    "type": "forbidden", "label": "程序本体"}]},
    ],
}


# ---------------------------------------------------------------------------
# 1. 建库、导入与回退
# ---------------------------------------------------------------------------
class DatabaseBuildTests(DatabaseCase):
    def test_new_database_is_created_with_the_current_schema_version(self):
        self.build(BASE_RULES)
        self.assertTrue(self.db_path.is_file())
        self.assertEqual(self.sql("PRAGMA user_version")[0][0], software_db.SCHEMA_VERSION)
        tables = {row[0] for row in self.sql("SELECT name FROM sqlite_master WHERE type='table'")}
        for expected in ("meta", "software", "path_rule", "protect_pattern", "alias"):
            self.assertIn(expected, tables)

    def test_existing_json_rules_keep_their_original_semantics(self):
        self.build(BASE_RULES)
        rules, patterns, info = software_db.load_rules(self.db_path)
        self.assertIsNotNone(rules)
        by_path = {entry["path"]: entry for rule in rules for entry in rule["paths"]}
        cache_path = os.path.normpath(os.environ[ENV_VAR] + r"\DemoBrowser\User Data\*\Cache")
        self.assertEqual(by_path[cache_path]["type"], "cache")
        self.assertTrue(any("cookies" in pattern.lower() for pattern in patterns), patterns)
        # forbidden 与 protected 都保持不可清理。
        kinds = {entry["type"] for rule in rules for entry in rule["paths"]}
        self.assertIn("forbidden", kinds)
        self.assertIn("protected", kinds)
        self.assertEqual(info["cache"], 1)

    def test_repeated_import_is_idempotent(self):
        first = self.build(BASE_RULES, {"software": [{"software_id": "extra", "name_zh": "附加软件",
                                                      "paths": [{"path": "%" + ENV_VAR + "%\\Extra\\Cache",
                                                                 "kind": "cache",
                                                                 "safety": "cache_removable",
                                                                 "label": "缓存",
                                                                 "evidence": "测试",
                                                                 "verified": 1}]}]})
        second = self.build(BASE_RULES, {"software": [{"software_id": "extra", "name_zh": "附加软件",
                                                       "paths": [{"path": "%" + ENV_VAR + "%\\Extra\\Cache",
                                                                  "kind": "cache",
                                                                  "safety": "cache_removable",
                                                                  "label": "缓存",
                                                                  "evidence": "测试",
                                                                  "verified": 1}]}]})
        self.assertEqual(first["software"], second["software"])
        self.assertEqual(first["paths"], second["paths"])
        self.assertEqual(len(self.sql("SELECT * FROM path_rule WHERE software_id='extra'")), 1)

    def test_stats_come_from_real_queries_and_the_real_file_size(self):
        self.build(BASE_RULES)
        stats = software_db.query_stats(self.db_path)
        self.assertEqual(stats["software"],
                         self.sql("SELECT COUNT(*) FROM software")[0][0])
        self.assertEqual(stats["paths"], self.sql("SELECT COUNT(*) FROM path_rule")[0][0])
        self.assertEqual(stats["bytes"], os.path.getsize(self.db_path))
        self.assertGreater(stats["bytes"], 0)

    def test_missing_database_falls_back_to_json_only(self):
        rules = self.load(BASE_RULES)
        self.assertIn("demo_browser", rules.rules)
        # 显式路径不存在时还会继续找程序目录里的库，所以要把程序目录隔离成空目录，
        # 才能验证"完全没有数据库"这一情形。
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            loaded, patterns, info = software_db.load_rules(self.db_path)
        self.assertIsNone(loaded)
        self.assertIsNone(patterns)
        self.assertTrue(info["error"])

    def test_corrupt_database_is_refused_without_crashing(self):
        self.db_path.write_bytes(b"this is not a sqlite database" * 40)
        loaded, patterns, info = software_db.load_rules(self.db_path)
        self.assertIsNone(loaded)
        self.assertIsNone(patterns)
        self.assertTrue(info["error"])
        rules = self.load(BASE_RULES)               # 主程序照常按 JSON 识别
        self.assertIn("demo_browser", rules.rules)

    def test_newer_schema_version_is_refused_instead_of_misread(self):
        self.build(BASE_RULES)
        self.exec_sql(f"PRAGMA user_version = {software_db.SCHEMA_VERSION + 5}")
        loaded, _patterns, info = software_db.load_rules(self.db_path)
        self.assertIsNone(loaded)
        self.assertIn("版本", info["error"])

    def test_database_never_overwrites_an_existing_file_when_build_fails(self):
        self.build(BASE_RULES)
        before = self.db_path.read_bytes()
        broken = Path(self.root) / "broken.json"
        broken.write_text("{ not json", encoding="utf-8")
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            with self.assertRaises(Exception):
                software_db.build_database(self.db_path, broken, None)
        self.assertEqual(self.db_path.read_bytes(), before)
        self.assertEqual([p.name for p in Path(self.root).glob(".lda_db_*.tmp")], [])


# ---------------------------------------------------------------------------
# 2. 可清理导出的安全降级（识别 ≠ 允许清理）
# ---------------------------------------------------------------------------
class SafetyExportTests(DatabaseCase):
    def _vendor_entry(self, rules):
        """取出"厂商产品"那条规则里、落在 Vendor\\Product 下的路径条目。"""
        prefix = os.path.normpath(os.environ[ENV_VAR] + r"\Vendor\Product").lower()
        for rule in rules:
            for entry in rule["paths"]:
                if entry["path"].lower().startswith(prefix):
                    return entry
        raise AssertionError("没有找到厂商产品的路径规则：" + str(rules))

    @staticmethod
    def _only_entry(rules):
        """唯一一条规则的唯一一条路径。"""
        entries = [entry for rule in rules for entry in rule["paths"]]
        if len(entries) != 1:
            raise AssertionError("期望只有一条路径规则：" + str(rules))
        return entries[0]

    def _seed(self, **path_kwargs):
        entry = {"path": "%" + ENV_VAR + "%\\Vendor\\Product\\Cache", "kind": "cache",
                 "safety": software_db.SAFETY_CACHE, "label": "缓存",
                 "evidence": "测试用", "verified": 1}
        entry.update(path_kwargs)
        return {"software": [{"software_id": "vendor_product", "name_zh": "厂商产品",
                              "paths": [entry]}]}

    def test_cache_removable_and_verified_exports_as_clearable(self):
        self.build(BASE_RULES, self._seed())
        rules, _patterns, info = software_db.load_rules(self.db_path)
        entry = self._vendor_entry(rules)
        self.assertEqual(entry["type"], "cache")

    def test_unverified_cache_removable_is_downgraded_to_protected(self):
        self.build(BASE_RULES, self._seed(verified=0))
        rules, _patterns, _info = software_db.load_rules(self.db_path)
        entry = self._vendor_entry(rules)
        self.assertEqual(entry["type"], "protected")

    def test_pending_verification_exports_as_protected(self):
        self.build(BASE_RULES, self._seed(safety=software_db.SAFETY_PENDING))
        rules, _patterns, _info = software_db.load_rules(self.db_path)
        entry = self._vendor_entry(rules)
        self.assertEqual(entry["type"], "protected")

    def test_forbidden_stays_forbidden(self):
        self.build(BASE_RULES, self._seed(safety=software_db.SAFETY_FORBIDDEN,
                                          path="%" + ENV_VAR + "%\\Vendor\\Product"))
        rules, _patterns, _info = software_db.load_rules(self.db_path)
        entry = self._vendor_entry(rules)
        self.assertEqual(entry["type"], "forbidden")

    def test_non_allowlisted_leaf_name_is_downgraded(self):
        self.build(BASE_RULES, self._seed(path="%" + ENV_VAR + "%\\Vendor\\Product\\User Data"))
        rules, _patterns, _info = software_db.load_rules(self.db_path)
        entry = self._vendor_entry(rules)
        self.assertEqual(entry["type"], "protected")

    def test_too_shallow_cache_path_is_downgraded(self):
        self.build(BASE_RULES, self._seed(path="C:\\Cache"))
        rules, _patterns, _info = software_db.load_rules(self.db_path)
        vendor = [rule for rule in rules if rule["id"] == "vendor_product"][0]
        self.assertEqual(vendor["paths"][0]["type"], "protected")

    def test_json_sourced_cache_rules_keep_their_verified_semantics(self):
        # JSON 导入的规则是本项目人工核验过的，豁免叶子名白名单，但其他检查照旧。
        self.build({"schema_version": 1, "protect_patterns": ["*\\cookies"],
                    "rules": [{"id": "legacy", "software": "历史规则",
                               "paths": [{"path": "%" + ENV_VAR + "%\\Legacy\\Odd Name Cache",
                                          "type": "cache", "label": "缓存"}]}]})
        rules, _patterns, _info = software_db.load_rules(self.db_path)
        self.assertEqual(self._only_entry(rules)["type"], "cache")

    def test_protect_patterns_beat_a_database_cache_rule(self):
        self.build(BASE_RULES, self._seed(path="%" + ENV_VAR + "%\\Vendor\\Product\\Cache\\Cookies"))
        rules = self.load(BASE_RULES)
        target = os.path.normpath(os.environ[ENV_VAR] + r"\Vendor\Product\Cache\Cookies")
        self.assertTrue(rules.is_protected(target))
        self.assertIsNone(rules.declared_cache_root(target))

    def test_unknown_software_identifier_is_reported_by_validation(self):
        self.build(BASE_RULES)
        self.exec_sql("PRAGMA foreign_keys = OFF")
        self.exec_sql("INSERT INTO path_rule(software_id, path_template, path_kind, safety) "
                      "VALUES('ghost', ?, 'cache', ?)",
                      ("%" + ENV_VAR + "%\\Ghost\\Cache", software_db.SAFETY_CACHE))
        problems = software_db.validate_database(self.db_path)
        self.assertTrue(any("software_id" in item for item in problems), problems)


# ---------------------------------------------------------------------------
# 3. 归集识别：一条中文软件条目 + 求和 + 去重
# ---------------------------------------------------------------------------
class AggregationTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        os.environ[ENV_VAR] = self.root

    def _rules(self):
        return main.SoftwareRules(*main.parse_rules_document(BASE_RULES))

    def test_scattered_directories_collapse_into_one_row(self):
        write_file(os.path.join(self.root, "DemoBrowser", "User Data", "profileA", "Cache", "a.bin"),
                   300 * 1024)
        write_file(os.path.join(self.root, "DemoBrowser", "User Data", "profileB", "Cache", "b.bin"),
                   200 * 1024)
        write_file(os.path.join(self.root, "DemoBrowser", "Body", "app.exe"), 50 * 1024)
        result = walk_once(self.root, self._rules())
        self.assertEqual(len(result["software"]), 1)
        row = result["software"][0]
        self.assertEqual(row["name"], "示例浏览器")
        self.assertEqual(row["bytes"], 550 * 1024)
        self.assertEqual(row["cache_bytes"], 500 * 1024)
        self.assertEqual(len(row["roots"]), 2)
        self.assertTrue(row["clearable"])

    def test_the_same_path_is_never_counted_twice(self):
        # 同一软件的两条规则指向同一目录时，文件只能算一次。
        write_file(os.path.join(self.root, "Vendor", "Product", "Cache", "a.bin"), 100 * 1024)
        doc = {"schema_version": 1, "protect_patterns": ["*\\cookies"],
               "rules": [{"id": "dup", "software": "重复规则",
                          "paths": [{"path": "%" + ENV_VAR + "%\\Vendor\\Product\\Cache",
                                     "type": "cache"},
                                    {"path": "%" + ENV_VAR + "%\\Vendor\\Product\\Cache",
                                     "type": "cache"}]}]}
        rules = main.SoftwareRules(*main.parse_rules_document(doc))
        result = walk_once(self.root, rules)
        self.assertEqual(result["software"][0]["bytes"], 100 * 1024)

    def test_nested_cache_paths_are_not_double_counted(self):
        write_file(os.path.join(self.root, "App", "Cache", "sub", "a.bin"), 40 * 1024)
        write_file(os.path.join(self.root, "App", "Cache", "b.bin"), 60 * 1024)
        doc = {"schema_version": 1, "protect_patterns": ["*\\cookies"],
               "rules": [{"id": "nest", "software": "嵌套规则",
                          "paths": [{"path": "%" + ENV_VAR + "%\\App\\Cache", "type": "cache"},
                                    {"path": "%" + ENV_VAR + "%\\App\\Cache\\sub", "type": "cache"}]}]}
        rules = main.SoftwareRules(*main.parse_rules_document(doc))
        result = walk_once(self.root, rules)
        self.assertEqual(result["software"][0]["bytes"], 100 * 1024)

    def test_chinese_and_spaces_and_case_are_handled(self):
        target = os.path.join(self.root, "示例 软件", "用户 数据", "Cache")
        write_file(os.path.join(target, "缓存 文件.bin"), 12 * 1024)
        doc = {"schema_version": 1, "protect_patterns": ["*\\cookies"],
               "rules": [{"id": "cn", "software": "中文示例",
                          "paths": [{"path": "%" + ENV_VAR + "%\\示例 软件\\用户 数据\\cache",
                                     "type": "cache"}]}]}
        rules = main.SoftwareRules(*main.parse_rules_document(doc))
        result = walk_once(self.root, rules)
        self.assertEqual(result["software"][0]["bytes"], 12 * 1024)

    def test_cache_directory_without_any_exe_is_still_recognized(self):
        write_file(os.path.join(self.root, "DemoBrowser", "User Data", "p", "Cache", "x.bin"), 9 * 1024)
        result = walk_once(self.root, self._rules())
        self.assertEqual(result["software"][0]["name"], "示例浏览器")

    def test_unowned_temp_directory_is_classified_and_not_clearable(self):
        write_file(os.path.join(self.root, "Mystery", "data.bin"), 7 * 1024)
        result = walk_once(self.root, self._rules())
        row = [item for item in result["software"] if item["key"] == "__content_cache__"][0]
        self.assertEqual(row["name"], "其他缓存与临时数据")
        self.assertFalse(row["clearable"])
        self.assertEqual(row["roots"], [])


# ---------------------------------------------------------------------------
# 4. 主程序接入：叠加数据库与用户规则
# ---------------------------------------------------------------------------
class IntegrationTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        os.environ[ENV_VAR] = self.root

    def test_database_rules_are_merged_with_the_existing_json(self):
        seed = {"software": [{"software_id": "vendor_product", "name_zh": "厂商产品",
                              "paths": [{"path": "%" + ENV_VAR + "%\\Vendor\\Product\\Cache",
                                         "kind": "cache", "safety": "cache_removable",
                                         "label": "缓存", "evidence": "测试", "verified": 1}]}]}
        self.build(BASE_RULES, seed)
        rules = self.load(BASE_RULES)
        self.assertIn("demo_browser", rules.rules)          # 原 JSON 规则仍在
        self.assertIn("vendor_product", rules.rules)        # 数据库规则叠加进来
        self.assertIn(software_db.DB_FILENAME, rules.source)
        self.assertIn(main.RULES_FILENAME, rules.source)

    def test_same_software_id_from_both_sources_stays_one_row(self):
        seed = {"software": [{"software_id": "demo_browser", "name_zh": "示例浏览器",
                              "paths": [{"path": "%" + ENV_VAR + "%\\DemoBrowser\\User Data\\*\\GPUCache",
                                         "kind": "cache", "safety": "cache_removable",
                                         "label": "GPU 缓存", "evidence": "测试", "verified": 1}]}]}
        self.build(BASE_RULES, seed)
        rules = self.load(BASE_RULES)
        self.assertEqual(len(rules.rules["demo_browser"]["paths"]), 4)
        write_file(os.path.join(self.root, "DemoBrowser", "User Data", "p", "Cache", "a.bin"),
                   10 * 1024)
        write_file(os.path.join(self.root, "DemoBrowser", "User Data", "p", "GPUCache", "b.bin"),
                   5 * 1024)
        result = walk_once(self.root, rules)
        rows = [row for row in result["software"] if row["key"] == "demo_browser"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["bytes"], 15 * 1024)

    def test_database_protect_patterns_are_added_not_replaced(self):
        seed = {"software": [{"software_id": "vendor_product", "name_zh": "厂商产品",
                              "paths": [{"path": "%" + ENV_VAR + "%\\Vendor\\Product",
                                         "kind": "chat", "safety": "protected_readonly",
                                         "label": "聊天记录", "evidence": "测试"}]}]}
        self.build(BASE_RULES, seed)
        rules = self.load(BASE_RULES)
        self.assertTrue(rules.is_protected(r"C:\any\Cookies"))          # 原 JSON 的
        self.assertTrue(any("cookies" in p.lower() for p in rules.protect_patterns))

    def test_corrupt_database_keeps_the_app_working_on_json_rules(self):
        (self.runtime / main.RULES_FILENAME).write_text(
            json.dumps(BASE_RULES, ensure_ascii=False), encoding="utf-8")
        (self.runtime / software_db.DB_FILENAME).write_bytes(b"\x00broken" * 100)
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            rules = main.load_software_rules()
        self.assertIn("demo_browser", rules.rules)
        self.assertNotIn(software_db.DB_FILENAME, rules.source)


# ---------------------------------------------------------------------------
# 5. 用户自定义规则（未知目录学习入口的落盘部分）
# ---------------------------------------------------------------------------
class UserRulesTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        os.environ[ENV_VAR] = self.root

    def _dir(self, relative):
        path = os.path.join(self.root, relative)
        os.makedirs(path, exist_ok=True)
        return path

    def test_learning_defaults_to_protected_readonly(self):
        target = self._dir(Path("Mystery") / "AppData")
        ui = Path(self.root) / "user_rules.json"
        ok, _message, notes = software_db.learn_path(target, "未知软件", user_rules_path=ui)
        self.assertTrue(ok)
        data = json.loads(ui.read_text(encoding="utf-8"))
        self.assertEqual(data["rules"][0]["paths"][0]["type"], "protected")
        self.assertTrue(any("受保护" in note for note in notes))

    def test_learning_refuses_cache_for_a_non_allowlisted_leaf(self):
        target = self._dir(Path("Mystery") / "Stuff")
        ui = Path(self.root) / "user_rules.json"
        _ok, _message, notes = software_db.learn_path(target, "未知软件", allow_cache=True,
                                                      user_rules_path=ui)
        data = json.loads(ui.read_text(encoding="utf-8"))
        self.assertEqual(data["rules"][0]["paths"][0]["type"], "protected")
        self.assertTrue(any("白名单" in note for note in notes))

    def test_learning_can_mark_a_real_cache_directory_after_the_safety_check(self):
        target = self._dir(Path("Vendor") / "Product" / "Cache")
        ui = Path(self.root) / "user_rules.json"
        _ok, _message, notes = software_db.learn_path(target, "厂商产品", allow_cache=True,
                                                      user_rules_path=ui)
        data = json.loads(ui.read_text(encoding="utf-8"))
        self.assertEqual(data["rules"][0]["paths"][0]["type"], "cache")
        self.assertTrue(any("可清理" in note for note in notes))

    def test_user_rule_cannot_override_protect_patterns(self):
        target = self._dir(Path("Vendor") / "Product" / "Cache" / "Cookies")
        ui = Path(self.root) / "user_rules.json"
        _ok, _message, notes = software_db.learn_path(target, "厂商产品", allow_cache=True,
                                                      user_rules_path=ui)
        data = json.loads(ui.read_text(encoding="utf-8"))
        self.assertEqual(data["rules"][0]["paths"][0]["type"], "protected")
        self.assertTrue(any("保护" in note for note in notes))

    def test_learning_refuses_a_directory_that_does_not_exist(self):
        ok, message, _notes = software_db.learn_path(
            os.path.join(self.root, "not-there"), "未知软件",
            user_rules_path=Path(self.root) / "user_rules.json")
        self.assertFalse(ok)
        self.assertIn("不存在", message)

    def test_learning_the_same_directory_twice_does_not_duplicate(self):
        target = self._dir(Path("Vendor") / "Product" / "Cache")
        ui = Path(self.root) / "user_rules.json"
        software_db.learn_path(target, "厂商产品", user_rules_path=ui)
        ok, message, _notes = software_db.learn_path(target, "厂商产品", user_rules_path=ui)
        self.assertFalse(ok)
        self.assertIn("已存在", message)
        data = json.loads(ui.read_text(encoding="utf-8"))
        self.assertEqual(len(data["rules"][0]["paths"]), 1)

    def test_user_rules_are_loaded_alongside_json_and_database(self):
        target = self._dir(Path("Vendor") / "Product" / "Cache")
        software_db.learn_path(target, "厂商产品", allow_cache=True,
                               user_rules_path=self.runtime / software_db.USER_RULES_FILENAME)
        self.build(BASE_RULES)
        rules = self.load(BASE_RULES)
        self.assertIn("demo_browser", rules.rules)
        self.assertTrue(any(rule["software"] == "厂商产品" for rule in rules.rules.values()))
        self.assertIn(software_db.USER_RULES_FILENAME, rules.source)

    def test_user_rule_paths_join_the_same_row_as_database_rules(self):
        target = self._dir(Path("Vendor") / "Product" / "Cache")
        seed = {"software": [{"software_id": "vendor_product", "name_zh": "厂商产品",
                              "paths": [{"path": target + "\\Sub", "kind": "cache",
                                         "safety": "pending_verification", "label": "待验证",
                                         "evidence": "测试"}]}]}
        self.build(BASE_RULES, seed)
        software_db.learn_path(target, "厂商产品", software_id="vendor_product",
                               user_rules_path=self.runtime / software_db.USER_RULES_FILENAME)
        rules = self.load(BASE_RULES)
        self.assertEqual(len(rules.rules["vendor_product"]["paths"]), 2)


# ---------------------------------------------------------------------------
# 6. 离线诊断与校验
# ---------------------------------------------------------------------------
class ExplainAndValidateTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        os.environ[ENV_VAR] = self.root
        self.build(BASE_RULES, {"software": [{"software_id": "vendor_product",
                                              "name_zh": "厂商产品", "name_en": "VendorProduct",
                                              "paths": [{"path": "%" + ENV_VAR + "%\\Vendor\\Product\\Cache",
                                                         "kind": "cache",
                                                         "safety": "cache_removable",
                                                         "label": "缓存", "evidence": "测试",
                                                         "verified": 1}]}]})
        shutil.copy(self.db_path, self.runtime / software_db.DB_FILENAME)

    def test_built_database_passes_validation(self):
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            problems = software_db.validate_database(self.db_path)
        self.assertEqual(problems, [], problems)

    def test_validation_flags_an_unsafe_cache_rule(self):
        self.exec_sql("INSERT INTO software(software_id, name_zh) VALUES('bad', '危险软件')")
        self.exec_sql("INSERT INTO path_rule(software_id, path_template, path_kind, safety, "
                      "verified, source) VALUES('bad', ?, 'cache', ?, 1, 'preset')",
                      ("%" + ENV_VAR + "%\\Bad\\User Data", software_db.SAFETY_CACHE))
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            problems = software_db.validate_database(self.db_path)
        self.assertTrue(any("降级" in item and "缓存目录名" in item for item in problems), problems)

    def test_validation_flags_a_shallow_cache_root(self):
        self.exec_sql("INSERT INTO software(software_id, name_zh) VALUES('bad', '危险软件')")
        self.exec_sql("INSERT INTO path_rule(software_id, path_template, path_kind, safety, "
                      "verified, source) VALUES('bad', ?, 'cache', ?, 1, 'preset')",
                      ("C:\\Cache", software_db.SAFETY_CACHE))
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            problems = software_db.validate_database(self.db_path)
        self.assertTrue(any("降级" in item and "层数" in item for item in problems), problems)

    def test_validation_flags_an_unverified_cache_declaration(self):
        self.exec_sql("INSERT INTO software(software_id, name_zh) VALUES('bad', '危险软件')")
        self.exec_sql("INSERT INTO path_rule(software_id, path_template, path_kind, safety, "
                      "verified, source) VALUES('bad', ?, 'cache', ?, 0, 'preset')",
                      ("%" + ENV_VAR + "%\\Bad\\Cache", software_db.SAFETY_CACHE))
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            problems = software_db.validate_database(self.db_path)
        self.assertTrue(any("未标记为已核验" in item for item in problems), problems)

    def test_validation_flags_an_invalid_path_template(self):
        self.exec_sql("INSERT INTO software(software_id, name_zh) VALUES('bad', '危险软件')")
        self.exec_sql("INSERT INTO path_rule(software_id, path_template, path_kind, safety) "
                      "VALUES('bad', 'relative\\path\\Cache', 'cache', 'pending_verification')")
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            problems = software_db.validate_database(self.db_path)
        self.assertTrue(any("无效路径" in item for item in problems), problems)

    def test_validation_flags_a_missing_database(self):
        missing = Path(self.root) / "nope.db"
        # 程序目录要指向一个真正空的目录，否则会找到 setUp 里建好的库或项目里的库。
        empty = Path(self.root) / "empty_runtime"
        empty.mkdir(exist_ok=True)
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[empty]):
            problems = software_db.validate_database(missing)
        self.assertTrue(any("未找到数据库" in item for item in problems), problems)

    def test_explain_reports_a_clearable_cache_root(self):
        target = os.path.normpath(os.environ[ENV_VAR] + r"\Vendor\Product\Cache")
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            report = software_db.explain(target)
        self.assertEqual(report["identity"], "厂商产品")
        self.assertTrue(report["clearable"])
        self.assertFalse(report["protected"])

    def test_explain_reports_a_subdirectory_as_not_clearable(self):
        target = os.path.normpath(os.environ[ENV_VAR] + r"\Vendor\Product\Cache\Sub")
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            report = software_db.explain(target)
        self.assertFalse(report["clearable"])

    def test_explain_reports_protect_patterns_as_the_reason(self):
        target = os.path.normpath(os.environ[ENV_VAR] + r"\Vendor\Product\Cache\Cookies")
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            report = software_db.explain(target)
        self.assertTrue(report["protected"])
        self.assertFalse(report["clearable"])
        self.assertIn("protect_patterns", report["reason"])

    def test_explain_reports_unknown_directories_as_protected(self):
        target = os.path.normpath(os.environ[ENV_VAR] + r"\SomethingElse")
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            report = software_db.explain(target)
        self.assertEqual(report["identity"], "")
        self.assertFalse(report["clearable"])
        self.assertIn(main.UNKNOWN_SOFTWARE, report["reason"])

    def test_weak_matches_are_only_hints(self):
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            hints = software_db.hint_for("VendorProduct")
        self.assertTrue(hints)
        self.assertEqual(hints[0]["software_id"], "vendor_product")
        # 候选提示只是提示：它不会让一个未命中路径规则的目录变成可清理。
        target = os.path.normpath(os.environ[ENV_VAR] + r"\VendorProduct")
        with mock.patch.object(main, "runtime_resource_dirs", return_value=[self.runtime]):
            report = software_db.explain(target)
        self.assertEqual(report["identity"], "")
        self.assertFalse(report["clearable"])
        self.assertTrue(report["candidates"])


# ---------------------------------------------------------------------------
# 7. 全离线：不联网、不上传、不改注册表
# ---------------------------------------------------------------------------
class OfflineTests(unittest.TestCase):
    def test_database_module_has_no_network_or_upload_calls(self):
        source = open(os.path.join(PROJECT, "software_db.py"), encoding="utf-8").read()
        for banned in ("socket", "urllib", "requests", "http.client", "ftplib", "smtplib",
                       "telemetry", "winreg", "subprocess"):
            self.assertNotIn(f"import {banned}", source, banned)
            self.assertNotIn(f"from {banned} import", source, banned)
        self.assertNotIn("urlopen", source)
        self.assertNotIn("upload", source.lower())

    def test_validation_only_opens_local_files(self):
        source = open(os.path.join(PROJECT, "software_db.py"), encoding="utf-8").read()
        self.assertIn("PRAGMA query_only = ON", source)   # 预置库只读加载
        self.assertIn("PRAGMA integrity_check", source)


# ---------------------------------------------------------------------------
# 8. 随项目分发的真实数据：种子文件与识别库本身必须自洽、不虚报
# ---------------------------------------------------------------------------
class ShippedDataTests(unittest.TestCase):
    """直接检查真实的 software_seed.json / software_database.db。

    这些断言针对实际文件，不是构造出来的样例：声明可清理的每一条都必须
    能通过同一套安全检查，统计数字必须与文件内容一致。
    """

    def setUp(self):
        self.seed_path = Path(PROJECT) / software_db.SEED_FILENAME
        self.db_path = Path(PROJECT) / software_db.DB_FILENAME
        if not self.seed_path.is_file():
            self.skipTest("尚未生成 software_seed.json")
        self.seed = json.loads(self.seed_path.read_text(encoding="utf-8-sig"))

    def _paths(self):
        for entry in self.seed.get("software") or []:
            for item in entry.get("paths") or []:
                yield entry, item

    def test_seed_declared_counts_match_the_actual_content(self):
        declared = (self.seed.get("meta") or {}).get("counts") or {}
        software = self.seed.get("software") or []
        paths = list(self._paths())
        cache = [item for _entry, item in paths
                 if item["safety"] == software_db.SAFETY_CACHE]
        self.assertEqual(declared.get("software"), len(software))
        self.assertEqual(declared.get("paths"), len(paths))
        self.assertEqual(declared.get("cache_removable"), len(cache))
        self.assertGreater(len(software), 0)

    def test_every_seed_path_expands_to_an_absolute_path(self):
        """路径模板必须是可展开的绝对路径。

        唯一例外：``**\\名称`` 形式的盘符无关规则（回收站、页面文件、装在非系统盘
        的软件等）。它们必须不是 cache 性质、不可清理，且数量与 meta 声明一致——
        不允许悄悄多出别的相对路径。
        """
        hints = []
        for entry, item in self._paths():
            expanded = main.expand_rule_path(item["path"])
            self.assertTrue(expanded, f"{entry['software_id']} 的路径无法展开：{item['path']}")
            if os.path.isabs(expanded):
                continue
            label = f"{entry['software_id']} 的相对路径不受支持：{item['path']}"
            self.assertTrue(item["path"].replace("/", "\\").startswith("**\\"), label)
            self.assertNotEqual(item["kind"], "cache", f"** 模板不得声明为缓存：{item['path']}")
            self.assertNotEqual(item["safety"], software_db.SAFETY_CACHE,
                                f"** 模板不得可清理：{item['path']}")
            hints.append(item)
        declared = ((self.seed.get("meta") or {}).get("counts") or {}).get("wildcard_relative")
        self.assertEqual(len(hints), declared, "meta 里的 wildcard_relative 数量必须与实际一致")

    def test_no_software_id_or_path_is_duplicated(self):
        seen_software = set()
        for entry in self.seed.get("software") or []:
            self.assertNotIn(entry["software_id"], seen_software, entry["software_id"])
            seen_software.add(entry["software_id"])
            self.assertTrue(entry.get("name_zh"), entry["software_id"])
            seen_paths = set()
            for item in entry.get("paths") or []:
                self.assertNotIn(item["path"], seen_paths, f"{entry['software_id']}:{item['path']}")
                seen_paths.add(item["path"])

    def test_every_clearable_path_passes_the_same_safety_gate(self):
        for entry, item in self._paths():
            if item["safety"] != software_db.SAFETY_CACHE:
                continue
            expanded = main.expand_rule_path(item["path"])
            problem = software_db.cache_path_problem(expanded)
            self.assertIsNone(problem, f"{entry['software_id']} :: {item['path']} :: {problem}")
            self.assertTrue(item.get("verified"),
                            f"{entry['software_id']} 声明可清理却没有标记已核验：{item['path']}")

    def test_unsure_paths_default_to_protected_not_clearable(self):
        for _entry, item in self._paths():
            self.assertIn(item["safety"], software_db.SAFETY_VALUES)
            if not item.get("verified"):
                self.assertNotEqual(item["safety"], software_db.SAFETY_CACHE,
                                    f"未核验的路径不得可清理：{item['path']}")

    def test_packaged_exe_prefers_the_database_next_to_it(self):
        """打包后：EXE 同级的外置库优先于内置兜底副本（§6 兼容与打包）。"""
        root = Path(tempfile.mkdtemp(prefix="lda_frozen_"))
        self.addCleanup(shutil.rmtree, root, True)
        exe_dir = Path(str(root / "exe_home")).resolve()
        bundle_dir = Path(str(root / "meipass")).resolve()
        exe_dir.mkdir(parents=True, exist_ok=True)
        bundle_dir.mkdir(parents=True, exist_ok=True)
        (bundle_dir / software_db.DB_FILENAME).write_bytes(b"bundle")
        (exe_dir / software_db.DB_FILENAME).write_bytes(b"sibling")
        with mock.patch.object(main.sys, "frozen", True, create=True), \
                mock.patch.object(main.sys, "executable", str(exe_dir / "App.exe")), \
                mock.patch.object(main.sys, "_MEIPASS", str(bundle_dir), create=True):
            self.assertEqual(main.runtime_resource_dirs(), [exe_dir, bundle_dir])
            self.assertEqual(software_db.found_database(), exe_dir / software_db.DB_FILENAME)
        # 同级没有库时回落到内置副本，而不是"没有数据库"。
        (exe_dir / software_db.DB_FILENAME).unlink()
        with mock.patch.object(main.sys, "frozen", True, create=True), \
                mock.patch.object(main.sys, "executable", str(exe_dir / "App.exe")), \
                mock.patch.object(main.sys, "_MEIPASS", str(bundle_dir), create=True):
            self.assertEqual(software_db.found_database(), bundle_dir / software_db.DB_FILENAME)

    def test_built_database_matches_the_seed_and_stays_within_budget(self):
        if not self.db_path.is_file():
            self.skipTest("尚未生成 software_database.db")
        stats = software_db.query_stats(self.db_path)
        self.assertEqual(software_db.validate_database(self.db_path), [])
        seed_ids = {entry["software_id"] for entry in self.seed.get("software") or []}
        self.assertGreater(len(seed_ids), 0)
        conn = sqlite3.connect(str(self.db_path))
        try:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],
                             software_db.SCHEMA_VERSION)
            # 种子里的每一条软件都必须真的进库（识别不能被静默丢弃）。
            stored = {row[0] for row in conn.execute("SELECT software_id FROM software")}
            self.assertFalse(seed_ids - stored, f"种子里有软件没进库：{sorted(seed_ids - stored)[:5]}")
            preset = conn.execute("SELECT COUNT(*) FROM software WHERE source=?",
                                  (software_db.SOURCE_PRESET,)).fetchone()[0]
            self.assertEqual(preset, len(seed_ids))
        finally:
            conn.close()
        self.assertGreater(stats["paths"], len(list(self._paths())))
        self.assertLess(stats["bytes"], 30 * 1024 * 1024, "数据库应远小于 30 MB 优化目标")
        conn = sqlite3.connect(str(self.db_path))
        try:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],
                             software_db.SCHEMA_VERSION)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
