"""软件实体与足迹清单：把散落在不同位置的路径归到同一个软件名下。

这一层解决两个问题：

1. **同一软件跨位置归拢**：注册表里的安装记录给出安装目录，再按名称推导
   ``%LOCALAPPDATA%`` / ``%APPDATA%`` / ``%PROGRAMDATA%`` 下的同名数据目录，
   这些路径会作为**只读**规则并入现有规则库，于是扫描任意一个根目录时，
   命中的内容都归到同一个 ``software_id`` 下。
2. **看清完整足迹**：即使本次只扫了一个文件夹，界面上也能显示“另有 N 处
   位置”，不会再出现“软件只显示了一半大小、却说不出另一半在哪”。

安全约束（硬性）：

* 这里新加的路径**一律是 protected**，永远不产生 ``cache`` 类型；
* 只有用户在界面上确认过的缓存规则才可能可清理，自动识别不授予删除权限；
* 目录名匹配只做“规范化后完全相等”，不做模糊包含，宁可少归并也不乱归并。
"""

from __future__ import annotations

import hashlib
import logging
import ntpath
import os
import re

from evidence import (_GENERIC_NAMES, pe_company, pe_product_name, pe_version,
                      probe_directory)

AUTO_PREFIX = "auto_"
APPX_PREFIX = "appx_"

# 名称归一化时要去掉的版本/架构尾巴，例如 “Foo 12.3 (x64)”。
_TAIL_PATTERNS = (
    re.compile(r"\s*\((?:x64|x86|64-bit|32-bit|64 位|32 位)\)\s*$", re.I),
    re.compile(r"\s+(?:x64|x86|64-bit|32-bit)\s*$", re.I),
    re.compile(r"\s+v?\d+(?:\.\d+){1,4}\s*$", re.I),
    re.compile(r"\s+\d{4}\s*$"),
    re.compile(r"[-\s]+(?:x64|x86|64[- ]?bit|32[- ]?bit)\s*$", re.I),
    re.compile(r"\s*[-–—]\s*(?:zh[-_]?cn|en[-_]?us|简体中文|繁体中文|中文版)\s*$", re.I),
    re.compile(r"\s+(?:installer|安装程序)\s*$", re.I),
)
_SYMBOLS = re.compile(r"[™®©]")
# 这些目录是所有软件共用的容器，绝不能当成某一个软件的“位置”：
# 一旦并入规则，整个 ProgramData/AppData 都会被记到一个软件名下。
_SHARED_ROOTS = frozenset({
    "programdata", "program files", "program files (x86)", "windows", "users",
    "appdata", "local", "locallow", "roaming", "public", "default",
    "desktop", "documents", "downloads", "pictures", "videos", "music",
    "temp", "tmp", "cache", "caches", "packages", "microsoft", "common files",
})


def _is_shared_root(path):
    """是否是“多个软件共用”的容器目录（盘符根、顶层系统目录）。"""
    try:
        normalized = ntpath.normpath(str(path))
    except Exception:
        return True
    parts = [part for part in normalized.replace("/", "\\").split("\\") if part]
    if len(parts) < 3:
        return True
    if len(parts) >= 2 and parts[1].lower() == "windows":
        return True
    if len(parts) >= 2 and parts[1].lower() == "users" and len(parts) <= 3:
        return True
    return ntpath.basename(normalized).lower() in _SHARED_ROOTS


def normalize_token(text):
    """把软件名/目录名归一成可比较的 token：去空格、标点、版本尾巴。"""
    value = _SYMBOLS.sub("", str(text or "")).strip().lower()
    for _ in range(3):
        before = value
        for pattern in _TAIL_PATTERNS:
            value = pattern.sub("", value).strip()
        if value == before:
            break
    value = re.sub(r"[\s_\-–—·.,:;!?'\"()\[\]{}]+", "", value)
    return value


