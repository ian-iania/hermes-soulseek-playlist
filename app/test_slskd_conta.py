import tempfile
import unittest
from pathlib import Path

import slskd_conta as sc

CONFIG = '''instance_name: musicas-local
web:
  authentication:
    api_keys:
      playlist_local:
        key: "abc"
soulseek:
  username: null
  password: null
  listen_port: 50300
logger:
  no_color: true
'''


class ContaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.config = Path(self.temp.name) / 'slskd.yml'
        self.config.write_text(CONFIG)

    def tearDown(self):
        self.temp.cleanup()

    def test_writes_only_the_soulseek_block_and_escapes(self):
        sc.write_account('  dj teste ', 'se"nha: #1', self.config)
        text = self.config.read_text()
        self.assertIn('  username: "dj teste"\n  password: "se\\"nha: #1"\n  listen_port: 50300\n', text)
        self.assertIn('        key: "abc"\n', text)
        self.assertTrue(text.endswith('logger:\n  no_color: true\n'))
        self.assertEqual(oct(self.config.stat().st_mode & 0o777), '0o600')
        self.assertEqual(sc.current_username(self.config), 'dj teste')

    def test_second_change_replaces_instead_of_duplicating(self):
        sc.write_account('a', 'b', self.config)
        sc.write_account('c', 'd', self.config)
        text = self.config.read_text()
        self.assertEqual(text.count('username:'), 1)
        self.assertEqual(sc.current_username(self.config), 'c')

    def test_rejects_empty_long_and_control_characters(self):
        for user, password in (('', 'x'), ('x', ''), ('x' * 31, 'p'), ('a\nb', 'p'), ('a', 'p\n')):
            with self.assertRaises(sc.ContaError):
                sc.write_account(user, password, self.config)
        self.assertIsNone(sc.current_username(self.config))

    def test_missing_config_is_a_clear_error(self):
        with self.assertRaises(sc.ContaError):
            sc.write_account('a', 'b', Path(self.temp.name) / 'nao.yml')

    def test_restart_kills_old_process_and_starts_detached(self):
        binary = Path(self.temp.name) / 'opt' / '0.26.2' / 'slskd'
        binary.parent.mkdir(parents=True)
        binary.write_text('')
        older = Path(self.temp.name) / 'opt' / '0.9.10' / 'slskd'
        older.parent.mkdir(parents=True)
        older.write_text('')
        self.assertEqual(sc.slskd_binary(Path(self.temp.name) / 'opt'), binary)
        calls, started = [], []
        sc.restart(binary, self.config, run=lambda cmd, **k: calls.append(cmd),
                   popen=lambda cmd, **k: started.append((cmd, k)), sleep=lambda s: None)
        self.assertEqual(calls, [['pkill', '-f', str(binary)]])
        command, kwargs = started[0]
        self.assertEqual(command[:3], [str(binary), '--app-dir', str(self.config.parent)])
        self.assertTrue(kwargs['start_new_session'])
        self.assertEqual(kwargs['cwd'], str(binary.parent))


    def test_stop_kills_slskd_without_starting_it_again(self):
        binary = Path(self.temp.name) / 'opt' / '0.26.2' / 'slskd'
        binary.parent.mkdir(parents=True)
        binary.write_text('')
        calls = []
        sc.stop(binary, run=lambda cmd, **k: calls.append(cmd), sleep=lambda s: None)
        self.assertEqual(calls, [['pkill', '-f', str(binary)]])


if __name__ == '__main__':
    unittest.main()
