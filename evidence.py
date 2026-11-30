"""离线证据采集：判断“这个目录属于哪个软件”。

本模块只做**读取**，不改任何文件、不写注册表、不联网。它回答两件事：

1. 本机装了哪些软件（注册表 Uninstall 键、AppX 包数据目录、服务）；
2. 某个目录/可执行文件自报的身份（PE 版本信息里的 ProductName / CompanyName）。

采集到的证据只用于“归属与展示”，**绝不授予删除权限**：能不能删仍然由
``software_db.path_rule.safety`` 与主程序的 protect_patterns 决定。
"""

from __future__ import annotations

import json
import logging
import ntpath
import os
import struct
import subprocess
import sys
import time

try:                                    # 非 Windows 环境下模块仍可导入（测试用）
    import winreg
except ImportError:                     # pragma: no cover - 仅非 Windows
    winreg = None

# PE 版本信息里对本项目有用的字段；其余（LegalCopyright 等）不采集。
# 现代应用经常只写 ProductShortName / CompanyShortName，不写 ProductName，
# 所以两套都收，取值时按优先级回退。
PE_KEYS = ("ProductName", "CompanyName", "FileDescription", "OriginalFilename",
           "InternalName", "ProductShortName", "CompanyShortName",
           "ProductVersion", "FileVersion")

# 明显不是“软件安装目录”的可执行文件名片段：先用名字排除，少读几个文件。
_NON_PRODUCT_EXE = ("unins", "uninst", "setup", "install", "update", "upgrade",
                    "crash", "report", "helper", "launcher_", "vcredist", "dxsetup")

# 名称过于通用，不能拿来做目录名匹配（否则会把整片 AppData 归错）。
_GENERIC_NAMES = frozenset({
    "microsoft", "windows", "common files", "program files", "program files (x86)",
    "programdata", "update", "setup", "installer", "system", "system32", "temp",
    "cache", "data", "app", "application", "client", "launcher", "runtime",
    "desktop", "default", "user", "users", "public", "bin", "lib",
})


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
def _norm(path):
    """规范化路径；带引号、带 ,0 图标尾注的注册表写法一并清掉。"""
    text = str(path or "").strip().strip('"')
    if not text:
        return ""
    # DisplayIcon 常见形式： "C:\App\a.exe",0  或  C:\App\a.exe,0
    if text.endswith(",0") and (text.count('"') % 2 == 0):
        text = text[:-2].strip().strip('"')
    try:
        return ntpath.normpath(os.path.expandvars(text))
    except Exception:
        return text


def _basename(path):
    return ntpath.basename(str(path or "").rstrip("\\/"))


def _read_value(key, name, default=""):
    """读一个注册表值；不存在或不可读时返回 default，绝不抛异常。"""
    try:
        value, _kind = winreg.QueryValueEx(key, name)
    except OSError:
        return default
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-16-le", "ignore").rstrip("\x00")
        except Exception:
            value = ""
    return value if value is not None else default


def _iter_subkeys(root, path, view_flag=0):
    """枚举子键；权限不足或路径不存在时安静返回。产出的键由生成器负责关闭。"""
    if winreg is None:
        return
    try:
        key = winreg.OpenKey(root, path, 0, winreg.KEY_READ | view_flag)
    except OSError:
        return
    try:
        index = 0
        while True:
            try:
                name = winreg.EnumKey(key, index)
            except OSError:
                break
            index += 1
            try:
                child = winreg.OpenKey(key, name, 0, winreg.KEY_READ | view_flag)
            except OSError:
                continue
            try:
                yield child
            finally:
                try:
                    winreg.CloseKey(child)
                except Exception:
                    pass
    finally:
        try:
            winreg.CloseKey(key)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 注册表：已安装软件（Uninstall 键）
# ---------------------------------------------------------------------------
_UNINSTALL_PATHS = (
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "machine", "64"),
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "machine", "32"),
)


