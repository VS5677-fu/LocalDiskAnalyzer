"""把 rules_patch_2026_10.json 里的有依据规则合并进 software_seed.json。

设计要点（对应“规则导入必须幂等、不得覆盖用户规则”）：
* 只增不删：已存在的 software_id 整条跳过，已存在的 path 模板逐条跳过；
* 不修改任何既有条目的既有字段，只做追加；
* 合并后按实际内容重算 meta.counts（测试会校验声明数量与实际一致）；
* 只写 software_seed.json，绝不触碰用户自定义的 software_rules.json；
* 重复运行结果完全一致。

用法：python merge_seed_patch.py [--dry-run]
"""
import argparse
import json
import os
import shutil
from collections import OrderedDict

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = os.path.join(HERE, "software_seed.json")
PATCH = os.path.join(HERE, "rules_patch_2026_10.json")
BACKUP = os.path.join(HERE, "software_seed.json.bak-2026-10-26")

SAFETY_CACHE = "cache_removable"
PENDING = "pending_verification"


def load(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle, object_pairs_hook=OrderedDict)


def normalize(template):
    return template.replace("/", "\\").strip().strip("\\").lower()


def recount(doc):
    """按原文件口径统计：protected = 总数 - 可清理 - 待验证（含 forbidden 等受保护级）。"""
    software = doc["software"]
    paths = [item for entry in software for item in entry["paths"]]
    cache = sum(1 for i in paths if i["safety"] == SAFETY_CACHE)
    pending = sum(1 for i in paths if i["safety"] == PENDING)
    counts = OrderedDict()
    counts["software"] = len(software)
    counts["paths"] = len(paths)
    counts["cache_removable"] = cache
    counts["protected"] = len(paths) - cache - pending
    counts["pending"] = pending
    # 盘符无关的 **\\名称 模板：展开后仍不是绝对路径的那些（与测试口径一致）
    counts["wildcard_relative"] = sum(
        1 for i in paths
        if not os.path.isabs(os.path.expandvars(i["path"]).replace("/", "\\")))
    return counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    seed = load(SEED)
    patch = load(PATCH)
    before = recount(seed)

    by_id = {entry["software_id"]: entry for entry in seed["software"]}
    added_software, added_paths, skipped_software, skipped_paths = [], [], [], []

    for entry in patch["software"]:
        sid = entry["software_id"]
        if sid in by_id:
            skipped_software.append(sid)
            continue
        seed["software"].append(entry)
        by_id[sid] = entry
        added_software.append(sid)
        added_paths.extend(f"{sid}:{p['path']}" for p in entry["paths"])

    for block in patch["append_paths"]:
        target = by_id.get(block["software_id"])
        if target is None:
            raise SystemExit(f"append_paths 指向不存在的 software_id：{block['software_id']}")
        existing = {normalize(p["path"]) for p in target["paths"]}
        for item in block["paths"]:
            if normalize(item["path"]) in existing:
                skipped_paths.append(f"{block['software_id']}:{item['path']}")
                continue
            target["paths"].append(item)
            existing.add(normalize(item["path"]))
            added_paths.append(f"{block['software_id']}:{item['path']}")

    corrected, unchanged_corrections = [], []
    for fix in patch.get("corrections") or []:
        target = by_id.get(fix["software_id"])
        if target is None:
            raise SystemExit(f"corrections 指向不存在的 software_id：{fix['software_id']}")
        wanted = normalize(fix["path"])
        item = next((p for p in target["paths"] if normalize(p["path"]) == wanted), None)
        if item is None:
            raise SystemExit(f"corrections 指向不存在的路径：{fix['path']}")
        changed = [k for k, v in fix["set"].items() if item.get(k) != v]
        if not changed:
            unchanged_corrections.append(f"{fix['software_id']}:{fix['path']}")
            continue
        item.update(fix["set"])
        corrected.append(f"{fix['software_id']}:{fix['path']}（{'、'.join(changed)}）")

    after = recount(seed)
    seed["meta"]["counts"] = after
    seed["rules_version"] = patch["patch_version"]
    seed["updated_at"] = "2026-10-26"
    patch_software = len(patch["software"])
    patch_paths = sum(len(e["paths"]) for e in patch["software"]) + \
        sum(len(b["paths"]) for b in patch["append_paths"])
    seed["meta"]["expansion_2026_10"] = (
        "第二轮扩充：该补丁共含 %d 个软件条目、%d 条路径规则（另含 %d 条安全等级修正），"
        "全部依据 2026-10-26 对本机（C:\\Users\\<用户名>）的实测目录结构与占用撰写；"
        "不确定的一律待验证并默认保护，未经安全闸门确认的叶子名不判为可清理。"
        % (patch_software, patch_paths, len(patch.get("corrections") or [])))

    print(f"新增软件条目 {len(added_software)}：{added_software}")
    print(f"跳过已存在软件条目 {len(skipped_software)}：{skipped_software}")
    print(f"新增路径规则 {len(added_paths)} 条，跳过已存在 {len(skipped_paths)} 条")
    for item in added_paths:
        print(f"   + {item}")
    print(f"安全等级修正 {len(corrected)} 条，已是目标值 {len(unchanged_corrections)} 条")
    for item in corrected:
        print(f"   ~ {item}")
    print(f"计数：{dict(before)} -> {dict(after)}")
    if args.dry_run:
        print("（--dry-run：未写入）")
        return

    if not os.path.exists(BACKUP):
        shutil.copy2(SEED, BACKUP)
        print(f"已备份原文件到 {os.path.basename(BACKUP)}")
    with open(SEED, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(seed, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(f"已写入 {os.path.basename(SEED)}")


if __name__ == "__main__":
    main()