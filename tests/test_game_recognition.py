"""Identity precision, manifest limits and no-cleanup regressions."""
import json
import os
from pathlib import Path
import queue
import shutil
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import main
import footprint
import game_evidence as games
import software_db


class GameRecognitionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.library = self.root / 'library'
        self.apps = self.library / 'steamapps'
        self.apps.mkdir(parents=True)

    def steam(self, appid='730', folder='Counter-Strike Global Offensive', name='Counter-Strike 2'):
        location = self.apps / 'common' / folder
        location.mkdir(parents=True, exist_ok=True)
        path = self.apps / f'appmanifest_{appid}.acf'
        path.write_text(f'"AppState" {{ "appid" "{appid}" "name" "{name}" "installdir" "{folder}" }}', encoding='utf8')
        return path, location

    def collect(self, **kwargs):
        return games.collect(steam_roots=[self.library], epic_manifests=[], **kwargs)

    def test_steam_custom_library_is_identified_and_readonly(self):
        _path, location = self.steam()
        records = self.collect()
        self.assertEqual(records[0]['name'], 'Counter-Strike 2')
        rules, manifest = footprint.apply([], {'games': records})
        self.assertEqual(rules[0]['paths'][0]['type'], 'protected')
        self.assertEqual(manifest['entities'][rules[0]['id']]['uninstall_string'], '')
        self.assertEqual(manifest['paths'][rules[0]['id']][0]['path'], str(location))

    def test_libraryfolders_modern_and_legacy(self):
        other = self.root / 'second'
        (other / 'steamapps/common/My Game').mkdir(parents=True)
        (other / 'steamapps/appmanifest_123.acf').write_text(
            '"AppState" { "appid" "123" "name" "My Game" "installdir" "My Game" }')
        for value in ('"1" { "path" ' + json.dumps(str(other)) + ' }',
                      '"1" ' + json.dumps(str(other))):
            with self.subTest(value=value):
                (self.apps / 'libraryfolders.vdf').write_text('"libraryfolders" { '+value+' }')
                self.assertEqual(self.collect()[0]['name'], 'My Game')

    def test_scan_parent_finds_unregistered_library(self):
        self.steam()
        result = games.collect(steam_roots=[], epic_manifests=[], scan_root=self.root)
        self.assertEqual(len(result), 1)

    def test_duplicate_library_and_missing_game(self):
        path, _ = self.steam()
        self.assertEqual(len(games.collect(steam_roots=[self.library]*2, epic_manifests=[])), 1)
        path.write_text('"AppState" {"appid" "730" "name" "Gone" "installdir" "Gone"}')
        self.assertEqual(self.collect(), [])

    def test_traversal_absolute_path_and_appid_mismatch_rejected(self):
        path, _ = self.steam()
        for folder in ('..', '../escape', r'C:\Windows', 'a/b', '.'):
            path.write_text('"AppState" { "appid" "730" "name" "Bad" "installdir" '+json.dumps(folder)+' }')
            self.assertIsNone(games.steam_manifest(path))
        path.write_text('"AppState" {"appid" "999" "name" "Bad" "installdir" "Existing"}')
        self.assertIsNone(games.steam_manifest(path))

    def test_size_limit_and_invalid_documents(self):
        path, _ = self.steam()
        path.write_bytes(b'x'*(games.MAX_MANIFEST_BYTES+1))
        self.assertEqual(games.read_small(path), '')
        for text in ('"AppState" {', '"AppState" "not object"', '{{}}'):
            path.write_text(text)
            self.assertIsNone(games.steam_manifest(path))
        self.assertEqual(games.parse_vdf('"a" {' * 17 + '}' * 17), {})

    def test_vdf_comments_unicode_and_escapes(self):
        self.assertEqual(games.parse_vdf('// comment\n"a" {"name" "中文 \\"游戏\\""}'),
                         {'a': {'name': '中文 "游戏"'}})

    def test_cancel_timeout_and_count_cap(self):
        self.steam()
        self.steam('123', 'Second', 'Second')
        stop = threading.Event(); stop.set()
        self.assertEqual(self.collect(cancel_event=stop), [])
        self.assertEqual(self.collect(time_budget=0), [])
        self.assertEqual(len(self.collect(max_games=1)), 1)

    def test_epic_custom_path_and_invalid_input(self):
        folder = self.root / 'Epic Games' / 'SomeGame'; folder.mkdir(parents=True)
        path = self.root / 'test.item'
        data = {'AppName': 'id-123', 'DisplayName': 'A New Game', 'InstallLocation': str(folder)}
        path.write_text(json.dumps(data))
        self.assertEqual(games.epic_manifest(path)['name'], 'A New Game')
        for bad in ({**data, 'bIsIncompleteInstall': True}, {**data, 'InstallLocation': str(folder.parent)},
                    [], {**data, 'DisplayName': None}, {**data, 'InstallLocation': 'relative'}):
            path.write_text(json.dumps(bad))
            self.assertIsNone(games.epic_manifest(path))

    def test_manifest_game_not_swallowed_by_launcher(self):
        _, location = self.steam()
        launcher = {'id': 'steam', 'software': 'Steam', 'paths': [{'path': str(self.library), 'type': 'protected'}]}
        rules = main.SoftwareRules([launcher], [])
        merged, _ = footprint.apply([launcher], {'games': self.collect()}, rules.match_dir)
        result = main.SoftwareRules(merged, []).match_dir(str(location))
        self.assertNotEqual(result['rule_id'], 'steam')
        self.assertEqual(result['software'], 'Counter-Strike 2')

    def test_known_game_name_beats_launcher_path(self):
        launcher = {'id': 'steam', 'software': 'Steam', 'paths': []}
        game = {'id': 'cs2', 'software': '反恐精英2', 'aliases': ['Counter-Strike 2'], 'paths': []}
        entity = {'name': 'Counter-Strike 2', 'install_location': str(self.root / 'CS2')}
        self.assertEqual(footprint.match_rule(entity, [launcher, game],
            lambda _: {'rule_id': 'steam', 'root': str(self.root), 'type': 'protected'}), 'cs2')

    def test_ambiguous_and_generic_aliases_not_guessed(self):
        rules = [{'id': 'one', 'software': 'One', 'aliases': ['shared', 'client']},
                 {'id': 'two', 'software': 'Two', 'aliases': ['shared']}]
        for name in ('shared', 'client'):
            self.assertEqual(footprint.match_rule({'name': name, 'install_location': str(self.root)}, rules), '')

    def test_trie_glob_does_not_leak_into_absolute_siblings(self):
        idx = main.RuleIndex()
        for root, sid in [(r'**\5EClient', 'fivee'), (r'C:\Apps\Specific', 'specific'),
                          (r'C:\Vendor\**\Game', 'game')]:
            idx.add(root, {'root': root, 'rule_id': sid, 'type': 'protected'})
        self.assertIsNone(idx.match(r'D:\Backup\C:\Apps\Specific'))
        self.assertIsNone(idx.match(r'C:\Vendor\Other'))
        self.assertEqual(idx.match(r'C:\Vendor\Game')['rule_id'], 'game')
        self.assertEqual(idx.match(r'C:\Vendor\One\Two\Game')['rule_id'], 'game')
        self.assertEqual(idx.match(r'E:\download\5EClient\resources')['rule_id'], 'fivee')
        self.assertIsNone(idx.match(r'E:\download\5EClientBackup'))

    def test_catalog_fivee_alias_and_portable_path(self):
        raw, patterns, _ = software_db.load_rules(Path(main.__file__).parent / 'software_database.db')
        rules = main.SoftwareRules(raw, patterns)
        self.assertEqual(rules.match_dir(r'E:\download\5EClient')['rule_id'], 'five_e_client')
        self.assertEqual(footprint.match_rule({'name': '5EClient 8.2.8',
            'install_location': r'F:\Custom\RenamedClient'}, raw), 'five_e_client')
        self.assertEqual(rules.match_dir(r'E:\download\5EClient')['type'], 'protected')
        self.assertIsNone(rules.declared_cache_root(r'E:\download\5EClient'))

    def test_game_scan_accounts_data_without_cleanup(self):
        _, location = self.steam()
        (location / 'save.dat').write_bytes(b'abcde')
        raw, _ = footprint.apply([], {'games': self.collect()})
        rules = main.SoftwareRules(raw, [])
        events = queue.Queue()
        main.scandir_walk(str(location), threading.Event(), events, rules=rules)
        result = next(e for e in list(events.queue) if e.get('type') == 'finished')
        self.assertEqual(result['total_bytes'], 5)
        self.assertTrue(all(not row['clearable'] for row in result['software']))

    def test_remote_manifest_paths_rejected_without_reading(self):
        self.assertFalse(games.local_directory(r'\\server\share\Games'))
        with patch.object(games.os, 'lstat', side_effect=AssertionError('must not access remote path')):
            self.assertEqual(games.read_small(r'\\server\share\manifest.item'), '')

    def test_older_database_without_alias_table_still_loads(self):
        path = self.root / 'old.db'
        shutil.copy2(Path(main.__file__).parent / 'software_database.db', path)
        conn = sqlite3.connect(path)
        conn.execute('DROP TABLE alias'); conn.commit(); conn.close()
        rules, _, info = software_db.load_rules(path)
        self.assertTrue(rules)
        self.assertEqual(info['error'], '')


if __name__ == '__main__':
    unittest.main()
