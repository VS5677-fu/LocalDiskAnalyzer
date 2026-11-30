"""本地软件识别数据库（SQLite）。

# [新增：本地识别数据库]

设计要点
--------
* 只用标准库 ``sqlite3``，不引入第三方依赖；全程离线，不发起任何网络请求，
  不上传任何本地信息（软件清单、路径、用户规则都只写在本机文件里）。
* 数据库**只存元数据与路径规则**：软件标识、中英文名、厂商、签名发布者、
  包标识、路径模板、目录性质、安全等级、置信度、来源与备注；不存安装包、
  二进制、图标或用户文件。
* 识别与清理权限**分开判断**：``path_rule.path_kind`` 描述"这是什么目录"
  （身份），``path_rule.safety`` 描述"能不能删"（权限）。只有
  ``cache_removable`` 且已核验、叶子名属于缓存白名单、且不与保护模式冲突的
  路径才会导出成主程序的可清理类型 ``cache``，其余一律导出为
  ``protected`` / ``forbidden``。
* 运行时把全部规则一次性读进内存里的前缀树（``main.RuleIndex``），
  扫描过程中不再查库，因此不会对每个文件做昂贵的全表扫描。
* 数据库缺失/损坏/读取失败时返回 ``None``，由主程序回退到原来的 JSON 识别
  逻辑并记日志，绝不崩溃。
* ``PRAGMA user_version`` 管理 schema 版本；重复导入靠唯一约束 + UPSERT 保证
  幂等，不会产生重复规则。
"""

import fnmatch
import json
import ntpath
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

DB_FILENAME = "software_database.db"
USER_RULES_FILENAME = "user_rules.json"
SEED_FILENAME = "software_seed.json"
SCHEMA_VERSION = 2
# v1 库只有“软件 + 路径规则”，v2 追加“身份证据 + 足迹清单”。
# 读取端同时接受 v1/v2：老库仍然可用，只是没有本机安装记录带来的跨位置信息。
READABLE_SCHEMA_VERSIONS = (1, SCHEMA_VERSION)

# 安全等级：识别身份 ≠ 允许清理。
SAFETY_CACHE = "cache_removable"
SAFETY_PROTECTED = "protected_readonly"
SAFETY_FORBIDDEN = "forbidden"
SAFETY_PENDING = "pending_verification"
SAFETY_VALUES = (SAFETY_CACHE, SAFETY_PROTECTED, SAFETY_FORBIDDEN, SAFETY_PENDING)

# 现有 JSON schema 的 type ⇄ 数据库安全等级。
JSON_TYPE_TO_SAFETY = {"cache": SAFETY_CACHE, "protected": SAFETY_PROTECTED,
                       "forbidden": SAFETY_FORBIDDEN}
SAFETY_TO_JSON_TYPE = {SAFETY_CACHE: "cache", SAFETY_PROTECTED: "protected",
                       SAFETY_FORBIDDEN: "forbidden", SAFETY_PENDING: "protected"}

PATH_KINDS = ("cache", "config", "data", "chat", "documents", "install",
              "system", "driver", "oem", "program", "log")

SOURCE_JSON = "json"
SOURCE_PRESET = "preset"
SOURCE_USER = "user"

