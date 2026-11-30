"""v1.4 catalog descriptions, UI columns, scrolling and distribution budget."""
import json
from pathlib import Path
import unittest

import main
import software_db


class CatalogDescriptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(main.__file__).parent
        cls.rules = main.load_software_rules()

    def test_requested_product_descriptions(self):
        expected = {
            "qq": ("腾讯", "社交软件"),
            "forza_horizon5": ("微软", "赛车游戏"),
            "microsoft_office": ("微软", "办公软件"),
            "five_e_client": ("游戏对战平台", "CS2"),
        }
        for key, words in expected.items():
            self.assertIn(key, self.rules.rules)
            description = main.software_description(self.rules.rules[key])
            for word in words:
                self.assertIn(word, description, (key, description))
            self.assertNotIn("受保护", description)
            self.assertNotIn("可清理", description)

    def test_every_database_rule_has_a_product_introduction(self):
        for key, rule in self.rules.rules.items():
            text = main.software_description(rule)
            self.assertTrue(text, key)
            self.assertIn("：", text, (key, text))
            self.assertLessEqual(len(text), 180, (key, text))

    def test_catalog_is_materially_expanded_without_cleanup_grants(self):
        data = json.loads((self.root / software_db.SEED_FILENAME).read_text(encoding="utf-8-sig"))
        self.assertGreaterEqual(len(data["software"]), 600)
        self.assertGreaterEqual(sum(len(e.get("paths", [])) for e in data["software"]), 1400)
        expansion = [e for e in data["software"] if e.get("source") == "preset"]
        # New entries are identification-only; the legacy verified cache set remains bounded.
        self.assertTrue(all(p["safety"] != software_db.SAFETY_CACHE or p.get("verified")
                            for e in expansion for p in e.get("paths", [])))

    def test_common_version_and_locale_suffixes_match_whole_aliases(self):
        import footprint
        index = footprint._name_index(list(self.rules.rules.values()))
        samples = {
            "PotPlayer-64 bit": "potplayer",
            "Microsoft Office 家庭和学生版 2021 - zh-cn": "microsoft_office",
            "5EClient 8.2.8": "five_e_client",
            "Microsoft OneDrive": "onedrive",
        }
        for name, want in samples.items():
            entity = {"name": name, "install_location": r"C:\Apps\Product"}
            self.assertEqual(footprint.match_rule(entity, list(self.rules.rules.values()),
                                                  self.rules.match_dir, index), want, name)

    def test_distribution_database_is_small(self):
        self.assertLess((self.root / software_db.DB_FILENAME).stat().st_size, 50 * 1024 * 1024)


class RowDescriptionTests(unittest.TestCase):
    def test_product_description_is_separate_from_cleanup_note(self):
        rules = main.SoftwareRules([{
            "id": "qq", "software": "腾讯 QQ", "description": "腾讯 QQ：腾讯旗下的社交软件。",
            "paths": [{"path": r"C:\QQ", "type": "protected", "label": "数据", "note": "登录数据"}],
        }], [])
        rows = main.build_software_rows(rules, {"qq": {r"C:\QQ": 100}}, {}, {}, 0)
        self.assertEqual(rows[0]["description"], "腾讯 QQ：腾讯旗下的社交软件。")
        self.assertIn("受保护", rows[0]["note"])
        self.assertNotIn("受保护", rows[0]["description"])


if __name__ == "__main__":
    unittest.main()
