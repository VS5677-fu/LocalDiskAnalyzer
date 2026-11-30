"""给内置 software_rules.json 补“具体说明”文案（《修复3.md》§2）。

- 只新增可选的 ``note`` 字段与缺失的 ``label``：id / path / type / protect_patterns
  一律不动，因此匹配与清理权限完全不变。
- 幂等：字段已存在且内容一致时不重复写入。
用法：python patch_rules_notes.py [--check]
"""
import io
import json
import os
import re
import sys

PROJ = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(PROJ, "software_rules.json")

# rule_id -> 规则级说明（描述用途、可能包含的数据、为何保护/何种条件可清理）
NOTES = {
    "chrome": "网页缓存、代码缓存、着色器缓存与浏览器指标数据；书签、密码、"
              "登录态与浏览历史受保护，不在清理范围",
    "edge": "网页缓存、代码缓存、着色器缓存与浏览器指标数据；收藏夹、密码、"
            "登录态与浏览历史受保护，不在清理范围",
    "firefox": "网页缓存、启动缓存、着色器缓存与缩略图缓存；书签、密码与配置"
               "文件受保护，不在清理范围",
    "adobe": "Photoshop、Premiere Pro、After Effects 等创意软件的媒体缓存与 "
             "CameraRaw 缓存；许可、预设与 Acrobat 用户设置受保护",
    "autodesk": "AutoCAD、Revit、3ds Max 等软件的配置、缓存与许可相关文件；"
                "需区分缓存与配置/许可数据",
    "wechat": "微信客户端数据，可能包含账号配置、聊天记录、接收文件或缓存；"
              "仅清理明确识别的临时缓存",
    "qq": "腾讯 QQ 客户端数据，可能包含账号配置、聊天记录与接收文件；"
          "仅清理明确识别的临时缓存",
    "jianying": "剪映（JianyingPro）的素材、特效与页面缓存；草稿与工程文件受"
                "保护，不在清理范围",
    "huorong": "火绒安全软件的杀毒引擎本体与运行数据；受保护，不建议手动删除",
    "windows_update": "Windows 更新下载暂存、系统与用户临时文件、预读取缓存与"
                      "组件安装日志；只清理明确识别的缓存与日志",
    "microsoft_system": "Windows 系统目录与系统级共享数据；系统运行必需，"
                        "受保护，不可清理",
    "program_files": "程序安装目录与 ProgramData 共享数据；软件本体与用户配置"
                     "所在位置，不可清理",
    "nvidia": "显卡驱动或 NVIDIA 应用共享运行数据；驱动和配置相关内容受保护",
    "intel": "Intel 显卡/芯片组驱动与共享的驱动运行数据；驱动相关内容受保护",
    "oem_acer": "宏碁预装的服务组件、驱动与设备管理数据；厂商驱动与恢复相关"
                "内容应保留",
}