def identity_tokens(text):
    """Conservative whole-name variants; no substring or edit-distance matching."""
    value = str(text or "").strip()
    variants = {normalize_token(value)}
    without_locale = re.sub(r"\s*[-–—]\s*(?:zh[-_]?cn|en[-_]?us|简体中文|繁体中文|中文版)\s*$",
                            "", value, flags=re.I)
    variants.add(normalize_token(without_locale))
    without_version = re.sub(r"\s+(?:版本\s*)?v?\d+(?:\.\d+){0,4}.*$", "", without_locale,
                             flags=re.I)
    variants.add(normalize_token(without_version))
    return {token for token in variants if token and token not in _GENERIC_NAMES}


def _clean_name(text):
    """展示用名称：去掉架构括号与尾随版本号，保留原始大小写。"""
    value = _SYMBOLS.sub("", str(text or "")).strip()
    for pattern in _TAIL_PATTERNS:
        value = pattern.sub("", value).strip()
    return value or str(text or "").strip()


def _under(path, parent):
    """path 是否位于 parent 之内（含相等）。"""
    try:
        left = ntpath.normpath(path).lower().rstrip("\\")
        right = ntpath.normpath(parent).lower().rstrip("\\")
    except Exception:
        return False
    return left == right or left.startswith(right + "\\")


def _minimal(roots):
    """去掉被别的根包含的嵌套根，避免补扫同一批文件两次。"""
    unique = sorted({ntpath.normpath(path) for path in roots if path},
                    key=lambda item: (item.count("\\"), len(item)))
    kept = []
    for path in unique:
        if any(_under(path, outer) for outer in kept):
            continue
        kept.append(path)
    return kept


def _auto_id(name, install):
    base = re.sub(r"[^0-9a-z]+", "_", str(name or "").lower()).strip("_")[:24]
    digest = hashlib.sha1(f"{name}|{install}".encode("utf-8", "ignore")).hexdigest()[:8]
    return f"{AUTO_PREFIX}{base + '_' if base else ''}{digest}"


def _appx_id(family):
    digest = hashlib.sha1(str(family).encode("utf-8", "ignore")).hexdigest()[:8]
    return f"{APPX_PREFIX}{digest}"


def _data_dir_candidates(name, exe_stem):
    """按名称推导可能的数据目录（只返回**当前确实存在**的目录）。"""
    seen, result = set(), []
    names = []
    for raw in (name, exe_stem):
        cleaned = _clean_name(raw)
        if cleaned and normalize_token(cleaned) not in _GENERIC_NAMES:
            names.append(cleaned)
    bases = []
    for env in ("LOCALAPPDATA", "APPDATA", "PROGRAMDATA"):
        base = os.environ.get(env) or ""
        if base:
            bases.append(base)
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        bases.append(ntpath.join(local, "Programs"))
    for base in bases:
        for candidate in names:
            path = ntpath.join(base, candidate)
            key = path.lower()
            if key in seen:
                continue
            seen.add(key)
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    result.append(path)
            except OSError:
                continue
    return result


