from __future__ import annotations

import os
import ntpath
import time
import queue
import threading
import traceback
import webbrowser
import html
import heapq
import logging
import ctypes
import stat
import fnmatch
import json
import re
import sys
import shlex
import subprocess
from pathlib import Path
from datetime import datetime
from collections import Counter
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk
from analyzer_ui import AnalyzerUiMixin, C

APP_NAME = "本地磁盘分析工具"
APP_VERSION = "1.6.0"
LARGE_FILE_BYTES = 100 * 1024 * 1024
REPORT_TOP_N = 500
UI_POLL_MS = 200
UI_FILE_THROTTLE = 200
# How many random names to try before deciding a folder refuses new files.
TEMP_NAME_ATTEMPTS = 8

# 一格滚轮默认只滚 20 px（不到一行），滚起来像卡住；调成约两行。
ROW_SCROLL_UNITS = 4
# 结果表格分块填充的行数：一次性创建几千个单元格控件会冻结界面数秒，
# 分块后每块之间让出事件循环，滚动条全程可用，且不需要用户手动翻页加载。
SW_RENDER_CHUNK = 60

# 本次迭代：软件缓存规则引擎相关常量
RULES_FILENAME = "software_rules.json"
LOGS_DIR_NAME = "logs"
LOG_FILENAME = "app.log"
CACHE_LABEL = "缓存可清理"
PROTECTED_LABEL = "基本不可动"
FORBIDDEN_LABEL = "不能动"
PATH_TYPE_LABELS = {"cache": CACHE_LABEL, "protected": PROTECTED_LABEL, "forbidden": FORBIDDEN_LABEL}
UNKNOWN_SOFTWARE = "其他未知目录"
UNKNOWN_NOTE = "未能可靠识别归属；默认受保护，不可清理"
# 规则库自身没有说明字段时的兜底文案（按命中路径里的目录名匹配，先具体后通用）。
# 只用于“说明”列，说明目录用途、可能包含的数据与保留原因，不改变任何安全等级。
PATH_PURPOSE_NOTES = (
    (("campusnet",), "校园网认证/拨号自动登录工具的配置或运行数据；未确认具体内容前保留"),
    (("battleye",), "游戏反作弊组件及相关运行数据；受保护，不建议手动删除"),
    (("battle.net", "blizzard entertainment"), "暴雪战网客户端的配置、更新缓存与日志；只允许清理明确识别的临时缓存"),
    (("blizzard",), "暴雪游戏的缓存、日志或设置；需区分可清理缓存与用户设置"),
    (("carecenter", "care center"), "电脑厂商服务中心/设备管理组件；驱动、设备管理或恢复相关内容应保留"),
    (("autodesk",), "AutoCAD、Revit、3ds Max 等软件的配置、缓存与许可相关文件；需区分缓存与配置/许可数据"),
    (("assembly",), ".NET 程序集缓存（DLL 缓存），用于加速程序运行；不建议手动删除"),
    (("xwechat", "wechat files", "\\wechat", "微信"), "微信客户端数据，可能包含账号配置、聊天记录、接收文件或缓存；仅清理明确识别的临时缓存"),
    (("microsoft\\office",), "Office 应用数据，可能包含文档恢复、模板、配置或缓存；只允许清理明确的临时缓存"),
    (("nvidia corporation", "\\nvidia\\"), "显卡驱动或 NVIDIA 应用共享运行数据；驱动和配置相关内容受保护"),
    (("\\backup", "备份"), "可能包含用户自定义备份文件；未确认内容前保留"),
    (("\\cache\\", "\\caches\\"), "通用缓存目录，可能被多个应用共用；只有确认归属且符合缓存白名单时才可清理"),
)
# 本次迭代：安全等级标签，供表格“说明”列与导出报告共用同一口径。
SAFETY_LABELS = {"cache": "可清理（缓存）", "protected": "受保护（只读）",
                 "forbidden": "禁止清理", "unknown": "未知，默认受保护"}
# 未识别目录统计的内存上限：只对“最上层未识别目录”建键，正常磁盘远达不到；
# 极端目录结构下按占用保留最大的若干项，避免统计本身拖垮扫描。
UNKNOWN_TRACK_LIMIT = 4096
UNKNOWN_TRACK_KEEP = 512
# 未识别分组相对扫描根最多下探的层数：1 = 只按扫描根的直接子目录分组，
# 2 = 再往下钻一层（例如 AppData\Local 而不是整个 AppData）。
# 实测（C:\Users\<用户名>）：层数 2 会把 7.3 GB 全压在 AppData 一个组里，
# 层数 3 才能给出可直接照着补规则的名字（如 AppData\Local\ms-playwright），
# 再深则分组过碎，因此取 3。
UNKNOWN_GROUP_DEPTH = 3
# 单个软件最多从规则声明里展开多少个真实存在的缓存目录（防止通配规则展开失控）。
MAX_DECLARED_TARGETS = 512
# 跨位置补扫最多追加多少个根目录：只覆盖“扫描范围内已安装软件”的其它位置，
# 上限用于防止一次扫描把整台机器的用户目录都拖进来。
MAX_FOOTPRINT_SCAN_ROOTS = 200
# 官方卸载器最长等待时间：超时不强杀，只报告“可能仍在运行”。
UNINSTALL_TIMEOUT_SECONDS = 900
# 规则文件缺失时的兜底保护模式：只保护，不识别，宁可少清理。
DEFAULT_PROTECT_PATTERNS = [
    "*\\cookies", "*\\login data*", "*\\history*", "*\\bookmarks*",
    "*\\local storage\\*", "*\\session storage\\*", "*\\indexeddb\\*",
    "*\\wechat files\\*", "*\\tencent files\\*", "*\\com.lveditor.draft*",
]
_VAR_PATTERN = re.compile(r"%([^%]+)%")
# 本次迭代：当前生效的日志文件路径，供“打开日志”入口使用。
_LOG_PATH = None

SYSTEM_DIRS = {
    "windows", "$recycle.bin", "system volume information",
    "recovery", "boot", "perflogs",
    # Left behind by Windows upgrades; these only ever sit at a drive root.
    "windows.old", "$windows.~bt", "$windows.~ws",
}
APP_DIRS = {
    "program files", "program files (x86)", "programdata",
    "windowsapps",
}
CACHE_DIR_NAMES = {
    "temp", "tmp", "prefetch", "cache", "caches", "code cache",
    "gpucache", "shadercache", "inetcache", "webcache",
}
USER_DIR_NAMES = {
    "desktop", "documents", "downloads", "pictures", "videos",
    "music", "文档", "下载", "图片", "视频", "音乐", "桌面",
}
USER_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".txt", ".rtf", ".odt", ".ods", ".odp", ".csv",
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff",
    ".webp", ".heic", ".mp4", ".mkv", ".mov", ".avi", ".wmv",
    ".webm", ".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg",
    ".zip", ".7z", ".rar", ".tar", ".gz", ".iso",
}

# 未命中软件规则时继续按内容本身分类。这样相册、影视素材、文档和开发项目
# 不会为了“有个名字”而被错误归到某个软件，也不会全部挤进“其他未知目录”。
# 这些分类只用于展示，始终只读，不授予任何清理权限。
CONTENT_TYPE_SPECS = {
    "system": ("系统与恢复文件", "Windows 系统、恢复环境及设备恢复相关文件。"),
    "cache": ("其他缓存与临时数据", "尚未归属到具体软件的缓存或临时数据；仅分类展示，不自动清理。"),
    "application": ("其他应用与应用数据", "尚未归属到具体产品的程序文件、运行组件、配置或应用数据。"),
    "image": ("图片", "按文件格式识别的照片、截图、插画和其他图像文件。"),
    "video": ("视频", "按文件格式识别的影片、录像、剪辑素材和其他视频文件。"),
    "audio": ("音频", "按文件格式识别的音乐、录音和其他音频文件。"),
    "document": ("文档", "按文件格式识别的文字、表格、演示文稿、电子书和其他文档。"),
    "archive": ("压缩包与磁盘镜像", "压缩归档、安装镜像和其他封装文件。"),
    "development": ("开发项目与源代码", "源代码、项目配置、构建描述和开发相关文件。"),
    "database": ("数据库与数据文件", "数据库、索引及结构化数据文件。"),
    "font": ("字体", "字体及字形资源文件。"),
    "log": ("日志与诊断记录", "程序运行日志、跟踪记录和诊断文件。"),
    "user": ("其他用户文件", "位于用户资料目录、但不属于上述格式的个人文件。"),
}
CONTENT_EXTENSIONS = {
    "image": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp",
              ".heic", ".heif", ".avif", ".raw", ".dng", ".cr2", ".cr3", ".nef",
              ".arw", ".rw2", ".orf", ".raf", ".svg", ".ico"},
    "video": {".mp4", ".mkv", ".mov", ".avi", ".wmv", ".webm", ".m4v", ".mpg",
              ".mpeg", ".mts", ".m2ts", ".ts", ".flv", ".vob", ".3gp", ".rm", ".rmvb"},
    "audio": {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg", ".wma", ".ape",
              ".opus", ".aiff", ".mid", ".midi"},
    "document": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt",
                 ".rtf", ".odt", ".ods", ".odp", ".csv", ".epub", ".mobi", ".azw3",
                 ".md", ".xps"},
    "archive": {".zip", ".7z", ".rar", ".tar", ".gz", ".bz2", ".xz", ".zst", ".cab",
                ".iso", ".img", ".vhd", ".vhdx", ".wim", ".esd"},
    "development": {".py", ".pyw", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte",
                    ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".cs", ".java", ".kt",
                    ".go", ".rs", ".swift", ".php", ".rb", ".lua", ".sh", ".ps1", ".bat",
                    ".cmd", ".sql", ".html", ".css", ".scss", ".less", ".xml", ".yaml",
                    ".yml", ".toml", ".gradle", ".sln", ".vcxproj", ".csproj"},
    "database": {".db", ".sqlite", ".sqlite3", ".mdb", ".accdb", ".parquet", ".arrow",
                 ".feather", ".dbf"},
    "font": {".ttf", ".otf", ".woff", ".woff2", ".eot"},
    "log": {".log", ".etl", ".dmp", ".trace"},
}
CONTENT_PATH_TRACK_LIMIT = 2048
SYSTEM_FILES = {
    "pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr",
    "bootnxt", "ntldr",
}
# Main category names are stable for report and UI.
CATEGORIES = ["系统文件", "应用软件", "用户文件", "缓存与临时文件", "其他"]

def enable_windows_long_paths(path: str) -> str:
    """Add extended-length prefix where applicable; leave non-Windows paths alone."""
    if os.name != "nt":
        return path
    absolute = os.path.abspath(path)
    if absolute.startswith("\\\\?\\"):
        return absolute
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute[2:]
    return "\\\\?\\" + absolute

def get_local_fixed_drives():
    """Return fixed local drive roots on Windows. On other OSes, provide a safe fallback."""
    drives = []
    if os.name == "nt":
        DRIVE_FIXED = 3
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            if bitmask & 1:
                root = f"{letter}:\\"
                try:
                    if ctypes.windll.kernel32.GetDriveTypeW(root) == DRIVE_FIXED:
                        drives.append(root)
                except Exception:
                    pass
            bitmask >>= 1
    else:
        # Useful for developer testing only; distributed app targets Windows.
        drives = [os.path.abspath(os.sep)]
    return drives

def format_size(size: int) -> str:
    value = float(max(0, size))
    units = ["B", "KB", "MB", "GB", "TB", "PB", "EB"]
    for index, unit in enumerate(units):
        # Carry into the next unit as soon as the *rounded* value reaches 1,024,
        # so a size just below a boundary reads "1.0 MB" rather than "1,024.0 KB".
        if index == len(units) - 1 or round(value, 1) < 1024:
            return f"{int(value):,} B" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024

def category_for(path: str, drive_root: str, is_dir: bool = False) -> str:
    """Path-first classification. A file is counted in exactly one category."""
    p = ntpath.normpath(path)
    name = ntpath.basename(p).lower()
    lower = p.lower().replace("/", "\\")
    # Classification is independent of the selected scan folder.
    _drive, tail = ntpath.splitdrive(lower)
    rel = tail.lstrip("\\")
    parts = [part for part in rel.split("\\") if part]
    low_parts = [part.lower() for part in parts]

    if name in SYSTEM_FILES and len(low_parts) == 1:
        return "系统文件"
    # System directories are recognised only at the top level of the scanned
    # root. Matching them at any depth would label e.g. a user folder or a
    # source tree named "Windows" as a system directory, and would preempt the
    # cache rule below for %LOCALAPPDATA%\Microsoft\Windows\{INetCache,WebCache}.
    if low_parts and low_parts[0] in SYSTEM_DIRS:
        return "系统文件"

    # Cache path classification precedes generic user files and app directories.
    if any(part in CACHE_DIR_NAMES for part in low_parts):
        return "缓存与临时文件"
    # Remaining AppData is application installation or application data.
    if "appdata" in low_parts:
        return "应用软件"

    if low_parts and low_parts[0] in APP_DIRS:
        return "应用软件"

    # Common user folders are recognized anywhere below Users/<profile>/...
    if any(part in USER_DIR_NAMES for part in low_parts):
        return "用户文件"
    ext = ntpath.splitext(name)[1].lower()
    if not is_dir and ext in USER_EXTENSIONS:
        return "用户文件"
    if not is_dir and ext in {".exe", ".dll", ".sys", ".msi", ".msp"}:
        return "应用软件"
    return "其他"


def content_type_for(path: str, category: str) -> str | None:
    """Classify a non-software file by its actual content role.

    System, cache and application locations take precedence over extensions: a PNG in a
    browser cache is application cache, not a personal photograph. Unknown binary data
    outside a meaningful location intentionally remains unclassified.
    """
    if category == "系统文件":
        return "system"
    if category == "缓存与临时文件":
        return "cache"
    if category == "应用软件":
        return "application"
    extension = ntpath.splitext(ntpath.basename(ntpath.normpath(path)))[1].lower()
    for kind, extensions in CONTENT_EXTENSIONS.items():
        if extension in extensions:
            return kind
    if category == "用户文件":
        return "user"
    return None

