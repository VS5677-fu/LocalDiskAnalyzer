# -*- coding: utf-8 -*-
"""English UI strings for the English build.

Applied at build time to a copy of the sources (main.py / analyzer_ui.py); the
Chinese sources in the repository are never modified.

PLAIN  : exact string value -> English (applied to every string constant)
FSTR   : canonical unparsed source of an f-string -> English template.
         {0}, {1}, ... stand for the original formatted values in order.
SKIP_FUNCS : functions whose Chinese literals must stay untouched (pattern data).
"""

SKIP_FUNCS = {"_has_cjk"}

# 不可翻译的数据型字符串：这些是用于匹配路径的关键词，不是界面文案
KEEP_VERBATIM = {"微信", "备份"}

PLAIN = {
    # ---------- 应用与分类 ----------
    "本地磁盘分析工具": "Local Disk Analyzer",
    "磁盘空间": "Disk space",
    "本地扫描  /  离线分析": "Local scan  /  offline analysis",
    "软件与内容占用": "Software & content usage",
    "搜索": "Search",
    "软件 / 目录": "Software / folder",
    "总占用": "Total size",
    "可清理": "Cleanable",
    "说明": "Details",
    "设置": "Settings",
    "导出报告": "Export report",
    "选择文件夹": "Choose folder",
    "开始扫描": "Start scan",
    "停止": "Stop",
    "打开日志": "Open log",
    "未识别详情": "Unidentified",
    "查看路径": "Show paths",
    "清理缓存": "Clean cache",
    "卸载…": "Uninstall…",
    "扫描摘要": "Scan summary",
    "浅色": "Light",
    "深色": "Dark",
    "跟随系统": "System",
    "全部": "All",
    "受保护": "Protected",
    "未识别": "Unidentified",
    "大文件": "Large files",
    "目录占用": "Folder usage",
    "准备就绪": "Ready",
    "选择磁盘或文件夹，开始查看空间占用": "Pick a drive or folder to see where the space went",
    "选择磁盘或文件夹后点击开始扫描。\n扫描只读，清理与卸载需要单独确认。":
        "Pick a drive or folder, then start scanning.\nScanning is read-only; cleaning and uninstalling always need your confirmation.",
    "还没有扫描结果\n选择一个位置，点击「开始扫描」": "No results yet\nPick a location and hit “Start scan”",
    "共 0 条": "0 items",
    "选择一项查看详情": "Select a row for details",
    "扫描不会修改文件": "Scanning never modifies files",
    "没有匹配的结果": "No matching results",
    "试试其他关键词或筛选条件": "Try another keyword or filter",
    "就绪 · 所有分析均在本机完成": "Ready · everything runs on this PC",
    "补扫软件其他位置（可能跨盘）": "Also scan other locations (may cross drives)",

    # ---------- 安全等级 ----------
    "可清理（缓存）": "Cleanable (cache)",
    "受保护（只读）": "Protected (read-only)",
    "禁止清理": "Never delete",
    "未知，默认受保护": "Unknown, protected by default",
    "缓存可清理": "Cache cleanable",
    "基本不可动": "Do not touch",
    "不能动": "Do not touch",
    "其他未知目录": "Other unidentified",
    "未能可靠识别归属；默认受保护，不可清理":
        "Could not be identified reliably; protected by default and never cleaned.",
    "尚未匹配到可靠的软件身份；该部分保持只读并列入未识别汇总。":
        "No reliable software identity matched; kept read-only and listed under unidentified.",
    "扫描失败": "Scan failed",
    "已完成": "Completed",
    "已取消（部分结果）": "Cancelled (partial results)",
    "完成": "Completed",
    "已取消": "Cancelled",

    # ---------- 分类 ----------
    "系统文件": "System files",
    "应用软件": "Applications",
    "用户文件": "User files",
    "缓存与临时文件": "Cache & temp files",
    "其他": "Other",
    "文档": "Documents",
    "下载": "Downloads",
    "图片": "Images",
    "视频": "Videos",
    "音乐": "Music",
    "桌面": "Desktop",
    "音频": "Audio",
    "压缩包与磁盘镜像": "Archives & disk images",
    "开发项目与源代码": "Projects & source code",
    "数据库与数据文件": "Databases & data files",
    "字体": "Fonts",
    "日志与诊断记录": "Logs & diagnostics",
    "其他用户文件": "Other user files",
    "系统与恢复文件": "System & recovery files",
    "其他应用与应用数据": "Other apps & app data",
    "其他缓存与临时数据": "Other cache & temp data",
    "Windows 系统、恢复环境及设备恢复相关文件。":
        "Windows system files, the recovery environment and device recovery data.",
    "尚未归属到具体产品的程序文件、运行组件、配置或应用数据。":
        "Program files, runtime components, settings or app data not tied to a specific product yet.",
    "按文件格式识别的照片、截图、插画和其他图像文件。":
        "Photos, screenshots, artwork and other images recognised by file type.",
    "按文件格式识别的影片、录像、剪辑素材和其他视频文件。":
        "Films, recordings, footage and other video files recognised by file type.",
    "按文件格式识别的音乐、录音和其他音频文件。":
        "Music, recordings and other audio files recognised by file type.",
    "按文件格式识别的文字、表格、演示文稿、电子书和其他文档。":
        "Text, spreadsheets, presentations, e-books and other documents recognised by file type.",
    "压缩归档、安装镜像和其他封装文件。": "Archives, installer images and other packaged files.",
    "源代码、项目配置、构建描述和开发相关文件。":
        "Source code, project settings, build files and other development files.",
    "数据库、索引及结构化数据文件。": "Databases, indexes and structured data files.",
    "字体及字形资源文件。": "Fonts and glyph resource files.",
    "程序运行日志、跟踪记录和诊断文件。": "Runtime logs, traces and diagnostic files.",
    "位于用户资料目录、但不属于上述格式的个人文件。":
        "Personal files in your user profile that do not match the formats above.",
    "尚未归属到具体软件的缓存或临时数据；仅分类展示，不自动清理。":
        "Cache or temporary data not yet tied to a specific app; shown for analysis only, never cleaned.",

    # ---------- 路径用途说明（说明列） ----------
    "校园网认证/拨号自动登录工具的配置或运行数据；未确认具体内容前保留":
        "Settings or runtime data of a campus-network sign-in tool; kept as-is until its contents are confirmed.",
    "游戏反作弊组件及相关运行数据；受保护，不建议手动删除":
        "Anti-cheat component and its runtime data; protected and not meant to be deleted by hand.",
    "暴雪战网客户端的配置、更新缓存与日志；只允许清理明确识别的临时缓存":
        "Battle.net settings, update cache and logs; only explicitly identified temporary cache may be cleaned.",
    "暴雪游戏的缓存、日志或设置；需区分可清理缓存与用户设置":
        "Blizzard game cache, logs or settings; cache and user settings must be told apart.",
    "电脑厂商服务中心/设备管理组件；驱动、设备管理或恢复相关内容应保留":
        "Vendor service centre or device-management component; drivers, device settings and recovery data should stay.",
    "AutoCAD、Revit、3ds Max 等软件的配置、缓存与许可相关文件；需区分缓存与配置/许可数据":
        "Settings, cache and licensing files of AutoCAD, Revit, 3ds Max and similar tools; cache must be told apart from settings and licences.",
    ".NET 程序集缓存（DLL 缓存），用于加速程序运行；不建议手动删除":
        ".NET assembly cache (DLL cache) that speeds up app start-up; not meant to be deleted by hand.",
    "微信客户端数据，可能包含账号配置、聊天记录、接收文件或缓存；仅清理明确识别的临时缓存":
        "WeChat client data, possibly including account settings, chat history, received files or cache; only explicitly identified temporary cache is cleaned.",
    "Office 应用数据，可能包含文档恢复、模板、配置或缓存；只允许清理明确的临时缓存":
        "Office app data, possibly including document recovery, templates, settings or cache; only explicitly identified temporary cache may be cleaned.",
    "显卡驱动或 NVIDIA 应用共享运行数据；驱动和配置相关内容受保护":
        "Shared runtime data of the graphics driver or NVIDIA apps; driver and settings data is protected.",
    "可能包含用户自定义备份文件；未确认内容前保留":
        "May contain your own backup files; kept as-is until the contents are confirmed.",
    "通用缓存目录，可能被多个应用共用；只有确认归属且符合缓存白名单时才可清理":
        "Generic cache folder that several apps may share; cleanable only when the owner is confirmed and the name is on the cache allowlist.",

    # ---------- 扫描状态 ----------
    "正在扫描……": "Scanning…",
    "当前路径：": "Current path: ",
    "当前路径：准备中…": "Current path: preparing…",
    "扫描进行中\n已扫描文件：": "Scanning\nFiles scanned: ",
    "\n已访问目录：": "\nFolders visited: ",
    "\n已统计逻辑大小：": "\nLogical size so far: ",
    "\n运行时间：": "\nElapsed: ",
    " 秒": " s",
    "扫描完成": "Scan complete",
    "扫描已取消（部分结果可导出）": "Scan cancelled (partial results can be exported)",
    "扫描根目录：": "Scan root: ",
    "扫描根目录：—": "Scan root: —",
    "未记录到扫描异常。": "No scan errors recorded.",
    "正在安全停止扫描……": "Stopping safely…",
    "正在采集本机安装记录…": "Reading local install records…",
    "扫描启动中……\n请保持程序运行。": "Starting scan…\nPlease keep the app open.",
    "无法扫描": "Cannot scan",
    "未检测到可扫描的本地磁盘。": "No local drive available to scan.",
    "扫描仍在进行，请等扫描结束后再清理。": "A scan is still running; wait for it to finish before cleaning.",
    "扫描仍在进行，请等扫描结束后再卸载。": "A scan is still running; wait for it to finish before uninstalling.",
    "扫描仍在进行。停止扫描并退出吗？": "A scan is still running. Stop it and quit?",
    "扫描线程发生未处理异常": "The scan thread hit an unhandled error",

    # ---------- 扫描摘要 ----------
    "扫描状态：": "Status: ",
    "\n扫描根目录：": "\nScan root: ",
    "\n文件总数：": "\nFiles: ",
    "\n目录总数：": "\nFolders: ",
    "\n逻辑大小：": "\nLogical size: ",
    "\n耗时：": "\nElapsed: ",
    "大文件（≥100 MB）：": "Large files (≥100 MB): ",
    " 个，其中列出最大的 ": " listed, largest ",
    " 个": "",
    "软件缓存规则：": "Software rules: ",
    "未找到规则文件，已启用兜底保护模式": "No rule file found; fallback protection mode is on",
    "\n归集后软件/内容条目：": "\nGrouped software/content entries: ",
    " 条，共 ": "",
    "（其中可清理 ": " cleanable: ",
    " 条 / ": " / ",
    "）": ")",
    "未识别项：": "Unidentified: ",
    " 个文件、": " files, ",
    " 处目录（默认受保护）": " folders (protected by default)",
    " + 受保护 ": " + protected ",
    " + 未识别 ": " + unidentified ",
    "与已统计大小一致": "matches the total",
    "与已统计大小不一致": "does not match the total",
    "异常/跳过总次数：": "Errors/skips: ",
    "异常摘要：\n": "Error summary:\n",

    # ---------- 未识别摘要 ----------
    "未识别项：本次扫描没有未识别内容。\n\n": "Unidentified: nothing this scan.\n\n",
    "未识别项统计（默认受保护，不参与清理）：": "Unidentified items (protected by default, never cleaned):",
    "占用最大的未识别目录：": "Largest unidentified folders:",
    "未匹配原因：": "Why they did not match:",
    "无匹配规则（目录不在任何软件规则内）": "No matching rule (folder is outside every software rule)",
    "已识别但身份为受保护/禁止清理（不参与清理，非识别失败）":
        "Identified, but protected / never-delete (not cleaned; this is not a recognition failure)",
    "规则内声明的非缓存/只读路径内容（已归入对应软件，不参与清理）":
        "Declared non-cache / read-only paths (already counted under their software, not cleaned)",
    "规则冲突：命中缓存规则但同时命中 protect_patterns，已排除":
        "Rule conflict: matched a cache rule but also hit protect_patterns, so it was excluded",
    "权限不足，目录无法读取": "Permission denied, folder cannot be read",
    "跳过符号链接/联接/重解析点（不跟随，避免重复计数）":
        "Skipped symlinks / junctions / reparse points (not followed, to avoid double counting)",
    "跳过重解析点": "Skipped reparse points",
    "跳过符号链接": "Skipped symlinks",
    " 个文件": "",
    " 次": "",
    " 项": "",
    "高频未识别目录名：": "Most common unidentified folder names: ",
    " 个文件；分组目录 ": " files; ",
    " 处、其下子目录 ": " groups, ",
    " 个": " subfolders",
    " 文件）": " files)",
    "（": "(", "，": ", ", "；": "; ",

    # ---------- 表格与选择 ----------
    " · 点击表头排序": " · click a header to sort",
    " 条": " items",
    "显示 ": "Showing ",
    " / 共 ": " of ",
    " · 已填充 ": " · filled ",
    "共 ": "",
    "已选择：": "Selected: ",
    "已识别 ": "Identified ",
    " 项  ·  可清理 ": " items  ·  cleanable ",
    " 处缓存根目录，可清理 ": " cache folders, cleanable ",
    "｜命中 ": "｜matched ",
    "｜清理前会再次弹窗确认。": "｜you will be asked again before anything is deleted.",
    "｜该项受保护或为未知目录，不可清理": "｜protected or unidentified, cannot be cleaned",
    "｜未发现可安全清理的缓存。": "｜no cache that is safe to clean.",
    "请先扫描，然后在下方表格中选择一个“缓存可清理”的软件。":
        "Scan first, then pick a “cache cleanable” row in the table below.",
    "请先在下方表格中选择一个标记为“缓存可清理”的软件。":
        "Pick a row marked “cache cleanable” in the table below first.",
    "｜可直接点“卸载所选软件”调用官方卸载程序。":
        "｜you can run the official uninstaller from here.",
    "总占用 ": "Total ",
    " · 可清理 ": " · cleanable ",
    " · 受保护 ": " · protected ",
    "双击一行查看完整路径 · 清理前需确认": "Double-click a row for the full path · confirmation required before cleaning",
    "   ·   可清理 ": "   ·   cleanable ",
    "   ·   受保护 ": "   ·   protected ",
    "未扫描，不计入": "Not scanned, not counted",
    "双击展开目录，同层按大小降序；目录视图最多记录 50,000 个目录。":
        "Double-click to expand; siblings are sorted by size. The folder view keeps up to 50,000 folders.",
    "本次超过上限，下列目录大小不完整；全局扫描总计不受影响。":
        "The limit was exceeded, so some folder sizes below are incomplete; totals are unaffected.",
    "部分目录，大小可能不完整": "Some folders; sizes may be incomplete",
    "含子目录": "incl. subfolders",
    "按大小降序，展示 ≥100 MB 的最大 500 个文件；只提供查看与定位。":
        "The 500 largest files ≥100 MB, sorted by size; view and locate only.",
    "未知目录统计": "Unidentified folder stats",
    "未识别目录 / 文件统计": "Unidentified folders / files",
    "这些内容没有命中任何软件规则，无法归集到某个软件名下。\n它们默认受保护、不会被清理；如果需要识别，请按下面的目录补充规则。":
        "These items matched no software rule, so they cannot be grouped under an app.\nThey stay protected and are never cleaned; add a rule for a folder below if you want it recognised.",
    "本次扫描没有未识别的目录或文件。": "This scan found no unidentified folders or files.",
    "路径详情": "Path details",
    "请先扫描并选择一行。": "Scan first, then select a row.",
    "逻辑大小": "Logical size",
    "类型 / 状态": "Type / state",
    "完整路径": "Full path",
    "目录": "Folder",
    "条目": "Entry",
    "无法定位": "Cannot locate",
    "复制路径": "Copy path",
    "在资源管理器中定位": "Show in Explorer",
    "关闭": "Close",
    "加载…": "Loading…",
    "路径不可用": "Path unavailable",
    "该路径已不存在，或是包含通配符的规则。请重新扫描确认。":
        "This path no longer exists, or it is a rule containing wildcards. Rescan to confirm.",
    "请先完成或取消一次扫描。": "Finish or cancel a scan first.",

    # ---------- 清理 ----------
    "确认清理缓存": "Confirm cache cleanup",
    "仅清理规则标记的缓存，不会删除软件本体或用户配置；受保护路径将跳过。\n下列缓存目录的内容会被清空，目录本身保留：":
        "Only cache folders flagged by the rules are cleaned; the app itself and your settings are never deleted. Protected paths are skipped.\nThe contents of these cache folders will be removed, the folders themselves stay:",
    "移入回收站（推荐，可从回收站还原）": "Move to Recycle Bin (recommended, restorable)",
    "直接永久删除（不可还原，需再次确认）": "Delete permanently (not restorable, asks again)",
    "取消（不删除任何文件）": "Cancel (delete nothing)",
    "开始清理": "Start cleaning",
    "将清理：": "Will clean:",
    "（只清空目录内容，缓存根目录本身保留；以下为即将删除的完整路径）":
        " (folder contents only; the cache root itself stays. Full paths to be deleted:)",
    "本次共清理 ": "Cleaned ",
    " 个缓存目录、": " cache folders, ",
    " 个文件，合计 ": " files, ",
    "，受保护跳过 ": ", skipped as protected: ",
    "[缓存根] ": "[cache root] ",
    "          待清理 ": "          to clean ",
    " 个文件，约 ": " files, about ",
    "[跳过] ": "[skipped] ",
    "          [保留] ": "          [kept] ",
    "          [读取失败，跳过] ": "          [unreadable, skipped] ",
    "          …（清单过长，剩余 ": "          …(list too long; ",
    " 个文件未逐条列出，但同样会按此规则清理）": " more files are not listed one by one but will be cleaned the same way)",
    "正在核验清理计划…": "Verifying the cleanup plan…",
    "正在清理并重新统计原扫描范围…": "Cleaning and recounting the scanned range…",
    "复核完成（": "Recount done (",
    "）\n清理前：": ")\nBefore: ",
    "\n清理后：": "\nAfter: ",
    "\n\n已按原扫描范围重新统计全部结果。": "\n\nAll results were recounted for the scanned range.",
    "未发现可安全清理的缓存": "No cache that is safe to clean",
    "没有可清理的缓存目录。": "No cache folder to clean.",
    "：未发现可安全清理的缓存。\n\n未通过安全复核的路径：\n":
        ": no cache that is safe to clean.\n\nPaths that failed the safety check:\n",
    "再次确认永久删除": "Confirm permanent deletion again",
    "你选择了“直接永久删除”。\n\n这些文件不会进入回收站，删除后无法恢复。\n\n确定继续吗？":
        "You chose “delete permanently”.\n\nThese files will not go to the Recycle Bin and cannot be recovered.\n\nContinue?",
    "清理完成": "Cleanup complete",
    "移入回收站的逻辑大小": "Logical size moved to the Recycle Bin",
    "已删除文件的逻辑大小": "Logical size of deleted files",
    "\n回收站仍占用磁盘空间，实际释放量以磁盘可用空间为准。":
        "\nThe Recycle Bin still uses disk space; actual free space is what matters.",
    "软件：": "Software: ",
    "\n已处理：": "\nProcessed: ",
    " 个文件\n": " files\n",
    "\n跳过：": "\nSkipped: ",
    " 项；失败：": "; failed: ",
    "\n\n失败明细：\n": "\n\nFailure details:\n",
    "回收站": "Recycle Bin",
    "永久删除": "Permanent delete",
    "缓存": "cache",
    "，其余为软件缓存": ", the rest is app cache",
    "占": " uses ",
    "（另有 ": " (plus ",
    " 受保护内容未计入可清理量）": " of protected content, not counted as cleanable)",
    "清理成功｜软件=%s｜方式=%s｜文件=%s": "Cleaned｜software=%s｜mode=%s｜file=%s",
    "清理失败｜软件=%s｜文件=%s｜原因=%s": "Cleanup failed｜software=%s｜file=%s｜reason=%s",
    "清理跳过｜软件=%s｜目录=%s｜原因=%s": "Cleanup skipped｜software=%s｜folder=%s｜reason=%s",
    "受保护跳过：": "Skipped (protected): ",
    "目录读取失败，已跳过：": "Folder could not be read, skipped: ",
    "：复核未通过（": ": failed the safety check (",
    "路径复核未通过（保护、缺失或重解析点），已跳过：":
        "Path failed the safety check (protected, missing or a reparse point), skipped: ",
    "目录保留（非空或不可删）：": "Folder kept (not empty or not removable): ",
    "跳过清理目标 %s：%s": "Skipping target %s: %s",
    "清理目标补充：软件规则 %s 声明的缓存目录另有 %d 处存在，已纳入本次清理":
        "Extra targets: %d more cache folders declared by rule %s exist and were added to this cleanup",
    "清理目标忽略：软件规则 %s 有 %d 处声明在磁盘上不存在或不是可清理目录，未加入删除":
        "Ignored targets: %d paths declared by rule %s do not exist or are not cleanable, so they were not added",
    "不是绝对路径": "not an absolute path",
    "目标过于宽泛（盘符根或一级目录）": "target too broad (drive root or a top-level folder)",
    "不是规则声明的可清理缓存根目录": "not a cleanable cache root declared by the rules",
    "命中保护模式": "matches a protection pattern",
    "目录不存在、不可访问、受保护或包含重解析点":
        "folder missing, inaccessible, protected or containing a reparse point",
    "位于本次扫描范围之外": "outside this scan's range",
    "当前系统不支持回收站 API": "This system does not provide the Recycle Bin API",
    "操作被系统中止": "The operation was aborted by the system",
    "SHFileOperation 错误码 ": "SHFileOperation error code ",

    # ---------- 卸载 ----------
    "没有卸载命令": "No uninstall command",
    "所选条目没有可用的卸载命令。\n\n它可能是系统组件、仅识别到数据目录的软件，或本机安装记录里缺少\nUninstallString。可以改成清理缓存，或到“设置 → 应用”里卸载。":
        "This entry has no uninstall command.\n\nIt may be a system component, an app with only its data folder recognised, or an install record without an UninstallString. You can clean its cache instead, or uninstall it from Settings → Apps.",
    "命令：": "Command: ",
    "\n\n卸载会修改系统设置并可能删除该软件的全部数据，本工具无法撤销。\n建议先保存工作并关闭该软件。是否继续？":
        "\n\nUninstalling changes system settings and may delete all data of that app; this tool cannot undo it.\nSave your work and close the app first. Continue?",
    "确认卸载": "Confirm uninstall",
    "正在卸载 ": "Uninstalling ",
    "发布者：": "Publisher: ",
    "版本：": "Version: ",
    "安装目录：": "Install folder: ",
    "将调用该软件自带的卸载程序：\n\n软件：": "Will run this app's own uninstaller:\n\nSoftware: ",
    "启动卸载程序｜软件=%s｜参数=%s｜工作目录=%s": "Uninstaller started｜software=%s｜args=%s｜workdir=%s",
    "卸载程序为空": "Uninstall command is empty",
    "卸载程序启动失败｜软件=%s": "Could not start the uninstaller｜software=%s",
    "卸载未完成": "Uninstall not finished",
    "卸载未完成，请完成后重新扫描": "Uninstall not finished; complete it and rescan",
    "卸载程序已退出": "The uninstaller exited",
    "退出码：": "Exit code: ",
    "。结果已重新扫描。\n退出不代表卸载成功，请核实软件状态。":
        ". Results were recounted.\nAn exit does not mean the uninstall succeeded — check the app's state.",
    "卸载程序已退出，正在重新统计…": "The uninstaller exited; recounting…",
    "等待超过 ": "Waited more than ",
    " 分钟，卸载程序可能仍在运行，请手动完成后再重新扫描。":
        " minutes; the uninstaller may still be running. Finish it manually, then rescan.",

    # ---------- 报告与导出 ----------
    "导出 HTML 报告": "Export HTML report",
    "HTML 报告": "HTML report",
    "导出成功": "Export complete",
    "导出失败": "Export failed",
    "导出 HTML 报告失败": "Could not export the HTML report",
    "磁盘分析报告_": "disk-report_",
    "报告已保存：\n": "Report saved:\n",
    "\n\n是否立即在浏览器中打开？": "\n\nOpen it in your browser now?",
    "无法打开浏览器": "Could not open the browser",
    "报告已保存，但无法自动打开浏览器：\n": "Report saved, but the browser could not be opened:\n",
    "\n\n请手动打开该文件。": "\n\nPlease open the file manually.",
    "无法写入报告：": "Could not write the report: ",

    # ---------- 日志 / 提示 / 错误 ----------
    "提示": "Notice",
    "请稍候": "Please wait",
    "清理或卸载复核仍在进行，完成后可退出。": "A cleanup or uninstall recount is still running; quit when it finishes.",
    "退出程序": "Quit",
    "操作失败": "Something went wrong",
    "操作失败，结果可能已过期，请重新扫描": "Something went wrong; results may be stale, please rescan",
    "后台操作失败": "Background task failed",
    "日志不可用": "Log unavailable",
    "本次运行未能建立日志文件。": "No log file could be created for this run.",
    "打开日志失败": "Could not open the log",
    "无法打开日志": "Cannot open the log",
    "日志路径：\n": "Log file:\n",
    "应用启动失败": "App failed to start",
    "启动失败": "Startup failed",
    "程序启动失败。请查看日志文件：": "The app failed to start. Check the log file: ",
    "未知错误": "Unknown error",
    "扫描根目录无法读取：%s（%s）": "Scan root cannot be read: %s (%s)",
    "无法读取扫描根目录：\n": "Cannot read the scan root:\n",
    "扫描失败：\n": "Scan failed:\n",
    "\n未统计到任何数据，因此不会生成报告。\n请确认该磁盘已连接且可访问，或改选其他磁盘后重试。\n详细信息已记录到应用日志。":
        "\nNo data was collected, so no report will be generated.\nMake sure the drive is connected and accessible, or pick another drive and try again.\nDetails were written to the app log.",

    # ---------- 扫描事件 / 规则加载 ----------
    "已加载软件规则：%s（%d 条）": "Software rules loaded: %s (%d entries)",
    "未找到可用的 %s；所有目录都按“%s”处理且不可清理。":
        "No usable %s found; every folder is treated as “%s” and cannot be cleaned.",
    "规则文件不可用，跳过：%s": "Rule file unusable, skipped: %s",
    "规则文件根节点必须是对象": "Rule file root must be an object",
    "规则文件缺少 rules 数组": "Rule file has no rules array",
    "规则文件中没有可用规则": "Rule file contains no usable rules",
    "已加载用户自定义规则：%s（%d 条）": "User rules loaded: %s (%d entries)",
    "用户自定义规则不可用，已跳过。": "User rules unusable, skipped.",
    "本地识别数据库模块不可用，按 JSON 规则识别。":
        "The local recognition database module is unavailable; using JSON rules.",
    "读取本地识别数据库失败，按 JSON 规则识别。":
        "Could not read the local recognition database; using JSON rules.",
    "本机安装记录模块不可用，按原规则识别。":
        "The install-record module is unavailable; using the existing rules.",
    "本机安装记录采集失败，按原规则识别。":
        "Could not read install records; using the existing rules.",
    "本机足迹未写入数据库，仅在本轮扫描中生效。":
        "Local footprint was not written to the database; it applies to this scan only.",
    "跨位置补扫路径计算失败": "Could not compute the extra scan locations",
    "扫描根是符号链接或重解析点": "The scan root is a symlink or reparse point",
    "未预期异常:": "Unexpected error: ",
    "本机安装记录（": "Local install records (",
    " + 本机安装记录（": " + local install records (",
    " 个软件 / ": " apps / ",
    " 个软件）": " apps)",
    " 处位置）": " locations)",
    " 条软件 / ": " apps / ",
    " 条路径，其中可清理": " paths, cleanable ",
    " 条）": ")",

    # ---------- 表格行的附加信息 ----------
    "其他位置（本次未扫描）": "Other locations (not scanned)",
    "；另有 ": "; ",
    " 处位置本次未计入（跨位置补扫后可见）":
        " more locations are not counted in this scan (enable “also scan other locations” to include them)",
    "内容": "Content",
    " 个文件 · 全部受保护；内容分类仅用于空间分析，不参与清理。":
        " files · all protected; content categories are for analysis only and are never cleaned.",
    "软件": "software",
    "该软件": "this app",
    "：一款本机已安装的": ": an installed ",
    "：一款通过 ": ": a game recognised from the ",
    " 本地安装清单识别的游戏。": " local install manifest.",
    "：由 ": ": published by ",
    " 发布的": " — ",
    "[无扩展名]": "[no extension]",
    "无": "none",
}

