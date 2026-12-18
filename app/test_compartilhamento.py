import json
import tempfile
import unittest
from pathlib import Path

import compartilhamento
import slskd_conta

YML = """instance_name: x
shares:
  directories:
    - "/Users/x/Music/Soulseek-Playlist/Compartilhadas"
web:
  port: 5030
soulseek:
  username: "a"
  password: "b"
"""


class SharesYamlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cfg = Path(self.temp.name) / 'slskd.yml'

    def test_read_and_write_keep_the_rest(self):
        self.cfg.write_text(YML, encoding='utf-8')
        self.assertEqual(slskd_conta.read_shares(self.cfg), ['/Users/x/Music/Soulseek-Playlist/Compartilhadas'])
        self.assertTrue(slskd_conta.write_shares(['/a', '/b c'], self.cfg))
        text = self.cfg.read_text(encoding='utf-8')
        self.assertEqual(slskd_conta.read_shares(self.cfg), ['/a', '/b c'])
        self.assertIn('web:\n  port: 5030', text)
        self.assertIn('username: "a"', text)
        self.assertFalse(slskd_conta.write_shares(['/a', '/b c'], self.cfg))   # sem mudança: não regrava

    def test_empty_list_and_missing_block(self):
        self.cfg.write_text('shares:\n  directories: []\nweb:\n  port: 1\n', encoding='utf-8')
        self.assertEqual(slskd_conta.read_shares(self.cfg), [])
        slskd_conta.write_shares(['/x'], self.cfg)
        self.assertEqual(slskd_conta.read_shares(self.cfg), ['/x'])
        self.assertIn('web:\n  port: 1', self.cfg.read_text(encoding='utf-8'))
        self.cfg.write_text('web:\n  port: 1\n', encoding='utf-8')
        slskd_conta.write_shares(['/y'], self.cfg)
        self.assertEqual(slskd_conta.read_shares(self.cfg), ['/y'])
        slskd_conta.write_shares([], self.cfg)
        self.assertEqual(slskd_conta.read_shares(self.cfg), [])


def caminhos(cfg):
    return [compartilhamento.caminho_da_entrada(e) for e in slskd_conta.read_shares(cfg)]


class SincronizarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name) / 'base'
        self.dest = Path(self.temp.name) / 'DJ'
        self.cfg = Path(self.temp.name) / 'slskd.yml'
        self.cfg.write_text(YML, encoding='utf-8')
        self.nova = self.base / 'Nova'
        self.nova.mkdir(parents=True)
        (self.nova / 'criterios_busca.json').write_text(json.dumps({'output_dir': str(self.dest / 'Nova')}), encoding='utf-8')
        self.antiga = self.base / 'Antiga'
        self.antiga.mkdir()
        (self.antiga / 'criterios_busca.json').write_text('{}', encoding='utf-8')
        self.roots = [self.nova, self.antiga]

    def test_shares_each_delivery_folder_only(self):
        self.assertTrue(compartilhamento.sincronizar(self.base, self.roots, self.cfg))
        shares = caminhos(self.cfg)
        self.assertIn(str(self.dest / 'Nova'), shares)
        self.assertIn(str(self.antiga / 'Prontas para Rekordbox'), shares)
        self.assertIn('/Users/x/Music/Soulseek-Playlist/Compartilhadas', shares)   # a do usuário continua
        self.assertNotIn(str(self.base), shares)
        self.assertTrue((self.dest / 'Nova').is_dir())
        self.assertFalse(compartilhamento.sincronizar(self.base, self.roots, self.cfg))   # idempotente

    def test_folder_inside_existing_share_is_not_added_again(self):
        self.cfg.write_text(YML.replace('/Users/x/Music/Soulseek-Playlist/Compartilhadas', str(self.dest)), encoding='utf-8')
        compartilhamento.sincronizar(self.base, [self.nova], self.cfg)
        self.assertEqual(caminhos(self.cfg), [str(self.dest)])

    def test_turning_off_removes_only_what_the_app_added(self):
        compartilhamento.sincronizar(self.base, self.roots, self.cfg)
        compartilhamento.definir(self.base, False)
        self.assertTrue(compartilhamento.sincronizar(self.base, self.roots, self.cfg))
        self.assertEqual(caminhos(self.cfg), ['/Users/x/Music/Soulseek-Playlist/Compartilhadas'])
        self.assertFalse(compartilhamento.carregar(self.base)['ativo'])
        self.assertFalse(compartilhamento.sincronizar(self.base, self.roots, self.cfg))   # desligado: não readiciona
        compartilhamento.definir(self.base, True)
        self.assertTrue(compartilhamento.sincronizar(self.base, self.roots, self.cfg))

    def test_nested_delivery_folders_collapse(self):
        outra = self.base / 'Outra'
        outra.mkdir()
        (outra / 'criterios_busca.json').write_text(json.dumps({'output_dir': str(self.dest / 'Nova' / 'sub')}), encoding='utf-8')
        self.assertEqual(compartilhamento.desejadas([self.nova, outra]), [(str(self.dest / 'Nova'), 'Nova')])

    def test_same_folder_name_gets_unique_aliases_and_old_entries_are_migrated(self):
        for nome in ('P1', 'P2'):
            r = self.base / nome
            r.mkdir()
            (r / 'criterios_busca.json').write_text('{}', encoding='utf-8')   # ambas: .../Prontas para Rekordbox
        roots = [self.base / 'P1', self.base / 'P2']
        # estado deixado pela versão 1.2.0: caminhos sem apelido, marcados como do app
        slskd_conta.write_shares(['/Users/x/Music/Soulseek-Playlist/Compartilhadas'] + [str(r / 'Prontas para Rekordbox') for r in roots], self.cfg)
        compartilhamento.salvar(self.base, {'ativo': True, 'gerenciadas': [str(r / 'Prontas para Rekordbox') for r in roots]})
        self.assertTrue(compartilhamento.sincronizar(self.base, roots, self.cfg))
        entradas = slskd_conta.read_shares(self.cfg)
        apelidos = [e[1:e.index(']')] for e in entradas if e.startswith('[')]
        self.assertEqual(sorted(apelidos), ['P1', 'P2'])
        self.assertEqual(len(set(apelidos)), 2)
        self.assertFalse(compartilhamento.sincronizar(self.base, roots, self.cfg))


if __name__ == '__main__':
    unittest.main()