# ---------------------------------------------------------------------------
# 本次迭代：软件规则引擎（外置 software_rules.json）
# 只做路径前缀/通配匹配，不联网、不查签名库；路径规则独立生效，
# 因此缓存目录里没有 EXE 也能识别出软件。
# ---------------------------------------------------------------------------
def app_dir() -> Path:
    """程序自身所在目录：冻结运行时为 EXE 同级目录，开发时为源码目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent

def runtime_resource_dirs():
    """查找外置资源的候选目录，EXE 同级目录优先于打包临时目录。"""
    dirs = [app_dir()]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidate = Path(bundle)
        if candidate not in dirs:
            dirs.append(candidate)
    return dirs

def _lookup_env(name: str):
    value = os.environ.get(name)
    if value is not None:
        return value
    lowered = name.lower()
    for key, item in os.environ.items():
        if key.lower() == lowered:
            return item
    return None

def expand_rule_path(raw):
    """展开 %VAR% 并规范化。变量未知或结果不是绝对路径时返回空串（规则作废）。"""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    def replace_var(match):
        found = _lookup_env(match.group(1))
        return found if found is not None else match.group(0)
    expanded = _VAR_PATTERN.sub(replace_var, raw.strip())
    if "%" in expanded:
        return ""
    normalized = ntpath.normpath(expanded)
    if not ntpath.isabs(normalized):
        # 本次迭代：允许以 ** 开头的跨盘符规则（例如 **\Huorong\Sysdiag）；
        # 其余相对路径仍然作废，避免把用户自己的相对目录当成系统目录。
        if not path_components(normalized)[:1] == ["**"]:
            return ""
    return normalized

def path_components(path: str):
    """把路径拆成小写分量，驱动符单独作为首分量，便于跨盘符的 ** 匹配。"""
    drive, tail = ntpath.splitdrive(ntpath.normpath(path))
    parts = [part for part in tail.replace("/", "\\").split("\\") if part]
    if drive:
        parts.insert(0, drive.lower())
    return [part.lower() for part in parts]

class RuleIndex:
    """路径分量前缀树。'*' 匹配任意一层目录名，'**' 匹配任意多层目录。

    匹配按“目录”进行，且由调用方沿目录树向下传递父目录的结果，
    因此规则路径下所有子目录都归属同一条规则；更深的规则自然覆盖更浅的规则。
    """

    _PAYLOAD = "\0payload"
    _PATTERNS = "\0patterns"
    _STAR = "*"
    _GLOBSTAR = "**"
    # 同深度冲突时的保护级别：可清理最低，其余（受保护/禁止/配置等）同级且更高，
    # 即“不同规则之间保护优先”。
    _TYPE_RANK = {"cache": 0}

    def __init__(self):
        self._root = {}

    def add(self, path: str, payload):
        components = path_components(path)
        if not components:
            return
        node = self._root
        for component in components:
            if component == self._GLOBSTAR:
                # 自环节点：匹配时可以吞掉任意多层分量。
                node = node.setdefault(self._GLOBSTAR, {"\0repeat": True})
            elif any(mark in component for mark in "*?["):
                patterns = node.setdefault(self._PATTERNS, {})
                node = patterns.setdefault(component, {})
            else:
                node = node.setdefault(component, {})
        node[self._PAYLOAD] = payload

    def match(self, path: str):
        """返回最深匹配的 payload，无匹配返回 None。"""
        return self.match_ex(path)[0]

    @classmethod
    def _prefer(cls, candidate, incumbent):
        """同深度冲突时谁胜出：规则内部以“写得更具体”的声明为准，跨规则以保护为准。

        这条取舍是本次修复的核心。此前同深度直接取“先遍历到的那一个”，而遍历顺序
        由栈决定，于是同一条规则里的通配保护项（如 Edge 的
        ``User Data\\*``，protected）会把同一条规则里显式写出的缓存目录
        （``User Data\\ShaderCache``，cache）顶掉——那些缓存既进不了
        “命中缓存根”，也无法一键清理。现在：

        * 同一条规则内：分量更确定（通配符更少）的那个胜出，显式声明优先；
        * 不同规则之间：保护级别更高的胜出（宁可少清理），级别相同再比具体程度，
          仍相同则保持先到者，保证结果稳定、可复现。
        """
        c_payload, c_depth, c_wild, _c_order = candidate
        i_payload, i_depth, i_wild, _i_order = incumbent
        if c_depth != i_depth:
            return c_depth > i_depth
        if c_payload["rule_id"] == i_payload["rule_id"]:
            if c_wild != i_wild:
                return c_wild < i_wild
            return False
        c_rank = cls._TYPE_RANK.get(c_payload["type"], 1)
        i_rank = cls._TYPE_RANK.get(i_payload["type"], 1)
        if c_rank != i_rank:
            return c_rank > i_rank
        if c_wild != i_wild:
            return c_wild < i_wild
        return False

    def match_ex(self, path: str):
        """返回 (最深匹配的 payload, 匹配深度)。

        深度用于判断某个目录是否**正好**是规则声明的那个根目录：带通配符的
        规则（如 %LOCALAPPDATA%\\...\\User Data\\*\\Cache）无法用字符串相等比较，
        但可以用分量个数判断，从而挡住“缓存根下面的子目录”当清理目标。
        """
        components = path_components(path)
        candidates = []
        stack = [(self._root, 0, 0)]
        seen = set()
        while stack:
            node, index, wild = stack.pop()
            marker = (id(node), index)
            if marker in seen:
                continue
            seen.add(marker)
            payload = node.get(self._PAYLOAD)
            if payload is not None:
                candidates.append((payload, index, wild, len(candidates)))
            glob = node.get(self._GLOBSTAR)
            if glob is not None:
                stack.append((glob, index, wild + 1))
            if index >= len(components):
                continue
            child = node.get(components[index])
            if child is not None:
                stack.append((child, index + 1, wild))
            for pattern, pattern_node in node.get(self._PATTERNS, {}).items():
                if fnmatch.fnmatchcase(components[index], pattern):
                    stack.append((pattern_node, index + 1, wild + 1))
            star = node.get(self._STAR)
            if star is not None:
                stack.append((star, index + 1, wild + 1))
            if node.get("\0repeat"):
                stack.append((node, index + 1, wild + 1))
        if not candidates:
            return None, -1
        best = candidates[0]
        for candidate in candidates[1:]:
            if self._prefer(candidate, best):
                best = candidate
        return best[0], best[1]

class SoftwareRules:
    """已展开的规则集合，提供目录匹配与保护模式判断。"""

    def __init__(self, rules, protect_patterns, source=""):
        self.rules = {}
        self.source = source
        self.index = RuleIndex()
        # [新增：软件实体/足迹] 由本机安装记录补全的软件身份与位置清单。
        # 键都是规则 id（software_id）；没有采集过时保持空字典，行为与旧版一致。
        self.entities = {}
        self.footprint = {}
        self.footprint_summary = {}
        self.protect_patterns = [p.strip() for p in protect_patterns
                                 if isinstance(p, str) and p.strip()]
        self._protect_re = [re.compile(fnmatch.translate(p.lower())) for p in self.protect_patterns]
        self._protected_parent_cache = {}
        for rule in rules:
            rule = dict(rule, paths=[dict(entry, label=entry.get("label") or "")
                                    for entry in rule["paths"]])
            self.rules[rule["id"]] = rule
            for entry in rule["paths"]:
                payload = {
                    "rule_id": rule["id"], "software": rule["software"],
                    "root": entry["path"], "type": entry["type"],
                    "label": entry.get("label") or PATH_TYPE_LABELS.get(entry["type"], ""),
                }
                self.index.add(entry["path"], payload)

    def match_dir(self, path: str):
        return self.index.match(path)

    def declared_cache_root(self, path: str):
        """目标是否正好是某条规则声明的可清理缓存根目录。

        命中更深/更浅的规则都不算：只有“这条规则本身、且分量个数吻合”才通过。
        无法匹配、类型不是 cache、或只是缓存根下面的子目录时返回 None。
        """
        matched, depth = self.index.match_ex(path)
        if matched is None or matched["type"] != "cache":
            return None
        if depth != len(path_components(path)):
            return None
        return matched

    def is_protected(self, path: str) -> bool:
        """命中 protect_patterns 即为受保护路径；保护优先于任何缓存规则。"""
        if not self._protect_re:
            return False
        lowered = ntpath.normpath(path).replace("/", "\\").lower()
        if any(regex.match(lowered) for regex in self._protect_re):
            return True
        parent = ntpath.dirname(lowered)
        if not parent or parent == lowered:
            return False
        if parent not in self._protected_parent_cache:
            protected = self.is_protected(parent)
            if len(self._protected_parent_cache) >= 8192:
                self._protected_parent_cache.clear()
            self._protected_parent_cache[parent] = protected
        return self._protected_parent_cache[parent]

def _clean_aliases(value):
    """规则里可选的别名列表：清洗成非空字符串列表，兼容旧 schema（没有该字段）。"""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    cleaned = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned

def _has_cjk(text) -> bool:
    """文本里是否含有汉字：用来判断显示名是不是已经中文化了。"""
    return any("一" <= char <= "鿿" for char in str(text or ""))

def software_display_name(rule):
    """软件条目的显示名：中文名优先，纯英文名补一个准确的中文类别。

    只影响显示层：内部关联键始终是规则 id（software_id），中文名不会改变匹配、
    归集、清理或安全等级。规则自带 ``display_name_zh`` 时以它为准（用户自定义
    显示名可以覆盖内置名称）；否则用已有显示名，若它还是纯英文，就在括号里补上
    数据库里已有的中文类别说明，而不是猜测中文产品名。
    """
    custom = str((rule or {}).get("display_name_zh") or "").strip()
    if custom:
        return custom
    base = str((rule or {}).get("software") or "").strip()
    if not base or _has_cjk(base):
        return base
    if "（" in base:
        # 名称里已经带了括号补充（如 “Visual Studio Code（VS Code）”），不再叠加类别。
        return base
    category = str((rule or {}).get("category") or "").strip()
    if category and _has_cjk(category) and category not in base:
        return f"{base}（{category}）"
    return base


def software_description(rule, entity=None):
    """Short product introduction; cleanup policy remains in separate fields."""
    rule = rule or {}
    entity = entity or {}
    text = str(rule.get("description") or rule.get("note") or "").strip()
    if text:
        return text
    name = software_display_name(rule) or str(entity.get("name") or "该软件")
    publisher = str(rule.get("publisher") or entity.get("publisher") or "").strip()
    category = str(rule.get("category") or "软件").strip()
    source = str(entity.get("source") or "").lower()
    if source in ("steam", "epic"):
        platform = "Steam" if source == "steam" else "Epic Games"
        return f"{name}：一款通过 {platform} 本地安装清单识别的游戏。"
    if publisher:
        return f"{name}：由 {publisher} 发布的{category}。"
    return f"{name}：一款本机已安装的{category}。"

def parse_rules_document(data):
    """按约定 schema 校验并清洗规则文档，返回 (rules, protect_patterns)。"""
    if not isinstance(data, dict):
        raise ValueError("规则文件根节点必须是对象")
    raw_rules = data.get("rules")
    if not isinstance(raw_rules, list):
        raise ValueError("规则文件缺少 rules 数组")
    rules = []
    for item in raw_rules:
        if not isinstance(item, dict):
            continue
        rule_id = str(item.get("id") or "").strip()
        software = str(item.get("software") or "").strip()
        raw_paths = item.get("paths")
        if not rule_id or not software or not isinstance(raw_paths, list):
            continue
        paths = []
        for entry in raw_paths:
            if not isinstance(entry, dict):
                continue
            expanded = expand_rule_path(entry.get("path"))
            kind = str(entry.get("type") or "").strip().lower()
            if not expanded or kind not in PATH_TYPE_LABELS:
                continue
            paths.append({"path": expanded, "type": kind,
                          "label": str(entry.get("label") or "").strip(),
                          # [新增：具体说明] 可选的“用途/保护原因”字段，兼容旧 schema：
                          # 旧规则没有这个字段时留空，说明列按标签兜底。
                          "note": str(entry.get("note") or entry.get("evidence") or "").strip()})
        if paths:
            rules.append({"id": rule_id, "software": software, "paths": paths,
                          # [新增：显示层与说明] 同样全部可选，旧 schema 不加也能正常识别。
                          "display_name_zh": str(item.get("display_name_zh") or "").strip(),
                          "category": str(item.get("category") or "").strip(),
                          "aliases": _clean_aliases(item.get("aliases")),
                          "note": str(item.get("note") or "").strip()})
    if not rules:
        raise ValueError("规则文件中没有可用规则")
    patterns = data.get("protect_patterns")
    if not isinstance(patterns, list):
        patterns = DEFAULT_PROTECT_PATTERNS
    return rules, patterns

def _merge_rule_sets(*rule_sets):
    """[新增：本地识别数据库] 按 id 合并多来源规则；路径取并集并去重。

    先出现的来源在冲突时优先（现有 JSON > 用户规则 > 数据库），这样"同一软件的
    多个目录归集成一条中文条目"在叠加来源后依然成立，也不会重复计数。
    """
    merged = {}
    for rule_set in rule_sets:
        for rule in rule_set or []:
            bucket = merged.get(rule["id"])
            if bucket is None:
                bucket = {"id": rule["id"], "software": rule["software"], "paths": [],
                          # 显示层与说明字段按同一优先级（先出现的来源优先）合并。
                          "display_name_zh": rule.get("display_name_zh", ""),
                          "category": rule.get("category", ""),
                          "aliases": list(rule.get("aliases") or []),
                          "note": rule.get("note", "")}
                merged[rule["id"]] = bucket
            else:
                if not bucket.get("display_name_zh") and rule.get("display_name_zh"):
                    bucket["display_name_zh"] = rule["display_name_zh"]
                if not bucket.get("category") and rule.get("category"):
                    bucket["category"] = rule["category"]
                if not bucket.get("note") and rule.get("note"):
                    bucket["note"] = rule["note"]
                for alias in rule.get("aliases") or []:
                    if alias not in bucket["aliases"]:
                        bucket["aliases"].append(alias)
            known = {entry["path"] for entry in bucket["paths"]}
            for entry in rule["paths"]:
                if entry["path"] in known:
                    continue
                bucket["paths"].append(dict(entry))
                known.add(entry["path"])
    return [rule for rule in merged.values() if rule["paths"]]

def _merge_protect_patterns(*pattern_sets):
    """保护模式只增不减：任何一个来源的保护要求都不会被别的来源削弱。"""
    merged = []
    for pattern_set in pattern_sets:
        for item in pattern_set or []:
            text = str(item or "").strip()
            if text and text not in merged:
                merged.append(text)
    return merged

def _load_recognition_sources(logger=None):
    """[新增：本地识别数据库] 叠加本地识别数据库与用户自定义规则。

    数据库不可用（缺失/损坏/版本不符）时返回空结果并记日志，主程序继续按
    JSON 规则识别，绝不因为数据库问题崩溃。全程只读本地文件，不联网。
    """
    log = logger or logging.getLogger(__name__)
    outcome = {"rules": [], "patterns": [], "source": "", "info": {}}
    try:
        import software_db
    except Exception:
        log.warning("本地识别数据库模块不可用，按 JSON 规则识别。", exc_info=True)
        return outcome
    try:
        rules, patterns, info = software_db.load_rules()
        outcome["info"] = info or {}
        if rules:
            outcome["rules"] = rules
            outcome["patterns"] = list(patterns or [])
            outcome["source"] = (f"{software_db.DB_FILENAME}（{info.get('software', 0)} 条软件 / "
                                 f"{info.get('paths', 0)} 条路径，其中可清理 "
                                 f"{info.get('cache', 0)} 条）")
    except Exception:
        log.warning("读取本地识别数据库失败，按 JSON 规则识别。", exc_info=True)
    try:
        user_paths = []
        for directory in runtime_resource_dirs():
            candidate = Path(directory) / software_db.USER_RULES_FILENAME
            if candidate not in user_paths:
                user_paths.append(candidate)
        fallback = software_db.user_rules_candidate()
        if fallback not in user_paths:
            user_paths.append(fallback)
        for candidate in user_paths:
            if not candidate.is_file():
                continue
            with open(candidate, "r", encoding="utf-8-sig") as handle:
                user_rules, user_patterns = parse_rules_document(json.load(handle))
            outcome["rules"] = outcome["rules"] + user_rules
            outcome["patterns"] = outcome["patterns"] + list(user_patterns)
            extra = f"{software_db.USER_RULES_FILENAME}（{len(user_rules)} 条）"
            outcome["source"] = f"{outcome['source']} + {extra}" if outcome["source"] else extra
            log.info("已加载用户自定义规则：%s（%d 条）", candidate, len(user_rules))
            break
    except Exception:
        log.warning("用户自定义规则不可用，已跳过。", exc_info=True)
    return outcome

def load_software_rules(explicit_path=None, logger=None):
    """加载外置规则：显式路径 > EXE 同级 > 打包内置资源 > 兜底（全部受保护）。

    # [新增：本地识别数据库] 之后叠加 SQLite 识别库与用户自定义规则，原有
    JSON 规则的匹配逻辑、优先级与安全等级完全不变。
    """
    log = logger or logging.getLogger(__name__)
    candidates = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    for directory in runtime_resource_dirs():
        candidate = directory / RULES_FILENAME
        if candidate not in candidates:
            candidates.append(candidate)
    rules, patterns, source = [], None, ""
    for candidate in candidates:
        try:
            if not candidate.is_file():
                continue
            # utf-8-sig：用户用记事本保存时可能带 BOM。
            with open(candidate, "r", encoding="utf-8-sig") as handle:
                data = json.load(handle)
            rules, patterns = parse_rules_document(data)
        except Exception:
            log.warning("规则文件不可用，跳过：%s", candidate, exc_info=True)
            continue
        log.info("已加载软件规则：%s（%d 条）", candidate, len(rules))
        source = str(candidate)
        break
    if patterns is None:
        log.warning("未找到可用的 %s；所有目录都按“%s”处理且不可清理。",
                    RULES_FILENAME, UNKNOWN_SOFTWARE)
        patterns = DEFAULT_PROTECT_PATTERNS
    extra = _load_recognition_sources(log)
    merged_rules = _merge_rule_sets(rules, extra["rules"])
    merged_patterns = _merge_protect_patterns(patterns, extra["patterns"])
    if extra["source"]:
        source = f"{source} + {extra['source']}" if source else extra["source"]
    return SoftwareRules(merged_rules, merged_patterns, source=source)

def augment_software_rules(rules, logger=None, probe_installs=True, persist=True, cancel_event=None, scan_root=None):
    """[新增：本机安装记录] 用注册表/PE/AppX 证据补全软件身份与跨位置足迹。

    这一步只增加**只读**路径，不改变任何已有条目的安全等级：合并完成后会重建
    规则索引，因此新路径立刻参与本次扫描的归集。采集失败时原样返回，绝不影响
    原有识别与清理逻辑。
    """
    log = logger or logging.getLogger(__name__)
    try:
        import evidence
        import footprint
        import software_db
    except Exception:
        log.warning("本机安装记录模块不可用，按原规则识别。", exc_info=True)
        return rules
    try:
        collected = evidence.collect(log, probe_installs=probe_installs, cancel_event=cancel_event, scan_root=scan_root)
        if cancel_event is not None and cancel_event.is_set():
            return rules
        merged, manifest = footprint.apply(list(rules.rules.values()), collected,
                                           rules.match_dir, log)
        augmented = SoftwareRules(merged, rules.protect_patterns, source=rules.source)
        augmented.entities = manifest["entities"]
        augmented.footprint = manifest["paths"]
        augmented.footprint_summary = manifest["summary"]
        count = manifest["summary"].get("entities", 0)
        if count:
            augmented.source = (f"{rules.source} + 本机安装记录（{count} 个软件 / "
                                f"{manifest['summary'].get('paths', 0)} 处位置）"
                                if rules.source else
                                f"本机安装记录（{count} 个软件）")
        if persist and count:
            try:
                stamp = datetime.now().astimezone().isoformat(timespec="seconds")
                rows = footprint.to_db_rows(manifest, stamp)
                target = str(software_db.footprint_database_path())
                software_db.save_footprint(target, *rows, logger=log, create=True)
            except Exception:
                log.info("本机足迹未写入数据库，仅在本轮扫描中生效。", exc_info=True)
        return augmented
    except Exception:
        log.warning("本机安装记录采集失败，按原规则识别。", exc_info=True)
        return rules


def supplement_scan_roots(rules, primary, limit=MAX_FOOTPRINT_SCAN_ROOTS):
    """本次扫描要额外补扫的根：属于“扫描范围内已安装软件”的其他位置。

    只有该软件在扫描根下确实有安装/数据目录时才补扫，避免扫一个文件夹却把
    整台机器的 AppData 拖进来；结果会去重并去掉被包含的嵌套路径。
    规则库里本来就声明的其它位置（不只是本次采集到的）同样计入，
    这样单根扫描也能看到同一软件散落在别处的部分。
    """
    try:
        import footprint
        rule_paths = {rule_id: rule.get("paths") or []
                      for rule_id, rule in (getattr(rules, "rules", {}) or {}).items()}
        return footprint.external_roots({"paths": getattr(rules, "footprint", {}) or {}},
                                        primary, limit=limit, rule_paths=rule_paths)
    except Exception:
        logging.getLogger(__name__).warning("跨位置补扫路径计算失败", exc_info=True)
        return []


def _clearable_note(detail, blocked_bytes, software_note="", path_note=""):
    """按实际扫描值拼说明列，例如“CameraRaw缓存占1.5 GB，其余为软件缓存，缓存可清理”。

    detail 是已按大小降序的 (字节数, 规则路径条目) 列表。
    """
    if not detail:
        return CACHE_LABEL
    top_size, top_entry = detail[0]
    text = f"{top_entry['label'] or '缓存'}占{format_size(top_size)}"
    if len(detail) > 1:
        text += "，其余为软件缓存"
    if blocked_bytes > 0:
        text += f"（另有 {format_size(blocked_bytes)} 受保护内容未计入可清理量）"
    # 说明列固定以规则标签收尾：缓存可清理 / 基本不可动 / 不能动。
    text += f"，{CACHE_LABEL}"
    # 已有说明字段（软件用途、缓存里究竟放了什么）优先复用，放在最前面。
    parts = [item for item in (str(software_note or "").strip(),
                               str(path_note or "").strip()) if item]
    if parts:
        text = "；".join(parts + [text])
    return text

def _path_purpose_note(text):
    """按目录名给出具体用途说明：规则自身没有说明字段时的兜底文案。

    只描述“是什么、可能包含什么、为何保留”，不改变任何安全等级。
    关键词里带反斜杠的按“目录分量”匹配（前后补上分隔符再比对），
    避免 ``app cache`` 这类含空格的上级目录名被误当成 ``\\cache``。
    """
    lowered = str(text or "").replace("/", "\\").lower()
    probe = "\\" + lowered.strip("\\") + "\\"
    for keywords, description in PATH_PURPOSE_NOTES:
        if any(keyword in probe for keyword in keywords):
            return description
    return ""

def _shrink(text, limit=90):
    """过长的说明截断到一句以内，避免说明列被单条证据撑爆。"""
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for mark in ("；", "。", "，"):
        head = cut.rsplit(mark, 1)[0]
        if len(head) >= limit // 3:
            return head + "…"
    return cut + "…"

def _protected_note(rule, detail, kind):
    """受保护/禁止清理条目的具体说明：是什么、可能包含什么、为何要保留。

    有具体说明（数据库或 JSON 里已有的 note / 分路径标签与证据）时不再显示
    “基本不可动”，但一定以安全等级收尾，保证清理安全状态明确、可区分。
    完全没有说明依据时保持原标签，不用类型名凑一句听起来像说明的话。
    """
    specific = str((rule or {}).get("note") or "").strip()
    if not specific:
        # 规则库没有说明字段时，按命中的目录名给一句具体用途。
        specific = _path_purpose_note(" ".join(entry.get("path", "") for entry in
                                              (rule or {}).get("paths", [])))
    label_text = ""
    if detail:
        top_size, top_entry = detail[0]
        label = str(top_entry.get("label") or "").strip()
        if label:
            label_text = f"{label}占{format_size(top_size)}"
            evidence = _shrink(top_entry.get("note") or "", 60)
            if evidence and evidence != specific:
                label_text = f"{label_text}，{evidence}"
    if not specific and not label_text:
        return PATH_TYPE_LABELS[kind]
    text = "；".join(item for item in (specific, label_text) if item)
    return f"{text}；{SAFETY_LABELS[kind]}"

def build_software_rows(rules, entry_bytes, protected_bytes, rule_roots, unknown_bytes,
                        protected_entries=None, content_bytes=None, content_paths=None,
                        content_files=None):
    """把按规则聚合的字节数整理成表格行，按总占用降序。

    entry_bytes 结构：{规则 id: {规则路径字符串: 字节数}}，键是规则里声明的
    路径（可能带 * 通配符），因此同一软件的多处缓存会聚合到同一行。
    rule_roots 结构：{规则 id: [实际命中的具体缓存目录]}，供清理与重算使用。
    """
    rows = []
    for rule_id, rule in rules.rules.items():
        sizes = entry_bytes.get(rule_id) or {}
        if not sizes and not protected_bytes.get(rule_id, 0):
            continue
        by_root = {entry["path"]: entry for entry in rule["paths"]}
        detail = sorted(((size, by_root[root]) for root, size in sizes.items() if root in by_root),
                        key=lambda item: item[0], reverse=True)
        cache_detail = [(size, entry) for size, entry in detail if entry["type"] == "cache"]
        roots = sorted(set(rule_roots.get(rule_id) or []))
        blocked = int(protected_bytes.get(rule_id, 0)) + sum(
            size for size, entry in detail if entry["type"] != "cache"
        )
        cache_bytes = sum(size for size, _entry in cache_detail)
        total = sum(size for size, _entry in detail) + int(protected_bytes.get(rule_id, 0))
        if cache_detail and cache_bytes > 0:
            note = _clearable_note(cache_detail, blocked, rule.get("note", ""),
                                   _shrink(cache_detail[0][1].get("note") or ""))
            # 没有具体命中目录时不允许清理，避免弹窗里出现空目标。
            clearable = cache_bytes > 0 and bool(roots)
            kind = "cache"
        else:
            kind = "forbidden" if any(e["type"] == "forbidden" for e in rule["paths"]) else "protected"
            # 本次迭代：说明列写具体用途与保护原因（来自数据库/JSON 已有的说明字段），
            # 而不是把所有受保护条目统一写成“基本不可动”。
            note = _protected_note(rule, detail, kind)
            clearable = False
            roots = []
        # [新增：软件实体/足迹] 本次没有扫到的声明路径单独列出，让“这个软件还有
        # 哪些位置”在单根扫描时也看得见；它们不计入 bytes，也不参与清理。
        entity = (getattr(rules, "entities", {}) or {}).get(rule_id) or {}
        other_locations = []
        for entry in rule["paths"]:
            if entry["path"] in sizes:
                continue
            # 只提示磁盘上确实存在、本次却没扫到的位置；已删除的旧路径不打扰用户。
            try:
                if not os.path.isdir(entry["path"]):
                    continue
            except OSError:
                continue
            other_locations.append({"path": entry["path"], "type": entry["type"],
                                    "label": entry.get("label") or "其他位置（本次未扫描）"})
        paths_detail = [{"path": entry["path"],
                         "bytes": int(size) + int((protected_entries or {}).get(rule_id, {}).get(entry["path"], 0)),
                         "protected_bytes": int((protected_entries or {}).get(rule_id, {}).get(entry["path"], 0))
                                            + (int(size) if entry["type"] != "cache" else 0),
                         "type": entry["type"],
                         "label": entry["label"] or PATH_TYPE_LABELS.get(entry["type"], ""),
                         "scanned": True}
                        for size, entry in detail]
        for entry in other_locations:
            paths_detail.append({"path": entry["path"], "bytes": 0, "type": entry["type"],
                                 "label": "其他位置（本次未扫描）", "scanned": False})
        if other_locations:
            note = (note + f"；另有 {len(other_locations)} 处位置本次未计入"
                    "（跨位置补扫后可见）")
        rows.append({
            "key": rule_id, "name": software_display_name(rule),
            "description": software_description(rule, entity),
            "note": f"可清理 {format_size(cache_bytes if clearable else 0)} · 受保护 {format_size(total - (cache_bytes if clearable else 0))}；" + note,
            "bytes": int(total), "cache_bytes": int(cache_bytes) if clearable else 0,
            "clearable": clearable, "roots": roots,
            # 本次迭代：分路径占用明细。表格、汇总和报告共用同一份数据，
            # 报告不再自己重算，也不会因为表格只显示一部分而丢失明细。
            "paths": paths_detail,
            "kind": kind,
            "safety": SAFETY_LABELS[kind],
            "protected_bytes": int(protected_bytes.get(rule_id, 0)),
            # 同一规则里受保护内容与不可清理路径的合计（仅缓存行计入），
            # 用于凑出“可清理 + 受保护 + 未识别 = 已统计”的精确账目。
            "blocked_bytes": int(total - cache_bytes) if clearable else int(total),
            # [新增：软件实体/足迹] 安装记录、卸载命令与本次未扫描的位置。
            "entity": entity,
            "other_locations": other_locations,
            # 优先用可见的卸载程序（用户能看到进度、完成确认）；静默命令仅作兜底。
            "uninstall": entity.get("uninstall_string")
                         or entity.get("quiet_uninstall_string") or "",
        })
    for content_kind, total in (content_bytes or {}).items():
        total = int(total)
        if total <= 0 or content_kind not in CONTENT_TYPE_SPECS:
            continue
        name, description = CONTENT_TYPE_SPECS[content_kind]
        path_sizes = (content_paths or {}).get(content_kind) or {}
        paths_detail = [{"path": path, "bytes": int(size), "protected_bytes": int(size),
                         "type": "protected", "label": f"{name}内容", "scanned": True}
                        for path, size in sorted(path_sizes.items(), key=lambda item: -item[1])]
        file_count = int((content_files or {}).get(content_kind, 0))
        rows.append({
            "key": f"__content_{content_kind}__", "name": name,
            "description": description,
            "note": f"{file_count:,} 个文件 · 全部受保护；内容分类仅用于空间分析，不参与清理。",
            "bytes": total, "cache_bytes": 0, "clearable": False, "roots": [],
            "paths": paths_detail, "kind": "protected", "safety": SAFETY_LABELS["protected"],
            "protected_bytes": total, "blocked_bytes": total, "entity": {},
            "other_locations": [], "uninstall": "", "content_kind": content_kind,
        })
    if unknown_bytes > 0:
        rows.append({"key": "__unknown__", "name": UNKNOWN_SOFTWARE,
                     "description": "尚未匹配到可靠的软件身份；该部分保持只读并列入未识别汇总。",
                     "note": UNKNOWN_NOTE,
                     "bytes": int(unknown_bytes), "clearable": False, "roots": [],
                     "paths": [], "kind": "unknown", "safety": SAFETY_LABELS["unknown"],
                     "protected_bytes": 0, "blocked_bytes": 0})
    rows.sort(key=lambda row: (-row["bytes"], row["name"]))
    return rows

def build_aggregate_view(result):
    """把一次扫描结果整理成 UI、摘要和报告共用的**唯一**归集视图。

    表格、汇总数字和导出报告都读这一份数据，报告不再另跑一套归集逻辑，
    因此“表格里看到的”和“报告里写的”必然是同一批条目、同一个总数。
    rows 直接沿用 build_software_rows 的排序（按占用降序）与分路径明细。
    """
    rows = list(result.get("software") or [])
    known = [row for row in rows if row["key"] != "__unknown__"]
    unknown_row = next((row for row in rows if row["key"] == "__unknown__"), None)
    clearable = [row for row in known if row["clearable"]]
    cache_total = sum(int(row.get("cache_bytes", row["bytes"])) for row in clearable)
    blocked = sum(int(row["bytes"]) for row in known) - cache_total
    unknown_bytes = int(unknown_row["bytes"]) if unknown_row else 0
    known_bytes = sum(int(row["bytes"]) for row in known)
    return {
        "rows": rows,
        "known": known,
        "unknown_row": unknown_row,
        "known_count": len(known),
        "known_bytes": known_bytes,
        "clearable": clearable,
        "clearable_count": len(clearable),
        "clearable_bytes": cache_total,
        "protected_bytes": blocked,
        "blocked_bytes": blocked,
        "unknown_bytes": unknown_bytes,
        "total_bytes": int(result.get("total_bytes") or 0),
        # 账目校验：可清理 + 受保护 + 未识别 必须正好等于已统计总大小，
        # 少了说明漏算，多了说明同一文件被重复计入。
        "accounted_bytes": known_bytes + unknown_bytes,
        "unknown": result.get("unknown") or {},
        "root": result.get("root", ""),
        "finished_at": result.get("finished_at", ""),
        "elapsed": float(result.get("elapsed") or 0),
        "files": int(result.get("files") or 0),
        "dirs": int(result.get("dirs") or 0),
        "state": {"finished": "已完成", "cancelled": "已取消（部分结果）"}.get(
            result.get("type"), "扫描失败"),
    }

def build_unknown_summary(unknown_bytes, file_count, top_dirs, branch_dirs,
                          bytes_by_root, files_by_root, dir_names, ext_bytes,
                          rows, errors, total_bytes):
    """汇总未识别项：数量、占用、最大目录、高频目录名、扩展名和未匹配原因。

    纯函数：输入全部来自一次扫描的累加器，便于直接构造数据做断言。
    “未匹配原因”只写有实测数字的项，不编造分类。
    """
    known = [row for row in rows if row["key"] != "__unknown__"]
    protected_known = sum(row["bytes"] for row in known if row["kind"] != "cache")
    blocked_total = sum(int(row.get("blocked_bytes") or 0) for row in known if row["kind"] == "cache")
    conflicted = sum(int(row.get("protected_bytes") or 0) for row in known)
    largest = sorted(bytes_by_root.items(), key=lambda item: (-item[1], item[0]))[:20]
    reasons = [{"reason": "无匹配规则（目录不在任何软件规则内）",
                "detail": f"{format_size(unknown_bytes)} / {file_count:,} 个文件"}]
    reasons.append({"reason": "已识别但身份为受保护/禁止清理（不参与清理，非识别失败）",
                    "detail": f"{format_size(protected_known)}"})
    if blocked_total or conflicted:
        # 同一条软件规则内部不可清理的部分：命中 protect_patterns 的单独列出，
        # 其余是规则声明为只读/非缓存的路径内容；两者相加不超过该规则的占用。
        reasons.append({"reason": "规则内声明的非缓存/只读路径内容（已归入对应软件，不参与清理）",
                        "detail": f"{format_size(blocked_total - conflicted)}"})
    if conflicted:
        reasons.append({"reason": "规则冲突：命中缓存规则但同时命中 protect_patterns，已排除",
                        "detail": f"{format_size(conflicted)}"})
    denied = sum(count for key, count in errors.items() if "PermissionError" in key)
    reasons.append({"reason": "权限不足，目录无法读取", "detail": f"{denied:,} 次"})
    skipped = sum(count for key, count in errors.items()
                  if key in ("跳过符号链接", "跳过重解析点"))
    reasons.append({"reason": "跳过符号链接/联接/重解析点（不跟随，避免重复计数）",
                    "detail": f"{skipped:,} 项"})
    return {
        "bytes": int(unknown_bytes),
        "files": int(file_count),
        "top_dirs": int(top_dirs),
        "dirs": int(branch_dirs),
        "share": (unknown_bytes / total_bytes) if total_bytes else 0.0,
        "largest": [{"path": path, "bytes": int(size),
                     "files": int(files_by_root.get(path, 0))} for path, size in largest],
        "dir_names": [[name, int(count)] for name, count in dir_names.most_common(20)],
        "extensions": [[ext, int(size)] for ext, size in ext_bytes.most_common(15)],
        "reasons": reasons,
    }

def scandir_walk(root: str, cancel_event: threading.Event, queue_out: queue.Queue,
                 emit_every: int = UI_FILE_THROTTLE, rules=None, extra_roots=None):
    """扫描一个或多个根目录；第一个是主根，其余用于“同一软件其它位置”的补扫。"""
    return scandir_walk_multi([root] + list(extra_roots or []), cancel_event,
                              queue_out, emit_every, rules)


def scandir_walk_multi(roots, cancel_event: threading.Event, queue_out: queue.Queue,
                       emit_every: int = UI_FILE_THROTTLE, rules=None):
    """Iterative scandir traversal over one or more roots; never retains paths."""
    log = logging.getLogger(__name__)
    # 本次迭代：按规则聚合软件缓存占用。每个目录只在出栈时匹配一次规则，
    # 匹配结果沿目录树向下传递，因此嵌套规则不会把同一文件重复计数。
    if rules is None:
        rules = load_software_rules()
    normalized, seen_roots = [], set()
    for item in roots:
        try:
            path = ntpath.normpath(str(item))
        except Exception:
            continue
        if not path or path.lower() in seen_roots:
            continue
        seen_roots.add(path.lower())
        normalized.append(path)
    roots = normalized or [os.path.abspath(os.sep)]
    primary = roots[0]
    traversal_roots = _minimal_roots(roots)
    # 栈元素：路径、所属规则、未识别分组、层数、所属根、根的层数、根的匹配结果。
    # 多根扫描时每个分支都带自己的根，未识别分组与分类按各自根计算，
    # 因此补扫的 AppData 目录不会把 Program Files 的分组带偏。
    stack = []
    for scan_root in traversal_roots:
        match, depth = rules.index.match_ex(scan_root)
        stack.append((scan_root, match, None, depth, scan_root, depth, match))
    scanned_files = 0
    scanned_dirs = 0
    large_files = 0
    errors = Counter()
    categories = Counter()
    extension_sizes = Counter()
    top_files = []
    total_bytes = 0
    software_entry_bytes = {}
    software_protected = Counter()
    software_protected_entries = {}
    software_roots = {}
    unknown_bytes = 0
    content_bytes = Counter()
    content_files = Counter()
    content_paths = {}
    tracked_content_paths = 0
    directory_sizes = {}
    directory_truncated = False
    # 本次迭代：未识别目录统计。把未识别文件的占用归到"最上层那个没匹配到
    # 规则的目录"，这样统计出来的名字（如 C:\Users\x\Documents）才是能指导
    # 补充规则的线索，而不是一堆琐碎的子目录。只在最上层目录处建键，键数量
    # 与目录规模无关，不会随扫描深度无限增长。
    unknown_bytes_by_root = {}
    unknown_files_by_root = Counter()
    unknown_branch_dirs = 0                     # 位于未识别分支下的目录总数
    unknown_dir_names = Counter()               # 未识别目录末级名（高频特征）
    unknown_ext_bytes = Counter()               # 未识别文件的扩展名分布
    unknown_file_count = 0
    started = time.monotonic()
    current_path = primary
    root_error = ""
    primary_dirs = primary_files = 0
    failed_extra_roots = 0

    def note_unknown_file(group_path, size, name):
        """把一个未识别文件记到它的最上层未识别目录上。"""
        nonlocal unknown_file_count
        unknown_file_count += 1
        bucket = unknown_bytes_by_root.get(group_path)
        if bucket is None:
            if len(unknown_bytes_by_root) >= UNKNOWN_TRACK_LIMIT:
                # 极端目录结构下的兜底：只留占用最大的若干项，避免内存无上限增长。
                keep = sorted(unknown_bytes_by_root.items(), key=lambda item: -item[1])
                unknown_bytes_by_root.clear()
                for stale, _value in keep[:UNKNOWN_TRACK_KEEP]:
                    unknown_bytes_by_root[stale] = _value
                unknown_files_by_root.clear()
            unknown_bytes_by_root[group_path] = 0
        unknown_bytes_by_root[group_path] += size
        unknown_files_by_root[group_path] += 1
        unknown_ext_bytes[os.path.splitext(name)[1].lower() or "[无扩展名]"] += size

    def note_content_file(kind, group_path, size):
        """Count a classified non-software file with bounded path-detail memory."""
        nonlocal tracked_content_paths
        content_bytes[kind] += size
        content_files[kind] += 1
        bucket = content_paths.setdefault(kind, {})
        if group_path in bucket:
            bucket[group_path] += size
        elif tracked_content_paths < CONTENT_PATH_TRACK_LIMIT:
            bucket[group_path] = size
            tracked_content_paths += 1

    def note_roots(matched, depth, directory):
        """记录“正好落在规则声明的缓存根上”的具体目录，供清理与重算定位。"""
        if (matched is not None and matched["type"] == "cache"
                and depth == len(path_components(directory))):
            software_roots.setdefault(matched["rule_id"], set()).add(directory)

    def report(current=None):
        nonlocal scanned_files, scanned_dirs, total_bytes
        payload = {
            "type": "progress", "files": scanned_files, "dirs": scanned_dirs,
            "total_bytes": total_bytes, "current": current or current_path,
            "categories": dict(categories), "errors": dict(errors),
            "elapsed": time.monotonic() - started,
        }
        try:
            # The UI consumes snapshots; drop intermediate progress instead of
            # allowing unbounded queue growth. The terminal event below uses a
            # blocking put so it can never be dropped.
            queue_out.put_nowait(payload)
        except queue.Full:
            pass

    def note_root_failure(path, exc, branch_root):
        """Remember that a scan root itself could not be read.

        Whether that is fatal is decided after the walk, not here: the root is
        popped before it is read, but listing it can abort part-way and leave
        subdirectories already queued for traversal. Whatever those yield is
        real data, so a mid-walk snapshot of the counters must not condemn them.
        只有主根失败才算整次扫描失败；补扫根失败只计数，不影响主结果。
        """
        nonlocal root_error, failed_extra_roots
        if path != branch_root:
            return
        if branch_root == primary:
            if not root_error:
                root_error = f"{type(exc).__name__}: {exc}"
        else:
            failed_extra_roots += 1

    while stack and not cancel_event.is_set():
        (current_path, current_rule, current_unknown, current_depth,
         branch_root, branch_depth, branch_match) = stack.pop()
        if current_path == branch_root:
            note_roots(branch_match, branch_depth, current_path)
            try:
                root_stat = os.lstat(enable_windows_long_paths(current_path))
            except OSError:
                root_stat = None  # scandir below reports the concrete access error
            if root_stat is not None and (stat.S_ISLNK(root_stat.st_mode) or
                    getattr(root_stat, "st_file_attributes", 0) & 0x400):
                errors["跳过重解析点"] += 1
                note_root_failure(current_path, OSError("扫描根是符号链接或重解析点"), branch_root)
                continue
        try:
            # Extended path prefixes help on Windows where long-path support is enabled.
            scan_path = enable_windows_long_paths(current_path)
            with os.scandir(scan_path) as iterator:
                scanned_dirs += 1
                if len(directory_sizes) < 50000:
                    directory_sizes.setdefault(current_path, 0)
                elif current_path not in directory_sizes:
                    directory_truncated = True
                if _within_roots(current_path, [primary]):
                    primary_dirs += 1
                try:
                    for entry in iterator:
                        if cancel_event.is_set():
                            break
                        try:
                            # Keep display/classification paths normalized; only the scandir
                            # argument receives the Windows extended-length prefix.
                            entry_path = os.path.join(current_path, entry.name)
                            # Do not follow symlinks or Windows reparse points.
                            if entry.is_symlink():
                                errors["跳过符号链接"] += 1
                                continue
                            try:
                                is_dir = entry.is_dir(follow_symlinks=False)
                            except OSError as exc:
                                errors[type(exc).__name__] += 1
                                continue
                            if is_dir:
                                # Reparse-point directories are excluded to avoid cycles.
                                try:
                                    attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
                                    if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                                        errors["跳过重解析点"] += 1
                                        continue
                                except OSError as exc:
                                    errors[type(exc).__name__] += 1
                                    continue
                                pushed_match, pushed_depth = rules.index.match_ex(entry_path)
                                if pushed_match is not None:
                                    note_roots(pushed_match, pushed_depth, entry_path)
                                    # 已识别分支：其下内容计入该软件，不再算未知。
                                    child_unknown = None
                                else:
                                    unknown_branch_dirs += 1
                                    # 分组从扫描根的直接子目录开始，并最多再下探
                                    # UNKNOWN_GROUP_DEPTH 层：只取最上面一层会把
                                    # AppData 这种巨型目录整块吞掉，统计出来还是
                                    # 不知道该给哪个目录补规则。
                                    if (current_unknown is None
                                            or current_depth + 1 <= branch_depth + UNKNOWN_GROUP_DEPTH):
                                        child_unknown = entry_path
                                        if current_unknown != entry_path:
                                            unknown_dir_names[entry.name.lower()] += 1
                                    else:
                                        child_unknown = current_unknown
                                stack.append((entry_path, pushed_match or current_rule,
                                              child_unknown, current_depth + 1, branch_root,
                                              branch_depth, branch_match))
                                continue

                            try:
                                st = entry.stat(follow_symlinks=False)
                                size = int(st.st_size)
                            except OSError as exc:
                                errors[type(exc).__name__] += 1
                                continue
                            scanned_files += 1
                            if _within_roots(entry_path, [primary]):
                                primary_files += 1
                            total_bytes += size
                            if current_path in directory_sizes:
                                directory_sizes[current_path] += size
                            category = category_for(entry_path, branch_root, is_dir=False)
                            categories[category] += size
                            # 本次迭代：把文件计入所属软件规则的缓存根目录。
                            # 命中的是“规则路径”而不是当前目录，所以同一规则下的
                            # 子目录内容会合并到同一个缓存根上，不会重复计数。
                            if current_rule is None:
                                group_path = current_unknown or os.path.dirname(entry_path)
                                content_kind = content_type_for(entry_path, category)
                                if content_kind:
                                    note_content_file(content_kind, group_path, size)
                                else:
                                    unknown_bytes += size
                                    note_unknown_file(group_path, size, entry.name)
                            else:
                                rule_id = current_rule["rule_id"]
                                if current_rule["type"] == "cache" and rules.is_protected(entry_path):
                                    # 保护模式优先：即使位于缓存目录内部也排除，不计入可清理量。
                                    software_protected[rule_id] += size
                                    entry_root = current_rule["root"]
                                    software_entry_bytes.setdefault(rule_id, {}).setdefault(entry_root, 0)
                                    bucket = software_protected_entries.setdefault(rule_id, {})
                                    bucket[entry_root] = bucket.get(entry_root, 0) + size
                                else:
                                    entry_root = current_rule["root"]
                                    bucket = software_entry_bytes.setdefault(rule_id, {})
                                    bucket[entry_root] = bucket.get(entry_root, 0) + size
                            ext = os.path.splitext(entry.name)[1].lower() or "[无扩展名]"
                            extension_sizes[ext] += size
                            if size >= LARGE_FILE_BYTES:
                                # Count every large file, but retain only the largest
                                # REPORT_TOP_N in a bounded min-heap; the reported count
                                # must not be capped by the retained sample.
                                large_files += 1
                                item = (size, entry_path, category)
                                if len(top_files) < REPORT_TOP_N:
                                    heapq.heappush(top_files, item)
                                elif item[0] > top_files[0][0]:
                                    heapq.heapreplace(top_files, item)

                            if scanned_files % emit_every == 0:
                                report(current=entry_path)
                        except (PermissionError, FileNotFoundError, NotADirectoryError, OSError) as exc:
                            errors[type(exc).__name__] += 1
                            continue
                except (PermissionError, FileNotFoundError, OSError) as exc:
                    errors[type(exc).__name__] += 1
                    # The directory opened but listing it failed.
                    note_root_failure(current_path, exc, branch_root)
        except (PermissionError, FileNotFoundError, NotADirectoryError, OSError) as exc:
            errors[type(exc).__name__] += 1
            # The root is popped first, so reaching this handler with nothing
            # scanned yet means the root itself could not be opened.
            note_root_failure(current_path, exc, branch_root)
        except Exception as exc:
            errors[f"未预期异常:{type(exc).__name__}"] += 1
            note_root_failure(current_path, exc, branch_root)

        if scanned_dirs % 8 == 0:
            report(current=current_path)

    for directory in sorted(directory_sizes, key=lambda p: len(path_components(p)), reverse=True):
        parent = ntpath.dirname(directory)
        if parent in directory_sizes:
            directory_sizes[parent] += directory_sizes[directory]
    top_sorted = sorted(top_files, reverse=True)
    # Decide now, with the whole walk behind us. A root failure only means the
    # run read nothing if the walk also came back empty; a root whose listing
    # aborted part-way still had its subdirectories walked, and throwing those
    # results away would misreport the drive far worse than the unread root does.
    # The failure itself stays in `errors`, so the report still discloses it.
    if root_error and (primary_files or primary_dirs > 1):
        root_error = ""
    if root_error:
        # A root that was never read is a failure even when a stop was also
        # requested: there are no partial results to offer, and reporting
        # "cancelled" would hide an unreadable drive behind the user's own stop
        # request and send them looking for the wrong fault.
        result_type = "failed"
    elif cancel_event.is_set():
        result_type = "cancelled"
    else:
        result_type = "finished"
    software_rows = build_software_rows(rules, software_entry_bytes, software_protected,
                                        software_roots, unknown_bytes, software_protected_entries,
                                        content_bytes, content_paths, content_files)
    unknown_summary = build_unknown_summary(
        unknown_bytes, unknown_file_count, len(unknown_bytes_by_root), unknown_branch_dirs,
        unknown_bytes_by_root, unknown_files_by_root, unknown_dir_names,
        unknown_ext_bytes, software_rows, errors, total_bytes)
    result = {
        "type": result_type,
        "root": primary, "roots": list(roots), "traversal_roots": traversal_roots,
        "files": scanned_files, "dirs": scanned_dirs,
        "total_bytes": total_bytes, "categories": dict(categories),
        "extensions": dict(extension_sizes), "errors": dict(errors),
        "directory_sizes": directory_sizes, "directory_truncated": directory_truncated,
        "top_files": top_sorted, "large_files": large_files,
        # 本次迭代：软件聚合结果（大小｜软件/目录｜说明），按总占用降序。
        "software": software_rows,
        "content": {kind: {"bytes": int(size), "files": int(content_files[kind]),
                            "paths": dict(content_paths.get(kind) or {})}
                    for kind, size in content_bytes.items()},
        # 本次迭代：未知项统计，用于定位识别盲区与生成报告。
        "unknown": unknown_summary,
        # 本次迭代：条目级明细，供清理后“按原规则重扫并重算”精确合并（对外部接口无影响）。
        "software_entries": {rule_id: dict(bucket) for rule_id, bucket in software_entry_bytes.items()},
        "software_protected": dict(software_protected),
        "software_roots": {rule_id: sorted(paths) for rule_id, paths in software_roots.items()},
        "rules_source": rules.source,
        "extra_roots": list(roots[1:]),
        "failed_extra_roots": failed_extra_roots,
        "error": root_error,
        "elapsed": time.monotonic() - started,
        "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    queue_out.put(result)
    if unknown_bytes > 0:
        log.info("未识别项统计：%s（占已统计 %.1f%%），分组目录 %d 处、含其下子目录 %d 个；"
                 "占用最大：%s", format_size(unknown_bytes), unknown_summary["share"] * 100,
                 unknown_summary["top_dirs"], unknown_branch_dirs,
                 unknown_summary["largest"][0]["path"] if unknown_summary["largest"] else "无")

# ---------------------------------------------------------------------------
# 本次迭代：一键清理（回收站优先，永久删除需二次确认）
# 只用 Windows 自带 Shell API 与标准库，不引入第三方依赖、不联网。
# ---------------------------------------------------------------------------
FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400
# 拒绝盘符根、一级目录等宽泛目标：缓存根至少要有三层路径分量。
MIN_CLEANUP_DEPTH = 3
# 弹窗清单逐条列出的路径上限（超出部分明确计数告知，不静默截断）。
MAX_DIALOG_LINES = 20000

class _SHFILEOPSTRUCTW(ctypes.Structure):
    """Shell 文件操作结构体，用于调用 SHFileOperationW 移入回收站。"""
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", ctypes.c_bool),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]

def send_to_recycle_bin(path: str):
    """把单个文件移入回收站，返回 (成功, 原因)。

    任何失败都如实上报，绝不悄悄退化成永久删除。
    """
    if os.name != "nt":
        return False, "当前系统不支持回收站 API"
    operation = _SHFILEOPSTRUCTW()
    operation.wFunc = FO_DELETE
    # pFrom 需要双 NUL 结尾；字符串自带的 \0 加 ctypes 终止符即满足。
    operation.pFrom = os.path.abspath(path) + "\0"
    operation.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    try:
        code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if code != 0:
        return False, f"SHFileOperation 错误码 {code}"
    if operation.fAnyOperationsAborted:
        return False, "操作被系统中止"
    return True, ""

def split_uninstall_command(command: str):
    """把注册表里的卸载命令行拆成参数列表（不经过 shell，避免命令注入）。"""
    text = str(command or "").strip()
    if not text:
        return []
    try:
        parts = shlex.split(text, posix=False)
    except ValueError:
        parts = text.split()
    cleaned = []
    for part in parts:
        if len(part) >= 2 and part[0] == part[-1] == '"':
            part = part[1:-1]
        if part:
            cleaned.append(part)
    return cleaned


def _within_roots(path: str, roots) -> bool:
    """路径是否位于任一扫描根之内；roots 可以是字符串或列表。

    多根扫描（主根 + 跨位置补扫根）时，清理范围按“所有实际扫过/声明的根”判断，
    不在其中的仍然拒绝，避免把范围外的东西悄悄删掉。
    """
    if not roots:
        return True
    if isinstance(roots, str):
        roots = [roots]
    lowered = ntpath.normpath(path).lower()
    for root in roots:
        try:
            scope = ntpath.normpath(str(root)).lower().rstrip("\\")
        except Exception:
            continue
        if not scope:
            continue
        if lowered == scope or lowered.startswith(scope + "\\"):
            return True
    return False

def cleanup_path_allowed(path, root, rules):
    """Recheck policy and every path component; never follow reparse points."""
    if not _within_roots(path, [root]):
        return False
    current = ntpath.normpath(path)
    while current:
        if rules.is_protected(current):
            return False
        # A child protection rule overrides its cache ancestor. Protected ancestors
        # above the declared cache root may legitimately contain an explicit cache.
        if _within_roots(current, [root]):
            match = rules.match_dir(current)
            if not match or match["type"] != "cache":
                return False
        try:
            info = os.lstat(enable_windows_long_paths(current))
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                return False
        except OSError:
            return False
        parent = ntpath.dirname(current)
        if parent == current:
            break
        current = parent
    return True


def is_safe_cleanup_root(root: str, rules, scan_root: str):
    """删除前对目标做路径归属与保护规则复核，返回 (是否安全, 原因)。"""
    normalized = ntpath.normpath(root)
    if not ntpath.isabs(normalized):
        return False, "不是绝对路径"
    if len(path_components(normalized)) < MIN_CLEANUP_DEPTH:
        return False, "目标过于宽泛（盘符根或一级目录）"
    matched = rules.declared_cache_root(normalized)
    if matched is None:
        return False, "不是规则声明的可清理缓存根目录"
    if rules.is_protected(normalized):
        return False, "命中保护模式"
    if not cleanup_path_allowed(normalized, normalized, rules):
        return False, "目录不存在、不可访问、受保护或包含重解析点"
    if scan_root and not _within_roots(normalized, scan_root):
        return False, "位于本次扫描范围之外"
    return True, ""

def _is_reparse_point(entry) -> bool:
    """目录联接/符号链接/其他重解析点：一律不跟随、不清理，避免越界。"""
    if entry.is_symlink():
        return True
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return True                     # 取不到属性时按可保留处理，宁可少清理
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))

def _collect_tree(directory: str, rules):
    """列出目录下将被清理的内容；保护路径整棵保留，不跟随符号链接/联接/重解析点。"""
    files, dirs, blocked, errors = [], [], [], []
    total = 0
    stack = [directory]
    while stack:
        current = stack.pop()
        if not cleanup_path_allowed(current, directory, rules):
            blocked.append(current)
            continue
        try:
            with os.scandir(enable_windows_long_paths(current)) as iterator:
                entries = list(iterator)
        except OSError as exc:
            errors.append((current, f"{type(exc).__name__}: {exc}"))
            continue
        for entry in entries:
            path = os.path.join(current, entry.name)
            # 保护模式优先：命中即整棵保留，连同其内容。
            if not cleanup_path_allowed(path, directory, rules):
                blocked.append(path)
                continue
            try:
                if _is_reparse_point(entry):
                    blocked.append(path)  # 本次迭代：不跟随重解析点，避免越界清理
                elif entry.is_dir(follow_symlinks=False):
                    dirs.append(path)
                    stack.append(path)
                else:
                    files.append(path)
                    try:
                        total += int(entry.stat(follow_symlinks=False).st_size)
                    except OSError:
                        pass
            except OSError as exc:
                errors.append((path, f"{type(exc).__name__}: {exc}"))
    return files, dirs, blocked, errors, total

def _minimal_roots(roots):
    """去掉被别的根目录包含的嵌套根，避免同一批文件被重复计数或重复删除。

    外层目录的遍历本身就已覆盖内层（更深层规则条目优先），所以只保留最外层即可。
    """
    unique = sorted({ntpath.normpath(path) for path in roots},
                    key=lambda item: (item.count("\\"), len(item)))
    kept = []
    for path in unique:
        lowered = path.lower().rstrip("\\")
        if any(lowered == outer.lower().rstrip("\\")
               or lowered.startswith(outer.lower().rstrip("\\") + "\\") for outer in kept):
            continue
        kept.append(path)
    return kept

def _declared_entries(rule, types=("cache",)):
    """该规则里指定类型的路径条目。``type == cache`` 表示已通过安全闸门。"""
    return [entry for entry in (rule or {}).get("paths", [])
            if entry.get("type") in types]


def _declared_cache_entries(rule):
    """该规则里显式声明为可清理缓存的路径条目（type == cache 即已通过安全闸门）。"""
    return _declared_entries(rule, ("cache",))


def expand_declared_targets(rules, rule_id, types=("cache",), limit=MAX_DECLARED_TARGETS):
    """把某条规则声明的（指定类型的）路径，在文件系统上查找成真实存在的目录。

    只做“查找并校验”，不做推断：带 ``*`` 的模板按真实目录逐层展开；不存在、
    不是目录、是符号链接/联接等重解析点的候选一律丢弃。返回
    ``(存在的目录, 被丢弃的候选数)``，丢弃原因写日志，绝不静默加入删除清单。
    """
    rule = rules.rules.get(rule_id)
    if rule is None:
        return [], 0
    found, dropped = [], 0
    for entry in _declared_entries(rule, types):
        parts = [part for part in entry["path"].replace("/", "\\").split("\\") if part]
        if any(part == "**" for part in parts):
            dropped += 1                 # 多层通配无法确定边界，不参与清理
            continue
        heads = [parts[0] + "\\"] if parts[0].endswith(":") else [parts[0]]
        for part in parts[1:]:
            next_heads = []
            for base in heads:
                if "*" in part:
                    try:
                        with os.scandir(enable_windows_long_paths(base)) as iterator:
                            for child in iterator:
                                try:
                                    if not child.is_dir(follow_symlinks=False):
                                        continue
                                    if _is_reparse_point(child):
                                        continue
                                except OSError:
                                    continue
                                if fnmatch.fnmatchcase(child.name.lower(), part.lower()):
                                    next_heads.append(os.path.join(base, child.name))
                                    if len(next_heads) >= limit:
                                        break
                    except OSError:
                        continue
                else:
                    candidate = os.path.join(base, part)
                    if os.path.isdir(candidate):
                        next_heads.append(candidate)
            heads = next_heads
            if not heads:
                break
        for concrete in heads:
            # 三重确认：存在、是普通目录、不是重解析点；其余一律丢弃并计数。
            if not os.path.isdir(concrete) or os.path.islink(concrete):
                dropped += 1
                continue
            found.append(concrete)
    return found, dropped


def expand_cleanup_targets(roots, rules, rule_id=None, logger=None):
    """本次要处理的全部缓存目标：扫描命中的缓存根 + 规则声明且当前确实存在的缓存目录。

    后一半是“同一软件分散在多个目录”的兜底：规则里声明过、磁盘上也存在、
    但没有出现在本次扫描结果里的缓存路径，同样纳入清理。只查规则里 ``type``
    已是 cache 的条目（即已通过安全闸门），不做任何路径推断；不存在、不是
    目录或是重解析点的候选一律丢弃并计数。
    """
    log = logger or logging.getLogger(__name__)
    targets = list(roots or [])
    if not rule_id:
        return targets
    declared, dropped = expand_declared_targets(rules, rule_id, ("cache",))
    known = {ntpath.normpath(item).lower() for item in targets}
    added = [item for item in declared if ntpath.normpath(item).lower() not in known]
    if added:
        targets.extend(added)
        log.info("清理目标补充：软件规则 %s 声明的缓存目录另有 %d 处存在，已纳入本次清理",
                 rule_id, len(added))
    if dropped:
        log.info("清理目标忽略：软件规则 %s 有 %d 处声明在磁盘上不存在或不是可清理目录，未加入删除",
                 rule_id, dropped)
    return targets


def collect_cleanup_plan(roots, rules, scan_root, logger=None, rule_id=None):
    """生成清理计划：弹窗清单与真正执行的删除目标来自同一份计划。

    roots 是本次扫描实际命中的缓存根；再叠加该软件规则里声明、且当前确实存在
    并通过同一套安全复核的缓存目录（修同一软件多处缓存时的漏清问题）。规则里
    声明但磁盘上不存在、或不符合缓存规则的目录只计数、不加入删除。
    """
    log = logger or logging.getLogger(__name__)
    targets = expand_cleanup_targets(roots, rules, rule_id, log)
    plans, skipped = [], []
    for root in _minimal_roots(targets):
        allowed, reason = is_safe_cleanup_root(root, rules, scan_root)
        if not allowed:
            skipped.append((root, reason))
            log.warning("跳过清理目标 %s：%s", root, reason)
            continue
        files, dirs, blocked, errors, total = _collect_tree(root, rules)
        plans.append({"root": root, "files": files, "dirs": dirs, "blocked": blocked,
                      "errors": errors, "bytes": total})
    return plans, skipped

def clean_cache_root(plan, use_recycle_bin, rules, scan_root, logger=None):
    """清空一个缓存根目录的内容，缓存根目录本身始终保留。

    单项失败只记录并继续，不让整个流程中断。
    """
    log = logger or logging.getLogger(__name__)
    result = {"removed": 0, "bytes": 0, "skipped": [], "failed": []}
    allowed, reason = is_safe_cleanup_root(plan["root"], rules, scan_root)
    if not allowed:
        result["failed"].append(f"{plan['root']}：复核未通过（{reason}）")
        return result
    mode = "回收站" if use_recycle_bin else "永久删除"
    for path in plan["files"]:
        if not cleanup_path_allowed(path, plan["root"], rules):
            result["skipped"].append(f"路径复核未通过（保护、缺失或重解析点），已跳过：{path}")
            continue
        try:
            size = int(os.path.getsize(path))
        except OSError:
            size = 0
        if use_recycle_bin:
            try:
                done, why = send_to_recycle_bin(path)
            except Exception as exc:
                # 单项异常（含 Shell API 意外失败）只记录并继续，不中断整轮清理。
                done, why = False, f"{type(exc).__name__}: {exc}"
        else:
            try:
                os.remove(enable_windows_long_paths(path))
                done, why = True, ""
            except OSError as exc:
                done, why = False, f"{type(exc).__name__}: {exc}"
        if done:
            result["removed"] += 1
            result["bytes"] += size
            log.info("清理成功｜软件=%s｜方式=%s｜文件=%s", plan.get("software", ""), mode, path)
        else:
            result["failed"].append(f"{path}：{why}")
            log.warning("清理失败｜软件=%s｜文件=%s｜原因=%s", plan.get("software", ""), path, why)
    for path in plan["blocked"]:
        result["skipped"].append(f"受保护跳过：{path}")
    # 计划阶段读不到的子目录：如实记为跳过并写日志，不影响其余目标。
    for path, reason in plan.get("errors") or []:
        result["skipped"].append(f"目录读取失败，已跳过：{path}（{reason}）")
        log.warning("清理跳过｜软件=%s｜目录=%s｜原因=%s", plan.get("software", ""), path, reason)
    # 子目录只有在清空后确实为空时才删除（os.rmdir 对非空目录必然失败）。
    for path in sorted(plan["dirs"], key=len, reverse=True):
        if not cleanup_path_allowed(path, plan["root"], rules):
            result["skipped"].append(f"受保护跳过：{path}")
            continue
        try:
            os.rmdir(enable_windows_long_paths(path))
        except OSError as exc:
            result["skipped"].append(f"目录保留（非空或不可删）：{path}（{type(exc).__name__}）")
    return result

def _cleanup_manifest(plans, skipped):
    """生成弹窗里的待清理清单（纯文本，可滚动，条目与真正的删除目标一致）。

    用单个只读文本框而不是成百上千个控件：缓存目录动辄上万个文件，控件式列表
    会卡死界面，而文本框可以完整列出全部绝对路径。
    """
    lines = []
    total_files = sum(len(plan["files"]) for plan in plans)
    total_bytes = sum(plan["bytes"] for plan in plans)
    lines.append(f"本次共清理 {len(plans)} 个缓存目录、{total_files:,} 个文件，"
                 f"合计 {format_size(total_bytes)}。")
    lines.append("（只清空目录内容，缓存根目录本身保留；以下为即将删除的完整路径）")
    lines.append("")
    shown = 0
    truncated = False
    for plan in plans:
        extra = f"，受保护跳过 {len(plan['blocked'])} 项" if plan["blocked"] else ""
        lines.append(f"[缓存根] {plan['root']}")
        lines.append(f"          待清理 {len(plan['files']):,} 个文件，约 {format_size(plan['bytes'])}{extra}")
        # 超出上限时只说明一次剩余数量，避免每个缓存根都重复提示。
        if not truncated:
            for path in plan["files"]:
                if shown >= MAX_DIALOG_LINES:
                    lines.append(f"          …（清单过长，剩余 {total_files - shown:,} 个文件未逐条列出，"
                                 "但同样会按此规则清理）")
                    truncated = True
                    break
                lines.append(f"          - {path}")
                shown += 1
        # 受保护跳过的内容也列出来，让用户看清楚哪些不会被删。
        for path in plan["blocked"]:
            lines.append(f"          [保留] {path}")
        for path, reason in plan["errors"]:
            lines.append(f"          [读取失败，跳过] {path}（{reason}）")
        lines.append("")
    for path, reason in skipped:
        lines.append(f"[跳过] {path}（{reason}）")
    return "\n".join(lines)

def rescan_snapshot(primary, roots, rules):
    """Reconcile all original roots with a fresh token and complete counters."""
    events = queue.Queue()
    ordered = [primary] + [path for path in roots if path != primary]
    scandir_walk_multi(ordered, threading.Event(), events, rules=rules)
    result = None
    while not events.empty():
        event = events.get_nowait()
        if event["type"] != "progress":
            result = event
    if result is None:
        raise RuntimeError("复核扫描没有返回结果")
    return result


def scan_paths_once(paths, rules, cancel_event=None):
    """只重扫指定路径，用于清理后按原规则重算占用（复用同一个遍历实现）。

    返回 (条目级字节数, 受保护字节数, 实际命中的缓存目录)；条目键是规则里声明的
    路径而不是具体目录，因此多个 profile 命中同一规则时会正确相加，而不是互相覆盖。
    """
    event = cancel_event or threading.Event()
    merged, protected, roots = {}, {}, {}
    for path in _minimal_roots(paths):
        if not os.path.isdir(path):
            continue
        out = queue.Queue()
        # 重算只关心终态，把进度事件抑制掉。
        scandir_walk(path, event, out, emit_every=1 << 30, rules=rules)
        result = None
        while True:
            try:
                item = out.get_nowait()
            except queue.Empty:
                break
            if item.get("type") in ("finished", "cancelled", "failed"):
                result = item
        if not result or result.get("type") != "finished":
            continue
        for rule_id, bucket in (result.get("software_entries") or {}).items():
            target = merged.setdefault(rule_id, {})
            for entry_root, size in bucket.items():
                target[entry_root] = target.get(entry_root, 0) + size
        for rule_id, size in (result.get("software_protected") or {}).items():
            protected[rule_id] = protected.get(rule_id, 0) + size
        for rule_id, found in (result.get("software_roots") or {}).items():
            roots.setdefault(rule_id, set()).update(found)
    return merged, protected, roots

def _create_beside(target_path: Path):
    """Create an exclusively-owned temp file next to the target.

    Returns (fd, path), or (None, None) when this folder will not accept a new
    file at all. tempfile.mkstemp is the obvious tool here and is deliberately
    not used: on Windows it reads a permission error as a name collision and
    retries until TMP_MAX, which is 2**31 - 1 attempts. A folder that denies
    creating files - exactly the case the caller falls back for - would spin for
    days and freeze the UI instead of ever reaching that fallback. A random name
    does not collide, so one bounded attempt is all this needs.
    """
    for _ in range(TEMP_NAME_ATTEMPTS):
        candidate = target_path.parent / f"{target_path.name}.{os.urandom(8).hex()}.tmp"
        try:
            fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue            # only reachable if the random name collided
        except OSError:
            return None, None   # this folder refuses new files
        return fd, candidate
    return None, None

def _write_in_place(target_path: Path, payload: bytes):
    """Replace the report's bytes without the rename, never truncating first.

    Reached when the atomic rename is refused because another program holds the
    old report open. Opening with mode "w" would cut that report to zero bytes
    before a single new byte landed, so a write that then failed - a byte-range
    lock held by the very program that blocked the rename, for instance - would
    leave the user with no report at all. Overwriting the old bytes and trimming
    the file afterwards leaves the previous content intact whenever the write
    does not get through.
    """
    fd = os.open(target_path, os.O_WRONLY | os.O_CREAT, 0o666)
    with os.fdopen(fd, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.ftruncate(handle.fileno(), len(payload))

def _software_report_rows(view):
    """软件归集主记录 + 分路径明细行。每个软件只出一条主记录，明细单独成行。"""
    out = []
    for row in view["rows"]:
        out.append(
            "<tr class=\"sw-main\" data-key=\"{}\"><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                html.escape(str(row["key"])), html.escape(format_size(int(row["bytes"]))),
                html.escape(str(row["name"])),
                html.escape(str(row.get("description") or row["note"])))
        )
        details = []
        for entry in row.get("paths") or []:
            details.append(
                "<li>{} · {} · <code>{}</code></li>".format(
                    html.escape(format_size(int(entry["bytes"]))),
                    html.escape(str(entry.get("label") or entry.get("type") or "")),
                    html.escape(str(entry["path"]))))
        blocked = int(row.get("blocked_bytes") or 0)
        if blocked > 0:
            details.append(f"<li>{html.escape(format_size(blocked))} · 受保护/不可清理内容"
                           "（已包含在总占用内，不可清理）</li>")
        if row.get("roots"):
            shown = "、".join(f"<code>{html.escape(str(path))}</code>"
                              for path in row["roots"][:20])
            more = f"，另有 {len(row['roots']) - 20:,} 处未逐条列出" if len(row["roots"]) > 20 else ""
            details.append(f"<li>本次实际命中的缓存根目录（{len(row['roots']):,} 处）：{shown}{more}</li>")
        if not details:
            details.append("<li>无分路径明细（该项为未识别目录汇总）</li>")
        out.append("<tr class=\"sw-paths\"><td colspan=\"3\"><ul>"
                   + "".join(details) + "</ul></td></tr>")
    return "".join(out)

def _unknown_report_sections(view):
    """未识别项统计：数量、容量、占用最大的目录、高频目录名、扩展名与原因。"""
    summary = view["unknown"]
    if not summary or not summary.get("bytes"):
        return ("<section><h2>未识别项统计</h2><p class=\"muted\">本次扫描没有未识别内容。"
                "</p></section>", "")
    largest = "".join(
        "<tr><td>{}</td><td>{:,}</td><td>{}</td></tr>".format(
            html.escape(format_size(int(item["bytes"]))), int(item["files"]),
            html.escape(str(item["path"])))
        for item in summary.get("largest", []))
    names = "、".join(f"{html.escape(str(name))}（{int(count):,}）"
                     for name, count in summary.get("dir_names", []))
    exts = "、".join(f"{html.escape(str(ext))} {html.escape(format_size(int(size)))}"
                    for ext, size in summary.get("extensions", []))
    reasons = "".join(
        "<tr><td>{}</td><td>{}</td></tr>".format(html.escape(str(item["reason"])),
                                                html.escape(str(item["detail"])))
        for item in summary.get("reasons", []))
    block = f"""<section><h2>未识别项统计</h2>