# 补充片段（构建时追加）
PLAIN.update({
    '未识别项统计：%s（占已统计 %.1f%%），分组目录 %d 处、含其下子目录 %d 个；占用最大：%s': 'Unidentified: %s (%.1f%% of scanned), %d groups with %d subfolders; largest: %s',
    '复核扫描没有返回结果': 'The verification scan returned no results',
    ' 条路径，其中可清理 ': ' paths, cleanable ',
    '选择要扫描的文件夹': 'Choose a folder to scan',
    '文件 0 · 目录 0 · 已统计 0 B': 'Files 0 · Folders 0 · Scanned 0 B',
    ' 秒\n已记录异常/跳过类型：': ' s\nErrors/skip types: ',
    '，占已统计 ': ', ',
    '扫描失败：': 'Scan failed: ',
    '卸载命令为空': 'Uninstall command is empty',
    '文件 ': 'Files ',
    ' · 目录 ': ' · Folders ',
    ' · 已统计 ': ' · Scanned ',
    '  ·  未识别 ': '  ·  unidentified ',
    '可清理 ': 'Cleanable ',
    '（另补扫同一软件的其他 ': ' (also scanned ',
    ' 秒\n大文件（≥100 MB）：': ' s\nLarge files (≥100 MB): ',
    ' 个\n软件缓存规则：': ' listed\nSoftware rules: ',
    '）\n未识别项：': ')\nUnidentified: ',
    ' 处目录（默认受保护）\n账目校验：可清理 ': ' folders (protected by default)\nTotals check: cleanable ',
    '）\n异常/跳过总次数：': ')\nErrors/skips: ',
    '程序启动失败。请查看日志文件：\n': 'The app failed to start. Check the log file:\n',
    '没有匹配的结果\n试试其他关键词或筛选条件': 'No matching results\nTry another keyword or filter',
})