def collect_uninstall_entries(logger=None):
    """读取本机已安装软件清单（HKLM 64/32 位视图 + HKCU）。

    返回条目字段：name / version / publisher / install_location /
    uninstall_string / quiet_uninstall_string / display_icon / scope / view。
    跳过系统组件、补丁与不含 DisplayName 的键。
    """
    log = logger or logging.getLogger(__name__)
    if winreg is None:
        return []
    entries, seen = [], set()
    sources = [(winreg.HKEY_LOCAL_MACHINE, path, scope, view,
                winreg.KEY_WOW64_64KEY if view == "64" else winreg.KEY_WOW64_32KEY)
               for path, scope, view in _UNINSTALL_PATHS]
    sources.append((winreg.HKEY_CURRENT_USER, _UNINSTALL_PATHS[0][0], "user", "64", 0))
    for root, path, scope, view, flag in sources:
        for key in _iter_subkeys(root, path, flag):
            name = str(_read_value(key, "DisplayName", "")).strip()
            if not name:
                continue
            if int(_read_value(key, "SystemComponent", 0) or 0) == 1:
                continue
            if str(_read_value(key, "ParentKeyName", "")).strip():
                continue                 # 更新/补丁，不是独立软件
            if str(_read_value(key, "ReleaseType", "")).strip().lower() in (
                    "security update", "update rollup", "hotfix", "update"):
                continue
            install = _norm(_read_value(key, "InstallLocation", ""))
            icon = _norm(_read_value(key, "DisplayIcon", ""))
            uninstall = str(_read_value(key, "UninstallString", "")).strip()
            quiet = str(_read_value(key, "QuietUninstallString", "")).strip()
            if not install and icon:
                candidate = ntpath.dirname(icon)
                if candidate and os.path.isdir(candidate):
                    install = candidate
            if not install and uninstall:
                # 卸载器通常就在安装目录里；只在确实存在时才采用。
                head = _norm(uninstall.split(" ")[0])
                candidate = ntpath.dirname(head)
                if candidate and os.path.isdir(candidate) and _basename(candidate).lower() not in (
                        "windows", "system32", "syswow64"):
                    install = candidate
            try:
                size_kb = int(_read_value(key, "EstimatedSize", 0) or 0)
            except (TypeError, ValueError):
                size_kb = 0
            identity = (name.lower(), install.lower(), uninstall.lower())
            if identity in seen:
                continue
            seen.add(identity)
            entries.append({
                "name": name,
                "version": str(_read_value(key, "DisplayVersion", "")).strip(),
                "publisher": str(_read_value(key, "Publisher", "")).strip(),
                "install_location": install,
                "display_icon": icon,
                "uninstall_string": uninstall,
                "quiet_uninstall_string": quiet,
                "estimated_kb": size_kb,
                "scope": scope,
                "view": view,
            })
    log.info("证据采集：注册表安装记录 %d 条", len(entries))
    return entries


def collect_services(logger=None):
    """读取服务可执行路径，返回 ``{安装目录: [服务名, ...]}``（仅作弱证据）。"""
    log = logger or logging.getLogger(__name__)
    result = {}
    if winreg is None:
        return result
    for key in _iter_subkeys(winreg.HKEY_LOCAL_MACHINE,
                             r"SYSTEM\CurrentControlSet\Services",
                             winreg.KEY_WOW64_64KEY):
        try:
            image = str(_read_value(key, "ImagePath", "")).strip()
            if ".exe" not in image.lower():
                continue
            image = image.split(" -")[0].strip().strip('"')
            exe = _norm(image)
            if not ntpath.isabs(exe):
                continue
            directory = ntpath.dirname(exe)
            if len(directory) < 6:
                continue
            display = str(_read_value(key, "DisplayName", "")).strip()
            result.setdefault(directory, []).append(display or _basename(exe))
        except Exception:
            continue
    log.info("证据采集：服务可执行目录 %d 处", len(result))
    return result


# ---------------------------------------------------------------------------
# AppX / MSIX
# ---------------------------------------------------------------------------
def collect_appx_data_dirs():
    """枚举 ``%LOCALAPPDATA%\\Packages``：每个包一个数据目录，族名即身份。

    不需要联网、不需要管理员权限，也不需要解析 AppxManifest（那个目录通常
    拒绝读取）。返回 ``[{family, path}]``。
    """
    base = os.environ.get("LOCALAPPDATA") or ""
    if not base:
        return []
    packages = ntpath.join(base, "Packages")
    result = []
    try:
        with os.scandir(packages) as iterator:
            for entry in iterator:
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                result.append({"family": entry.name, "path": entry.path})
    except OSError:
        return []
    return result