# ---------------------------------------------------------------------------
# 实体构建
# ---------------------------------------------------------------------------
def build_entities(collected, logger=None):
    """把证据整理成软件实体列表（每个实体 = 一个软件，带若干候选位置）。"""
    log = logger or logging.getLogger(__name__)
    entities = []
    for entry in (collected or {}).get("uninstall") or []:
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        install = str(entry.get("install_location") or "").strip()
        icon = str(entry.get("display_icon") or "").strip()
        exe_stem = ""
        if icon.lower().endswith(".exe"):
            exe_stem = ntpath.splitext(ntpath.basename(icon))[0]
        pe = entry.get("pe") or {}
        if not exe_stem and pe.get("OriginalFilename"):
            exe_stem = ntpath.splitext(str(pe["OriginalFilename"]))[0]
        if not exe_stem and install:
            exe_stem = ntpath.basename(install.rstrip("\\"))
        evidence = ["registry:uninstall"]
        if pe:
            evidence.append("pe:" + str(pe.get("ProductName") or pe.get("CompanyName") or "version"))
        entities.append({
            "software_id": "",
            "name": _clean_name(name),
            "raw_name": name,
            "name_en": pe_product_name(pe),
            "publisher": (str(entry.get("publisher") or "").strip()
                          or pe_company(pe)),
            "version": (str(entry.get("version") or "").strip()
                        or pe_version(pe)),
            "install_location": install,
            "uninstall_string": str(entry.get("uninstall_string") or "").strip(),
            "quiet_uninstall_string": str(entry.get("quiet_uninstall_string") or "").strip(),
            "appx_family": "",
            "scope": entry.get("scope", ""),
            "confidence": 90 if install else 60,
            "evidence": evidence,
            "source": "registry",
            "data_dirs": _data_dir_candidates(name, exe_stem),
            "_exe_stem": exe_stem,
        })
    # AppX：每个包一个实体。族名去掉发布者哈希作为显示名，路径就是数据目录。
    for item in (collected or {}).get("appx") or []:
        family = str(item.get("family") or "")
        if not family or "_" not in family:
            continue
        display = family.rsplit("_", 1)[0]
        entities.append({
            "software_id": "",
            "name": display,
            "raw_name": display,
            "name_en": display,
            "publisher": "",
            "version": "",
            "install_location": "",
            "uninstall_string": "",
            "quiet_uninstall_string": "",
            "appx_family": family,
            "scope": "user",
            "confidence": 80,
            "evidence": ["appx:packagefamily"],
            "source": "appx",
            "data_dirs": [item.get("path")] if item.get("path") else [],
            "_exe_stem": "",
        })
    # Platform manifests identify individual games, not their parent launcher.
    for game in (collected or {}).get("games") or []:
        entities.append(dict(game, raw_name=game["name"], name_en=game["name"],
                             software_id="", publisher="", version="", appx_family="",
                             uninstall_string="", quiet_uninstall_string="", scope="machine",
                             confidence=95, evidence=[game["source"] + ":install_manifest"]))
    # 合并同名同安装目录的重复条目（32/64 位注册表视图经常各有一条）。
    merged = {}
    for entity in entities:
        key = (normalize_token(entity["name"]), entity["install_location"].lower())
        bucket = merged.get(key)
        if bucket is None:
            merged[key] = entity
            continue
        if not bucket.get("uninstall_string") and entity.get("uninstall_string"):
            bucket["uninstall_string"] = entity["uninstall_string"]
        if not bucket.get("quiet_uninstall_string") and entity.get("quiet_uninstall_string"):
            bucket["quiet_uninstall_string"] = entity["quiet_uninstall_string"]
        for path in entity.get("data_dirs") or []:
            if path not in bucket["data_dirs"]:
                bucket["data_dirs"].append(path)
    log.info("实体解析：候选软件 %d 个（注册表 + AppX）", len(merged))
    return list(merged.values())


def _name_index(rule_dicts):
    """规则名/别名索引，用于按名称把实体归到已有软件。"""
    index = {}
    for rule in rule_dicts:
        tokens = set()
        tokens.update(identity_tokens(rule.get("software")))
        tokens.update(identity_tokens(rule.get("display_name_zh")))
        for alias in rule.get("aliases") or []:
            tokens.update(identity_tokens(alias))
        tokens.discard("")
        for token in tokens:
            if token in _GENERIC_NAMES:
                continue
            # Ambiguous aliases must not depend on database insertion order.
            if token in index and index[token] != rule["id"]:
                index[token] = ""
            else:
                index[token] = rule["id"]
    return index


def match_rule(entity, rule_dicts, match_dir=None, name_index=None):
    """返回实体应归属的规则 id；没有可靠依据时返回空串。

    注意：规则库里有“程序安装目录（保护）”这类**容器规则**（根就是
    ``C:\\Program Files`` / ``C:\\ProgramData``）。它们只说明“这片目录受保护”，
    不构成软件身份；命中它们时必须继续按名称匹配，否则所有装在 Program Files
    下的软件都会被并成同一行。
    """
    install = entity.get("install_location") or ""
    if not install and entity.get("appx_family") == "":
        return ""
    index = name_index if name_index is not None else _name_index(rule_dicts)
    # A known full product name outranks a broad launcher/vendor directory.
    for token in identity_tokens(entity.get("name")):
        named = index.get(token, "")
        if named:
            return named
    if install and match_dir is not None and not entity.get("game_id"):
        payload = match_dir(install)
        if (payload and payload.get("rule_id")
                and ntpath.normcase(ntpath.normpath(payload.get("root") or "")) ==
                    ntpath.normcase(ntpath.normpath(install))
                and not _is_shared_root(payload.get("root") or "")):
            return payload["rule_id"]
    return ""



