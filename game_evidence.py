"""Bounded, offline Steam/Epic installation evidence. Never grants cleanup rights."""
import hashlib
import json
import ntpath
import os
import re
import stat
import time
from pathlib import Path

MAX_MANIFEST_BYTES = 256 * 1024
MAX_GAMES = 2048
MAX_LIBRARIES = 64
MAX_ENTRIES = 8192
_TOKEN = re.compile(r'//[^\n]*|"((?:\\.|[^"\\])*)"|([{}])|([^\s{}"]+)')


def local_directory(path):
    try:
        path = Path(path)
        if not path.is_absolute() or str(path).startswith(('\\\\', '//')):
            return False
        if os.name == 'nt':
            import ctypes
            if ctypes.windll.kernel32.GetDriveTypeW(ntpath.splitdrive(str(path))[0] + '\\') == 4:
                return False
        for part in (path, *path.parents):
            info = os.lstat(part)
            if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                return False
        return True
    except (OSError, ValueError, TypeError):
        return False


def read_small(path):
    try:
        if not local_directory(Path(path).parent):
            return ''
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            return ''
        if info.st_size > MAX_MANIFEST_BYTES:
            return ''
        with open(path, 'rb') as handle:
            data = handle.read(MAX_MANIFEST_BYTES + 1)
        return data.decode('utf-8-sig') if len(data) <= MAX_MANIFEST_BYTES else ''
    except (OSError, UnicodeError, ValueError):
        return ''


def parse_vdf(text):
    """Iterative KeyValues subset; comments/escapes supported, no recursive parser."""
    root = {}
    stack = [root]
    pending = None
    for token in _TOKEN.finditer(text):
        if token.group(0).startswith('//'):
            continue
        brace = token.group(2)
        if brace == '{':
            if pending is None or len(stack) >= 16:
                return {}
            child = {}
            stack[-1][pending] = child
            stack.append(child)
            pending = None
        elif brace == '}':
            if len(stack) == 1 or pending is not None:
                return {}
            stack.pop()
        else:
            value = token.group(1) if token.group(1) is not None else token.group(3)
            value = re.sub(r'\\([\\"])', r'\1', value)
            if pending is None:
                pending = value.casefold()
            else:
                stack[-1][pending] = value
                pending = None
    return root if len(stack) == 1 and pending is None else {}


def safe_directory(path):
    """Reject root/shared containers and any reparse component of manifest targets."""
    try:
        path = Path(path)
        if not path.is_absolute() or len(path.parts) < 3:
            return False
        if path.name.casefold() in {'common', 'steamapps', 'games', 'epic games',
                                    'program files', 'program files (x86)', 'users',
                                    'windows', 'programdata', 'documents', 'downloads'}:
            return False
        return local_directory(path)
    except (OSError, ValueError, TypeError):
        return False


def _entity(name, location, source, identity):
    if not isinstance(name, str) or not name.strip() or len(name) > 256 or any(ord(c) < 32 for c in name):
        return None
    if not isinstance(location, str) or not safe_directory(location):
        return None
    return {'name': name.strip(), 'install_location': os.path.normpath(location),
            'source': source, 'game_id': source + '_' + hashlib.sha256(
                identity.encode('utf8')).hexdigest()[:16], 'data_dirs': []}


def steam_manifest(path):
    state = parse_vdf(read_small(path)).get('appstate')
    if not isinstance(state, dict):
        return None
    appid, folder = state.get('appid', ''), state.get('installdir', '')
    if not isinstance(appid, str) or not appid.isdigit():
        return None
    if Path(path).name.casefold() != f'appmanifest_{appid}.acf':
        return None
    if not isinstance(folder, str) or not folder or folder in ('.', '..'):
        return None
    if any(c in folder for c in '\\/:\x00'):
        return None
    return _entity(state.get('name'), str(Path(path).parent / 'common' / folder), 'steam', appid)


def epic_manifest(path):
    try:
        doc = json.loads(read_small(path))
        if not isinstance(doc, dict) or doc.get('bIsIncompleteInstall'):
            return None
        identity = doc.get('AppName')
        if not isinstance(identity, str) or not identity:
            return None
        return _entity(doc.get('DisplayName'), doc.get('InstallLocation'), 'epic', identity)
    except (ValueError, TypeError, RecursionError):
        return None


