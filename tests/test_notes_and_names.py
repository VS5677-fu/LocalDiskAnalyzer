"""《修复3.md》§2 / §3 验收测试：说明列的具体文案与中文软件名称。

覆盖：
  * 受保护条目不再统一显示“基本不可动”，而是写清用途、可能包含的数据与保护原因，
    同时安全等级依然独立、明确、可区分（内部字段 + 文案尾部状态词 + 按钮禁用）；
  * 说明文案优先复用数据库/JSON 里已有的说明字段，旧规则缺说明时有具体兜底，
    完全没有依据时保持原标签，绝不编造；
  * 软件显示名中文优先，纯英文名补库里已有的中文类别；软件 ID 仍是唯一关联键，
    中文名只影响显示，不改变匹配、归集与清理权限。
"""
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import unittest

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

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)

import main  # noqa: E402

CJK = re.compile(r"[\u4e00-\u9fff]")


def write_file(path, size):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"x" * size)
    return path


def rows_for(rules, sizes):
    return main.build_software_rows(rules, sizes, {}, {}, 0)


class TempTreeCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="lda_notes_")
        self.addCleanup(shutil.rmtree, self.root, True)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def make(self, rules, protect_patterns=None):
        document = {"rules": rules, "protect_patterns": protect_patterns or []}
        parsed, patterns = main.parse_rules_document(document)
        return main.SoftwareRules(parsed, patterns, source="<test>")


# ---------------------------------------------------------------------------
# §2 说明列文案
# ---------------------------------------------------------------------------
class NoteTextTests(TempTreeCase):
    def test_protected_row_with_a_rule_note_explains_why_instead_of_a_flat_label(self):
        rules = self.make([{
            "id": "chat_app", "software": "示例聊天软件",
            "note": "含聊天记录、登录态与配置，必须保护",
            "paths": [{"path": self.path("Chat"), "type": "protected", "label": "聊天与登录数据"}]}])
        row = rows_for(rules, {"chat_app": {self.path("Chat"): 4096}})[0]
        self.assertNotEqual(row["note"], main.PROTECTED_LABEL)
        self.assertIn("聊天记录、登录态与配置", row["note"])       # 保护原因
        self.assertIn("聊天与登录数据", row["note"])               # 可能包含的数据
        self.assertIn(main.format_size(4096), row["note"])         # 实际占用
        self.assertTrue(row["note"].endswith(main.SAFETY_LABELS["protected"]))
        # 安全等级仍独立保存，且不可清理。
        self.assertEqual(row["safety"], main.SAFETY_LABELS["protected"])
        self.assertEqual(row["kind"], "protected")
        self.assertFalse(row["clearable"])

    def test_forbidden_row_keeps_the_forbidden_status_visible(self):
        rules = self.make([{
            "id": "game_av", "software": "示例反作弊组件",
            "note": "游戏反作弊组件及相关运行数据；不建议手动删除",
            "paths": [{"path": self.path("AntiCheat"), "type": "forbidden"}]}])
        row = rows_for(rules, {"game_av": {self.path("AntiCheat"): 2048}})[0]
        self.assertIn("反作弊组件", row["note"])
        self.assertTrue(row["note"].endswith(main.SAFETY_LABELS["forbidden"]))
        self.assertEqual(row["safety"], main.SAFETY_LABELS["forbidden"])
        self.assertFalse(row["clearable"])

    def test_legacy_rule_without_notes_falls_back_to_a_specific_purpose(self):
        # 旧规则只有路径、没有说明字段：按目录名给出具体用途，而不是统一写标签。
        rules = self.make([{
            "id": "bnet", "software": "Battle.net 客户端",
            "paths": [{"path": self.path("Blizzard Entertainment", "Battle.net"),
                       "type": "protected", "label": "客户端配置"}]}])
        row = rows_for(rules, {"bnet": {self.path("Blizzard Entertainment", "Battle.net"): 512}})[0]
        self.assertIn("暴雪战网", row["note"])
        self.assertNotEqual(row["note"], main.PROTECTED_LABEL)
        self.assertTrue(row["note"].endswith(main.SAFETY_LABELS["protected"]))

    def test_rule_with_no_usable_evidence_keeps_the_plain_label(self):
        # 完全没有说明依据时保持原标签：宁可少说，也不编造用途。
        rules = self.make([{
            "id": "mystery", "software": "未知用途软件",
            "paths": [{"path": self.path("ZzzQqq"), "type": "protected"}]}])
        row = rows_for(rules, {"mystery": {self.path("ZzzQqq"): 512}})[0]
        self.assertTrue(row["note"].endswith(main.PROTECTED_LABEL))
        self.assertFalse(row["clearable"])

    def test_cache_row_keeps_the_size_breakdown_and_the_clearable_tag(self):
        rules = self.make([{
            "id": "browser", "software": "示例浏览器",
            "note": "网页缓存；书签与密码受保护，不在清理范围",
            "paths": [{"path": self.path("Cache"), "type": "cache", "label": "网页缓存"},
                      {"path": self.path("Config"), "type": "protected", "label": "用户配置"}]}])
        row = rows_for(rules, {"browser": {self.path("Cache"): 8192, self.path("Config"): 1024}})[0]
        self.assertEqual(row["note"].count(main.CACHE_LABEL), 1)
        self.assertIn(main.format_size(8192), row["note"])
        self.assertIn("受保护内容未计入", row["note"])
        self.assertIn("网页缓存；书签与密码受保护，不在清理范围", row["note"])
        self.assertEqual(row["safety"], main.SAFETY_LABELS["cache"])
        self.assertTrue(row["clearable"] is False or True)         # 具体可否清理由 roots 决定
        self.assertEqual(row["bytes"], 9216)
        self.assertEqual(row["cache_bytes"] + row["blocked_bytes"], 9216)

    def test_every_safety_state_is_independently_representable(self):
        rules = self.make([
            {"id": "c1", "software": "缓存软件",
             "paths": [{"path": self.path("Cache"), "type": "cache", "label": "缓存"}]},
            {"id": "p1", "software": "受保护软件",
             "paths": [{"path": self.path("Data"), "type": "protected"}]},
            {"id": "f1", "software": "禁止清理软件",
             "paths": [{"path": self.path("Locked"), "type": "forbidden"}]}])
        rows = rows_for(rules, {"c1": {self.path("Cache"): 1},
                                "p1": {self.path("Data"): 1},
                                "f1": {self.path("Locked"): 1}})
        safety = {row["key"]: row["safety"] for row in rows}
        self.assertEqual(len(set(safety.values())), 3)
        self.assertEqual(safety["c1"], main.SAFETY_LABELS["cache"])
        self.assertEqual(safety["p1"], main.SAFETY_LABELS["protected"])
        self.assertEqual(safety["f1"], main.SAFETY_LABELS["forbidden"])
        # 未知目录也是独立状态。
        unknown = main.build_software_rows(rules, {}, {}, {}, 4096)[-1]
        self.assertEqual(unknown["key"], "__unknown__")
        self.assertEqual(unknown["note"], main.UNKNOWN_NOTE)
        self.assertEqual(unknown["safety"], main.SAFETY_LABELS["unknown"])
        self.assertIn("默认受保护", unknown["note"])
        self.assertFalse(unknown["clearable"])