# ---------------------------------------------------------------------------
# 并入规则库
# ---------------------------------------------------------------------------
def _path_entry(path, kind, evidence):
    labels = {"install": "安装目录", "data": "数据目录", "appx": "应用数据"}
    return {"path": path, "type": "protected",
            "label": labels.get(kind, "相关目录"),
            "note": f"本机安装记录自动识别（{evidence}）；只读，不可清理"}


def apply(rule_dicts, collected=None, match_dir=None, logger=None):
    """把实体并入规则：已有软件补路径，新软件建规则。返回 (规则, 清单)。

    清单结构::

        {"entities": {rule_id: {...}}, "paths": {rule_id: [ {...} ]},
         "summary": {...}}
    """
    log = logger or logging.getLogger(__name__)
    entities = build_entities(collected, log)
    rules = [dict(rule, paths=[dict(entry) for entry in rule.get("paths") or []])
             for rule in rule_dicts]
    by_id = {rule["id"]: rule for rule in rules}
    name_index = _name_index(rules)
    manifest = {"entities": {}, "paths": {}, "summary": {}}
    created = 0
    for entity in entities:
        # 先算“这台机器上确实存在的可用位置”，一个都没有的实体直接跳过：
        # 不建空规则，也不写进清单，免得界面上多出无路径的条目。
        points = []
        install = entity.get("install_location") or ""
        if install and os.path.isdir(install) and not _is_shared_root(install):
            points.append((install, "install", "install_location"))
        for path in entity.get("data_dirs") or []:
            if os.path.isdir(path) and not _is_shared_root(path):
                points.append((path, "appx" if entity.get("appx_family") else "data",
                               "appx_package" if entity.get("appx_family") else "name_match"))
        if not points:
            continue
        rule_id = match_rule(entity, rules, match_dir, name_index)
        if not rule_id:
            rule_id = entity.get("game_id") or _auto_id(entity["name"], install)
            category = "游戏" if entity.get("game_id") else "软件"
            entity_rule = {"id": rule_id, "software": entity["name"], "paths": [],
                           "display_name_zh": "", "category": category,
                           "publisher": entity.get("publisher", ""),
                           "description": (f"{entity['name']}：一款通过 "
                                           f"{'Steam' if entity.get('source') == 'steam' else 'Epic Games'} 本地安装清单识别的游戏。"
                                           if entity.get("game_id") else
                                           f"{entity['name']}：由本机安装记录识别的软件。"),
                           "aliases": [entity.get("name_en") or ""],
                           "note": "由本机安装记录自动识别；所有路径均为只读，不可清理"}
            rules.append(entity_rule)
            by_id[rule_id] = entity_rule
            created += 1
        rule = by_id.get(rule_id)
        if rule is None:
            continue
        known = {entry["path"].lower() for entry in rule["paths"]}
        added = []
        for path, kind, evidence in points:
            if path.lower() in known:
                added.append(path)
                continue
            rule["paths"].append(_path_entry(path, kind, evidence))
            known.add(path.lower())
            added.append(path)
        item = manifest["entities"].get(rule_id)
        if item is None:
            manifest["entities"][rule_id] = {
                "software_id": rule_id, "name": entity["name"],
                "raw_name": entity.get("raw_name", entity["name"]),
                "publisher": entity.get("publisher", ""),
                "version": entity.get("version", ""),
                "install_location": install,
                "uninstall_string": entity.get("uninstall_string", ""),
                "quiet_uninstall_string": entity.get("quiet_uninstall_string", ""),
                "appx_family": entity.get("appx_family", ""),
                "scope": entity.get("scope", ""),
                "confidence": entity.get("confidence", 0),
                "evidence": list(entity.get("evidence") or []),
                "source": entity.get("source", ""),
            }
        for path in added:
            manifest["paths"].setdefault(rule_id, []).append({
                "path": path,
                "kind": "install" if path == install else "data",
                "policy": "readonly",
                "evidence": "footprint",
                "exists": True,
            })
    manifest["summary"] = {"entities": len(manifest["entities"]),
                           "created_rules": created,
                           "paths": sum(len(v) for v in manifest["paths"].values())}
    log.info("足迹归并：识别软件 %d 个（新建只读规则 %d 条），关联位置 %d 处",
             manifest["summary"]["entities"], created, manifest["summary"]["paths"])
    return rules, manifest