<p class="muted">未识别占用 {html.escape(format_size(int(summary["bytes"])))}，
占已统计 {float(summary.get("share", 0)) * 100:.1f}%，共 {int(summary.get("files", 0)):,} 个文件；
未识别分组目录 {int(summary.get("top_dirs", 0)):,} 处，其下子目录共 {int(summary.get("dirs", 0)):,} 个。
未识别内容默认受保护、不参与清理。</p>
<h3>未匹配原因</h3><table><thead><tr><th>原因</th><th>实测数据</th></tr></thead><tbody>{reasons}</tbody></table>
<h3>占用最大的未识别目录（前 {len(summary.get("largest", []))}）</h3>
<table><thead><tr><th>占用</th><th>文件数</th><th>目录</th></tr></thead><tbody>{largest}</tbody></table>
<h3>高频未识别目录名</h3><p class="muted">{names or "无"}</p>
<h3>未识别文件扩展名（按占用，前 {len(summary.get("extensions", []))}）</h3><p class="muted">{exts or "无"}</p>
</section>"""
    return block, "".join(
        "<tr><td>{}</td><td>{:,}</td><td>{}</td></tr>".format(
            html.escape(format_size(int(item["bytes"]))), int(item["files"]),
            html.escape(str(item["path"])))
        for item in summary.get("largest", [])[:10])

def write_html_report(result: dict, target: str):
    categories = result.get("categories", {})
    total = sum(categories.values())
    top_files = result.get("top_files", [])
    errors = result.get("errors", {})
    extensions = result.get("extensions", {})
    # How many large files were actually seen, versus how many were retained.
    large_count = int(result.get("large_files", len(top_files)))
    root = html.escape(str(result.get("root", "")))
    # 唯一的归集数据源：与 UI 表格、扫描摘要完全同源，报告不重新扫描、不另算一套。
    view = build_aggregate_view(result)
    state = view["state"]
    unknown_section, _unknown_top = _unknown_report_sections(view)
    rows = []
    for cat in CATEGORIES:
        size = int(categories.get(cat, 0))
        pct = (size / total * 100) if total else 0
        rows.append(
            f"<tr><td>{html.escape(cat)}</td><td>{format_size(size)}</td>"
            f"<td>{pct:.2f}%</td><td><div class='bar'><span style='width:{pct:.2f}%'></span></div></td></tr>"
        )
    file_rows = []
    for size, path, category in top_files:
        file_rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                html.escape(format_size(int(size))), html.escape(str(category)),
                html.escape(str(path))
            )
        )
    ext_rows = []
    for ext, size in sorted(extensions.items(), key=lambda x: x[1], reverse=True)[:30]:
        ext_rows.append(f"<tr><td>{html.escape(str(ext))}</td><td>{format_size(int(size))}</td></tr>")
    error_rows = [f"<tr><td>{html.escape(str(k))}</td><td>{int(v):,}</td></tr>" for k, v in sorted(errors.items(), key=lambda x: -x[1])]
    # 账目校验：可清理 + 受保护 + 未识别 应正好等于已统计总大小。
    accounted_note = ("账目校验：可清理 {} + 已识别受保护 {} + 未识别 {} = {}，"
                      "与已统计逻辑大小{}。").format(
        html.escape(format_size(view["clearable_bytes"])),
        html.escape(format_size(view["blocked_bytes"])),
        html.escape(format_size(view["unknown_bytes"])),
        html.escape(format_size(view["accounted_bytes"])),
        "一致（汇总口径一致，不代表无硬链接重复）"
        if view["accounted_bytes"] == view["total_bytes"] else
        f"不一致，差额 {html.escape(format_size(view['accounted_bytes'] - view['total_bytes']))}")
    scope_section = "<section><h2>实际扫描范围</h2><ul>" + "".join(
        "<li><code>" + html.escape(str(path)) + "</code></li>"
        for path in result.get("traversal_roots", result.get("roots", [result.get("root", "")]))
    ) + "</ul><p>补扫失败：" + str(int(result.get("failed_extra_roots", 0))) + " 处</p></section>"
    software_section = f"""<section><h2>软件与内容归集（共 {view["known_count"]:,} 条，按占用降序）</h2>
