# -*- coding: utf-8 -*-
"""English data layer for software_db: English names, no Chinese note/label text.

Appended to the translated copy of ``software_db.py`` so that ``load_rules``
returns English display names. Safety classification is untouched — it still
comes from the original ``export_rule_type`` / ``classify_export``.
"""

_NAME_FIX = {
    "谷歌 Chrome 浏览器（Google Chrome）": "Google Chrome",
    "微软 Edge 浏览器（Microsoft Edge）": "Microsoft Edge",
    "火狐浏览器（Mozilla Firefox）": "Mozilla Firefox",
    "Adobe 创意软件（Photoshop/PS、Premiere Pro/PR、AE 等）": "Adobe Creative Cloud apps",
    "欧特克 Autodesk 桌面产品（AutoCAD/Revit/3ds Max 等）": "Autodesk desktop apps",
    "微信（WeChat）": "WeChat",
    "腾讯 QQ": "QQ",
    "剪映（JianyingPro / CapCut）": "JianyingPro / CapCut",
}


import re as _re

_ASCII_RUN = _re.compile(r"[A-Za-z][A-Za-z0-9 .&+'/-]{1,}")


def _english_name(row):
    name_en = str(row["name_en"] or "").strip()
    if name_en:
        return name_en
    name_zh = str(row["name_zh"] or "").strip()
    if name_zh in _NAME_FIX:
        return _NAME_FIX[name_zh]
    # 中文名里常带着英文品牌（微信（WeChat）、腾讯 QQ、NVIDIA（…））
    runs = [run.strip(" .-+&'/") for run in _ASCII_RUN.findall(name_zh)]
    runs = [run for run in runs if len(run) >= 2]
    if runs:
        return max(runs, key=len)
    return name_zh


def load_rules(db_path=None, logger=None):
    import logging
    log = logger or logging.getLogger(__name__)
    info = {"path": "", "software": 0, "paths": 0, "cache": 0, "protect": 0,
            "rules_version": "", "updated_at": "", "error": ""}
    candidate = found_database(db_path)
    if candidate is None:
        info["error"] = "database not found"
        return None, None, info
    info["path"] = str(candidate)
    conn = None
    try:
        conn = connect(candidate, readonly=True)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            raise ValueError(f"schema version mismatch: {version} vs {SCHEMA_VERSION}")
        _require_tables(conn)
        app = _app()
        patterns = [row["pattern"] for row in
                    conn.execute("SELECT pattern FROM protect_pattern ORDER BY pattern")]
        if not patterns:
            patterns = list(app.DEFAULT_PROTECT_PATTERNS)
        info["protect"] = len(patterns)
        is_protected = _protected_checker(patterns)
        rows = conn.execute(
            """SELECT s.software_id, s.name_zh, s.name_en, s.publisher,
                      r.path_template, r.path_kind, r.safety, r.verified, r.source
                 FROM path_rule r JOIN software s ON s.software_id = r.software_id
                ORDER BY r.priority DESC, s.software_id, r.path_template""").fetchall()
        grouped = {}
        for row in rows:
            expanded = expand_template(row["path_template"])
            if not expanded:
                continue
            kind = export_rule_type(expanded, row["safety"], row["verified"],
                                    row["source"], is_protected)
            entry = {"path": expanded, "type": kind, "label": "", "note": ""}
            name = _english_name(row)
            publisher = str(row["publisher"] or "").strip().rstrip(".")
            has_cjk = any("一" <= ch <= "鿿" for ch in publisher)
            note = (f"{name} — published by {publisher}."
                    if publisher and not has_cjk else "")
            bucket = grouped.setdefault(row["software_id"],
                                        {"id": row["software_id"],
                                         "software": name,
                                         "display_name_zh": name,
                                         "category": "", "note": note,
                                         "publisher": str(row["publisher"] or "").strip(),
                                         "aliases": [], "paths": []})
            known = {item["path"] for item in bucket["paths"]}
            if expanded in known:
                continue
            bucket["paths"].append(entry)
            info["paths"] += 1
            if kind == "cache":
                info["cache"] += 1
        rules = [bucket for bucket in grouped.values() if bucket["paths"]]
        info["software"] = len(rules)
        meta = {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")}
        info["rules_version"] = meta.get("rules_version", "")
        info["updated_at"] = meta.get("updated_at", "")
        if not rules:
            raise ValueError("no usable path rules in the database")
        log.info("recognition database loaded: %s (%d apps / %d paths, %d cleanable)",
                 candidate, info["software"], info["paths"], info["cache"])
        return rules, patterns, info
    except Exception as exc:
        info["error"] = f"{type(exc).__name__}: {exc}"
        log.warning("recognition database unavailable, falling back to JSON rules: %s (%s)",
                    candidate, info["error"])
        return None, None, info
    finally:
        if conn is not None:
            conn.close()