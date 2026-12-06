# -*- coding: utf-8 -*-
"""English replacements for functions whose text is built at runtime.

Appended to the end of the translated ``main.py``: Python resolves module-level
names at call time, so later definitions simply take over.
"""


def software_description(rule, entity=None):
    rule = rule or {}
    entity = entity or {}
    text = str(rule.get("description") or rule.get("note") or "").strip()
    if text:
        return text
    name = software_display_name(rule) or str(entity.get("name") or "This app")
    publisher = str(rule.get("publisher") or entity.get("publisher") or "").strip().rstrip(".")
    source = str(entity.get("source") or "").lower()
    if source in ("steam", "epic"):
        platform = "Steam" if source == "steam" else "Epic Games"
        return f"{name}: a game recognised from the {platform} local install manifest."
    if publisher and not any("一" <= ch <= "鿿" for ch in publisher):
        return f"{name} — published by {publisher}."
    return f"{name} — installed app, settings and data folders."


def _clearable_note(detail, blocked_bytes, software_note="", path_note=""):
    if not detail:
        return "Cache cleanable"
    top_size, _top_entry = detail[0]
    text = f"Temporary cache used by this app: {format_size(top_size)}"
    if len(detail) > 1:
        text += " across several folders"
    if blocked_bytes > 0:
        text += f" (plus {format_size(blocked_bytes)} of protected content, not counted)"
    return f"{text}. Settings, chat history and documents are never touched."


def _protected_note(rule, detail, kind):
    parts = []
    if kind == "forbidden":
        parts.append("System, driver or anti-cheat data — never deleted")
    else:
        parts.append("User settings, documents or app data — read-only, never cleaned")
    if detail:
        top_size, _top_entry = detail[0]
        parts.append(f"{format_size(top_size)} stored here")
    parts.append(f"{SAFETY_LABELS[kind]} · recognition only")
    return "; ".join(parts)


def _software_report_rows(view):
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
            details.append(f"<li>{html.escape(format_size(blocked))} · protected / not cleanable"
                           " (already included in the total)</li>")
        if row.get("roots"):
            shown = ", ".join(f"<code>{html.escape(str(path))}</code>"
                              for path in row["roots"][:20])
            more = f", plus {len(row['roots']) - 20:,} more not listed" if len(row["roots"]) > 20 else ""
            details.append(f"<li>Cache roots matched in this scan ({len(row['roots']):,}): {shown}{more}</li>")
        if not details:
            details.append("<li>No path details (this is the unidentified summary row)</li>")
        out.append("<tr class=\"sw-paths\"><td colspan=\"3\"><ul>"
                   + "".join(details) + "</ul></td></tr>")
    return "".join(out)


def _unknown_report_sections(view):
    summary = view["unknown"]
    if not summary or not summary.get("bytes"):
        return ("<section><h2>Unidentified items</h2><p class=\"muted\">Nothing unidentified in this scan."
                "</p></section>", "")
    largest = "".join(
        "<tr><td>{}</td><td>{:,}</td><td>{}</td></tr>".format(
            html.escape(format_size(int(item["bytes"]))), int(item["files"]),
            html.escape(str(item["path"])))
        for item in summary.get("largest", []))
    names = ", ".join(f"{html.escape(str(name))} ({int(count):,})"
                      for name, count in summary.get("dir_names", []))
    exts = ", ".join(f"{html.escape(str(ext))} {html.escape(format_size(int(size)))}"
                     for ext, size in summary.get("extensions", []))
    reasons = "".join(
        "<tr><td>{}</td><td>{}</td></tr>".format(html.escape(str(item["reason"])),
                                                html.escape(str(item["detail"])))
        for item in summary.get("reasons", []))
    block = f"""<section><h2>Unidentified items</h2>
<p class="muted">Unidentified size {html.escape(format_size(int(summary["bytes"])))},
{float(summary.get("share", 0)) * 100:.1f}% of scanned, {int(summary.get("files", 0)):,} files;
{int(summary.get("top_dirs", 0)):,} unidentified groups with {int(summary.get("dirs", 0)):,} subfolders.
Unidentified content stays protected and is never cleaned.</p>
<h3>Why they did not match</h3><table><thead><tr><th>Reason</th><th>Measured</th></tr></thead><tbody>{reasons}</tbody></table>
<h3>Largest unidentified folders (top {len(summary.get("largest", []))})</h3>
<table><thead><tr><th>Size</th><th>Files</th><th>Folder</th></tr></thead><tbody>{largest}</tbody></table>
<h3>Most common unidentified folder names</h3><p class="muted">{names or "none"}</p>
<h3>Unidentified file extensions (by size, top {len(summary.get("extensions", []))})</h3><p class="muted">{exts or "none"}</p>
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
    large_count = int(result.get("large_files", len(top_files)))
    root = html.escape(str(result.get("root", "")))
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
    error_rows = [f"<tr><td>{html.escape(str(k))}</td><td>{int(v):,}</td></tr>"
                  for k, v in sorted(errors.items(), key=lambda x: -x[1])]
    accounted_note = ("Totals check: cleanable {} + protected {} + unidentified {} = {}, "
                      "{} the scanned size.").format(
        html.escape(format_size(view["clearable_bytes"])),
        html.escape(format_size(view["blocked_bytes"])),
        html.escape(format_size(view["unknown_bytes"])),
        html.escape(format_size(view["accounted_bytes"])),
        "matching" if view["accounted_bytes"] == view["total_bytes"] else
        f"NOT matching, difference {html.escape(format_size(view['accounted_bytes'] - view['total_bytes']))}")
    scope_section = "<section><h2>What was scanned</h2><ul>" + "".join(
        "<li><code>" + html.escape(str(path)) + "</code></li>"
        for path in result.get("traversal_roots", result.get("roots", [result.get("root", "")]))
    ) + "</ul><p>Extra locations that could not be scanned: " + str(int(result.get("failed_extra_roots", 0))) + "</p></section>"
    software_section = f"""<section><h2>Software &amp; content ({view["known_count"]:,} entries, largest first)</h2>