def collect_appx_packages(timeout=20, logger=None):
    """用系统自带 PowerShell 读取 AppX 包清单（离线，失败返回空列表）。

    默认不启用：启动 PowerShell 需要 1~2 秒，且不是识别所必需；仅在显式需要
    包显示名时调用。任何失败都静默降级。
    """
    log = logger or logging.getLogger(__name__)
    if winreg is None:
        return []
    script = ("Get-AppxPackage | Select-Object Name,PackageFamilyName,InstallLocation,"
              "PublisherDisplayName,Version | ConvertTo-Json -Compress")
    try:
        completed = subprocess.run(
            ["powershell", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if completed.returncode != 0 or not completed.stdout.strip():
            return []
        data = json.loads(completed.stdout)
        return data if isinstance(data, list) else [data]
    except Exception as exc:
        log.info("AppX 包清单不可用（已跳过）：%s", exc)
        return []


# ---------------------------------------------------------------------------
# PE 版本信息（纯标准库解析，不依赖 pywin32）
# ---------------------------------------------------------------------------
def _u16(buf, offset):
    return struct.unpack_from("<H", buf, offset)[0]


def _u32(buf, offset):
    return struct.unpack_from("<I", buf, offset)[0]


def _align4(value):
    return (value + 3) & ~3


def _decode_utf16z(buf, offset, limit):
    end = offset
    while end + 1 < limit and not (buf[end] == 0 and buf[end + 1] == 0):
        end += 2
    return buf[offset:end].decode("utf-16-le", "ignore"), min(end + 2, limit)


def _parse_version_block(buf, offset, limit, version_out, strings):
    """递归解析 VS_VERSIONINFO 块；越界即停，永不抛异常。"""
    if offset + 6 > limit:
        return
    length = _u16(buf, offset)
    value_length = _u16(buf, offset + 2)
    block_end = min(offset + length, limit) if length else limit
    if block_end <= offset + 6:
        return
    key, pos = _decode_utf16z(buf, offset + 6, block_end)
    if key == "VS_VERSION_INFO":
        if value_length >= 52 and pos + 52 <= block_end:
            ms = _u32(buf, pos + 8)
            ls = _u32(buf, pos + 12)
            version_out["file_version"] = (f"{ms >> 16}.{ms & 0xFFFF}."
                                           f"{ls >> 16}.{ls & 0xFFFF}")
        pos = _align4(pos + value_length)
    elif value_length:
        # 文本节点：value_length 是字符数（含结尾 NUL）。
        raw_end = min(pos + value_length * 2, block_end)
        if raw_end > pos:
            text = buf[pos:raw_end].decode("utf-16-le", "ignore").split("\x00")[0].strip()
            if key and text and key in PE_KEYS:
                strings[key] = text
        pos = _align4(pos + value_length * 2)
    while pos + 6 <= block_end:
        child_length = _u16(buf, pos)
        if child_length < 6:
            break
        _parse_version_block(buf, pos, block_end, version_out, strings)
        pos = _align4(pos + child_length)


def _resource_blob(buf, res_rva, want_type=16, want_name=1):
    """在资源目录里找 ``类型/编号/第一个语言`` 的数据块，返回相对偏移与长度。"""
    try:
        named = _u16(buf, 12)
        ids = _u16(buf, 14)
        total = named + ids
        type_offset = None
        for index in range(total):
            entry = 16 + index * 8
            if entry + 8 > len(buf):
                break
            name, data_off = _u32(buf, entry), _u32(buf, entry + 4)
            if name == want_type and data_off & 0x80000000:
                type_offset = data_off & 0x7FFFFFFF
                break
        if type_offset is None:
            return None
        # 第二层：资源编号
        named = _u16(buf, type_offset + 12)
        ids = _u16(buf, type_offset + 14)
        name_offset = None
        for index in range(named + ids):
            entry = type_offset + 16 + index * 8
            if entry + 8 > len(buf):
                break
            name, data_off = _u32(buf, entry), _u32(buf, entry + 4)
            if name == want_name and data_off & 0x80000000:
                name_offset = data_off & 0x7FFFFFFF
                break
        if name_offset is None:
            return None
        # 第三层：语言（取第一个）
        entry = name_offset + 16
        if entry + 8 > len(buf):
            return None
        data_off = _u32(buf, entry + 4)
        if data_off & 0x80000000:
            return None
        if data_off + 16 > len(buf):
            return None
        data_rva = _u32(buf, data_off)
        size = _u32(buf, data_off + 4)
        offset = data_rva - res_rva
        if offset < 0 or offset + size > len(buf):
            return None
        return offset, size
    except (struct.error, IndexError):
        return None


def read_pe_version(path):
    """读取 exe/dll 的版本信息，返回 ``{ProductName, CompanyName, ...}``。

    任何格式不符/读不到的情况都返回空字典——调用方按“没有证据”处理。
    """
    try:
        with open(path, "rb") as handle:
            dos = handle.read(64)
            if len(dos) < 64 or dos[:2] != b"MZ":
                return {}
            pe_offset = struct.unpack_from("<I", dos, 0x3C)[0]
            handle.seek(pe_offset)
            nt = handle.read(24)
            if len(nt) < 24 or nt[:4] != b"PE\x00\x00":
                return {}
            sections_count = _u16(nt, 6)
            optional_size = _u16(nt, 20)
            handle.seek(pe_offset + 24)
            optional = handle.read(optional_size)
            if len(optional) < 2:
                return {}
            magic = _u16(optional, 0)
            data_dirs = 96 if magic == 0x10B else 112 if magic == 0x20B else 0
            if not data_dirs or len(optional) < data_dirs + 24:
                return {}
            if _u32(optional, data_dirs - 4) < 3:
                return {}
            res_rva, res_size = struct.unpack_from("<II", optional, data_dirs + 16)
            if not res_rva or not res_size:
                return {}
            handle.seek(pe_offset + 24 + optional_size)
            section_data = handle.read(40 * sections_count)
            sections = []
            for index in range(sections_count):
                base = index * 40
                if base + 40 > len(section_data):
                    break
                vsize, va, raw_size, raw_ptr = struct.unpack_from(
                    "<IIII", section_data, base + 8)
                sections.append((va, max(vsize, raw_size), raw_ptr))
            # 资源目录必须是文件里的连续区间；只读这一段，避免整文件读入。
            offset = None
            for va, size, raw_ptr in sections:
                if va <= res_rva < va + size and raw_ptr:
                    offset = res_rva - va + raw_ptr
                    break
            if offset is None:
                return {}
            handle.seek(offset)
            res = handle.read(min(res_size, 4 * 1024 * 1024))
            if len(res) < 16:
                return {}
    except (OSError, struct.error, ValueError):
        return {}
    blob = _resource_blob(res, res_rva)
    if not blob:
        return {}
    start, size = blob
    strings, version_out = {}, {}
    _parse_version_block(res[start:start + size], 0, size, version_out, strings)
    info = {key: value for key, value in strings.items() if value}
    if "FileVersion" not in info and version_out.get("file_version"):
        info["FileVersion"] = version_out["file_version"]
    return info


def pe_product_name(info):
    """从 PE 信息里取“产品名”，按可靠性从高到低回退。"""
    for key in ("ProductName", "ProductShortName", "FileDescription", "InternalName"):
        value = str((info or {}).get(key) or "").strip()
        if value:
            return value
    return ""


def pe_company(info):
    """从 PE 信息里取“厂商名”。"""
    for key in ("CompanyName", "CompanyShortName"):
        value = str((info or {}).get(key) or "").strip()
        if value:
            return value
    return ""


def pe_version(info):
    for key in ("ProductVersion", "FileVersion"):
        value = str((info or {}).get(key) or "").strip()
        if value:
            return value
    return ""


def find_executables(directory, limit=6, max_depth=2):
    """在目录里找体积最大的若干可执行文件（浅层、跳过明显的安装/卸载器）。"""
    found = []
    stack = [(directory, 0)]
    while stack and len(found) < limit * 4:
        current, depth = stack.pop()
        try:
            with os.scandir(current) as iterator:
                for entry in iterator:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if depth < max_depth:
                                stack.append((entry.path, depth + 1))
                            continue
                    except OSError:
                        continue
                    lowered = entry.name.lower()
                    if not lowered.endswith((".exe", ".dll")):
                        continue
                    if lowered.endswith(".dll"):
                        continue
                    if any(token in lowered for token in _NON_PRODUCT_EXE):
                        continue
                    try:
                        size = entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
                    found.append((size, entry.path))
        except OSError:
            continue
    found.sort(reverse=True)
    return [path for _size, path in found[:limit]]


def probe_directory(directory):
    """探测目录里最有代表性的可执行文件，返回版本信息字典（含 exe 路径）。"""
    if not directory or not os.path.isdir(directory):
        return {}
    for exe in find_executables(directory):
        info = read_pe_version(exe)
        if pe_product_name(info) or pe_company(info):
            info["_exe"] = exe
            return info
    return {}


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def collect(logger=None, probe_installs=True, max_probe=200, cancel_event=None, scan_root=None):
    """采集一次全部证据（注册表 + 服务 + AppX 数据目录 + 安装目录 PE 信息）。"""
    log = logger or logging.getLogger(__name__)
    started = time.monotonic()
    uninstall = collect_uninstall_entries(log)
    services = collect_services(log)
    appx = collect_appx_data_dirs()
    # 只为有安装目录的软件探测一次主程序版本信息；数量设上限，保证启动不卡。
    probed = 0
    if probe_installs:
        for entry in uninstall:
            if probed >= max_probe or (cancel_event is not None and cancel_event.is_set()):
                break
            location = entry.get("install_location") or ""
            if not location or not os.path.isdir(location):
                continue
            probed += 1  # bound attempts, including executables without version metadata
            info = probe_directory(location)
            if info:
                entry["pe"] = info
    log.info("证据采集完成：安装记录 %d、服务目录 %d、AppX 数据目录 %d、PE 探测 %d，"
             "耗时 %.2f 秒", len(uninstall), len(services), len(appx), probed,
             time.monotonic() - started)
    try:
        import game_evidence
        games = game_evidence.collect(uninstall, scan_root, cancel_event)
    except Exception:
        log.warning("游戏清单读取失败，保留原有识别规则", exc_info=True)
        games = []
    log.info("本机游戏安装清单：%d 个游戏", len(games))
    return {"uninstall": uninstall, "services": services, "appx": appx,
            "games": games, "pe_probed": probed}
