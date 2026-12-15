"""Excluir uma playlist e, se pedido, o que ela deixou no disco."""
import json
import os
import tempfile
import unittest
from pathlib import Path

import excluir_playlist
from runner import single_instance


class FakeApi:
    def __init__(self):
        self.cancelled = []

    def cancel(self, user, transfer_id):
        self.cancelled.append((user, transfer_id))


def build(base, output_dir=None, name='Lista'):
    """Playlist com 2 prontas (uma com cópia sem perda), downloads e um arquivo alheio no destino."""
    base = Path(base)
    root = base / name
    root.mkdir(parents=True)
    out = Path(output_dir) if output_dir else root / 'Prontas para Rekordbox'
    (out / 'Sem perda').mkdir(parents=True)
    files = {k: out / f'{k}.mp3' for k in ('a', 'b')}
    for f in files.values():
        f.write_bytes(b'x' * 10)
    lossless = out / 'Sem perda' / 'a.flac'
    lossless.write_bytes(b'y' * 20)
    (root / 'playlist.json').write_text(json.dumps({'playlist_name': 'Minha lista', 'tracks': []}))
    (root / 'criterios_busca.json').write_text(json.dumps({'output_dir': str(out)}))
    records = {'1': {'position': 1, 'status': 'completed_verified', 'final_path': str(files['a']),
                     'lossless_copy': {'path': str(lossless), 'format': 'FLAC'}},
               '2': {'position': 2, 'status': 'downloading', 'batch_id': 'b1', 'transfer_id': 't9',
                     'candidate': {'username': 'fulano'}, 'final_path': str(files['b'])}}
    (root / 'progresso.json').write_text(json.dumps({'tracks': records}))
    dl = base / 'Downloads' / name / '001'
    dl.mkdir(parents=True)
    (dl / 'a.flac').write_bytes(b'z' * 30)
    return root, out, files, lossless


class ExcluirPlaylistTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name) / 'base'
        self.base.mkdir()
        self.dest = Path(self.temp.name) / 'DJ'

    def tearDown(self):
        self.temp.cleanup()

    def test_plan_counts_without_touching_anything(self):
        root, out, files, lossless = build(self.base, self.dest)
        p = excluir_playlist.plan(self.base, root)
        self.assertEqual(p['nome'], 'Minha lista')
        self.assertEqual((p['prontas']['arquivos'], p['sem_perda']['arquivos']), (2, 1))
        self.assertEqual(p['downloads']['arquivos'], 1)
        self.assertEqual(p['transferencias_ativas'], 1)
        self.assertTrue(all(f.exists() for f in files.values()) and root.exists())

    def test_delete_everything_keeps_foreign_files_and_their_folder(self):
        root, out, files, lossless = build(self.base, self.dest)
        (out / 'minha-musica.mp3').write_bytes(b'meu')
        api = FakeApi()
        summary = excluir_playlist.delete(self.base, root, True, api=api)
        self.assertFalse(root.exists())
        self.assertFalse(files['a'].exists() or files['b'].exists() or lossless.exists())
        self.assertFalse((self.base / 'Downloads' / 'Lista').exists())
        self.assertTrue((out / 'minha-musica.mp3').exists())
        self.assertEqual(summary['pastas_mantidas'], [str(out)])
        self.assertEqual(summary['arquivos_apagados'], 4)
        self.assertEqual(api.cancelled, [('fulano', 't9')])

    def test_delete_everything_removes_empty_destination(self):
        root, out, files, lossless = build(self.base, self.dest)
        summary = excluir_playlist.delete(self.base, root, True)
        self.assertFalse(out.exists())
        self.assertEqual(summary['pastas_mantidas'], [])

    def test_keep_files_option_leaves_delivered_and_downloads_untouched(self):
        root, out, files, lossless = build(self.base, self.dest)
        excluir_playlist.delete(self.base, root, False)
        self.assertFalse(root.exists())
        self.assertTrue(files['a'].exists() and lossless.exists())
        self.assertTrue((self.base / 'Downloads' / 'Lista' / '001' / 'a.flac').exists())

    def test_destination_inside_playlist_folder(self):
        root, out, files, lossless = build(self.base)
        (root / 'backups').mkdir()
        excluir_playlist.delete(self.base, root, False)
        self.assertTrue(files['a'].exists())
        self.assertFalse((root / 'playlist.json').exists() or (root / 'backups').exists())
        root2, out2, files2, _ = build(self.base, name='Outra')
        excluir_playlist.delete(self.base, root2, True)
        self.assertFalse(root2.exists())

    def test_never_deletes_registered_path_outside_destination(self):
        root, out, files, lossless = build(self.base, self.dest)
        outside = Path(self.temp.name) / 'fora.mp3'
        outside.write_bytes(b'nao mexa')
        data = json.loads((root / 'progresso.json').read_text())
        data['tracks']['1']['final_path'] = str(outside)
        (root / 'progresso.json').write_text(json.dumps(data))
        excluir_playlist.delete(self.base, root, True)
        self.assertTrue(outside.exists())

    def test_symlink_in_registered_files_is_skipped(self):
        root, out, files, lossless = build(self.base, self.dest)
        alvo = Path(self.temp.name) / 'alvo.mp3'
        alvo.write_bytes(b'k')
        files['b'].unlink()
        os.symlink(alvo, files['b'])
        excluir_playlist.delete(self.base, root, True)
        self.assertTrue(alvo.exists())

    def test_rejects_non_playlist_and_outside_base(self):
        (self.base / 'Solta').mkdir()
        with self.assertRaises(ValueError):
            excluir_playlist.delete(self.base, self.base / 'Solta', True)
        root, *_ = build(Path(self.temp.name) / 'outra-base')
        with self.assertRaises(ValueError):
            excluir_playlist.delete(self.base, root, True)
        self.assertTrue(root.exists())

    def test_rejects_symlinked_playlist_folder(self):
        real, *_ = build(Path(self.temp.name) / 'real')
        os.symlink(real, self.base / 'Link')
        with self.assertRaises(ValueError):
            excluir_playlist.delete(self.base, self.base / 'Link', True)
        self.assertTrue(real.exists())

    def test_refuses_while_runner_holds_lock(self):
        root, out, files, lossless = build(self.base, self.dest)
        with single_instance(root):
            with self.assertRaises(ValueError) as ctx:
                excluir_playlist.delete(self.base, root, True)
        self.assertIn('Pausar', str(ctx.exception))
        self.assertTrue(root.exists() and files['a'].exists())

    def test_cancel_errors_do_not_stop_deletion(self):
        root, *_ = build(self.base, self.dest)

        class Broken:
            def cancel(self, *a):
                raise OSError('slskd fora do ar')
        excluir_playlist.delete(self.base, root, True, api=Broken())
        self.assertFalse(root.exists())


if __name__ == '__main__':
    unittest.main()
