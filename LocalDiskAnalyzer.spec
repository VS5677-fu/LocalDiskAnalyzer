# -*- mode: python ; coding: utf-8 -*-
# Build on Windows with: pyinstaller --clean LocalDiskAnalyzer.spec
import os

from PyInstaller.utils.hooks import collect_all

ctk_datas, ctk_binaries, ctk_hiddenimports = collect_all("customtkinter")

# 本次迭代：把规则文件作为 EXE 内兜底资源一起打包。运行时仍优先读取 EXE
# 同级的 software_rules.json，只有同级文件缺失时才回落到这份内置副本。
rule_datas = [("software_rules.json", ".")]

# [新增：本地识别数据库] 识别库同样"同级优先、内置兜底"：用户可以在不重新
# 编译 EXE 的前提下替换 EXE 同级的 software_database.db 来更新识别规则。
# 未生成数据库时跳过这一项，保证打包流程仍然可用。
if os.path.exists("software_database.db"):
    rule_datas.append(("software_database.db", "."))

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=ctk_binaries,
    datas=ctk_datas + rule_datas,
    # software_db / evidence / footprint 都是延迟导入的（失败时回退旧逻辑），
    # 显式声明避免被静态分析漏掉；缺失任意一个都不会崩溃，但会失去对应能力。
    hiddenimports=ctk_hiddenimports + ["software_db", "evidence", "footprint", "game_evidence"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="LocalDiskAnalyzer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
    version="version_info.txt",
)
