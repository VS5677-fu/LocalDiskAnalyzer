import os
import sys
import unittest

# Allow core classifier tests to run without installing the optional UI package.
# The production build still installs customtkinter from requirements.txt.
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

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from main import category_for, format_size

class ClassifierTests(unittest.TestCase):
    def test_windows_system_dir(self):
        self.assertEqual(category_for(r"C:\Windows\System32\kernel32.dll", r"C:\\"), "系统文件")

    def test_pagefile(self):
        self.assertEqual(category_for(r"C:\pagefile.sys", r"C:\\"), "系统文件")

    def test_temp_cache(self):
        self.assertEqual(category_for(r"C:\Users\Alice\AppData\Local\Temp\a.tmp", r"C:\\"), "缓存与临时文件")

    def test_app_program_files(self):
        self.assertEqual(category_for(r"C:\Program Files\Example\app.exe", r"C:\\"), "应用软件")

    def test_user_document(self):
        self.assertEqual(category_for(r"C:\Users\Alice\Documents\report.pdf", r"C:\\"), "用户文件")

    def test_other(self):
        self.assertEqual(category_for(r"C:\data\unknown.blob", r"C:\\"), "其他")

    def test_size_format(self):
        self.assertIn("KB", format_size(2048))

class ClassifierBranchTests(unittest.TestCase):
    """Branches that the headline cases above do not reach.

    test_temp_cache exits at the cache rule, so the remaining AppData branch and
    the executable-extension rule would otherwise be untested here.
    """

    def test_appdata_without_a_cache_component_is_application(self):
        self.assertEqual(category_for(r"C:\Users\Alice\AppData\Roaming\App\config.ini", r"C:\\"), "应用软件")

    def test_local_appdata_without_a_cache_component_is_application(self):
        self.assertEqual(category_for(r"C:\Users\Alice\AppData\Local\SomeApp\data.dat", r"C:\\"), "应用软件")

    def test_executable_extension_outside_program_files(self):
        self.assertEqual(category_for(r"C:\tools\helper.dll", r"C:\\"), "应用软件")
        self.assertEqual(category_for(r"C:\tools\setup.msi", r"C:\\"), "应用软件")

    def test_chinese_user_folder(self):
        self.assertEqual(category_for(r"C:\Users\Alice\下载\a.bin", r"C:\\"), "用户文件")

    def test_nested_windows_folder_is_not_a_system_dir(self):
        """Only the top level below the root is a system directory (README rule 1)."""
        self.assertEqual(category_for(r"D:\projects\windows\src\main.c", r"D:\\"), "其他")
        self.assertEqual(category_for(r"C:\Windows\System32\kernel32.dll", r"C:\\"), "系统文件")

    def test_microsoft_cache_under_appdata_is_cache(self):
        self.assertEqual(
            category_for(r"C:\Users\Alice\AppData\Local\Microsoft\Windows\INetCache\a.js", r"C:\\"),
            "缓存与临时文件",
        )

    def test_directory_is_not_matched_by_file_extension(self):
        self.assertEqual(category_for(r"C:\data\archive.zip", r"C:\\", is_dir=True), "其他")

    def test_path_on_another_drive_is_not_offset_by_the_root(self):
        self.assertEqual(category_for(r"D:\misc\thing.blob", r"C:\\"), "其他")

    def test_size_format_carries_into_the_next_unit(self):
        self.assertEqual(format_size(1024 ** 2 - 1), "1.0 MB")

if __name__ == "__main__":
    unittest.main()