<p class="muted">同一软件的多个分散目录会归并为一条主记录；未归属软件的图片、视频、文档等按内容类型归集（共 {len(view["rows"]):,} 行，
含未识别汇总 {1 if view["unknown_row"] else 0} 行）；每条主记录下方列出它的分路径占用明细。清理权限独立判断：
未知或置信度不足的目录默认受保护，不可清理。此表与界面表格、上方汇总使用同一份归集数据，
不受界面可视行数或滚动位置影响。</p>
<table><thead><tr><th>总占用</th><th>软件 / 目录</th><th>说明</th></tr></thead>
<tbody>{_software_report_rows(view)}</tbody></table></section>""" if view["rows"] else ""
    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>本地磁盘分析报告</title><style>
:root{{--bg:#f5f7fb;--panel:#fff;--text:#172033;--muted:#667085;--line:#e3e8ef;--accent:#3b82f6}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:14px/1.6 "Segoe UI","Microsoft YaHei",sans-serif}}
main{{max-width:1100px;margin:30px auto;padding:0 18px}}h1{{font-size:28px;margin:0 0 8px}}h2{{font-size:18px;margin:0 0 14px}}h3{{font-size:15px;margin:18px 0 8px}}
.meta{{color:var(--muted);margin-bottom:22px}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin:18px 0}}
.card,section{{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px;margin-bottom:16px;box-shadow:0 2px 8px #18223008}}
.metric{{font-size:24px;font-weight:700}}.muted{{color:var(--muted)}}table{{width:100%;border-collapse:collapse;table-layout:auto}}th,td{{text-align:left;padding:9px 8px;border-bottom:1px solid var(--line);vertical-align:top}}th{{color:var(--muted);font-weight:600}}
td:last-child{{overflow-wrap:anywhere}}.bar{{height:8px;background:#edf1f6;border-radius:99px;min-width:80px;overflow:hidden}}.bar span{{display:block;height:100%;background:var(--accent)}}
.notice{{padding:12px;border-radius:10px;background:#fff7e6;color:#7a4b00}}footer{{color:var(--muted);font-size:12px;padding:12px 0 30px}}
tr.sw-main td{{font-weight:600;border-bottom:none}}tr.sw-paths td{{background:#fafbfe;padding-top:0}}tr.sw-paths ul{{margin:2px 0 8px;padding-left:20px}}tr.sw-paths li{{color:var(--muted);font-weight:400}}code{{font:12px/1.5 Consolas,"Courier New",monospace;overflow-wrap:anywhere}}
@media(max-width:650px){{main{{margin:16px auto}}table{{font-size:12px}}th,td{{padding:7px 4px}}}}
</style></head><body><main>
<h1>本地磁盘分析报告</h1><div class="meta">生成时间：{html.escape(str(result.get("finished_at","")))} · 扫描根目录：{root}</div>
<div class="grid">
<div class="card"><div class="muted">扫描状态</div><div class="metric">{state}</div></div>
<div class="card"><div class="muted">已扫描文件</div><div class="metric">{int(result.get("files",0)):,}</div></div>
<div class="card"><div class="muted">已访问目录</div><div class="metric">{int(result.get("dirs",0)):,}</div></div>
<div class="card"><div class="muted">已统计逻辑大小</div><div class="metric">{format_size(total)}</div></div>
<div class="card"><div class="muted">耗时</div><div class="metric">{float(result.get("elapsed",0)):.1f} 秒</div></div>
<div class="card"><div class="muted">大文件（≥100 MB）</div><div class="metric">{large_count:,}</div><div class="muted">下表仅列出其中最大的 {len(top_files):,} 个</div></div>
<div class="card"><div class="muted">归集后软件与内容条目</div><div class="metric">{view["known_count"]:,} 条</div><div class="muted">另有未识别汇总 {1 if view["unknown_row"] else 0} 行</div></div>
<div class="card"><div class="muted">已识别占用</div><div class="metric">{format_size(view["known_bytes"])}</div><div class="muted">其中可清理 {format_size(view["clearable_bytes"])}（{view["clearable_count"]:,} 条）</div></div>
<div class="card"><div class="muted">未识别项</div><div class="metric">{format_size(view["unknown_bytes"])}</div><div class="muted">{float(view["unknown"].get("share", 0)) * 100:.1f}% · {int(view["unknown"].get("files", 0)):,} 个文件</div></div>
</div>
<div class="notice">说明：这是本次成功访问并分类的文件逻辑大小总和，不等同于 Windows 显示的磁盘已用空间。系统保护目录、独占文件及无法访问的项目可能未被统计。报告仅包含本地扫描结果。<br>{accounted_note}</div>
{scope_section}
{software_section}
{unknown_section}
<section><h2>分类占用</h2><table><thead><tr><th>分类</th><th>大小</th><th>占比</th><th>可视化</th></tr></thead><tbody>{''.join(rows)}</tbody></table></section>
<section><h2>最大文件（仅列出 ≥100 MB 的前 {REPORT_TOP_N} 个）</h2><table><thead><tr><th>大小</th><th>分类</th><th>完整路径</th></tr></thead><tbody>{''.join(file_rows) or '<tr><td colspan="3">未发现符合条件的文件</td></tr>'}</tbody></table></section>
<section><h2>扩展名占用（前 30 项）</h2><table><thead><tr><th>扩展名</th><th>大小</th></tr></thead><tbody>{''.join(ext_rows) or '<tr><td colspan="2">无数据</td></tr>'}</tbody></table></section>
<section><h2>异常与跳过项目摘要</h2><table><thead><tr><th>类型</th><th>次数</th></tr></thead><tbody>{''.join(error_rows) or '<tr><td colspan="2">未记录到扫描异常</td></tr>'}</tbody></table></section>
<footer>本地磁盘分析工具 {APP_VERSION} · 只读扫描 · 分类规则为启发式规则，结果仅供磁盘空间分析参考。</footer>
</main></body></html>"""
    # Write to a fresh temp file and rename, so a failure part-way through cannot
    # destroy a report the user exported earlier, and no pre-existing file is ever
    # clobbered. The name is random and created exclusively, so the temp file is
    # always one this call owns.
    target_path = Path(target)
    payload = doc.encode("utf-8", "backslashreplace")
    fd, tmp_path = _create_beside(target_path)
    if fd is None:
        # Some folders allow overwriting an existing file but deny creating new
        # ones. There is no way to be atomic there, so write in place instead.
        logging.warning("无法创建临时报告文件，改为直接写入 %s", target, exc_info=True)
        _write_in_place(target_path, payload)
        return
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        try:
            os.replace(tmp_path, target_path)
            return
        except OSError:
            # os.replace needs delete access to the destination, which it does
            # not have while the old report is open in another program. Write in
            # place instead, which only needs write access.
            logging.warning("无法原子替换报告 %s，改用直接写入", target, exc_info=True)
        _write_in_place(target_path, payload)
    finally:
        # A successful os.replace already consumed the temp file.
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                logging.warning("临时报告文件未能删除：%s", tmp_path, exc_info=True)