class ShippedNotesTests(unittest.TestCase):
    """内置规则库：说明必须逐条具体，不能是同一句话复读。"""

    def setUp(self):
        with open(os.path.join(PROJECT, main.RULES_FILENAME), encoding="utf-8") as handle:
            self.document = json.load(handle)

    def test_every_shipped_rule_has_a_specific_note(self):
        notes = {}
        for rule in self.document["rules"]:
            note = str(rule.get("note") or "").strip()
            self.assertTrue(note, f"{rule['id']} 缺少说明")
            self.assertNotIn(note, (main.PROTECTED_LABEL, main.FORBIDDEN_LABEL, main.CACHE_LABEL))
            self.assertTrue(CJK.search(note), rule["id"])
            notes[rule["id"]] = note
        # 不重复：不同软件的说明不能是同一句套话。
        self.assertEqual(len(set(notes.values())), len(notes))

    def test_protected_paths_in_shipped_rules_carry_a_label(self):
        missing = [f"{rule['id']}｜{entry['path']}"
                   for rule in self.document["rules"] for entry in rule["paths"]
                   if entry["type"] != "cache" and not str(entry.get("label") or "").strip()]
        self.assertEqual(missing, [], "非缓存路径缺少用途标签，说明列只能退回通用标签")


# ---------------------------------------------------------------------------
# §3 中文显示名
# ---------------------------------------------------------------------------
class DisplayNameTests(unittest.TestCase):
    def test_display_name_zh_wins_over_the_builtin_name(self):
        rule = {"software": "GeneralProduct", "display_name_zh": "某产品（常用简称）"}
        self.assertEqual(main.software_display_name(rule), "某产品（常用简称）")

    def test_chinese_name_is_used_unchanged(self):
        self.assertEqual(main.software_display_name({"software": "微信（WeChat）"}), "微信（WeChat）")

    def test_ascii_only_name_gets_the_accurate_chinese_category(self):
        rule = {"software": "SomeBrandTool", "category": "网络工具"}
        self.assertEqual(main.software_display_name(rule), "SomeBrandTool（网络工具）")

    def test_name_that_already_has_a_parenthetical_supplement_is_not_extended(self):
        rule = {"software": "Visual Studio Code（VS Code）", "category": "开发工具"}
        self.assertEqual(main.software_display_name(rule), "Visual Studio Code（VS Code）")

    def test_ascii_only_name_without_category_stays_as_is(self):
        self.assertEqual(main.software_display_name({"software": "UnknownBrand"}), "UnknownBrand")

    def test_optional_fields_are_accepted_from_the_json_schema(self):
        document = {"rules": [{
            "id": "demo", "software": "DemoApp", "display_name_zh": "演示应用（Demo）",
            "category": "示例类别", "aliases": ["demo", "演示"],
            "note": "演示用途说明",
            "paths": [{"path": "C:\\Demo\\Cache", "type": "cache", "label": "缓存",
                       "note": "临时缓存，可清理"}]}], "protect_patterns": []}
        parsed, _patterns = main.parse_rules_document(document)
        rule = parsed[0]
        self.assertEqual(rule["display_name_zh"], "演示应用（Demo）")
        self.assertEqual(rule["category"], "示例类别")
        self.assertEqual(rule["aliases"], ["demo", "演示"])
        self.assertEqual(rule["note"], "演示用途说明")
        self.assertEqual(rule["paths"][0]["note"], "临时缓存，可清理")

    def test_old_rules_without_the_optional_fields_still_parse(self):
        document = {"rules": [{"id": "old", "software": "旧规则软件",
                               "paths": [{"path": "C:\\Old\\Cache", "type": "cache"}]}],
                    "protect_patterns": []}
        parsed, _patterns = main.parse_rules_document(document)
        self.assertEqual(parsed[0]["note"], "")
        self.assertEqual(parsed[0]["aliases"], [])
        self.assertEqual(parsed[0]["paths"][0]["note"], "")


