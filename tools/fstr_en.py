# -*- coding: utf-8 -*-
"""English templates for the f-strings that contain Chinese text.

Keys are indices into ``to_translate.json`` → ``fstring`` list (stable as long as
the extraction order is unchanged). ``{0}``, ``{1}`` … stand for the original
formatted values in order, keeping their format specs.
"""

TEMPLATES = {
    0: "{0}: an installed {1}.",
    1: "{0} uses {1}",
    2: "{0}: a game recognised from the {1} local install manifest.",
    3: "{0}: a {2} published by {1}.",
    4: " (plus {0} of protected content, not counted as cleanable)",
    5: "Cleaned {0} cache folders, {1} files, {2} in total.",
    6: "disk-report_{0}.html",
    7: "{0} ({1} apps / {2} paths, {3} cleanable)",
    8: "{0} ({1} entries)",
    9: "{0} uses {1}",
    10: "{0} / {1} files",
    11: "{0} times",
    12: "{0} items",
    13: "SHFileOperation error code {0}",
    14: "{0}: failed the safety check ({1})",
    15: "Skipped (protected): {0}",
    16: "Folder could not be read, skipped: {0} ({1})",
    17: ", skipped as protected: {0}",
    18: "[cache root] {0}",
    19: "          to clean {0} files, about {1}{2}",
    20: "[skipped] {0} ({1})",
    21: "Recount done ({0})\nBefore: {1}\nAfter: {2}",
    22: ("Command: {0}\n\nUninstalling changes system settings and may delete all data of "
         "that app; this tool cannot undo it.\nSave your work and close the app first. Continue?"),
    23: "Uninstalling {0}…",
    24: ("Scanning\nFiles scanned: {0}\nFolders visited: {1}\nLogical size so far: {2}\n"
         "Elapsed: {3} s\nErrors/skip types: {4}"),
    25: "Total {0}, {1}% of scanned, {2} files; {3} groups with {4} subfolders",
    26: "Total {0} · cleanable {1} · protected {2}.\n{3}",
    27: "Cannot read the scan root:\n{0}\n\n{1}",
    28: ("Scan failed: {0}\nNo data was collected, so no report will be generated.\n"
         "Make sure the drive is connected and accessible, or pick another drive and try again.\n"
         "Details were written to the app log."),
    29: "{0} + local install records ({1} apps / {2} locations)",
    30: "Local install records ({0} apps)",
    31: ("; {0} more locations are not counted in this scan "
         "(enable “also scan other locations” to include them)"),
    32: "{0} content",
    33: ("{0} files · all protected; content categories are for analysis only "
         "and are never cleaned."),
    34: "Path failed the safety check (protected, missing or a reparse point), skipped: {0}",
    35: "          [kept] {0}",
    36: "          [unreadable, skipped] {0} ({1})",
    37: "{0}: no cache that is safe to clean.\n\nPaths that failed the safety check:\n{1}",
    38: "Software: {0}\nProcessed: {1} files\n{2}: {3}\nSkipped: {4}; failed: {5}",
    39: "Publisher: {0}",
    40: "Version: {0}",
    41: "Install folder: {0}",
    42: "Will run this app's own uninstaller:\n\nSoftware: {0}\n",
    43: ("Exit code: {0}. Results were recounted.\n"
         "An exit does not mean the uninstall succeeded — check the app's state."),
    44: "Current path: {0}",
    45: "Files {0} · Folders {1} · Scanned {2}",
    46: "Scan root: {0}",
    47: "Files {0} · Folders {1} · Scanned {2}",
    48: "• {0} ({1} files) {2}",
    49: "Identified {0}  ·  cleanable {1}  ·  unidentified {2}",
    50: "Report saved:\n{0}\n\nOpen it in your browser now?",
    51: "Cleanable {0} · protected {1}; ",
    52: "Unexpected error: {0}",
    53: "Folder kept (not empty or not removable): {0} ({1})",
    54: ("Selected: {0}｜matched {1} cache folders, cleanable {2}"
         "｜you will be asked again before anything is deleted."),
    55: "Selected: {0}｜protected or unidentified, cannot be cleaned{1}",
    56: "Selected: {0}｜no cache that is safe to clean.",
    57: ("Waited more than {0} minutes; the uninstaller may still be running. "
         "Finish it manually, then rescan."),
    58: "Log file:\n{0}\n\n{1}",
    59: "Scan root: {0} (also scanned {1} other locations of the same apps)",
    60: ("Status: {0}\nScan root: {1}\nFiles: {2}\nFolders: {3}\nLogical size: {4}\n"
         "Elapsed: {5} s\nLarge files (≥100 MB): {6} listed, largest {7}\n"
         "Software rules: {8}\nGrouped entries: {9} apps, {10} in total "
         "(cleanable {11} / {12})\nUnidentified: {13}, {14}% of scanned, {15} files, "
         "{16} folders (protected by default)\n"
         "Totals check: cleanable {17} + protected {18} + unidentified {19} = {20} ({21})\n"
         "Errors/skips: {22}\n\n"),
    61: "Could not write the report: {0}",
    62: "The app failed to start. Check the log file:\n{0}",
    63: ("          …(list too long; {0} more files are not listed one by one "
         "but will be cleaned the same way)"),
    64: "Will clean: {0}",
    65: "Report saved, but the browser could not be opened:\n{0}\n\nPlease open the file manually.",
    66: "{0} items",
    67: "Showing {0} of {1}",
    68: " · filled {0}",
    69: "Total {0}   ·   cleanable {1}   ·   protected {2}",
}