# 只有"名字本身就是纯缓存"的目录才允许从数据库导出为可清理规则。
# 现有 JSON 里的规则已人工核验，豁免这个白名单（见 export_rule_type）。
CACHE_LEAF_ALLOWLIST = frozenset({
    "browsermetrics", "cache", "cache2", "caches", "cache storage", "cbs", "cer",
    "code cache", "download", "effect", "gpucache", "gpu cache", "grshadercache",
    "graphitedawncache", "jumplisticons", "media cache", "media cache files",
    "prefetch", "shader-cache", "shadercache", "shader cache", "startupcache",
    "temp", "thumbnails", "typesupport", "web services", "webcache", "inetcache",
    "htmlcache", "appcache", "dawncache", "dawn webgpu cache", "npm-cache",
    "pip cache", "v3-cache", "gocache", "modcache", "wheels", "packages",
})

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS software (
    software_id TEXT PRIMARY KEY,
    name_zh     TEXT NOT NULL,
    name_en     TEXT NOT NULL DEFAULT '',
    vendor      TEXT NOT NULL DEFAULT '',
    publisher   TEXT NOT NULL DEFAULT '',
    category    TEXT NOT NULL DEFAULT '',
    package_ids TEXT NOT NULL DEFAULT '',
    confidence  INTEGER NOT NULL DEFAULT 0,
    source      TEXT NOT NULL DEFAULT 'preset',
    note        TEXT NOT NULL DEFAULT '',
    rule_version TEXT NOT NULL DEFAULT '',
    updated_at  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS path_rule (
    rule_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    software_id   TEXT NOT NULL REFERENCES software(software_id) ON DELETE CASCADE,
    path_template TEXT NOT NULL,
    path_kind     TEXT NOT NULL DEFAULT 'data',
    safety        TEXT NOT NULL DEFAULT 'pending_verification',
    label         TEXT NOT NULL DEFAULT '',
    priority      INTEGER NOT NULL DEFAULT 50,
    scope         TEXT NOT NULL DEFAULT 'user',
    exclude       TEXT NOT NULL DEFAULT '',
    evidence      TEXT NOT NULL DEFAULT '',
    verified      INTEGER NOT NULL DEFAULT 0,
    source        TEXT NOT NULL DEFAULT 'preset',
    updated_at    TEXT NOT NULL DEFAULT '',
    UNIQUE (software_id, path_template)
);

CREATE TABLE IF NOT EXISTS protect_pattern (
    pattern TEXT PRIMARY KEY,
    note    TEXT NOT NULL DEFAULT '',
    source  TEXT NOT NULL DEFAULT 'json'
);

CREATE TABLE IF NOT EXISTS alias (
    token       TEXT NOT NULL,
    software_id TEXT NOT NULL REFERENCES software(software_id) ON DELETE CASCADE,
    origin      TEXT NOT NULL DEFAULT 'derived',
    PRIMARY KEY (token, software_id)
);

CREATE INDEX IF NOT EXISTS idx_path_rule_software ON path_rule(software_id);
CREATE INDEX IF NOT EXISTS idx_path_rule_safety   ON path_rule(safety);
CREATE INDEX IF NOT EXISTS idx_path_rule_template ON path_rule(path_template);
CREATE INDEX IF NOT EXISTS idx_path_rule_kind     ON path_rule(path_kind);
CREATE INDEX IF NOT EXISTS idx_software_name      ON software(name_zh);
CREATE INDEX IF NOT EXISTS idx_software_category  ON software(category);
CREATE INDEX IF NOT EXISTS idx_alias_software     ON alias(software_id);
"""

# ---------------------------------------------------------------------------
# v2：软件实体（身份证据）与本机足迹清单
# ---------------------------------------------------------------------------
# 设计约束（务必保持）：
# * ``footprint`` 只回答“这个软件的哪些位置在本机存在”，**不授予删除权限**；
#   真正能不能删仍然由 ``path_rule.safety`` 与主程序的保护模式决定。
# * ``policy`` 只有 ``readonly`` / ``removable`` 两档，``removable`` 只能来自
#   已核验的缓存规则，绝不由安装记录推断。
_SCHEMA_V2_SQL = """
CREATE TABLE IF NOT EXISTS identity_evidence (
    evidence_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    software_id    TEXT NOT NULL,
    evidence_type  TEXT NOT NULL DEFAULT '',
    evidence_value TEXT NOT NULL DEFAULT '',
    confidence     INTEGER NOT NULL DEFAULT 0,
    source         TEXT NOT NULL DEFAULT '',
    collected_at   TEXT NOT NULL DEFAULT '',
    UNIQUE (software_id, evidence_type, evidence_value)
);

CREATE TABLE IF NOT EXISTS footprint (
    path         TEXT NOT NULL,
    software_id  TEXT NOT NULL,
    path_kind    TEXT NOT NULL DEFAULT 'data',
    policy       TEXT NOT NULL DEFAULT 'readonly',
    confidence   INTEGER NOT NULL DEFAULT 0,
    evidence     TEXT NOT NULL DEFAULT '',
    exists_flag  INTEGER NOT NULL DEFAULT 1,
    size_bytes   INTEGER NOT NULL DEFAULT -1,
    updated_at   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (path, software_id)
);

CREATE INDEX IF NOT EXISTS idx_footprint_software ON footprint(software_id);
CREATE INDEX IF NOT EXISTS idx_footprint_path     ON footprint(path);
CREATE INDEX IF NOT EXISTS idx_evidence_software  ON identity_evidence(software_id);
"""

# v2 给 software 表补的列；SQLite 不支持 ADD COLUMN IF NOT EXISTS，按表结构检查后逐列加。
_SOFTWARE_V2_COLUMNS = (
    ("install_location", "TEXT NOT NULL DEFAULT ''"),
    ("uninstall_string", "TEXT NOT NULL DEFAULT ''"),
    ("quiet_uninstall_string", "TEXT NOT NULL DEFAULT ''"),
    ("appx_family", "TEXT NOT NULL DEFAULT ''"),
    ("version", "TEXT NOT NULL DEFAULT ''"),
    ("identity_source", "TEXT NOT NULL DEFAULT ''"),
)


# ---------------------------------------------------------------------------
# 复用主程序实现（延迟导入，避免循环依赖）
# ---------------------------------------------------------------------------
def _app():
    """延迟导入主程序模块，复用它的路径展开与保护判断，避免出现两套实现。"""
    import main as app
    return app


def expand_template(raw):
    """展开路径模板；不可用时返回空串（该条规则作废）。"""
    try:
        return _app().expand_rule_path(raw)
    except Exception:
        try:
            return ntpath.normpath(os.path.expandvars(raw.strip()))
        except Exception:
            return ""


def _protected_checker(pattern_list):
    """用主程序既有的 protect_patterns 实现构造一个受保护判断函数。"""
    rules = _app().SoftwareRules([], list(pattern_list), source="<db-protect>")
    return rules.is_protected


# ---------------------------------------------------------------------------
# 连接与初始化
# ---------------------------------------------------------------------------
def database_candidates(explicit=None):
    """数据库候选路径：显式路径 > EXE 同级目录 > 打包内置资源目录。"""
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    try:
        for directory in _app().runtime_resource_dirs():
            candidate = Path(directory) / DB_FILENAME
            if candidate not in candidates:
                candidates.append(candidate)
    except Exception:
        pass
    return candidates


def found_database(explicit=None):
    """返回第一个真实存在的数据库路径，没有则返回 None。"""
    for candidate in database_candidates(explicit):
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def user_rules_candidate():
    """用户自定义规则文件的位置：优先 EXE 同级，不可写时用用户数据目录。"""
    try:
        dirs = _app().runtime_resource_dirs()
    except Exception:
        dirs = []
    for directory in dirs:
        candidate = Path(directory) / USER_RULES_FILENAME
        if os.access(str(directory), os.W_OK):
            return candidate
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or tempfile.gettempdir()
    return Path(base) / "LocalDiskAnalyzer" / USER_RULES_FILENAME


def connect(db_path, create=False, readonly=False):
    """打开数据库；readonly=True 时禁止写入（预置库只读加载）。"""
    path = str(db_path)
    if not create and not os.path.isfile(path):
        raise FileNotFoundError(path)
    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if readonly:
        # 用 query_only 而不是 URI 上的 mode=ro：路径里带空格/中文时 URI 会打开失败。
        conn.execute("PRAGMA query_only = ON")
    return conn


def _table_columns(conn, table):
    """表已存在时返回列名集合；表不存在返回空集合。"""
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.DatabaseError:
        return set()


def _apply_v2(conn):
    """把库升级到 v2：追加足迹/证据表，并给 software 补可选列（幂等）。"""
    conn.executescript(_SCHEMA_V2_SQL)
    columns = _table_columns(conn, "software")
    for name, ddl in _SOFTWARE_V2_COLUMNS:
        if name not in columns:
            conn.execute(f"ALTER TABLE software ADD COLUMN {name} {ddl}")
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()


def initialize_schema(conn):
    """幂等初始化/迁移：0 建库，1 升级到 2，已是当前版本时沿用。"""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        return version
    if version > SCHEMA_VERSION:
        raise ValueError(f"数据库 schema 版本 {version} 高于本程序支持的 {SCHEMA_VERSION}")
    if version == 0:
        conn.executescript(_SCHEMA_SQL)
    _apply_v2(conn)
    return SCHEMA_VERSION


def _set_meta(conn, **items):
    for key, value in items.items():
        conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, str(value)))


def _upsert_software(conn, entry, rule_version=""):
    conn.execute(
        """INSERT INTO software(software_id, name_zh, name_en, vendor, publisher, category,
                                package_ids, confidence, source, note, rule_version, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(software_id) DO UPDATE SET
             name_zh=excluded.name_zh, name_en=excluded.name_en, vendor=excluded.vendor,
             publisher=excluded.publisher, category=excluded.category,
             package_ids=excluded.package_ids, confidence=excluded.confidence,
             source=excluded.source, note=excluded.note,
             rule_version=excluded.rule_version, updated_at=excluded.updated_at""",
        (entry["software_id"], entry["name_zh"], entry.get("name_en", ""),
         entry.get("vendor", ""), entry.get("publisher", ""), entry.get("category", ""),
         entry.get("package_ids", ""), int(entry.get("confidence") or 0),
         entry.get("source") or SOURCE_PRESET, entry.get("note", ""),
         entry.get("rule_version", rule_version), entry.get("updated_at", "")))


def _upsert_path_rule(conn, software_id, path, **extra):
    conn.execute(
        """INSERT INTO path_rule(software_id, path_template, path_kind, safety, label,
                                 priority, scope, exclude, evidence, verified, source, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(software_id, path_template) DO UPDATE SET
             path_kind=excluded.path_kind, safety=excluded.safety, label=excluded.label,
             priority=excluded.priority, scope=excluded.scope, exclude=excluded.exclude,
             evidence=excluded.evidence, verified=excluded.verified,
             source=excluded.source, updated_at=excluded.updated_at""",
        (software_id, path, extra.get("path_kind", "data"), extra.get("safety", SAFETY_PENDING),
         extra.get("label", ""), int(extra.get("priority") or 50), extra.get("scope", "user"),
         extra.get("exclude", ""), extra.get("evidence", ""), 1 if extra.get("verified") else 0,
         extra.get("source") or SOURCE_PRESET, extra.get("updated_at", "")))


def _derive_aliases(software_id, entry):
    """从 id/英文名/包标识派生弱匹配 token（仅作候选提示，永不授权清理）。"""
    tokens = set()
    for raw in (software_id, entry.get("name_en", "")) + tuple(
            (entry.get("package_ids") or "").replace(";", ",").split(",")):
        token = str(raw or "").strip().lower()
        if not token:
            continue
        tokens.add(token)
        for part in token.replace("_", " ").replace("-", " ").split():
            if len(part) >= 4 and part.isascii() and part.isalpha():
                tokens.add(part)
    tokens.discard("")
    return tokens


# ---------------------------------------------------------------------------
# 导入：现有 JSON schema 与新增种子数据
# ---------------------------------------------------------------------------
def import_rules_document(conn, data, source=SOURCE_JSON, rule_version="", updated_at=""):
    """导入现有 software_rules.json（保持原字段含义与安全等级）。"""
    stats = {"software": 0, "paths": 0, "protect": 0, "skipped": 0}
    if not isinstance(data, dict):
        raise ValueError("规则文件根节点必须是对象")
    for rule in data.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        software_id = str(rule.get("id") or "").strip()
        name_zh = str(rule.get("software") or "").strip()
        if not software_id or not name_zh:
            stats["skipped"] += 1
            continue
        _upsert_software(conn, {
            "software_id": software_id, "name_zh": name_zh,
            "source": source, "rule_version": rule_version, "updated_at": updated_at,
            "note": str(rule.get("note") or ""),
        }, rule_version)
        stats["software"] += 1
        for token in rule.get("aliases") or []:
            if isinstance(token, str) and token.strip():
                conn.execute("INSERT OR REPLACE INTO alias(token, software_id, origin) VALUES(?,?,?)",
                             (token.strip(), software_id, "explicit"))
        for entry in rule.get("paths") or []:
            if not isinstance(entry, dict):
                stats["skipped"] += 1
                continue
            template = str(entry.get("path") or "").strip()
            kind = str(entry.get("type") or "").strip().lower()
            if not template or kind not in JSON_TYPE_TO_SAFETY:
                stats["skipped"] += 1
                continue
            _upsert_path_rule(conn, software_id, template,
                              path_kind="cache" if kind == "cache" else kind,
                              safety=JSON_TYPE_TO_SAFETY[kind],
                              label=str(entry.get("label") or ""),
                              evidence="由现有 software_rules.json 导入（已人工核验）",
                              # JSON 里的规则是本项目原先人工核验过的，导入后保持原语义。
                              verified=1, source=source)
            stats["paths"] += 1
    for pattern in data.get("protect_patterns") or []:
        pattern = str(pattern).strip()
        if not pattern:
            continue
        conn.execute("INSERT INTO protect_pattern(pattern, note, source) VALUES(?,?,?) "
                     "ON CONFLICT(pattern) DO UPDATE SET note=excluded.note, source=excluded.source",
                     (pattern, "由现有 software_rules.json 导入", source))
        stats["protect"] += 1
    conn.commit()
    return stats


def import_seed_document(conn, data, source=SOURCE_PRESET, rule_version="", updated_at=""):
    """导入新增的软件识别种子数据（software[] 结构）。"""
    stats = {"software": 0, "paths": 0, "skipped": 0}
    if not isinstance(data, dict):
        raise ValueError("种子文件根节点必须是对象")
    rule_version = rule_version or str(data.get("rules_version") or "")
    updated_at = updated_at or str(data.get("updated_at") or "")
    for entry in data.get("software") or []:
        if not isinstance(entry, dict):
            stats["skipped"] += 1
            continue
        software_id = str(entry.get("software_id") or "").strip().lower()
        name_zh = str(entry.get("name_zh") or "").strip()
        if not software_id or not name_zh:
            stats["skipped"] += 1
            continue
        _upsert_software(conn, {**entry, "software_id": software_id, "name_zh": name_zh,
                                "source": source, "rule_version": rule_version,
                                "updated_at": updated_at}, rule_version)
        stats["software"] += 1
        for token in entry.get("aliases") or []:
            if isinstance(token, str) and token.strip():
                conn.execute("INSERT OR REPLACE INTO alias(token, software_id, origin) VALUES(?,?,?)",
                             (token.strip(), software_id, "explicit"))
        for token in _derive_aliases(software_id, entry):
            conn.execute("INSERT OR IGNORE INTO alias(token, software_id, origin) "
                         "VALUES(?,?,?)", (token, software_id, "derived"))
        for path in entry.get("paths") or []:
            if not isinstance(path, dict):
                stats["skipped"] += 1
                continue
            template = str(path.get("path") or "").strip()
            safety = str(path.get("safety") or "").strip().lower()
            if not template or safety not in SAFETY_VALUES:
                stats["skipped"] += 1
                continue
            kind = str(path.get("kind") or "data").strip().lower()
            _upsert_path_rule(conn, software_id, template,
                              path_kind=kind if kind in PATH_KINDS else "data",
                              safety=safety, label=str(path.get("label") or ""),
                              priority=int(path.get("priority") or 50),
                              scope=str(path.get("scope") or "user"),
                              exclude=str(path.get("exclude") or ""),
                              evidence=str(path.get("evidence") or ""),
                              verified=1 if path.get("verified") else 0,
                              source=source)
            stats["paths"] += 1
    conn.commit()
    return stats


def import_file(conn, path, kind, source=None, rule_version="", updated_at=""):
    """读取一个 JSON 文件并导入（kind 为 'rules' 或 'seed'）。"""
    with open(path, "r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    source = source or (SOURCE_JSON if kind == "rules" else SOURCE_PRESET)
    if kind == "rules":
        return import_rules_document(conn, data, source, rule_version, updated_at)
    return import_seed_document(conn, data, source, rule_version, updated_at)


def build_database(target, rules_json=None, seed_json=None, logger=None):
    """构建/刷新数据库：先写临时库再原子替换，失败不会破坏旧库。

    可重复执行：唯一约束 + UPSERT 保证重复导入不会产生重复规则。
    """
    import logging
    log = logger or logging.getLogger(__name__)
    app = _app()
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_path = tempfile.mkstemp(prefix=".lda_db_", suffix=".tmp", dir=str(target.parent))
    os.close(handle)
    summary = {"software": 0, "paths": 0, "protect": 0, "skipped": 0, "sources": []}
    conn = None
    try:
        conn = sqlite3.connect(temp_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        initialize_schema(conn)
        json_path = Path(rules_json) if rules_json else next(
            (d / app.RULES_FILENAME for d in app.runtime_resource_dirs()
             if (d / app.RULES_FILENAME).is_file()), None)
        if json_path and Path(json_path).is_file():
            with open(json_path, "r", encoding="utf-8-sig") as fh:
                doc = json.load(fh)
            stats = import_rules_document(conn, doc, SOURCE_JSON,
                                         rule_version=str(doc.get("schema_version") or ""))
            summary["sources"].append(f"{json_path}({stats['software']} 条软件 / {stats['paths']} 条路径)")
            for key in ("software", "paths", "protect", "skipped"):
                summary[key] += stats.get(key, 0)
        seed_path = Path(seed_json) if seed_json else Path(__file__).resolve().parent / SEED_FILENAME
        if seed_path.is_file():
            stats = import_seed_document(conn, json.loads(seed_path.read_text(encoding="utf-8-sig")))
            summary["sources"].append(f"{seed_path.name}({stats['software']} 条软件 / "
                                     f"{stats['paths']} 条路径)")
            for key in ("software", "paths", "skipped"):
                summary[key] += stats.get(key, 0)
        counts = {"software": conn.execute("SELECT COUNT(*) FROM software").fetchone()[0],
                  "paths": conn.execute("SELECT COUNT(*) FROM path_rule").fetchone()[0]}
        _set_meta(conn, db_version=SCHEMA_VERSION, schema_version=SCHEMA_VERSION,
                  rules_version=_rules_version(seed_path),
                  updated_at=_file_date(seed_path), software_count=counts["software"],
                  rule_count=counts["paths"], built_by="software_db.build_database")
        conn.commit()
        conn.close()
        conn = None
        os.replace(temp_path, str(target))
    except Exception:
        # 失败时关掉连接再删临时文件（Windows 上占用的文件删不掉），
        # 现有数据库原封不动，不影响旧库与 JSON。
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise
    summary.update(query_stats(target))
    summary["bytes"] = os.path.getsize(target)
    log.info("识别数据库已构建：%s（软件 %d 条 / 路径 %d 条 / %s）",
             target, summary["software"], summary["paths"], summary["bytes"])
    return summary


def _rules_version(seed_path):
    try:
        data = json.loads(Path(seed_path).read_text(encoding="utf-8-sig"))
        return str(data.get("rules_version") or "")
    except Exception:
        return ""


def _file_date(path):
    try:
        from datetime import date
        return date.fromtimestamp(os.path.getmtime(path)).isoformat()
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# 读取规则（运行时）
# ---------------------------------------------------------------------------
def cache_path_problem(expanded_path, source=None):
    """可清理路径的机械复核：返回拒绝原因，通过则返回 None。

    与现有 JSON 规则保持一致：允许中间层出现 ``*``（如 ``User Data\\*\\Cache``，
    Chrome/Edge 的缓存就是这样声明的），但
      * 禁止 ``**`` 多层通配符（会吞掉任意深度，无法判定边界）；
      * 末级目录名必须是确定的、且在缓存白名单里的名字（不能是通配符）；
      * 通配符之前必须至少有两个确定的目录分量，挡掉 ``X:\\*\\Cache`` 这类过宽匹配；
      * 至少三层分量，挡掉盘符根和一级目录。
    ``source == SOURCE_JSON`` 时豁免白名单（现有 JSON 规则是人工核验过的）。
    """
    parts = [p for p in expanded_path.replace("/", "\\").split("\\") if p]
    if len(parts) < _app().MIN_CLEANUP_DEPTH:
        return f"路径层数不足（至少需要 {_app().MIN_CLEANUP_DEPTH} 层分量）"
    if any(part == "**" for part in parts):
        return "可清理路径不得使用 ** 多层通配符"
    leaf = parts[-1].strip().lower()
    if "*" in leaf:
        return "可清理路径的末级目录名不能是通配符"
    if source != SOURCE_JSON and leaf not in CACHE_LEAF_ALLOWLIST:
        return f"叶子名“{leaf}”不是公认的缓存目录名"
    literal = 0
    for part in parts[:-1]:
        if "*" in part:
            break
        literal += 1
    if literal < 2:
        return "通配符之前缺少足够的确定目录层级"
    return None


def classify_export(expanded_path, safety, verified, source, is_protected):
    """把数据库安全等级映射成主程序既有的 JSON type，并给出降级原因。

    识别可以放宽，删除权限绝不放宽：``cache_removable`` 之外一律导出为
    ``protected``；即便标了 ``cache_removable``，还需要已核验、通过
    ``cache_path_problem`` 的机械复核、且不与 ``protect_patterns`` 冲突，
    否则同样降级。

    返回 ``(导出的 type, 降级原因)``；只有"声明可清理却被降级"时原因才非空。
    """
    if safety == SAFETY_FORBIDDEN:
        return "forbidden", ""
    if safety != SAFETY_CACHE:
        # protected_readonly / pending_verification：身份已知，但不可清理。
        return "protected", ""
    if not verified:
        return "protected", "声明可清理但未标记为已核验"
    problem = cache_path_problem(expanded_path, source)
    if problem:
        return "protected", problem
    if is_protected(expanded_path):
        return "protected", "命中 protect_patterns"
    return "cache", ""


def export_rule_type(expanded_path, safety, verified, source, is_protected):
    """只需要导出类型时的便捷包装。"""
    return classify_export(expanded_path, safety, verified, source, is_protected)[0]


def load_rules(db_path=None, logger=None):
    """读取数据库并转换成主程序既有的规则结构。

    返回 ``(rules, protect_patterns, info)``；数据库不可用时返回
    ``(None, None, info)``，由调用方回退到 JSON 识别逻辑。
    """
    import logging
    log = logger or logging.getLogger(__name__)
    info = {"path": "", "software": 0, "paths": 0, "cache": 0, "protect": 0,
            "rules_version": "", "updated_at": "", "error": ""}
    candidate = found_database(db_path)
    if candidate is None:
        info["error"] = "未找到数据库"
        return None, None, info
    info["path"] = str(candidate)
    conn = None
    try:
        conn = connect(candidate, readonly=True)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version not in READABLE_SCHEMA_VERSIONS:
            raise ValueError(f"schema 版本不匹配：库为 {version}，程序支持 {SCHEMA_VERSION}")
        _require_tables(conn)
        app = _app()
        patterns = [row["pattern"] for row in
                    conn.execute("SELECT pattern FROM protect_pattern ORDER BY pattern")]
        if not patterns:
            patterns = list(app.DEFAULT_PROTECT_PATTERNS)
        info["protect"] = len(patterns)
        is_protected = _protected_checker(patterns)
        rows = conn.execute(
            """SELECT s.software_id, s.name_zh, s.name_en, s.vendor, s.publisher,
                      s.category, s.note,
                      r.path_template, r.path_kind, r.safety,
                      r.label, r.evidence, r.verified, r.source
                 FROM path_rule r JOIN software s ON s.software_id = r.software_id
                ORDER BY r.priority DESC, s.software_id, r.path_template""")
        grouped = {}
        for row in rows:
            expanded = expand_template(row["path_template"])
            if not expanded:
                continue                      # 变量未知/相对路径：规则作废
            kind = export_rule_type(expanded, row["safety"], row["verified"],
                                    row["source"], is_protected)
            # [说明文案] 复用库里已有的字段：条目标签 + 该路径的存在依据/保护原因。
            entry = {"path": expanded, "type": kind,
                     "label": str(row["label"] or "").strip(),
                     "note": str(row["evidence"] or "").strip()}
            bucket = grouped.setdefault(row["software_id"],
                                       {"id": row["software_id"],
                                        "software": row["name_zh"], "paths": [],
                                        # [中文显示名] 库里已有的类别用于给纯英文
                                        # 产品名补一句准确的中文说明（见 software_display_name）。
                                        "category": str(row["category"] or "").strip(),
                                        "vendor": str(row["vendor"] or "").strip(),
                                        "publisher": str(row["publisher"] or "").strip(),
                                        "description": str(row["note"] or "").strip(),
                                        "note": str(row["note"] or "").strip(),
                                        "aliases": [str(row["name_en"] or "").strip()]
                                                   if str(row["name_en"] or "").strip() else []})
            known = {item["path"] for item in bucket["paths"]}
            if expanded in known:             # 同一路径不重复计数
                continue
            bucket["paths"].append(entry)
            info["paths"] += 1
            if kind == "cache":
                info["cache"] += 1
        # Only curated whole-name aliases are identities. Derived tokens such as
        # "games", "client", "office" are deliberately excluded.
        has_aliases = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alias'").fetchone()
        for row in (conn.execute("SELECT token, software_id FROM alias WHERE origin='explicit'") if has_aliases else ()):
            bucket = grouped.get(row["software_id"])
            if bucket is not None and row["token"] not in bucket["aliases"]:
                bucket["aliases"].append(row["token"])
        rules = [bucket for bucket in grouped.values() if bucket["paths"]]
        info["software"] = len(rules)
        meta = {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")}
        info["rules_version"] = meta.get("rules_version", "")
        info["updated_at"] = meta.get("updated_at", "")
        if not rules:
            raise ValueError("数据库中没有可用路径规则")
        log.info("已加载识别数据库：%s（软件 %d 条 / 路径规则 %d 条，其中可清理 %d 条）",
                 candidate, info["software"], info["paths"], info["cache"])
        return rules, patterns, info
    except Exception as exc:
        info["error"] = f"{type(exc).__name__}: {exc}"
        log.warning("识别数据库不可用，回退到 JSON 规则：%s（%s）", candidate, info["error"])
        return None, None, info
    finally:
        if conn is not None:
            conn.close()


def _require_tables(conn):
    found = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    missing = {"meta", "software", "path_rule", "protect_pattern"} - found
    if missing:
        raise ValueError("数据库缺少数据表：" + "、".join(sorted(missing)))


# ---------------------------------------------------------------------------
# 统计、校验与离线诊断
# ---------------------------------------------------------------------------
def query_stats(db_path):
    """实际查询得到的软件数、规则数与安全等级分布（不做任何估算）。"""
    conn = connect(db_path, readonly=True)
    try:
        _require_tables(conn)
        stats = {
            "software": conn.execute("SELECT COUNT(*) FROM software").fetchone()[0],
            "paths": conn.execute("SELECT COUNT(*) FROM path_rule").fetchone()[0],
            "protect": conn.execute("SELECT COUNT(*) FROM protect_pattern").fetchone()[0],
            "aliases": conn.execute("SELECT COUNT(*) FROM alias").fetchone()[0],
            "by_safety": {row["safety"]: row["n"] for row in conn.execute(
                "SELECT safety, COUNT(*) AS n FROM path_rule GROUP BY safety")},
            "by_kind": {row["path_kind"]: row["n"] for row in conn.execute(
                "SELECT path_kind, COUNT(*) AS n FROM path_rule GROUP BY path_kind")},
            "by_category": {row["category"]: row["n"] for row in conn.execute(
                "SELECT category, COUNT(*) AS n FROM software GROUP BY category")},
        }
        stats["cache_exportable"] = conn.execute(
            "SELECT COUNT(*) FROM path_rule WHERE safety=? AND verified=1",
            (SAFETY_CACHE,)).fetchone()[0]
        if os.path.isfile(str(db_path)):
            stats["bytes"] = os.path.getsize(str(db_path))
    finally:
        conn.close()
    return stats


def validate_database(db_path=None):
    """完整性/schema/重复/无效路径/缺少安全等级/未知 software_id 检查。"""
    problems = []
    candidate = found_database(db_path)
    if candidate is None:
        return [f"未找到数据库文件（候选：{', '.join(str(p) for p in database_candidates(db_path))}）"]
    try:
        conn = connect(candidate, readonly=True)
    except Exception as exc:
        return [f"数据库无法打开：{type(exc).__name__}: {exc}"]
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if str(result).lower() != "ok":
            problems.append(f"完整性检查未通过：{result}")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            problems.append(f"schema 版本为 {version}，程序期望 {SCHEMA_VERSION}")
        try:
            _require_tables(conn)
        except ValueError as exc:
            problems.append(str(exc))
            return problems
        orphans = conn.execute(
            "SELECT COUNT(*) FROM path_rule r LEFT JOIN software s "
            "ON s.software_id = r.software_id WHERE s.software_id IS NULL").fetchone()[0]
        if orphans:
            problems.append(f"{orphans} 条路径规则引用了不存在的 software_id")
        bad_safety = conn.execute(
            "SELECT COUNT(*) FROM path_rule WHERE safety IS NULL OR safety='' OR safety NOT IN "
            "({})".format(",".join("?" * len(SAFETY_VALUES))), SAFETY_VALUES).fetchone()[0]
        if bad_safety:
            problems.append(f"{bad_safety} 条路径规则缺少合法安全等级")
        bad_kind = conn.execute(
            "SELECT COUNT(*) FROM path_rule WHERE path_kind IS NULL OR path_kind=''").fetchone()[0]
        if bad_kind:
            problems.append(f"{bad_kind} 条路径规则缺少目录性质（path_kind）")
        duplicates = conn.execute(
            "SELECT software_id, path_template, COUNT(*) AS n FROM path_rule "
            "GROUP BY software_id, path_template HAVING n > 1").fetchall()
        if duplicates:
            problems.append(f"{len(duplicates)} 组重复路径规则")
        no_path = conn.execute(
            "SELECT COUNT(*) FROM software s LEFT JOIN path_rule r "
            "ON r.software_id = s.software_id WHERE r.rule_id IS NULL").fetchone()[0]
        if no_path:
            problems.append(f"{no_path} 条软件没有任何路径规则")
        patterns = [row["pattern"] for row in conn.execute("SELECT pattern FROM protect_pattern")]
        if not patterns:
            problems.append("缺少 protect_patterns：保护模式不能为空")
        is_protected = _protected_checker(patterns)
        app = _app()
        flat = conn.execute(
            """SELECT s.software_id, s.name_zh, r.path_template, r.safety, r.verified, r.source
                 FROM path_rule r JOIN software s ON s.software_id = r.software_id""").fetchall()
        cache_rows = 0
        for row in flat:
            expanded = expand_template(row["path_template"])
            if not expanded:
                problems.append(f"无效路径（变量未知或非绝对路径）：{row['software_id']}"
                                f" → {row['path_template']}")
                continue
            kind, reason = classify_export(expanded, row["safety"], row["verified"],
                                           row["source"], is_protected)
            if row["safety"] == SAFETY_CACHE and reason:
                # 声明要清理却被安全降级：必须让规则维护者看到，而不是悄悄跳过。
                problems.append(f"声明可清理但已安全降级（{reason}）：{row['software_id']}"
                                f" → {row['path_template']}")
            if kind != "cache":
                continue
            cache_rows += 1
            # 兜底自检：导出成可清理的路径必须满足全部硬性约束。
            lowered = expanded.lower()
            components = app.path_components(expanded)
            if lowered.endswith("\\appdata") or lowered.endswith("\\users"):
                problems.append(f"可清理路径过于宽泛：{expanded}")
            if ntpath.basename(expanded.rstrip("\\")).lower() not in CACHE_LEAF_ALLOWLIST \
                    and row["source"] != SOURCE_JSON:
                problems.append(f"可清理路径的叶子名不在缓存白名单：{expanded}")
            if len(components) < app.MIN_CLEANUP_DEPTH:
                problems.append(f"可清理路径层数不足：{expanded}")
        if cache_rows == 0:
            problems.append("没有任何可清理路径规则（cache_removable + 已核验）")
    finally:
        conn.close()
    return problems


def hint_for(path_or_word, limit=5):
    """弱匹配候选提示：只用于告诉用户"疑似什么软件"，永不授权清理。"""
    candidate = found_database()
    if candidate is None:
        return []
    token = ntpath.basename(str(path_or_word).rstrip("\\/")).strip().lower()
    if not token:
        return []
    conn = None
    try:
        conn = connect(candidate, readonly=True)
        _require_tables(conn)
        rows = conn.execute(
            """SELECT s.software_id, s.name_zh, s.category, a.token
                 FROM alias a JOIN software s ON s.software_id = a.software_id
                WHERE a.token = ? LIMIT ?""", (token, limit)).fetchall()
        return [{"software_id": row["software_id"], "name_zh": row["name_zh"],
                 "category": row["category"], "token": row["token"]} for row in rows]
    except Exception:
        return []
    finally:
        if conn is not None:
            conn.close()


def explain(path, deep=False):
    """离线解释一个目录/文件：规则命中、保护状态、弱匹配候选、未匹配原因。"""
    app = _app()
    rules, patterns, info = load_rules()
    if rules is None:
        # 数据库不可用：仍然给出 JSON/兜底规则下的解释，不报错退出。
        rules, patterns = [], list(app.DEFAULT_PROTECT_PATTERNS)
    merged = app.SoftwareRules(rules or [], patterns or app.DEFAULT_PROTECT_PATTERNS,
                              source=info.get("path", ""))
    target = ntpath.normpath(str(path))
    matched = merged.match_dir(target)
    report = {
        "path": target,
        "protected": merged.is_protected(target),
        "matched_rule": None,
        "identity": "",
        "safety": "",
        "clearable": False,
        "reason": "",
        "candidates": hint_for(target),
        "rules_source": info.get("path", ""),
        "rules_error": info.get("error", ""),
    }
    if matched is None:
        report["reason"] = ("没有任何路径规则命中该目录：按“{}”处理，默认受保护、不参与清理。"
                            .format(app.UNKNOWN_SOFTWARE))
    else:
        report["matched_rule"] = matched["root"]
        report["identity"] = matched["software"]
        report["safety"] = app.PATH_TYPE_LABELS.get(matched["type"], matched["type"])
        declared = merged.declared_cache_root(target)
        report["clearable"] = declared is not None and not merged.is_protected(target)
        if report["protected"]:
            report["reason"] = "命中 protect_patterns：即使同时命中缓存规则也禁止清理。"
        elif declared is None:
            report["reason"] = ("命中的不是“正好这层”的缓存根目录（可能是缓存根下面的"
                                "子目录，或规则类型不是缓存），因此不能作为清理目标。")
        else:
            report["reason"] = "命中规则声明的缓存根，且未被保护模式拦截，可作为清理候选。"
    if deep and os.path.isdir(target):
        report["scan"] = _scan_summary(target)
    return report


def _scan_summary(directory):
    """复用主程序的遍历实现，给出未知目录的大小与文件/目录概况。"""
    import queue as queue_module
    import threading
    app = _app()
    out = queue_module.Queue()
    try:
        app.scandir_walk(directory, threading.Event(), out, rules=app.SoftwareRules([], []))
        # 遍历期间会推送进度事件，只取最后那条结果事件。
        result = None
        while True:
            try:
                event = out.get_nowait()
            except queue_module.Empty:
                break
            if event.get("type") in ("finished", "failed", "cancelled"):
                result = event
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    if result is None:
        return {"error": "遍历没有返回结果"}
    return {"bytes": result.get("total_bytes", 0), "files": result.get("files", 0),
            "dirs": result.get("dirs", 0), "top_files": result.get("top_files", [])[:10],
            "errors": result.get("errors", {})}


def db_protect_patterns():
    """读取数据库里的保护模式（不可用时返回空列表）。"""
    candidate = found_database()
    if candidate is None:
        return []
    conn = None
    try:
        conn = connect(candidate, readonly=True)
        _require_tables(conn)
        return [row["pattern"] for row in conn.execute("SELECT pattern FROM protect_pattern")]
    except Exception:
        return []
    finally:
        if conn is not None:
            conn.close()


def effective_protect_patterns(user_patterns=()):
    """用户规则生效时的保护模式全集：默认 + 数据库 + 用户自定义（只增不减）。"""
    app = _app()
    merged = list(app.DEFAULT_PROTECT_PATTERNS)
    for item in list(db_protect_patterns()) + list(user_patterns):
        text = str(item or "").strip()
        if text and text not in merged:
            merged.append(text)
    return merged


# ---------------------------------------------------------------------------
# 用户自定义规则（未知目录学习入口的落盘部分）
# ---------------------------------------------------------------------------
def _load_user_document(path):
    if not os.path.isfile(str(path)):
        return {"schema_version": 1, "meta": {"description": "本地自定义识别规则（用户维护，"
                                               "升级不会覆盖）"},
                "protect_patterns": [], "rules": []}
    with open(path, "r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("user_rules.json 根节点必须是对象")
    data.setdefault("rules", [])
    data.setdefault("protect_patterns", [])
    return data


def learn_path(target_path, name_zh, software_id=None, allow_cache=False,
               user_rules_path=None):
    """把一个未知目录登记为用户自定义规则（默认 protected_readonly）。

    用户确认归属只表示"这是什么软件"，不代表允许删除：必须显式 allow_cache
    且通过安全校验（层数、叶子名白名单、不与保护模式冲突）才会写成可清理。
    """
    app = _app()
    target = ntpath.normpath(str(target_path))
    if not os.path.isdir(target):
        return False, f"目录不存在或不是目录：{target}", []
    name_zh = str(name_zh or "").strip()
    if not name_zh:
        return False, "必须提供软件中文名称", []
    sid = (software_id or "").strip() or "user_" + "".join(
        ch if ch.isalnum() else "_" for ch in name_zh.lower()).strip("_")
    user_path = Path(user_rules_path) if user_rules_path else user_rules_candidate()
    data = _load_user_document(user_path)
    protect = [str(p) for p in (data.get("protect_patterns") or [])]
    is_protected = _protected_checker(effective_protect_patterns(protect))
    notes = []
    kind = "protected"
    if is_protected(target):
        notes.append("命中 protect_patterns，保持保护状态（用户规则不能覆盖系统保护规则）。")
    elif allow_cache:
        leaf = ntpath.basename(target.rstrip("\\")).lower()
        depth = len(app.path_components(target))
        if leaf not in CACHE_LEAF_ALLOWLIST:
            notes.append(f"叶子名“{leaf}”不在缓存白名单内，已按受保护写入；"
                         "确认是纯缓存后可手工改为 cache。")
        elif depth < app.MIN_CLEANUP_DEPTH:
            notes.append("路径层数过少，已按受保护写入，避免误删用户目录。")
        else:
            kind = "cache"
            notes.append("已按可清理写入（仅清理该目录内部，目录本身保留）。")
    else:
        notes.append("默认写成受保护：确认它确实是纯缓存后再单独授权清理。")
    rules = data["rules"]
    bucket = next((item for item in rules
                   if isinstance(item, dict) and str(item.get("id") or "") == sid), None)
    if bucket is None:
        bucket = {"id": sid, "software": name_zh, "paths": []}
        rules.append(bucket)
    paths = bucket.setdefault("paths", [])
    if any(str(item.get("path") or "") == target for item in paths if isinstance(item, dict)):
        return False, f"该目录已存在于用户规则中：{target}", notes
    paths.append({"path": target, "type": kind, "label": "用户登记"})
    user_path.parent.mkdir(parents=True, exist_ok=True)
    with open(user_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    return True, f"已写入用户规则：{user_path}", notes


# ---------------------------------------------------------------------------
# v2：足迹清单的读写
# ---------------------------------------------------------------------------
def footprint_database_path():
    """本机足迹库的位置：写在用户数据目录，而不是随程序分发的识别库。

    足迹是“这台机器上装了什么”的快照，和预置识别库（软件知识）性质不同：
    混在一起会让分发包被本机数据污染，重装后还会残留旧机器的记录。
    """
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or tempfile.gettempdir()
    return Path(base) / "LocalDiskAnalyzer" / "footprint.db"


def _resolve_for_write(db_path, create):
    """定位可写数据库：显式路径就只用它，绝不悄悄回退到随程序分发的识别库。"""
    if db_path:
        path = Path(db_path)
        if path.is_file():
            return path
        if not create:
            return None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
        return path
    return found_database(None)


def ensure_schema(db_path=None, create=False):
    """尽力把库升级到当前 schema；只读/无权限/缺失时返回 False，不抛异常。

    主程序启动时调用一次即可：老库升级后既能继续按路径规则识别，也能存放
    本机安装记录；升级失败不影响任何现有功能。
    """
    candidate = _resolve_for_write(db_path, create)
    if candidate is None:
        return False
    conn = None
    try:
        conn = connect(candidate, create=create, readonly=False)
        initialize_schema(conn)
        return True
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def save_footprint(db_path, software_rows, footprint_rows, evidence_rows, logger=None,
                   create=False):
    """保存一次采集结果：软件实体、足迹路径、身份证据。

    以 ``software_id`` 为单位**整体替换**足迹与证据，避免卸载后残留旧位置；
    只写元数据，不写任何文件内容。失败返回 (False, 原因)，绝不抛给调用方。
    ``create=True`` 时允许在显式路径上新建库（用于用户数据目录里的足迹库）。
    """
    import logging
    log = logger or logging.getLogger(__name__)
    candidate = _resolve_for_write(db_path, create)
    if candidate is None:
        return False, "未找到数据库"
    conn = None
    try:
        conn = connect(candidate, create=create, readonly=False)
        initialize_schema(conn)
        software_ids = sorted({str(row.get("software_id") or "").strip()
                               for row in software_rows or [] if row.get("software_id")})
        software_ids += sorted({str(row.get("software_id") or "").strip()
                                for row in footprint_rows or [] if row.get("software_id")})
        software_ids = sorted({item for item in software_ids if item})
        with conn:                      # 单事务：要么全写入，要么全回滚
            for software_id in software_ids:
                conn.execute("DELETE FROM footprint WHERE software_id=?", (software_id,))
                conn.execute("DELETE FROM identity_evidence WHERE software_id=?", (software_id,))
            for row in software_rows or []:
                conn.execute(
                    """INSERT INTO software(software_id, name_zh, name_en, vendor, publisher,
                                            category, package_ids, confidence, source, note,
                                            rule_version, updated_at, install_location,
                                            uninstall_string, quiet_uninstall_string,
                                            appx_family, version, identity_source)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(software_id) DO UPDATE SET
                         name_zh=excluded.name_zh,
                         name_en=COALESCE(NULLIF(excluded.name_en,''), software.name_en),
                         publisher=COALESCE(NULLIF(excluded.publisher,''), software.publisher),
                         category=COALESCE(NULLIF(excluded.category,''), software.category),
                         install_location=excluded.install_location,
                         uninstall_string=excluded.uninstall_string,
                         quiet_uninstall_string=excluded.quiet_uninstall_string,
                         appx_family=COALESCE(NULLIF(excluded.appx_family,''), software.appx_family),
                         version=COALESCE(NULLIF(excluded.version,''), software.version),
                         identity_source=excluded.identity_source,
                         updated_at=excluded.updated_at""",
                    (row.get("software_id", ""), row.get("name_zh") or row.get("software_id", ""),
                     row.get("name_en", ""), row.get("vendor", ""), row.get("publisher", ""),
                     row.get("category", ""), row.get("package_ids", ""),
                     int(row.get("confidence") or 0), row.get("source") or "discovered",
                     row.get("note", ""), row.get("rule_version", ""), row.get("updated_at", ""),
                     row.get("install_location", ""), row.get("uninstall_string", ""),
                     row.get("quiet_uninstall_string", ""), row.get("appx_family", ""),
                     row.get("version", ""), row.get("identity_source", "")))
            for row in evidence_rows or []:
                conn.execute(
                    """INSERT OR REPLACE INTO identity_evidence
                       (software_id, evidence_type, evidence_value, confidence, source, collected_at)
                       VALUES(?,?,?,?,?,?)""",
                    (row.get("software_id", ""), row.get("evidence_type", ""),
                     row.get("evidence_value", ""), int(row.get("confidence") or 0),
                     row.get("source", ""), row.get("collected_at", "")))
            for row in footprint_rows or []:
                conn.execute(
                    """INSERT OR REPLACE INTO footprint
                       (path, software_id, path_kind, policy, confidence, evidence,
                        exists_flag, size_bytes, updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (row.get("path", ""), row.get("software_id", ""),
                     row.get("path_kind", "data"), row.get("policy", "readonly"),
                     int(row.get("confidence") or 0), row.get("evidence", ""),
                     1 if row.get("exists", True) else 0,
                     int(row.get("size_bytes", -1)), row.get("updated_at", "")))
        return True, ""
    except Exception as exc:
        log.warning("写入本机足迹失败：%s", exc)
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def load_footprint(db_path=None, logger=None):
    """读取上次采集的足迹，返回 ``{software_id: {...}}``；库或表缺失时返回空字典。"""
    candidate = found_database(db_path)
    if candidate is None:
        return {}
    conn = None
    try:
        conn = connect(candidate, readonly=True)
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "footprint" not in tables:
            return {}
        meta = {}
        meta_columns = _table_columns(conn, "software")
        extra = ""
        if "install_location" in meta_columns:
            extra = (", install_location, uninstall_string, quiet_uninstall_string, "
                     "appx_family, version")
        for row in conn.execute("SELECT software_id, name_zh, name_en, publisher, "
                                "confidence, source, note" + extra + " FROM software"):
            item = {"software_id": row["software_id"], "name": row["name_zh"],
                    "name_en": row["name_en"], "publisher": row["publisher"],
                    "confidence": int(row["confidence"] or 0), "source": row["source"],
                    "note": row["note"], "paths": []}
            for key in ("install_location", "uninstall_string", "quiet_uninstall_string",
                        "appx_family", "version"):
                item[key] = row[key] if key in row.keys() else ""
            meta[row["software_id"]] = item
        for row in conn.execute("SELECT path, software_id, path_kind, policy, confidence, "
                                "evidence, exists_flag, size_bytes FROM footprint"):
            bucket = meta.setdefault(row["software_id"], {"software_id": row["software_id"],
                                                          "name": row["software_id"],
                                                          "paths": []})
            bucket["paths"].append({"path": row["path"], "kind": row["path_kind"],
                                    "policy": row["policy"],
                                    "confidence": int(row["confidence"] or 0),
                                    "evidence": row["evidence"],
                                    "exists": bool(row["exists_flag"]),
                                    "size_bytes": int(row["size_bytes"])})
        return meta
    except Exception as exc:
        (logger or __import__("logging").getLogger(__name__)).warning(
            "读取本机足迹失败：%s", exc)
        return {}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# 命令行：构建 / 校验 / 统计 / 解释 / 学习
# ---------------------------------------------------------------------------
def _print_stats(stats, path):
    print(f"数据库：{path}")
    print(f"软件数：{stats['software']}")
    print(f"路径规则数：{stats['paths']}")
    print(f"保护模式数：{stats['protect']}")
    print(f"弱匹配别名数：{stats['aliases']}")
    print(f"其中可导出为可清理的规则：{stats['cache_exportable']}")
    print(f"文件大小：{stats.get('bytes', 0):,} 字节")
    print("按安全等级：" + "，".join(f"{k}={v}" for k, v in sorted(stats["by_safety"].items())))
    print("按目录性质：" + "，".join(f"{k}={v}" for k, v in sorted(stats["by_kind"].items())))
    print("按类别：" + "，".join(f"{k or '未分类'}={v}" for k, v in
                                sorted(stats["by_category"].items(), key=lambda x: -x[1])))


def cli(argv=None):
    import argparse
    parser = argparse.ArgumentParser(
        description="本地软件识别数据库管理工具（全程离线，不联网、不上传任何信息）")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--build", action="store_true", help="从 JSON 与种子数据重建数据库（原子替换）")
    action.add_argument("--validate", action="store_true", help="校验数据库完整性与规则安全性")
    action.add_argument("--stats", action="store_true", help="输出实际统计（软件数/规则数/大小）")
    action.add_argument("--explain", metavar="PATH", help="解释某个目录/文件为何（未）被识别")
    action.add_argument("--learn", metavar="PATH", help="把未知目录登记为用户自定义规则")
    parser.add_argument("--db", help="数据库路径（默认 EXE 同级 software_database.db）")
    parser.add_argument("--json", dest="json_path", help="现有规则 JSON 路径")
    parser.add_argument("--seed", help="种子数据 JSON 路径")
    parser.add_argument("--name", help="--learn 时的软件中文名称")
    parser.add_argument("--id", dest="software_id", help="--learn 时的稳定 software_id")
    parser.add_argument("--allow-cache", action="store_true",
                        help="--learn 时申请把该目录标为可清理（仍需通过安全校验）")
    parser.add_argument("--user-rules", help="用户规则文件路径")
    parser.add_argument("--deep", action="store_true", help="--explain 时附带目录大小与文件概况")
    args = parser.parse_args(argv)
    logging_setup()

    if args.build:
        target = args.db or (Path(_app().app_dir()) / DB_FILENAME)
        summary = build_database(target, args.json_path, args.seed)
        print(f"已构建：{target}")
        print("来源：" + "；".join(summary["sources"]))
        _print_stats(summary, target)
        return 0
    if args.validate:
        problems = validate_database(args.db)
        target = found_database(args.db) or args.db or "（默认位置）"
        if problems:
            print(f"校验未通过（{len(problems)} 项）：")
            for item in problems:
                print(f"  - {item}")
            return 1
        stats = query_stats(target)
        print(f"校验通过：{target}")
        print(f"软件 {stats['software']} 条 / 路径规则 {stats['paths']} 条 / "
              f"保护模式 {stats['protect']} 条 / {stats.get('bytes', 0):,} 字节")
        return 0
    if args.stats:
        target = found_database(args.db)
        if target is None:
            print("未找到数据库：" + "，".join(str(p) for p in database_candidates(args.db)))
            return 1
        _print_stats(query_stats(target), target)
        return 0
    if args.explain:
        report = explain(args.explain, deep=args.deep)
        print(f"路径：{report['path']}")
        print(f"识别结果：{report['identity'] or '（未识别）'}")
        print(f"命中规则：{report['matched_rule'] or '（无）'}")
        print(f"保护状态：{'受 protect_patterns 保护' if report['protected'] else '未命中保护模式'}")
        print(f"安全等级：{report['safety'] or '未知'}")
        print(f"可清理：{'是' if report['clearable'] else '否'}")
        print(f"原因：{report['reason']}")
        print(f"规则来源：{report['rules_source'] or '（JSON）'} "
              f"{report['rules_error'] and '（数据库不可用：' + report['rules_error'] + '）'}")
        if report["candidates"]:
            print("弱匹配候选（仅提示，绝不授权清理）：")
            for item in report["candidates"]:
                print(f"  - {item['name_zh']}（{item['software_id']}，token={item['token']}）")
        if report.get("scan"):
            scan = report["scan"]
            print(f"目录概况：{scan.get('bytes', 0):,} 字节 / {scan.get('files', 0)} 个文件 / "
                  f"{scan.get('dirs', 0)} 个目录")
        return 0
    if args.learn:
        ok, message, notes = learn_path(args.learn, args.name, args.software_id,
                                       args.allow_cache, args.user_rules)
        print(message)
        for note in notes:
            print(f"  · {note}")
        return 0 if ok else 1
    return 2


def logging_setup():
    try:
        _app().configure_logging()
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(cli())
