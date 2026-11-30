"""v1.5 content categories and screenshot-driven software rules."""

import os
import queue
import tempfile
import threading
import unittest
from pathlib import Path

import main

# 规则里的 %USERPROFILE% 会在加载时展开成当前用户的配置目录，因此这里的用例
# 必须用同一台机器上真实存在的用户目录，否则换一台电脑（用户名不同）就会失败。
PROFILE = os.environ.get("USERPROFILE") or r"C:\Users\Test"


def scan_once(root):
    output = queue.Queue()
    rules = main.SoftwareRules([], [])
    main.scandir_walk(root, threading.Event(), output, emit_every=1000, rules=rules)
    while True:
        event = output.get_nowait()
        if event["type"] in {"finished", "cancelled", "failed"}:
            return event


class ContentTypeTests(unittest.TestCase):
    def test_real_content_types_are_specific(self):
        samples = {
            (r"E:\相册\桂林\photo.heic", "用户文件"): "image",
            (r"D:\工具\影视\movie.mkv", "用户文件"): "video",
            (r"D:\素材\music.flac", "用户文件"): "audio",
            (r"D:\资料\report.docx", "用户文件"): "document",
            (r"D:\backup\archive.7z", "用户文件"): "archive",
            (r"D:\project\main.py", "其他"): "development",
            (r"D:\data\index.sqlite", "其他"): "database",
            (r"D:\fonts\family.woff2", "其他"): "font",
        }
        for (path, category), expected in samples.items():
            self.assertEqual(main.content_type_for(path, category), expected, path)

    def test_location_role_precedes_extension(self):
        self.assertEqual(main.content_type_for(r"C:\Windows\Web\wallpaper.jpg", "系统文件"), "system")
        self.assertEqual(main.content_type_for(r"C:\App\Cache\thumb.jpg", "缓存与临时文件"), "cache")
        self.assertEqual(main.content_type_for(r"C:\Users\A\AppData\App\thumb.jpg", "应用软件"),
                         "application")

    def test_photos_and_videos_leave_only_true_binary_unknown(self):
        with tempfile.TemporaryDirectory(prefix="lda_content_", dir=Path(__file__).parent) as root:
            files = {
                "相册/桂林/photo.jpg": 200,
                "影视/movie.mp4": 300,
                "资料/report.pdf": 100,
                "mystery/blob.bin": 50,
            }
            for relative, size in files.items():
                path = os.path.join(root, *relative.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as stream:
                    stream.write(b"x" * size)
            result = scan_once(root)
        rows = {row["key"]: row for row in result["software"]}
        self.assertEqual(rows["__content_image__"]["bytes"], 200)
        self.assertEqual(rows["__content_video__"]["bytes"], 300)
        self.assertEqual(rows["__content_document__"]["bytes"], 100)
        self.assertEqual(rows["__unknown__"]["bytes"], 50)
        self.assertFalse(any(rows[key]["clearable"] for key in rows if key.startswith("__content_")))
        self.assertEqual(main.build_aggregate_view(result)["accounted_bytes"], result["total_bytes"])


class ScreenshotRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = main.load_software_rules()

    def test_screenshot_paths_have_specific_owners(self):
        expected = {
            rf"{PROFILE}\AppData\Local\OpenAI\Codex": "openai_codex",
            rf"{PROFILE}\AppData\Local\5eclient-updater": "five_e_client",
            rf"{PROFILE}\AppData\Local\cloud-code\cloudcode_cli": "cloud_code_cli",
            rf"{PROFILE}\AppData\Local\io.github.clash-verge-rev.clash-verge-rev\EBWebView":
                "clash_verge_rev",
            rf"{PROFILE}\AppData\Local\PC Manager Store\webview2": "ms_pc_manager",
            rf"{PROFILE}\AppData\Local\Microsoft\OneDrive": "onedrive",
            r"C:\msys64\ucrt64\lib": "msys2",
            r"D:\app cache\AI\uv-cache\wheels-v7": "uv_package_manager",
            r"D:\ProgramData\QuarkCloudDrive\VideoCache": "quark_cloud_drive",
            r"D:\app cache\qycache\temp_cache": "iqiyi",
            r"D:\app cache\Autocad 2025": "autodesk_desktop",
            r"E:\WindowsApps\OpenAI.Codex_26.1027.3384.0_x64__2p2nqsdoc76g0\app": "openai_codex",
        }
        for path, wanted in expected.items():
            match, _depth = self.rules.index.match_ex(path)
            self.assertIsNotNone(match, path)
            self.assertEqual(match["rule_id"], wanted, (path, match))
            self.assertNotEqual(match["type"], "cache", path)


if __name__ == "__main__":
    unittest.main()
