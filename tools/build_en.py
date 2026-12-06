# -*- coding: utf-8 -*-
"""Build the English-UI edition without touching the Chinese sources.

1. Extract user-facing strings from main.py / analyzer_ui.py.
2. Replace them with English via en_map.PLAIN / fstr_en.TEMPLATES (AST level).
3. Append English runtime overrides (notes, report, data layer).
4. Build a second EXE with its own spec.

The generated sources live in en_build/ and can be deleted afterwards.
"""
import ast
import io
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)          # repository root
OUT = os.path.join(HERE, "en_build")   # generated, safe to delete
VERSION = "1.5.0"

sys.path.insert(0, HERE)
from en_map import PLAIN, SKIP_FUNCS, KEEP_VERBATIM          # noqa: E402
from fstr_en import TEMPLATES                                 # noqa: E402


def docstring_ids(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                out.add(id(body[0].value))
    return out


OVERRIDDEN = {"software_description", "_clearable_note", "_protected_note",
              "_software_report_rows", "_unknown_report_sections", "write_html_report"}


def translate(source, fstring_map, drop_overridden=False):
    tree = ast.parse(source)
    if drop_overridden:
        # 这些函数在 en_overrides_main.py 里有英文实现，原中文定义不再保留
        tree.body = [node for node in tree.body
                     if not (isinstance(node, ast.FunctionDef) and node.name in OVERRIDDEN)]
    docs = docstring_ids(tree)
    owner = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(node):
                owner.setdefault(id(sub), node.name)

    pending = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            template = fstring_map.get(ast.unparse(node))
            if template is not None:
                pending.append((node, template))

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in docs or owner.get(id(node)) in SKIP_FUNCS:
                continue
            if node.value in KEEP_VERBATIM:
                continue
            if node.value in PLAIN:
                node.value = PLAIN[node.value]

    for node, template in pending:
        formatted = [value for value in node.values if isinstance(value, ast.FormattedValue)]
        chunks = re.split(r"\{(\d+)\}", template)
        values = []
        for index, chunk in enumerate(chunks):
            if index % 2 == 0:
                if chunk:
                    values.append(ast.Constant(value=chunk))
            else:
                position = int(chunk)
                if position >= len(formatted):
                    raise SystemExit(f"template needs {{{position}}} but only "
                                     f"{len(formatted)} values: {template[:60]}")
                values.append(formatted[position])
        node.values = values

    return ast.unparse(tree)


def load_fstring_map():
    data = json.load(io.open(os.path.join(HERE, "to_translate.json"), encoding="utf-8"))
    mapping = {}
    for index, item in enumerate(data["fstring"]):
        if index in TEMPLATES:
            mapping[item["src"]] = TEMPLATES[index]
    return mapping


def english_rules_json():
    names = {
        "chrome": "Google Chrome", "edge": "Microsoft Edge", "firefox": "Mozilla Firefox",
        "adobe": "Adobe Creative Cloud apps", "autodesk": "Autodesk desktop apps",
        "wechat": "WeChat", "qq": "QQ", "jianying": "JianyingPro / CapCut",
        "huorong": "Huorong Security", "windows_update": "Windows Update cache",
        "microsoft_system": "Microsoft Windows system folders",
        "program_files": "Program files", "nvidia": "NVIDIA driver data",
        "intel": "Intel driver data", "oem_acer": "OEM preinstalled components",
    }
    source = json.load(io.open(os.path.join(PROJ, "software_rules.json"), encoding="utf-8"))
    out = {"schema_version": source.get("schema_version", 1),
           "meta": {"description": "Built-in rules (English edition). Only the text changed; "
                                   "paths, types and protect_patterns are identical."},
           "protect_patterns": source["protect_patterns"],
           "rules": []}
    descriptions = {
        "chrome": "Google Chrome — web browser. Cache, code cache and shader cache are cleanable; "
                  "bookmarks, passwords, login state and history are protected.",
        "edge": "Microsoft Edge — web browser. Cache, code cache and shader cache are cleanable; "
                "favourites, passwords, login state and history are protected.",
        "firefox": "Mozilla Firefox — web browser. Cache and start-up cache are cleanable; "
                   "bookmarks, passwords and profiles are protected.",
        "adobe": "Adobe Creative Cloud apps — media and CameraRaw caches are cleanable; "
                 "presets, licences and user settings are protected.",
        "autodesk": "Autodesk desktop apps (AutoCAD, Revit, 3ds Max) — settings, cache and licence "
                    "files; cache is told apart from settings and licences.",
        "wechat": "WeChat — messaging app from Tencent. Temporary cache is cleanable; chat history, "
                  "received files and login state are protected.",
        "qq": "QQ — messaging app from Tencent. Temporary cache is cleanable; chat history and "
              "received files are protected.",
        "jianying": "JianyingPro / CapCut — video editor. Material, effect and page cache are cleanable; "
                    "drafts and project files are protected.",
        "huorong": "Huorong Security — antivirus engine and runtime data; never cleaned.",
        "windows_update": "Windows Update downloads, system temp files, prefetch cache and component logs.",
        "microsoft_system": "Microsoft Windows system folders and shared system data; never cleaned.",
        "program_files": "Program installation folders and ProgramData; applications live here, never cleaned.",
        "nvidia": "NVIDIA driver and app shared data; driver files and settings are protected.",
        "intel": "Intel graphics and chipset driver data; driver files are protected.",
        "oem_acer": "OEM (Acer) preinstalled services and device-management components; drivers and "
                    "recovery data should stay.",
    }
    for rule in source["rules"]:
        out["rules"].append({
            "id": rule["id"],
            "software": names.get(rule["id"], rule["id"]),
            "category": "",
            "note": descriptions.get(rule["id"], ""),
            "paths": [{"path": entry["path"], "type": entry["type"], "label": ""}
                      for entry in rule["paths"]],
        })
    return out


def write_spec():
    spec = io.open(os.path.join(PROJ, "LocalDiskAnalyzer.spec"), encoding="utf-8").read()
    spec = spec.replace('rule_datas = [("software_rules.json", ".")]',
                        'rule_datas = [("software_rules.json", ".")]')
    spec = spec.replace('name="LocalDiskAnalyzer"', 'name="LocalDiskAnalyzer-en"')
    spec = spec.replace('version="version_info.txt"', 'version="version_info_en.txt"')
    io.open(os.path.join(OUT, "LocalDiskAnalyzer-en.spec"), "w",
            encoding="utf-8", newline="\n").write(spec)


def write_version_info():
    info = io.open(os.path.join(PROJ, "version_info.txt"), encoding="utf-8").read()
    info = info.replace("本地磁盘分析工具（扫描与确认后清理）",
                        "Local Disk Analyzer (scan, review, clean)")
    info = info.replace("'本地磁盘分析工具'", "'Local Disk Analyzer'")
    info = info.replace("'LocalDiskAnalyzer.exe'", "'LocalDiskAnalyzer-en.exe'")
    io.open(os.path.join(OUT, "version_info_en.txt"), "w",
            encoding="utf-8", newline="\n").write(info)


def main():
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    fmap = load_fstring_map()
    for name in ("main.py", "analyzer_ui.py", "software_db.py"):
        source = io.open(os.path.join(PROJ, name), encoding="utf-8").read()
        if name == "software_db.py":
            text = ast.unparse(ast.parse(source))       # keep the module, no translation
        else:
            text = translate(source, fmap, drop_overridden=(name == "main.py"))
        if name == "main.py":
            text += "\n\n# ---- English overrides ----\n" + \
                    io.open(os.path.join(HERE, "en_overrides_main.py"), encoding="utf-8").read()
        if name == "software_db.py":
            text += "\n\n# ---- English overrides ----\n" + \
                    io.open(os.path.join(HERE, "en_overrides_db.py"), encoding="utf-8").read()
        io.open(os.path.join(OUT, name), "w", encoding="utf-8", newline="\n").write(text)
        print("wrote", name)

    json.dump(english_rules_json(), io.open(os.path.join(OUT, "software_rules.json"), "w",
                                            encoding="utf-8"), ensure_ascii=False, indent=1)
    shutil.copy2(os.path.join(PROJ, "software_database.db"), OUT)
    write_spec()
    write_version_info()

    # 编译检查
    for name in ("main.py", "analyzer_ui.py", "software_db.py"):
        subprocess.run([sys.executable, "-m", "py_compile", os.path.join(OUT, name)], check=True)
    print("compile ok")

    # 残留中文检查
    report = []
    for name in ("main.py", "analyzer_ui.py"):
        tree = ast.parse(io.open(os.path.join(OUT, name), encoding="utf-8").read())
        docs = docstring_ids(tree)
        owner = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for sub in ast.walk(node):
                    owner.setdefault(id(sub), node.name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and id(node) not in docs \
                    and any("\u4e00" <= ch <= "\u9fff" for ch in node.value):
                report.append((name, owner.get(id(node), "<module>"), node.value[:70]))
    print("\n残留中文字符串:", len(report))
    for item in report[:30]:
        print("   %s | %s | %s" % item)
    return 0


if __name__ == "__main__":
    sys.exit(main())