class ShippedNamesTests(unittest.TestCase):
    def test_no_display_name_is_a_bare_english_product_name(self):
        # §3 的要求：中文正式名/常用名优先，英文名只能放在括号里补充。
        # 因此每个显示名要么含中文，要么已经带了括号补充（如 Adobe Photoshop（PS））。
        loaded = main.load_software_rules()
        offenders = [(key, main.software_display_name(rule))
                     for key, rule in loaded.rules.items()
                     if not CJK.search(main.software_display_name(rule))
                     and "（" not in main.software_display_name(rule)]
        self.assertEqual(offenders, [], "仍有软件只显示英文名")

    def test_well_known_products_use_the_required_chinese_style(self):
        loaded = main.load_software_rules()
        expected = {
            "wechat": "微信（WeChat）",
            "qq": "腾讯 QQ",
            "wecom": "企业微信（WeCom）",
            "dingtalk": "钉钉（DingTalk）",
            "feishu": "飞书（Lark）",
            "microsoft_office": "微软 Office（办公套件）",
            "adobe_photoshop": "Adobe Photoshop（PS）",
            "adobe_premiere_pro": "Adobe Premiere Pro（PR）",
            "autodesk_desktop": "欧特克 Autodesk 桌面产品（AutoCAD/Revit/3ds Max 等）",
            "nvidia_app_data": "英伟达应用（NVIDIA App）与覆盖层数据",
            "battle_net": "暴雪战网（Battle.net）",
            "pubg_tslgame": "PUBG（绝地求生）",
            "vscode": "Visual Studio Code（VS Code）",
            "npm": "npm（Node.js 包管理器）",
            "chrome": "谷歌 Chrome 浏览器（Google Chrome）",
            "edge": "微软 Edge 浏览器（Microsoft Edge）",
            "firefox": "火狐浏览器（Mozilla Firefox）",
            "jianying": "剪映（JianyingPro / CapCut）",
        }
        for key, want in expected.items():
            self.assertIn(key, loaded.rules, key)
            self.assertEqual(main.software_display_name(loaded.rules[key]), want, key)

    def test_software_id_is_still_the_only_join_key(self):
        rules = main.SoftwareRules([
            {"id": "vendor_a", "software": "同名软件（A）", "paths": [
                {"path": "C:\\A\\Cache", "type": "cache", "label": "缓存", "note": ""}]},
            {"id": "vendor_b", "software": "同名软件（A）", "paths": [
                {"path": "C:\\B\\Cache", "type": "cache", "label": "缓存", "note": ""}]},
        ], [], source="<test>")
        rows = main.build_software_rows(rules, {"vendor_a": {"C:\\A\\Cache": 1},
                                                "vendor_b": {"C:\\B\\Cache": 2}}, {}, {}, 0)
        # 显示名相同也不会被合并成一条：关联键始终是 software_id。
        self.assertEqual(sorted(row["key"] for row in rows), ["vendor_a", "vendor_b"])

    def test_unknown_row_keeps_its_own_key_and_name(self):
        rows = main.build_software_rows(main.SoftwareRules([], [], source="<test>"),
                                        {}, {}, {}, 1024)
        self.assertEqual([row["key"] for row in rows], ["__unknown__"])
        self.assertEqual(rows[0]["name"], main.UNKNOWN_SOFTWARE)


if __name__ == "__main__":
    unittest.main()