<p class="muted">Several folders of the same app are merged into one row; images, videos and documents that belong to no app are grouped by content type
({len(view["rows"]):,} rows including the unidentified summary). Each row lists its per-path breakdown below. Cleanup permission is decided separately:
unknown or low-confidence folders stay protected and are never cleaned. This table, the app window and the summary above all use the same data.</p>
<table><thead><tr><th>Total size</th><th>Software / folder</th><th>Details</th></tr></thead>
<tbody>{_software_report_rows(view)}</tbody></table></section>""" if view["rows"] else ""
    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Disk analysis report</title><style>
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
<h1>Disk analysis report</h1><div class="meta">Generated: {html.escape(str(result.get("finished_at","")))} · Scan root: {root}</div>
<div class="grid">
<div class="card"><div class="muted">Scan status</div><div class="metric">{state}</div></div>
<div class="card"><div class="muted">Files scanned</div><div class="metric">{int(result.get("files",0)):,}</div></div>
<div class="card"><div class="muted">Folders visited</div><div class="metric">{int(result.get("dirs",0)):,}</div></div>
<div class="card"><div class="muted">Logical size</div><div class="metric">{format_size(total)}</div></div>
<div class="card"><div class="muted">Elapsed</div><div class="metric">{float(result.get("elapsed",0)):.1f} s</div></div>
<div class="card"><div class="muted">Large files (≥100 MB)</div><div class="metric">{large_count:,}</div><div class="muted">only the largest {len(top_files):,} are listed below</div></div>
<div class="card"><div class="muted">Grouped entries</div><div class="metric">{view["known_count"]:,}</div><div class="muted">plus the unidentified summary</div></div>
<div class="card"><div class="muted">Identified size</div><div class="metric">{format_size(view["known_bytes"])}</div><div class="muted">cleanable {format_size(view["clearable_bytes"])} ({view["clearable_count"]:,} entries)</div></div>
<div class="card"><div class="muted">Unidentified</div><div class="metric">{format_size(view["unknown_bytes"])}</div><div class="muted">{float(view["unknown"].get("share", 0)) * 100:.1f}% · {int(view["unknown"].get("files", 0)):,} files</div></div>
</div>
<div class="notice">Note: this is the logical size of files that were successfully visited and classified; it is not the same as the disk usage Windows reports. Protected system folders, exclusive files and unreadable items may be missing. Everything here comes from a local scan only.<br>{accounted_note}</div>
{scope_section}
{software_section}
{unknown_section}
<section><h2>By category</h2><table><thead><tr><th>Category</th><th>Size</th><th>Share</th><th>Preview</th></tr></thead><tbody>{''.join(rows)}</tbody></table></section>
<section><h2>Largest files (the {REPORT_TOP_N} largest ≥100 MB)</h2><table><thead><tr><th>Size</th><th>Category</th><th>Full path</th></tr></thead><tbody>{''.join(file_rows) or '<tr><td colspan="3">No matching files</td></tr>'}</tbody></table></section>
<section><h2>By extension (top 30)</h2><table><thead><tr><th>Extension</th><th>Size</th></tr></thead><tbody>{''.join(ext_rows) or '<tr><td colspan="2">No data</td></tr>'}</tbody></table></section>
<section><h2>Errors and skipped items</h2><table><thead><tr><th>Type</th><th>Count</th></tr></thead><tbody>{''.join(error_rows) or '<tr><td colspan="2">No scan errors recorded</td></tr>'}</tbody></table></section>
<footer>Local Disk Analyzer {APP_VERSION} · read-only scan · category rules are heuristics, for disk-space analysis only.</footer>
</main></body></html>"""
    target_path = Path(target)
    payload = doc.encode("utf-8", "backslashreplace")
    fd, tmp_path = _create_beside(target_path)
    if fd is None:
        logging.warning("could not create a temp report file, writing in place: %s", target, exc_info=True)
        _write_in_place(target_path, payload)
        return
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        try:
            os.replace(tmp_path, target_path)
            return
        except OSError:
            logging.warning("could not replace the report atomically: %s", target, exc_info=True)
        _write_in_place(target_path, payload)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                logging.warning("temp report file not removed: %s", tmp_path, exc_info=True)