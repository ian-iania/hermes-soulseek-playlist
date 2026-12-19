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


class MudancaDeContaTests(unittest.TestCase):
    """change(): confere o login, volta atrás se a senha for recusada e guarda a cópia no Keychain."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = Path(self.temp.name) / 'slskd.yml'
        self.config.write_text(CONFIG)
        (self.config.parent / 'logs').mkdir()
        self.log = self.config.parent / 'logs' / 'slskd-20261219.log'
        self.log.write_text('')
        self.binary = Path(self.temp.name) / 'slskd'
        self.binary.write_text('')
        self.keychain = {}
        sc.write_account('antigo', 'senhaboa', self.config)

    def _run(self, cmd, **kwargs):
        if cmd[0] == 'security' and cmd[1] == 'add-generic-password':
            self.keychain[cmd[cmd.index('-a') + 1]] = cmd[cmd.index('-w') + 1]
        if cmd[0] == 'security' and cmd[1] == 'find-generic-password':
            user = cmd[cmd.index('-a') + 1]
            return type('R', (), {'returncode': 0 if user in self.keychain else 44,
                                  'stdout': self.keychain.get(user, '') + '\n', 'stderr': ''})()
        return type('R', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()

    def _change(self, user, password, accepts):
        def popen(cmd, **kwargs):   # o slskd "sobe" e o Soulseek aceita ou recusa a senha gravada no slskd.yml
            now = sc.time.strftime('%Y-%m-%dT%H:%M:%S')
            password_now = sc.current_password(self.config)
            ok = password_now in accepts
            line = f'[{now}.000 INF] Logged in to the Soulseek server as {sc.current_username(self.config)}' if ok \
                else f'[{now}.000 ERR] Failed to reconnect: The server rejected login attempt: INVALIDPASS'
            with self.log.open('a') as out:
                out.write(line + '\n')
        return sc.change(user, password, self.config, binary=self.binary, run=self._run, popen=popen,
                         sleep=lambda s: None, verify_timeout=0)

    def test_accepted_password_is_saved_and_copied_to_keychain(self):
        self.assertEqual(self._change('novo', 'senhaNova', accepts={'senhaNova'}), 'novo')
        self.assertEqual(sc.current_username(self.config), 'novo')
        self.assertEqual(self.keychain, {'novo': 'senhaNova'})

    def test_rejected_password_rolls_back_to_the_previous_account(self):
        with self.assertRaises(sc.ContaError) as caught:
            self._change('antigo', 'errada', accepts={'senhaboa'})
        self.assertIn('recusou', str(caught.exception))
        self.assertEqual(sc.current_username(self.config), 'antigo')
        self.assertEqual(sc.current_password(self.config), 'senhaboa')   # a senha que funcionava não é perdida
        self.assertEqual(self.keychain, {})

    def test_blank_password_with_same_user_keeps_the_saved_password(self):
        self.assertEqual(self._change('antigo', '', accepts={'senhaboa'}), 'antigo')
        self.assertEqual(sc.current_password(self.config), 'senhaboa')
        self.assertEqual(self.keychain, {'antigo': 'senhaboa'})
        with self.assertRaises(sc.ContaError):   # em branco com outro usuário continua sendo erro
            self._change('outro', '', accepts=set())

    def test_login_result_reads_the_latest_event_after_a_time(self):
        self.log.write_text('[2026-12-19T10:00:00.000 INF] Logged in to the Soulseek server as a\n'
                            '[2026-12-19T11:00:00.000 ERR] Failed to reconnect: INVALIDPASS\n')
        self.assertEqual(sc.login_result(self.config), ('recusada', None))
        self.assertEqual(sc.login_result(self.config, since='2026-12-19T12:00:00'), (None, None))
        self.log.write_text('[2026-12-19T11:00:00.000 ERR] INVALIDPASS\n'
                            '[2026-12-19T11:05:00.000 INF] Logged in to the Soulseek server as zed\n')
        self.assertEqual(sc.login_result(self.config), ('ok', 'zed'))

    def test_restore_from_keychain_only_when_it_differs(self):
        self.assertIsNone(sc.restore_from_keychain(self.config, run=self._run))
        self.keychain['antigo'] = 'outra'
        self.assertEqual(sc.restore_from_keychain(self.config, run=self._run), ('antigo', 'outra'))
        self.keychain['antigo'] = 'senhaboa'
        self.assertIsNone(sc.restore_from_keychain(self.config, run=self._run))


if __name__ == '__main__':
    unittest.main()
