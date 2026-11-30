"""按《修复3.md》§3 的命名风格，为预置软件条目补中文正式名称/常用简称。

- 只改显示层字段 ``name_zh``：规则 id（software_id）、路径模板、安全等级、
  ``verified`` 等一律不动，因此匹配、归集、清理权限完全不变。
- 幂等：重复执行只会报告“已一致”，不会产生重复条目或追加内容。
- 不改 ``software_rules.json``，也不碰用户数据库/用户规则。
用法：python merge_display_names.py [--check]
"""
import io
import json
import os
import sys

PROJ = os.path.dirname(os.path.abspath(__file__))
SEED = os.path.join(PROJ, "software_seed.json")

PATCH_VERSION = "2026.10.3"

# 命名依据：《修复3.md》§3.1 的风格示例 + Adobe/微软/暴雪等厂商的正式中文名。
# 只写“能确认对应哪个具体产品”的条目；不确定的一律留给程序按库里已有的中文类别
# 兜底显示成“英文名（中文类别）”，不做猜测。
NAME_ZH = {
    # —— 通讯社交（§3.1 明确列出）
    "tencent_wechat_data": "微信（WeChat）客户端数据",
    "tencent_qq_client": "腾讯 QQ（QQ NT）客户端数据",
    "wecom": "企业微信（WeCom）",
    "dingtalk": "钉钉（DingTalk）",
    "feishu": "飞书（Lark）",
    # —— 微软办公与邮件（§3.1 明确列出）
    "microsoft_office": "微软 Office（办公套件）",
    "microsoft_365_c2r": "微软 Microsoft 365 应用版（即点即用更新）",
    "microsoft_outlook_classic": "微软 Outlook 经典版（邮件客户端）",
    "microsoft_outlook_new": "微软 Outlook 新版（邮件客户端）",
    # —— Adobe 创意软件（§3.1 的 PS / PR 风格，简称取自国内通用叫法）
    "adobe_photoshop": "Adobe Photoshop（PS）",
    "adobe_premiere_pro": "Adobe Premiere Pro（PR）",
    "adobe_after_effects": "Adobe After Effects（AE）",
    "adobe_illustrator": "Adobe Illustrator（AI）",
    "adobe_lightroom_classic": "Adobe Lightroom Classic（LR）",
    "adobe_indesign": "Adobe InDesign（ID）",
    "adobe_audition": "Adobe Audition（AU）",
    "adobe_animate": "Adobe Animate（AN）",
    "adobe_media_encoder": "Adobe Media Encoder（ME）",
    "adobe_dreamweaver": "Adobe Dreamweaver（DW）",
    "adobe_bridge": "Adobe Bridge（BR）",
    "adobe_acrobat": "Adobe Acrobat（PDF 编辑）",
    "adobe_acrobat_reader": "Adobe Acrobat Reader（PDF 阅读器）",
    # —— CAD / 三维（§3.1 明确列出）
    "autodesk_desktop": "欧特克 Autodesk 桌面产品（AutoCAD/Revit/3ds Max 等）",
    # —— 显卡与驱动
    "nvidia_app_data": "英伟达应用（NVIDIA App）与覆盖层数据",
    "nvidia_driver_cache": "英伟达显卡驱动着色器缓存（NVIDIA）",
    # —— 游戏平台与客户端
    "battle_net": "暴雪战网（Battle.net）",
    "pubg_tslgame": "PUBG（绝地求生）",
    "ea_app": "EA App（艺电游戏平台）",
    "ubisoft_connect": "Ubisoft Connect（育碧游戏平台）",
    "rockstar_launcher": "Rockstar Games Launcher（R 星游戏平台）",
    "wargaming_game_center": "Wargaming Game Center（战争三部曲游戏平台）",
    # —— 开发工具（§3.1 明确列出 VS Code / Node.js / npm）
    "vscode": "Visual Studio Code（VS Code）",
    "npm": "npm（Node.js 包管理器）",
    "yarn": "Yarn（Node.js 包管理器）",
    "bun": "Bun（JavaScript 运行时）",
    "conda": "conda（Anaconda / Miniconda 环境管理器）",
    "pip": "pip（Python 包管理器）",
}


def main():
    check = "--check" in sys.argv
    with io.open(SEED, encoding="utf-8") as handle:
        data = json.load(handle)
    software = data["software"]
    by_id = {item["software_id"]: item for item in software}
    missing = [sid for sid in NAME_ZH if sid not in by_id]
    if missing:
        print("以下 software_id 不在预置数据里（未做任何修改）：" + "、".join(missing))
        return 1
    changed, same = [], []
    for sid, name in NAME_ZH.items():
        item = by_id[sid]
        if item.get("name_zh") == name:
            same.append(sid)
            continue
        changed.append((sid, item.get("name_zh"), name))
        item["name_zh"] = name
    print(f"计划更新中文显示名：{len(NAME_ZH)} 条｜需修改 {len(changed)} 条｜已一致 {len(same)} 条")
    for sid, before, after in changed:
        print(f"  {sid}: {before} -> {after}")
    if check:
        print("（--check：未写入文件）")
        return 0
    if not changed:
        print("已是最新，无需写入。")
        return 0
    data["rules_version"] = PATCH_VERSION
    data["updated_at"] = "2026-10-26"
    meta = data.setdefault("meta", {})
    meta["display_names_2026_10"] = (
        "按《修复3.md》§3 的中文命名风格更新显示层 name_zh（微信/QQ/企业微信/钉钉/飞书/"
        "微软 Office 与 Outlook/Adobe 全家桶/Autodesk/NVIDIA/暴雪战网/PUBG/VS Code/npm 等）。"
        "只影响显示，software_id、路径规则与安全等级均未改动；规则库没有对应中文产品的条目，"
        "由程序按库里已有的中文类别显示为“英文名（中文类别）”。")
    tmp = SEED + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp, SEED)
    print(f"已写入 {SEED}")
    return 0


if __name__ == "__main__":
    sys.exit(main())