def external_roots(manifest, primary, limit=200, rule_paths=None):
    """本次扫描之外、属于“扫描范围内已安装软件”的足迹路径，用于跨位置补扫。

    只有这些软件在扫描根下有安装/数据目录时才会补扫，避免把整台机器的
    AppData 都拖进来。

    ``rule_paths`` 传入规则库里的 ``{rule_id: [{path, ...}]}`` 时，会把已经有
    规则声明的其它位置也算进来（例如数据库里本来就写着 OneDrive 在
    ``C:\\Program Files`` 和 ``C:\\ProgramData`` 两处）；不传则只看本次采集到的
    足迹。通配符路径和磁盘上不存在的路径会被跳过——补扫只扫真实存在的目录。
    """
    primary = str(primary or "")
    if not primary:
        return []
    groups = rule_paths if rule_paths is not None else (manifest or {}).get("paths", {})
    outside = []
    for rule_id, entries in (groups or {}).items():
        paths = []
        for item in entries or []:
            path = str(item.get("path") or "")
            if not path or "*" in path or "?" in path:
                continue
            if rule_paths is None and not item.get("exists", True):
                continue
            try:
                if not os.path.isdir(path):
                    continue
            except OSError:
                continue
            if _is_shared_root(path):
                continue
            paths.append(path)
        if not any(_under(path, primary) for path in paths):
            continue
        for path in paths:
            if not _under(path, primary):
                outside.append(path)
    result = _minimal(outside)
    return result[:limit]


def to_db_rows(manifest, timestamp=""):
    """把清单转成 software_db.save_footprint 需要的三组行。"""
    software_rows, footprint_rows, evidence_rows = [], [], []
    for rule_id, entity in (manifest or {}).get("entities", {}).items():
        software_rows.append({
            "software_id": rule_id,
            "name_zh": entity.get("name") or rule_id,
            "name_en": entity.get("name_en", ""),
            "publisher": entity.get("publisher", ""),
            "category": "",
            "confidence": int(entity.get("confidence") or 0),
            "source": "discovered",
            "note": "本机安装记录自动识别",
            "install_location": entity.get("install_location", ""),
            "uninstall_string": entity.get("uninstall_string", ""),
            "quiet_uninstall_string": entity.get("quiet_uninstall_string", ""),
            "appx_family": entity.get("appx_family", ""),
            "version": entity.get("version", ""),
            "identity_source": entity.get("source", ""),
            "updated_at": timestamp,
        })
        for item in entity.get("evidence") or []:
            evidence_type, _, value = str(item).partition(":")
            evidence_rows.append({"software_id": rule_id, "evidence_type": evidence_type,
                                  "evidence_value": value or item, "confidence": 60,
                                  "source": entity.get("source", ""),
                                  "collected_at": timestamp})
        for path in (manifest.get("paths") or {}).get(rule_id, []):
            footprint_rows.append({
                "path": path["path"], "software_id": rule_id,
                "path_kind": path.get("kind", "data"),
                "policy": "readonly",
                "confidence": 70, "evidence": path.get("evidence", ""),
                "exists": path.get("exists", True), "size_bytes": -1,
                "updated_at": timestamp,
            })
    return software_rows, footprint_rows, evidence_rows


def probe_unknown_directory(directory):
    """给“其他未知目录”一个身份提示：读目录里主程序的 PE 版本信息。

    只返回可用于显示/合并的提示，不改变该目录的清理权限。
    """
    info = probe_directory(directory)
    if not info:
        return {}
    return {"name": pe_product_name(info),
            "publisher": pe_company(info),
            "exe": info.get("_exe", ""),
            "version": pe_version(info)}