def collect(uninstall=(), scan_root=None, cancel_event=None, steam_roots=None,
            epic_manifests=None, max_games=MAX_GAMES, time_budget=3.0):
    """Discover only registered libraries / scan ancestors / immediate library children.

    Explicit roots allow deterministic tests. No whole-disk discovery, no network,
    at most 64 libraries, 8192 entries, 2048 games, one 256 KiB document at a time.
    """
    deadline = time.monotonic() + time_budget
    def stopped():
        return time.monotonic() >= deadline or (cancel_event is not None and cancel_event.is_set())
    candidates = []
    if steam_roots is not None:
        candidates.extend(Path(p) for p in steam_roots[:MAX_LIBRARIES])
    else:
        for item in uninstall:
            if str(item.get('name', '')).casefold() == 'steam' and item.get('install_location'):
                candidates.append(Path(item['install_location']))
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam') as key:
                candidates.append(Path(winreg.QueryValueEx(key, 'SteamPath')[0]))
        except (ImportError, OSError, TypeError):
            pass
        for env in ('PROGRAMFILES(X86)', 'PROGRAMFILES'):
            if os.environ.get(env):
                candidates.append(Path(os.environ[env]) / 'Steam')
    if scan_root:
        root = Path(scan_root)
        candidates.extend([root, *list(root.parents)[:16]])
        # Recognize a library on a disconnected/custom drive when its parent is scanned.
        try:
            if not local_directory(root):
                raise OSError('Not a local directory')
            with os.scandir(root) as entries:
                for i, entry in enumerate(entries):
                    if i >= 128 or stopped():
                        break
                    if entry.is_dir(follow_symlinks=False) and not entry.is_symlink():
                        candidates.append(Path(entry.path))
        except OSError:
            pass
    libraries, seen = [], set()
    for candidate in candidates[:256]:
        if stopped():
            break
        library = candidate.parent if candidate.name.casefold() == 'steamapps' else candidate
        if local_directory(library / 'steamapps'):
            key = str(library).casefold()
            if key not in seen and len(libraries) < MAX_LIBRARIES:
                seen.add(key)
                libraries.append(library)
    # Only initial libraries supply libraryfolders; do not recursively follow manifests.
    for library in list(libraries):
        if stopped():
            break
        doc = parse_vdf(read_small(library / 'steamapps' / 'libraryfolders.vdf')).get('libraryfolders', {})
        if not isinstance(doc, dict):
            continue
        for key, value in doc.items():
            if not key.isdigit() or len(libraries) >= MAX_LIBRARIES:
                continue
            path = value.get('path') if isinstance(value, dict) else value
            if isinstance(path, str) and Path(path).is_absolute() and path.casefold() not in seen and local_directory(Path(path) / 'steamapps'):
                seen.add(path.casefold())
                libraries.append(Path(path))
    if epic_manifests is None:
        base = os.environ.get('PROGRAMDATA')
        epic_manifests = [Path(base) / 'Epic/EpicGamesLauncher/Data/Manifests'] if base else []
    sources = [(p / 'steamapps', '.acf', steam_manifest) for p in libraries]
    sources += [(Path(p), '.item', epic_manifest) for p in epic_manifests[:MAX_LIBRARIES]]
    result, paths, entries_read = [], set(), 0
    for directory, suffix, reader in sources:
        if stopped():
            break
        try:
            if not local_directory(directory):
                continue
            with os.scandir(directory) as entries:
                for entry in entries:
                    entries_read += 1
                    if stopped() or entries_read > MAX_ENTRIES or len(result) >= max_games:
                        return result
                    if not entry.name.casefold().endswith(suffix):
                        continue
                    if suffix == '.acf' and not entry.name.casefold().startswith('appmanifest_'):
                        continue
                    game = reader(entry.path)
                    if game:
                        key = game['install_location'].casefold()
                        if key not in paths:
                            paths.add(key)
                            result.append(game)
        except OSError:
            continue
    return result