# rule_id -> {路径模板: 补充或修正的 label}（只补空标签，已有标签不动）
LABELS = {
    "chrome": {"%APPDATA%\\Google\\Chrome\\User Data": "浏览器用户配置（书签/密码/登录态）",
               "%LOCALAPPDATA%\\Google\\Chrome\\User Data\\*": "浏览器用户配置文件与数据"},
    "edge": {"%APPDATA%\\Microsoft\\Edge\\User Data": "浏览器用户配置（收藏夹/密码/登录态）",
             "%LOCALAPPDATA%\\Microsoft\\Edge\\User Data\\*": "浏览器用户配置文件与数据"},
    "firefox": {"%APPDATA%\\Mozilla\\Firefox\\Profiles": "浏览器用户配置（书签/密码）",
                "%LOCALAPPDATA%\\Mozilla\\Firefox\\Profiles\\*": "浏览器用户配置文件与数据"},
    "adobe": {"%APPDATA%\\Adobe\\*": "Adobe 用户设置与预设"},
    "autodesk": {"%APPDATA%\\Autodesk\\*": "Autodesk 用户设置与许可数据",
                 "%PROGRAMDATA%\\Autodesk": "Autodesk 共享组件与许可服务"},
    "wechat": {"%USERPROFILE%\\Documents\\WeChat Files": "聊天记录与接收文件",
               "%APPDATA%\\Tencent\\WeChat": "微信用户数据（配置与登录态）"},
    "qq": {"%USERPROFILE%\\Documents\\Tencent Files": "聊天记录与接收文件",
           "%APPDATA%\\Tencent\\QQ": "QQ 用户数据（配置与登录态）"},
    "jianying": {"%LOCALAPPDATA%\\JianyingPro\\User Data\\Projects": "工程文件",
                 "%LOCALAPPDATA%\\JianyingPro\\User Data\\Drafts": "草稿文件"},
    "huorong": {"**\\Huorong\\Sysdiag": "杀毒引擎本体",
                "%PROGRAMFILES%\\Huorong": "杀毒程序安装目录",
                "%PROGRAMDATA%\\Huorong": "杀毒运行数据"},
    "microsoft_system": {"%SYSTEMROOT%": "Windows 系统目录",
                         "%SYSTEMROOT%\\WinSxS": "WinSxS 组件存储",
                         "%PROGRAMDATA%\\Microsoft": "系统级共享数据"},
    "program_files": {"%PROGRAMFILES%": "64 位程序安装目录",
                      "%PROGRAMFILES(X86)%": "32 位程序安装目录",
                      "%PROGRAMDATA%": "程序共享数据"},
    "nvidia": {"%PROGRAMDATA%\\NVIDIA Corporation": "驱动共享数据",
               "%PROGRAMFILES%\\NVIDIA Corporation": "驱动组件安装目录"},
    "intel": {"%PROGRAMDATA%\\Intel": "Intel 驱动共享数据",
              "%PROGRAMFILES%\\Intel": "Intel 驱动组件目录"},
    "oem_acer": {"%PROGRAMFILES%\\Acer": "Acer 预装组件",
                 "%PROGRAMFILES%\\Acer Incorporated": "Acer 预装组件",
                 "%PROGRAMDATA%\\Acer": "Acer 共享数据"},
}

ENTRY_RE = re.compile(r'^(\s*)\{ "path": "((?:[^"\\]|\\.)*)", "type": "(\w+)"'
                      r'(?:, "label": "((?:[^"\\]|\\.)*)")? \},?\s*$')


def unescape(text):
    return json.loads(f'"{text}"')


def escape(text):
    return json.dumps(text, ensure_ascii=False)[1:-1]


def main():
    check = "--check" in sys.argv
    lines = io.open(TARGET, encoding="utf-8").read().split("\n")
    current = None
    out = []
    added_notes = 0
    added_labels = 0
    fixed_notes = []
    for index, line in enumerate(lines):
        match = re.match(r'^\s*"id": "([^"]+)",\s*$', line)
        if match:
            current = match.group(1)
        # 规则级 note 缺失时，插到 "software" 行的后面（先看下一行是否已经有 note）
        if current in NOTES and '"software":' in line:
            out.append(line)
            if not re.match(r'^\s*"note":', lines[index + 1] if index + 1 < len(lines) else ""):
                out.append(f'      "note": "{escape(NOTES[current])}",')
                added_notes += 1
            continue
        entry = ENTRY_RE.match(line)
        if entry and current in LABELS:
            indent, path, kind, label = entry.groups()
            wanted = LABELS[current].get(unescape(path))
            if wanted and not label:
                suffix = "," if line.rstrip().endswith(",") else ""
                out.append(f'{indent}{{ "path": "{path}", "type": "{kind}", '
                           f'"label": "{escape(wanted)}" }}{suffix}')
                added_labels += 1
                continue
            if wanted and label and unescape(label) != wanted:
                fixed_notes.append((current, unescape(path), unescape(label), wanted))
        out.append(line)
    print(f"新增规则说明 note：{added_notes} 条｜补齐路径标签 label：{added_labels} 条")
    if fixed_notes:
        print("已有标签与预期不一致（未改动，请人工确认）：")
        for item in fixed_notes:
            print("  ", item)
    if check:
        print("（--check：未写入文件）")
        return 0
    if not added_notes and not added_labels:
        print("已是最新，无需写入。")
        return 0
    io.open(TARGET, "w", encoding="utf-8", newline="\n").write("\n".join(out))
    print(f"已写入 {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())