class DiskAnalyzerApp(AnalyzerUiMixin, ctk.CTk):
    format_bytes = staticmethod(format_size)
    category_names = CATEGORIES

    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} v{APP_VERSION}")
        self.geometry("1100x800")
        self.minsize(900, 640)
        ctk.set_appearance_mode("Light")
        ctk.set_default_color_theme("blue")

        self.events = queue.Queue(maxsize=4)
        self.cancel_event = threading.Event()
        self.worker = None
        self.operation_busy = False
        self.closing = False
        self.last_result = None
        self.last_progress = {}
        self.scan_started = False
        self.stopping = False
        self.extra_roots = []
        # 本次迭代：软件缓存规则与表格选择状态
        self.rules = load_software_rules()
        self.software_rows = []
        self.selected_software = None
        self.sw_row_widgets = {}
        # 本次迭代：结果表格分块渲染的批次号，旧的批次填写中途作废。
        self.sw_render_token = 0
        self.drives = get_local_fixed_drives()
        if not self.drives:
            self.drives = [os.path.abspath(os.sep)]

        self.grid_columnconfigure(0, weight=1)
        # 结果表格独占剩余高度；扫描摘要改为折叠式，不再和表格抢行权重
        # （此前 row 4/5 都是 weight=1，加上摘要 200 px 文本框，
        #  默认窗口下表格视口只剩约 97 px，只能看到 2 行）。
        self.grid_rowconfigure(4, weight=1)
        self.grid_rowconfigure(5, weight=0)
        # 本次迭代：排队的回调句柄，窗口销毁时统一取消（否则窗口已销毁的
        # 回调仍会触发，打印 “invalid command name …” 之类的 Tcl 报错）。
        self._poll_job = None
        self._fill_job = None
        self._build_ui()
        self._refresh_drive_list()
        self._poll_job = self.after(UI_POLL_MS, self._poll_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def destroy(self):
        for handle in (self._poll_job, self._fill_job, getattr(self, "_search_job", None)):
            if handle:
                try:
                    self.after_cancel(handle)
                except Exception:
                    pass
        self._poll_job = self._fill_job = None
        # CTk widget callbacks can outlive destroyed labels during repeated rebuilds.
        for job in self.tk.call("after", "info"):
            try:
                # Leave command deletion to its owning widget's destroy().
                self.tk.call("after", "cancel", job)
            except tk.TclError:
                pass
        super().destroy()


    def _refresh_drive_list(self):
        self.drive_menu.configure(values=self.drives)
        if self.drives:
            self.drive_menu.set(self.drives[0])


    def choose_folder(self):
        """新增“选择单个文件夹扫描”，与原有盘符扫描并存。"""
        folder = filedialog.askdirectory(title="选择要扫描的文件夹")
        if not folder:
            return
        folder = os.path.normpath(folder)
        values = list(self.drive_menu.cget("values"))
        if folder not in values:
            values.append(folder)
        self.drive_menu.configure(values=values)
        self.drive_menu.set(folder)






    def _select_software(self, key):
        """选中一行；只有标记为可清理的行才允许启用一键清理。"""
        if getattr(self, "operation_busy", False):
            return
        previous = getattr(self, "selected_software", None)
        for cell in self.sw_row_widgets.get((previous or {}).get("key"), []):
            cell.configure(fg_color="transparent")
        self.selected_software = None
        row = self._rows_by_key.get(key) if hasattr(self, "_rows_by_key") else next(
            (item for item in self.software_rows if item["key"] == key), None)
        if row is None:
            self.clean_btn.configure(state="disabled")
            if hasattr(self, "uninstall_btn"):
                self.uninstall_btn.configure(state="disabled")
            self.clean_hint.configure(text="请先扫描，然后在下方表格中选择一个“缓存可清理”的软件。")
            if hasattr(self, "results_tree"):
                self._sync_selection(None)
            return
        for cell in self.sw_row_widgets.get(key, []):
            cell.configure(fg_color=C("soft"))
        # 选中行本身用于“卸载所选软件”：受保护条目也可以卸载，只是不能清缓存。
        self.selected_software = row
        if hasattr(self, "uninstall_btn"):
            self.uninstall_btn.configure(
                state="normal" if str(row.get("uninstall") or "").strip() else "disabled")
        if row["clearable"] and row["roots"]:
            self.clean_btn.configure(state="normal")
            self.clean_hint.configure(
                text=f"已选择：{row['name']}｜命中 {len(row['roots'])} 处缓存根目录，"
                     f"可清理 {format_size(row.get('cache_bytes', row['bytes']))}｜清理前会再次弹窗确认。")
        else:
            self.clean_btn.configure(state="disabled")
            extra = ("｜可直接点“卸载所选软件”调用官方卸载程序。"
                     if str(row.get("uninstall") or "").strip() else "")
            self.clean_hint.configure(
                text=f"已选择：{row['name']}｜该项受保护或为未知目录，不可清理{extra}")

        if hasattr(self, "results_tree"):
            self._sync_selection(row)

    def _set_busy(self, busy, text=""):
        self.operation_busy = busy
        for widget in (self.start_btn, self.folder_btn, self.drive_menu, self.related_check):
            widget.configure(state="disabled" if busy else "normal")
        if busy:
            self.clean_btn.configure(state="disabled")
            self.uninstall_btn.configure(state="disabled")
            self.report_btn.configure(state="disabled")
        else:
            self.report_btn.configure(state="normal" if self.last_result else "disabled")
            self._select_software((self.selected_software or {}).get("key"))
        if text:
            self.status_label.configure(text=text)

    def _submit_job(self, work, done, text):
        if self.operation_busy:
            return
        self._set_busy(True, text)
        def run():
            try:
                value = work()
                event = {"type": "job", "done": done, "value": value}
            except Exception as exc:
                logging.exception("后台操作失败")
                event = {"type": "job", "error": f"{type(exc).__name__}: {exc}"}
            self.events.put(event)
        self.worker = threading.Thread(target=run, name="DiskOperation", daemon=True)
        self.worker.start()

    def begin_cleanup(self):
        row = self.selected_software
        if self.operation_busy or not row or not row.get("clearable"):
            return
        scope = (self.last_result or {}).get("roots") or (self.last_result or {}).get("root", "")
        def prepare():
            targets = expand_cleanup_targets(row["roots"], self.rules, row["key"])
            plans, skipped = collect_cleanup_plan(targets, self.rules, scope)
            return targets, plans, skipped
        self._submit_job(prepare, lambda prepared: self.one_click_clean(prepared), "正在核验清理计划…")

    def one_click_clean(self, prepared=None):
        row = self.selected_software
        if not row or not row.get("clearable"):
            messagebox.showinfo("提示", "请先在下方表格中选择一个标记为“缓存可清理”的软件。")
            return
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("提示", "扫描仍在进行，请等扫描结束后再清理。")
            return
        # 本次扫描实际覆盖的范围（主根 + 跨位置补扫根），跨位置清理据此放行。
        scan_root = (self.last_result or {}).get("roots") or (self.last_result or {}).get("root", "")
        # 目标集合：扫描命中的缓存根 + 该软件规则声明且磁盘上确实存在的其余缓存目录。
        # 计划、弹窗清单、执行、清理后重算全部用这一份集合，避免任何一段各用一批路径。
        if prepared is None:
            targets = expand_cleanup_targets(row["roots"], self.rules, row["key"])
            plans, skipped = collect_cleanup_plan(targets, self.rules, scan_root)
        else:
            targets, plans, skipped = prepared
        if not plans:
            detail = "\n".join(f"{path}（{reason}）" for path, reason in skipped) or "没有可清理的缓存目录。"
            self.clean_hint.configure(text=f"已选择：{row['name']}｜未发现可安全清理的缓存。")
            messagebox.showwarning(
                "未发现可安全清理的缓存",
                f"{row['name']}：未发现可安全清理的缓存。\n\n未通过安全复核的路径：\n{detail}")
            return
        for plan in plans:
            plan["software"] = row["name"]
        mode = self._show_cleanup_dialog(row, plans, skipped)
        if mode is None:
            return                          # 取消或关闭弹窗：不删除任何文件
        if mode == "delete" and not messagebox.askyesno(
                "再次确认永久删除",
                "你选择了“直接永久删除”。\n\n这些文件不会进入回收站，删除后无法恢复。\n\n确定继续吗？"):
            return
        self._execute_cleanup(row, plans, mode == "recycle", targets)

    def _show_cleanup_dialog(self, row, plans, skipped):
        """返回 "recycle" 或 "delete"；取消/关闭窗口返回 None。"""
        dialog = ctk.CTkToplevel(self)
        dialog.title("确认清理缓存")
        dialog.geometry("780x600")
        dialog.minsize(640, 460)
        dialog.transient(self)
        ctk.CTkLabel(dialog, text=f"将清理：{row['name']}",
                     font=ctk.CTkFont(size=16, weight="bold")).pack(padx=18, pady=(16, 4), anchor="w")
        ctk.CTkLabel(dialog, anchor="w", justify="left", wraplength=720,
                     text="仅清理规则标记的缓存，不会删除软件本体或用户配置；受保护路径将跳过。\n"
                          "下列缓存目录的内容会被清空，目录本身保留：").pack(padx=18, anchor="w")
        body = ctk.CTkTextbox(dialog, height=250, wrap="none")
        body.pack(fill="both", expand=True, padx=18, pady=8)
        body.insert("1.0", _cleanup_manifest(plans, skipped))
        body.configure(state="disabled")     # 只读清单：与真正执行的删除目标完全一致
        choice = tk.StringVar(value="recycle")      # 默认选中“移入回收站”
        ctk.CTkRadioButton(dialog, text="移入回收站（推荐，可从回收站还原）",
                           variable=choice, value="recycle").pack(padx=18, pady=4, anchor="w")
        ctk.CTkRadioButton(dialog, text="直接永久删除（不可还原，需再次确认）",
                           variable=choice, value="delete").pack(padx=18, pady=4, anchor="w")
        outcome = {"mode": None}
        buttons = ctk.CTkFrame(dialog, fg_color="transparent")
        buttons.pack(fill="x", padx=18, pady=(8, 16))

        def confirm():
            outcome["mode"] = choice.get()
            dialog.destroy()

        def cancel():
            outcome["mode"] = None
            dialog.destroy()

        ctk.CTkButton(buttons, text="取消（不删除任何文件）", command=cancel, width=190,
                      height=34, corner_radius=9, fg_color=C("panel"), hover_color=C("soft"),
                      border_width=1, border_color=C("input_border"),
                      text_color=C("muted")).pack(side="left", padx=4)
        ctk.CTkButton(buttons, text="开始清理", command=confirm, width=140,
                      height=34, corner_radius=9, fg_color=C("accent"),
                      hover_color=C("accent_hover"), text_color=C("accent_text"),
                      font=ctk.CTkFont(size=13, weight="bold")).pack(side="right", padx=4)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.grab_set()
        self.wait_window(dialog)
        return outcome["mode"]

    def _execute_cleanup(self, row, plans, use_recycle_bin, targets=None):
        scope = (self.last_result or {}).get("roots") or [(self.last_result or {}).get("root", "")]
        primary = (self.last_result or {}).get("root", scope[0])
        def work():
            removed = moved = 0
            skipped, failed = [], []
            for plan in plans:
                result = clean_cache_root(plan, use_recycle_bin, self.rules, scope)
                removed += result["removed"]
                moved += result["bytes"]
                skipped.extend(result["skipped"])
                failed.extend(result["failed"])
            snapshot = rescan_snapshot(primary, scope, self.rules)
            return snapshot, removed, moved, skipped, failed
        def done(data):
            snapshot, removed, moved, skipped, failed = data
            self._finish_scan(snapshot)
            label = "移入回收站的逻辑大小" if use_recycle_bin else "已删除文件的逻辑大小"
            note = "\n回收站仍占用磁盘空间，实际释放量以磁盘可用空间为准。" if use_recycle_bin else ""
            detail = (f"软件：{row['name']}\n已处理：{removed} 个文件\n{label}：{format_size(moved)}"
                      f"\n跳过：{len(skipped)} 项；失败：{len(failed)} 项" + note)
            if failed:
                detail += "\n\n失败明细：\n" + "\n".join(failed[:5])
            detail += "\n\n已按原扫描范围重新统计全部结果。"
            messagebox.showinfo("清理完成", detail)
        self._submit_job(work, done, "正在清理并重新统计原扫描范围…")

    def _refresh_after_cleanup(self, row, mode, targets=None):
        """Synchronous reconciliation API; UI operations call it only in a worker."""
        result = self.last_result or {}
        primary = result.get("root") or (targets or row["roots"])[0]
        snapshot = rescan_snapshot(primary, result.get("roots") or [primary], self.rules)
        self.last_result = snapshot
        self._render_software(snapshot["software"])
        self._set_headline(build_aggregate_view(snapshot))
        new_row = next((item for item in snapshot["software"] if item["key"] == row["key"]), None)
        self._select_software(row["key"] if new_row and new_row["clearable"] else None)
        remaining = new_row["bytes"] if new_row else 0
        self._set_summary(f"复核完成（{mode}）\n清理前：{format_size(row['bytes'])}\n清理后：{format_size(remaining)}")
        return remaining

    def uninstall_selected(self):
        """调用所选软件自带的卸载程序；不做任何目录级的强删。"""
        row = self.selected_software
        command = str((row or {}).get("uninstall") or "").strip()
        if not row or not command:
            messagebox.showinfo(
                "没有卸载命令",
                "所选条目没有可用的卸载命令。\n\n"
                "它可能是系统组件、仅识别到数据目录的软件，或本机安装记录里缺少\n"
                "UninstallString。可以改成清理缓存，或到“设置 → 应用”里卸载。")
            return
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("提示", "扫描仍在进行，请等扫描结束后再卸载。")
            return
        entity = row.get("entity") or {}
        detail = []
        if entity.get("publisher"):
            detail.append(f"发布者：{entity['publisher']}")
        if entity.get("version"):
            detail.append(f"版本：{entity['version']}")
        if entity.get("install_location"):
            detail.append(f"安装目录：{entity['install_location']}")
        text = (f"将调用该软件自带的卸载程序：\n\n软件：{row['name']}\n"
                + ("\n".join(detail) + "\n" if detail else "")
                + f"命令：{command}\n\n"
                "卸载会修改系统设置并可能删除该软件的全部数据，本工具无法撤销。\n"
                "建议先保存工作并关闭该软件。是否继续？")
        if not messagebox.askyesno("确认卸载", text):
            return
        self._submit_job(lambda: self._run_uninstall(row, command),
                         lambda data: self._after_uninstall(row, *data),
                         f"正在卸载 {row['name']}…")

    def _run_uninstall(self, row, command):
        """后台执行卸载器并等待退出；结果通过 after() 回到界面线程。"""
        log = logging.getLogger(__name__)
        code, error = None, ""
        try:
            argv = split_uninstall_command(command)
            if not argv:
                raise ValueError("卸载命令为空")
            cwd = str((row.get("entity") or {}).get("install_location") or "") or None
            if cwd and not os.path.isdir(cwd):
                cwd = None
            log.info("启动卸载程序｜软件=%s｜参数=%s｜工作目录=%s", row["name"], argv, cwd)
            process = subprocess.Popen(
                argv, cwd=cwd, shell=False,
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            try:
                code = process.wait(timeout=UNINSTALL_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                error = (f"等待超过 {UNINSTALL_TIMEOUT_SECONDS // 60} 分钟，"
                         "卸载程序可能仍在运行，请手动完成后再重新扫描。")
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            log.exception("卸载程序启动失败｜软件=%s", row["name"])
        return code, error

    def _after_uninstall(self, row, code, error):
        if error:
            self.status_label.configure(text="卸载未完成，请完成后重新扫描")
            messagebox.showwarning("卸载未完成", error)
            return
        primary = self.last_result["root"]
        scope = self.last_result.get("roots") or [primary]
        def done(snapshot):
            self._finish_scan(snapshot)
            messagebox.showinfo("卸载程序已退出", f"退出码：{code}。结果已重新扫描。\n退出不代表卸载成功，请核实软件状态。")
        self._submit_job(lambda: rescan_snapshot(primary, scope, self.rules), done,
                         "卸载程序已退出，正在重新统计…")

    def _rescan_row(self, row):
        result = self.last_result or {}
        primary = result.get("root", "")
        snapshot = rescan_snapshot(primary, result.get("roots") or [primary], self.rules)
        self.last_result = snapshot
        self._render_software(snapshot["software"])
        self._set_headline(build_aggregate_view(snapshot))
        return next((item for item in snapshot["software"] if item["key"] == row["key"]), None)

    def open_log(self):
        path = log_file_path()
        if not path:
            messagebox.showwarning("日志不可用", "本次运行未能建立日志文件。")
            return
        try:
            os.startfile(path)
        except Exception as exc:
            logging.exception("打开日志失败")
            messagebox.showwarning("无法打开日志", f"日志路径：\n{path}\n\n{type(exc).__name__}: {exc}")

    def start_scan(self):
        if self.operation_busy or (self.worker and self.worker.is_alive()):
            return
        root = self.drive_menu.get()
        if not root:
            messagebox.showwarning("无法扫描", "未检测到可扫描的本地磁盘。")
            return
        self.events = queue.Queue(maxsize=4)
        self.cancel_event = threading.Event()
        self.last_result = None
        self.last_progress = {}
        self.scan_started = True
        self.stopping = False
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.report_btn.configure(state="disabled")
        # 本次迭代：每次扫描重新读取外置 JSON，并清空上一轮的软件缓存表格。
        self._render_software([])
        self._set_headline(None)
        self.unknown_btn.configure(state="disabled")
        self._set_busy(True, "正在采集本机安装记录…")
        if hasattr(self, "_status_dot"):
            self._status_dot("busy")
        include_related = self.include_related.get()
        # Clear the previous scan's numbers, otherwise the new scan's header sits
        # above the old scan's totals until the first progress event arrives.
        self.count_label.configure(text="文件 0 · 目录 0 · 已统计 0 B")
        self._update_cards({})
        self.path_label.configure(text="当前路径：准备中…")
        self.progress.configure(mode="indeterminate")
        self.progress.start()
        self._set_summary("扫描启动中……\n请保持程序运行。")
        self.worker = threading.Thread(
            target=self._worker_main, args=(root, include_related), name="DiskScanWorker", daemon=True
        )
        self.worker.start()

    def _worker_main(self, root, include_related=False):
        try:
            rules = load_software_rules()
            if not self.cancel_event.is_set():
                rules = augment_software_rules(rules, cancel_event=self.cancel_event, scan_root=root)
            extra = supplement_scan_roots(rules, root) if include_related and not self.cancel_event.is_set() else []
            self.events.put({"type": "prepared", "rules": rules, "extra": extra})
            scandir_walk(root, self.cancel_event, self.events, rules=rules, extra_roots=extra)
        except Exception as exc:
            logging.exception("扫描线程发生未处理异常")
            self.events.put({"type": "fatal", "error": f"{type(exc).__name__}: {exc}"})

    def stop_scan(self):
        if self.worker and self.worker.is_alive():
            self.stopping = True
            self.cancel_event.set()
            self.stop_btn.configure(state="disabled")
            self.status_label.configure(text="正在安全停止扫描……")

    def _poll_queue(self):
        latest_progress = None
        terminal = None
        try:
            while True:
                event = self.events.get_nowait()
                if event["type"] == "prepared":
                    self.rules = event["rules"]
                    self.extra_roots = event["extra"]
                elif event["type"] == "job":
                    self.worker = None
                    self._set_busy(False)
                    if event.get("error"):
                        self.status_label.configure(text="操作失败，结果可能已过期，请重新扫描")
                        self.last_result = None
                        self.report_btn.configure(state="disabled")
                        self._render_software([])
                        messagebox.showerror("操作失败", event["error"])
                    else:
                        event["done"](event["value"])
                elif event["type"] == "progress":
                    latest_progress = event
                else:
                    terminal = event
        except queue.Empty:
            pass

        if latest_progress:
            self.last_progress = latest_progress
            self._update_progress(latest_progress)
        if terminal:
            if terminal["type"] in ("fatal", "failed"):
                self._finish_scan_error(terminal)
            else:
                self._finish_scan(terminal)
        self._poll_job = self.after(UI_POLL_MS, self._poll_queue)

    def _update_progress(self, data):
        # A snapshot drained after the user pressed stop must not repaint the
        # scanning text over the "stopping" state.
        if not self.stopping:
            self.status_label.configure(text="正在扫描……")
            if hasattr(self, "_status_dot"):
                self._status_dot("busy")
        self.path_label.configure(text=f"当前路径：{data.get('current', '—')}")
        self.count_label.configure(
            text=f"文件 {data.get('files',0):,} · 目录 {data.get('dirs',0):,} · 已统计 {format_size(data.get('total_bytes',0))}"
        )
        self._update_cards(data.get("categories", {}))
        errors = data.get("errors", {})
        self._set_summary(
            f"扫描进行中\n已扫描文件：{data.get('files',0):,}\n"
            f"已访问目录：{data.get('dirs',0):,}\n"
            f"已统计逻辑大小：{format_size(data.get('total_bytes',0))}\n"
            f"运行时间：{data.get('elapsed',0):.1f} 秒\n"
            f"已记录异常/跳过类型：{len(errors)}"
        )

    def _update_cards(self, categories):
        total = sum(categories.values())
        for cat, (size_label, pct_label) in self.category_widgets.items():
            size = int(categories.get(cat, 0))
            pct = (size / total * 100) if total else 0
            size_label.configure(text=format_size(size))
            pct_label.configure(text=f"{pct:.1f}%")

    def _finish_scan(self, result):
        self.last_result = result
        self._set_busy(False)
        self.scan_started = False
        self.stopping = False
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self.progress.set(1 if result["type"] == "finished" else 0)
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.report_btn.configure(state="normal")
        self.status_label.configure(text="扫描完成" if result["type"] == "finished" else "扫描已取消（部分结果可导出）")
        if hasattr(self, "_status_dot"):
            self._status_dot("ok" if result["type"] == "finished" else "idle")
        self.path_label.configure(text=f"扫描根目录：{result['root']}")
        if result.get("extra_roots"):
            self.path_label.configure(
                text=f"扫描根目录：{result['root']}（另补扫同一软件的其他 "
                     f"{len(result['extra_roots'])} 处位置）")
        self.count_label.configure(text=f"文件 {result['files']:,} · 目录 {result['dirs']:,} · 已统计 {format_size(result['total_bytes'])}")
        self._update_cards(result.get("categories", {}))
        # 本次迭代：渲染软件缓存三列表格（大小｜软件 / 目录｜说明）。
        # 摘要、表格和报告都取自同一个归集视图 build_aggregate_view。
        view = build_aggregate_view(result)
        self._render_software(view["rows"])
        self._set_headline(view)
        self.unknown_btn.configure(state="normal" if view["unknown_bytes"] > 0 else "disabled")
        error_count = sum(result.get("errors", {}).values())
        unknown = view["unknown"]
        self._set_summary(
            f"扫描状态：{'完成' if result['type']=='finished' else '已取消'}\n"
            f"扫描根目录：{result['root']}\n文件总数：{result['files']:,}\n"
            f"目录总数：{result['dirs']:,}\n逻辑大小：{format_size(result['total_bytes'])}\n"
            f"耗时：{result['elapsed']:.1f} 秒\n"
            f"大文件（≥100 MB）：{result.get('large_files', len(result.get('top_files', []))):,} 个，"
            f"其中列出最大的 {len(result.get('top_files', [])):,} 个\n"
            f"软件缓存规则：{result.get('rules_source') or '未找到规则文件，已启用兜底保护模式'}\n"
            f"归集后软件/内容条目：{view['known_count']:,} 条，共 {format_size(view['known_bytes'])}"
            f"（其中可清理 {view['clearable_count']:,} 条 / {format_size(view['clearable_bytes'])}）\n"
            f"未识别项：{format_size(view['unknown_bytes'])}，占已统计 {unknown.get('share', 0)*100:.1f}%，"
            f"{unknown.get('files', 0):,} 个文件、{unknown.get('top_dirs', 0):,} 处目录（默认受保护）\n"
            f"账目校验：可清理 {format_size(view['clearable_bytes'])} + 受保护 {format_size(view['blocked_bytes'])}"
            f" + 未识别 {format_size(view['unknown_bytes'])} = {format_size(view['accounted_bytes'])}"
            f"（{'与已统计大小一致' if view['accounted_bytes'] == view['total_bytes'] else '与已统计大小不一致'}）\n"
            f"异常/跳过总次数：{error_count:,}\n\n"
            + self._unknown_summary_text(unknown)
            + ("异常摘要：\n" + "\n".join(f"• {k}: {v:,}" for k, v in sorted(result.get("errors", {}).items(), key=lambda x: -x[1])[:15]) if result.get("errors") else "未记录到扫描异常。")
        )

    @staticmethod
    def _unknown_summary_text(unknown):
        """未识别项摘要文本：数量、最大目录、高频目录名与未匹配原因。"""
        if not unknown or not unknown.get("bytes"):
            return "未识别项：本次扫描没有未识别内容。\n\n"
        lines = ["未识别项统计（默认受保护，不参与清理）：",
                 f"共 {format_size(unknown['bytes'])}，占已统计 {unknown.get('share', 0)*100:.1f}%，"
                 f"{unknown.get('files', 0):,} 个文件；分组目录 {unknown.get('top_dirs', 0):,} 处、"
                 f"其下子目录 {unknown.get('dirs', 0):,} 个",
                 "占用最大的未识别目录："]
        lines.extend(f"• {format_size(item['bytes'])}（{item['files']:,} 文件）{item['path']}"
                     for item in unknown.get("largest", [])[:10])
        if unknown.get("dir_names"):
            lines.append("高频未识别目录名：" + "、".join(
                f"{name}（{count:,}）" for name, count in unknown["dir_names"][:10]))
        lines.append("未匹配原因：")
        lines.extend(f"• {item['reason']}：{item['detail']}" for item in unknown.get("reasons", []))
        lines.append("")
        return "\n".join(lines) + "\n"

    def _set_headline(self, view):
        if not view:
            self.summary_headline.configure(text="就绪 · 所有分析均在本机完成")
            return
        self.summary_headline.configure(text=f"已识别 {view['known_count']:,} 项  ·  "
            f"可清理 {format_size(view['clearable_bytes'])}  ·  未识别 {format_size(view['unknown_bytes'])}")

    def _path_view(self, title, records, hint="", hierarchy=False):
        dialog = ctk.CTkToplevel(self)
        dialog.title(title)
        dialog.geometry("1000x650")
        dialog.minsize(720, 420)
        dialog.transient(self)
        ctk.CTkLabel(dialog, text=hint, wraplength=900, justify="left").pack(padx=12, pady=8, anchor="w")
        frame = ctk.CTkFrame(dialog)
        frame.pack(fill="both", expand=True, padx=12, pady=4)
        tree = ttk.Treeview(frame, columns=("size", "policy", "path"), show="tree headings",
                            selectmode="browse", style="Analyzer.Treeview")
        tree.heading("#0", text="目录" if hierarchy else "条目")
        tree.heading("size", text="逻辑大小")
        tree.heading("policy", text="类型 / 状态")
        tree.heading("path", text="完整路径")
        tree.column("#0", width=180, minwidth=100)
        tree.column("size", width=95, minwidth=80, stretch=False)
        tree.column("policy", width=150, minwidth=100, stretch=False)
        tree.column("path", width=500, minwidth=200)
        ybar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        xbar = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(0, weight=1)
        tree.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        xbar.grid(row=1, column=0, sticky="ew")
        by_path = {item[0]: item for item in records}
        children = {}
        for item in records:
            parent = ntpath.dirname(item[0]) if hierarchy else ""
            if parent not in by_path:
                parent = ""
            children.setdefault(parent, []).append(item)
        node_paths = {}
        def fill(parent_node, parent_path):
            for path, size, policy in sorted(children.get(parent_path, []), key=lambda item: (-item[1], item[0])):
                node = tree.insert(parent_node, "end", text=ntpath.basename(path) or path,
                                   values=(format_size(size), policy, path))
                node_paths[node] = path
                if hierarchy and path in children:
                    tree.insert(node, "end", text="加载…", tags=("placeholder",))
        fill("", "")
        def expand(_event):
            node = tree.focus()
            descendants = tree.get_children(node)
            if descendants and "placeholder" in tree.item(descendants[0], "tags"):
                tree.delete(*descendants)
                fill(node, node_paths[node])
        tree.bind("<<TreeviewOpen>>", expand)
        buttons = ctk.CTkFrame(dialog, fg_color="transparent")
        buttons.pack(fill="x", padx=12, pady=10)
        def selected():
            return node_paths.get(tree.focus(), "")
        def copy_path():
            path = selected()
            if path:
                self.clipboard_clear()
                self.clipboard_append(path)
        def locate():
            path = selected()
            if not path:
                return
            try:
                if os.path.isdir(path):
                    os.startfile(path)
                elif os.path.isfile(path):
                    subprocess.Popen(["explorer.exe", "/select,", path], shell=False)
                else:
                    messagebox.showinfo("路径不可用", "该路径已不存在，或是包含通配符的规则。请重新扫描确认。", parent=dialog)
            except OSError as exc:
                messagebox.showerror("无法定位", str(exc), parent=dialog)
        ctk.CTkButton(buttons, text="复制路径", command=copy_path).pack(side="left", padx=4)
        ctk.CTkButton(buttons, text="在资源管理器中定位", command=locate).pack(side="left", padx=4)
        ctk.CTkButton(buttons, text="关闭", command=dialog.destroy).pack(side="right", padx=4)

    def show_selected_paths(self):
        row = self.selected_software
        if not row:
            messagebox.showinfo("路径详情", "请先扫描并选择一行。")
            return
        records = [(entry["path"], entry["bytes"],
                    entry.get("label", "") if entry.get("scanned", True) else "未扫描，不计入")
                   for entry in row.get("paths", [])]
        cache = row.get("cache_bytes", row["bytes"] if row["clearable"] else 0)
        self._path_view(row["name"], records,
                        f"总占用 {format_size(row['bytes'])} · 可清理 {format_size(cache)} · "
                        f"受保护 {format_size(row['bytes'] - cache)}。\n{row.get('note', '')}")

    def show_large_files(self):
        if not self.last_result:
            messagebox.showinfo("大文件", "请先完成或取消一次扫描。")
            return
        self._path_view("大文件", [(path, size, cat) for size, path, cat in self.last_result.get("top_files", [])],
                        "按大小降序，展示 ≥100 MB 的最大 500 个文件；只提供查看与定位。")

    def show_directory_usage(self):
        if not self.last_result:
            messagebox.showinfo("目录占用", "请先完成或取消一次扫描。")
            return
        truncated = self.last_result.get("directory_truncated", False)
        state = "部分目录，大小可能不完整" if truncated else "含子目录"
        self._path_view("目录占用", [(path, size, state) for path, size in self.last_result.get("directory_sizes", {}).items()],
                        "双击展开目录，同层按大小降序；目录视图最多记录 50,000 个目录。"
                        + ("本次超过上限，下列目录大小不完整；全局扫描总计不受影响。" if truncated else ""), True)

    def show_unknown_summary(self):
        """低成本的“未知目录”查看入口：只读弹窗，内容与报告、日志同源。"""
        unknown = (self.last_result or {}).get("unknown") or {}
        if not unknown.get("bytes"):
            messagebox.showinfo("未知目录统计", "本次扫描没有未识别的目录或文件。")
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title("未知目录统计")
        dialog.geometry("860x620")
        dialog.minsize(680, 460)
        dialog.transient(self)
        ctk.CTkLabel(dialog, text="未识别目录 / 文件统计", font=ctk.CTkFont(size=16, weight="bold")
                     ).pack(padx=18, pady=(16, 4), anchor="w")
        ctk.CTkLabel(dialog, anchor="w", justify="left", wraplength=800,
                     text="这些内容没有命中任何软件规则，无法归集到某个软件名下。\n"
                          "它们默认受保护、不会被清理；如果需要识别，请按下面的目录补充规则。"
                     ).pack(padx=18, anchor="w")
        body = ctk.CTkTextbox(dialog, wrap="word")
        body.pack(fill="both", expand=True, padx=18, pady=8)
        body.insert("1.0", self._unknown_summary_text(unknown))
        body.configure(state="disabled")            # 只读展示，不修改任何数据
        ctk.CTkButton(dialog, text="关闭", width=120, command=dialog.destroy
                      ).pack(pady=(0, 16))

    def _finish_scan_error(self, event):
        self.last_result = None
        self._set_busy(False)
        self.scan_started = False
        self.stopping = False
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self.progress.set(0)
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.report_btn.configure(state="disabled")
        self.status_label.configure(text="扫描失败")
        if event.get("type") == "failed":
            # The scan root itself could not be opened; nothing was collected.
            logging.error("扫描根目录无法读取：%s（%s）",
                          event.get("root", ""), event.get("error", "未知错误"))
            detail = f"无法读取扫描根目录：\n{event.get('root', '')}\n\n{event.get('error', '未知错误')}"
        else:
            detail = event.get("error", "未知错误")
        self.path_label.configure(text="扫描根目录：—")
        self.count_label.configure(text="文件 0 · 目录 0 · 已统计 0 B")
        self._update_cards({})
        self._render_software([])
        self._set_headline(None)
        self.unknown_btn.configure(state="disabled")
        self._set_summary(
            f"扫描失败：{detail}\n"
            "未统计到任何数据，因此不会生成报告。\n"
            "请确认该磁盘已连接且可访问，或改选其他磁盘后重试。\n"
            "详细信息已记录到应用日志。"
        )
        messagebox.showerror("扫描失败", detail)

    def _set_summary(self, text):
        self.summary.configure(state="normal")
        self.summary.delete("1.0", "end")
        self.summary.insert("1.0", text)
        self.summary.configure(state="disabled")

    def export_report(self):
        if not self.last_result:
            messagebox.showinfo("提示", "请先完成或取消一次扫描。")
            return
        default_name = f"磁盘分析报告_{datetime.now().strftime('%Y%m%d_%H%M%S')}.html"
        target = filedialog.asksaveasfilename(
            title="导出 HTML 报告", defaultextension=".html",
            initialfile=default_name, filetypes=[("HTML 报告", "*.html")]
        )
        if not target:
            return
        try:
            write_html_report(self.last_result, target)
            if messagebox.askyesno("导出成功", f"报告已保存：\n{target}\n\n是否立即在浏览器中打开？"):
                # webbrowser.open returns False instead of raising when no
                # browser can be launched, so the result has to be checked.
                if not webbrowser.open(Path(target).resolve().as_uri()):
                    messagebox.showwarning(
                        "无法打开浏览器",
                        f"报告已保存，但无法自动打开浏览器：\n{target}\n\n请手动打开该文件。",
                    )
        except Exception as exc:
            # The packaged app has no console, so an escaping exception would fail
            # silently; report every failure mode to the user and the log.
            logging.exception("导出 HTML 报告失败")
            messagebox.showerror("导出失败", f"无法写入报告：{type(exc).__name__}: {exc}")

    def _on_close(self):
        if self.operation_busy and not self.scan_started:
            messagebox.showinfo("请稍候", "清理或卸载复核仍在进行，完成后可退出。")
            return
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno("退出程序", "扫描仍在进行。停止扫描并退出吗？"):
                return
            self.cancel_event.set()
        self.destroy()

def configure_logging():
    # 本次迭代：日志优先写到 EXE/程序同级的 logs 目录，不可写时回退到 %LOCALAPPDATA%。
    global _LOG_PATH
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    candidates = [app_dir() / LOGS_DIR_NAME]
    try:
        candidates.append(Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "LocalDiskAnalyzer" / LOGS_DIR_NAME)
    except Exception:
        pass
    for log_dir in candidates:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            target = log_dir / LOG_FILENAME
            handler = logging.FileHandler(target, encoding="utf-8")
            handler.setFormatter(formatter)
            root.addHandler(handler)
            _LOG_PATH = str(target)
            return _LOG_PATH
        except Exception:
            continue                       # 目录不可写：换下一个候选，日志失败不得影响主程序
    if not root.handlers:
        root.addHandler(logging.NullHandler())
    return None


def log_file_path():
    return _LOG_PATH

def main():
    configure_logging()
    try:
        app = DiskAnalyzerApp()
        app.mainloop()
    except Exception:
        logging.exception("应用启动失败")
        log_path = log_file_path() or "%LOCALAPPDATA%\\LocalDiskAnalyzer\\logs\\app.log"
        try:
            messagebox.showerror("启动失败", f"程序启动失败。请查看日志文件：\n{log_path}")
        except Exception:
            pass
        raise

if __name__ == "__main__":
    main()
