"""Já tenho no computador: varredura, regras de comparação e marcas no progresso (sem rede)."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import biblioteca_local as bl
from runner import Runner, single_instance


class FakeValidator:
    """Arquivo "ok" se o nome não diz o contrário; "192" = MP3 192 kbps; "curta" = outra duração."""

    def __init__(self):
        self.calls = []

    def validate(self, path, candidate, track):
        self.calls.append(path)
        name = str(path)
        if 'curta' in name:
            raise ValueError('Duração não corresponde à versão exata')
        if '192' in name:
            raise ValueError('MP3 não é MPEG1 Layer3 CBR320 em todos os frames')
        if 'aac' in name:
            raise ValueError('Codec/resolução real não é a fonte lossless solicitada')
        return {'format': candidate['format']}

    def probe(self, path):
        if '192' in str(path):
            return {'streams': [{'codec_type': 'audio', 'codec_name': 'mp3', 'bit_rate': '192000'}]}
        return {'streams': [{'codec_type': 'audio', 'codec_name': 'aac'}]}


def touch(path, size=1000):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'\0' * size)
    return path


TRACKS = [
    {'position': 1, 'spotify_id': 'a1', 'title': 'Beautiful Burnout', 'artists': [{'name': 'Underworld'}],
     'artists_display': 'Underworld', 'duration_ms': 489000},
    {'position': 2, 'spotify_id': 'a2', 'title': 'Ghostrack - Black Strobe Remix', 'artists': [{'name': 'Fritz'}],
     'artists_display': 'Fritz', 'duration_ms': 400000},
    {'position': 3, 'spotify_id': 'a3', 'title': 'Teardrop', 'artists': [{'name': 'Massive Attack'}],
     'artists_display': 'Massive Attack', 'duration_ms': 330000},
]


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.base = self.home / 'Music' / 'Soulseek-Playlist'
        self.music = self.home / 'Music'
        self.config = self.home / 'biblioteca.json'
        bl.save_config({'ativo': True, 'pastas': [str(self.music)]}, self.config)
        self.root = self.playlist('Nova', TRACKS)
        self.validator = FakeValidator()

    def tearDown(self):
        self.temp.cleanup()

    def playlist(self, name, tracks, progress=None, criteria=None):
        root = self.base / name
        root.mkdir(parents=True)
        (root / 'playlist.json').write_text(json.dumps({'playlist_name': name, 'tracks': tracks}))
        (root / 'criterios_busca.json').write_text(json.dumps(criteria or {
            'format_preference': ['WAV', 'FLAC', 'AIFF', 'ALAC', 'MP3_CBR_320'],
            'output_dir': str(self.music / 'Garimpo Digital' / name)}))
        if progress is not None:
            (root / 'progresso.json').write_text(json.dumps({'tracks': progress}))
        return root

    def check(self, **kwargs):
        return bl.check(self.root, base=self.base, config_path=self.config, validator=self.validator, now=100, **kwargs)

    def records(self):
        return json.loads((self.root / 'progresso.json').read_text())['tracks']


class ScanTests(Base):
    def test_indexes_audio_only_and_skips_what_is_not_the_users_music(self):
        touch(self.music / 'DJ' / 'Underworld - Beautiful Burnout.mp3')
        touch(self.music / 'DJ' / 'capa.jpg')
        touch(self.music / 'DJ' / '.oculto.mp3')
        touch(self.music / 'DJ' / '001 - Underworld - Beautiful Burnout.partial.mp3')
        touch(self.music / 'Music Library.musiclibrary' / 'Underworld - Beautiful Burnout.mp3')
        touch(self.music / '.Trash' / 'Underworld - Beautiful Burnout.mp3')
        touch(self.base / 'Downloads' / 'Nova' / '001' / 'Underworld - Beautiful Burnout.flac')
        touch(self.base / 'Incompletos' / 'Underworld - Beautiful Burnout.flac')
        os.symlink(self.music / 'DJ' / 'Underworld - Beautiful Burnout.mp3', self.music / 'link.mp3')
        index, stats = bl.scan([self.music], bl.excluded_folders(self.base))
        paths = [p for entries in index.values() for p, _ in entries]
        self.assertEqual(paths, [str(self.music / 'DJ' / 'Underworld - Beautiful Burnout.mp3')])
        self.assertEqual(stats, {'arquivos': 1, 'completa': True})

    def test_stops_at_the_file_limit_and_says_it_is_incomplete(self):
        for i in range(5):
            touch(self.music / f'Artista - Faixa {i}.mp3')
        _, stats = bl.scan([self.music], max_files=3)
        self.assertEqual(stats, {'arquivos': 3, 'completa': False})

    def test_folders_include_delivery_folders_without_repeating_nested_ones(self):
        outside = self.home / 'Externo' / 'Prontas'
        outside.mkdir(parents=True)
        (self.music / 'Garimpo Digital' / 'Nova').mkdir(parents=True)
        other = self.playlist('Outra', [], criteria={'output_dir': str(outside)})
        self.assertTrue(other.is_dir())
        folders = bl.folders_to_scan(self.base, bl.load_config(self.config))
        self.assertEqual(folders, [self.music, outside])   # caminho como o usuário conhece, não o "resolvido"

    def test_symlinked_parent_keeps_the_users_path(self):
        # macOS: /var é atalho para /private/var. O caminho gravado e mostrado é o de quem pediu.
        real = self.home / 'real'
        (real / 'Musicas').mkdir(parents=True)
        os.symlink(real, self.home / 'atalho')
        shown = self.home / 'atalho' / 'Musicas'
        self.assertEqual(bl.folders_to_scan(self.home / 'nada', {'pastas': [str(shown), str(real / 'Musicas')]}), [shown])


class CheckTests(Base):
    def test_marks_exact_matches_with_the_path_and_the_best_format_first(self):
        mp3 = touch(self.music / 'Garimpo Digital' / 'Antiga' / '007 - Underworld - Beautiful Burnout.mp3')
        flac = touch(self.music / 'Underworld' / 'Barking' / '03 Beautiful Burnout.flac')   # artista na pasta
        result = self.check()
        self.assertEqual((result['ja_tenho'], result['conferidas'], result['qualidade_menor']), (1, 3, 0))
        record = self.records()['1']
        self.assertEqual(record['status'], 'exists_in_other_library')
        self.assertTrue(record['skip_download'] and record['exists_in_other_library'])
        self.assertEqual((record['local_path'], record['local_format']), (str(flac), 'FLAC'))
        self.assertEqual(record['local_copies'], [str(flac), str(mp3)])
        self.assertEqual(record['external_library_source'], 'computador')
        self.assertNotIn('2', self.records())   # nada achado: o progresso dessa faixa não é criado
        check = json.loads((self.root / 'playlist.json').read_text())['local_library_check']
        self.assertEqual((check['ja_tenho'], check['em']), (1, 100))

    def test_runner_then_skips_the_track_without_searching_or_downloading(self):
        touch(self.music / 'Underworld - Beautiful Burnout.mp3')
        self.check()
        api = mock.Mock()
        matcher = mock.Mock(side_effect=AssertionError('não pode buscar'))
        result = Runner(self.root, TRACKS[:1], {'automatic_download_enabled': True}, api=api, matcher=matcher,
                        max_wait=0).run(download=True)
        self.assertEqual(result['tracks']['1']['status'], 'exists_in_other_library')
        self.assertEqual(result['already_in_external_library'], 1)
        self.assertEqual(api.mock_calls, [])

    def test_other_version_other_artist_or_other_duration_is_not_the_same_track(self):
        touch(self.music / 'Fritz - Ghostrack.mp3')                         # sem o remix
        touch(self.music / 'Fritz - Ghostrack (Extended Mix).mp3')          # outra versão
        touch(self.music / 'Outro Artista - Teardrop.mp3')                  # outro artista
        touch(self.music / 'Teardrop.mp3')                                  # sem artista em lugar nenhum
        touch(self.music / 'Underworld' / 'Beautiful Burnout curta.mp3')    # nome não casa
        touch(self.music / 'Underworld - Beautiful Burnout (curta).mp3')    # nome não casa
        result = self.check()
        self.assertEqual(result['ja_tenho'], 0)
        self.assertFalse((self.root / 'progresso.json').exists())

    def test_duration_is_checked_in_the_real_file(self):
        touch(self.music / 'curta' / 'Underworld - Beautiful Burnout.mp3')
        self.assertEqual(self.check()['ja_tenho'], 0)

    def test_lower_quality_copy_is_reported_and_the_track_is_still_downloaded(self):
        touch(self.music / '192' / 'Massive Attack - Teardrop.mp3')
        result = self.check()
        self.assertEqual((result['ja_tenho'], result['qualidade_menor']), (0, 1))
        record = self.records()['3']
        self.assertEqual(record['status'], 'pending')
        self.assertNotIn('skip_download', record)
        self.assertEqual(record['local_lower_quality']['motivo'], 'MP3 192 kbps')
        self.assertIn('qualidade menor', bl.describe(result))

    def test_format_not_accepted_by_the_playlist_is_only_reported(self):
        self.root = self.playlist('SoWav', TRACKS, criteria={'format_preference': ['WAV']})
        touch(self.music / 'Massive Attack - Teardrop.mp3')
        result = self.check()
        self.assertEqual((result['ja_tenho'], result['qualidade_menor']), (0, 1))
        self.assertIn('não aceito', self.records()['3']['local_lower_quality']['motivo'])

    def test_lossy_m4a_is_not_alac(self):
        touch(self.music / 'aac' / 'Massive Attack - Teardrop.m4a')
        self.check()
        self.assertEqual(self.records()['3']['local_lower_quality']['motivo'], 'AAC (com perda)')

    def test_ready_active_excluded_and_review_tracks_are_never_touched(self):
        tracks = [dict(TRACKS[0]), dict(TRACKS[1]), dict(TRACKS[2], excluded=True),
                  dict(TRACKS[0], position=4, spotify_id='a4', version_requires_review=True)]
        progress = {'1': {'position': 1, 'spotify_id': 'a1', 'status': 'completed_verified', 'final_path': '/x'},
                    '2': {'position': 2, 'spotify_id': 'a2', 'status': 'downloading', 'batch_id': 'b'}}
        self.root = self.playlist('Andando', tracks, progress=progress)
        touch(self.music / 'Underworld - Beautiful Burnout.mp3')
        touch(self.music / 'Fritz - Ghostrack (Black Strobe Remix).mp3')
        touch(self.music / 'Massive Attack - Teardrop.mp3')
        result = self.check()
        self.assertEqual((result['conferidas'], result['ja_tenho']), (0, 0))
        self.assertEqual(self.records(), progress)
        self.assertEqual(self.validator.calls, [])

    def test_not_found_tracks_waiting_for_a_new_search_can_be_marked(self):
        progress = {'3': {'position': 3, 'spotify_id': 'a3', 'status': 'notfound', 'next_retry_at': 999,
                          'retry_exhausted': True}}
        self.root = self.playlist('Faltando', TRACKS, progress=progress)
        touch(self.music / 'Massive Attack - Teardrop.wav')
        self.assertEqual(self.check()['ja_tenho'], 1)
        record = self.records()['3']
        self.assertEqual(record['status'], 'exists_in_other_library')
        self.assertNotIn('next_retry_at', record)

    def test_spreadsheet_marks_are_left_alone(self):
        progress = {'3': {'position': 3, 'spotify_id': 'a3', 'status': 'exists_in_other_library',
                          'exists_in_other_library': True, 'external_library_source': 'planilha.xlsx'}}
        self.root = self.playlist('Planilha', TRACKS, progress=progress)
        self.check()
        self.assertEqual(self.records()['3'], progress['3'])

    def test_file_gone_sends_the_track_back_to_the_search(self):
        path = touch(self.music / 'Massive Attack - Teardrop.mp3')
        self.check()
        path.unlink()
        result = self.check()
        self.assertEqual(result['voltaram_para_busca'], 1)
        record = self.records()['3']
        self.assertEqual(record['status'], 'pending')
        for key in ('skip_download', 'exists_in_other_library', 'local_path'):
            self.assertNotIn(key, record)

    def test_download_anyway_clears_the_mark_and_is_remembered(self):
        path = touch(self.music / 'Massive Attack - Teardrop.mp3')
        self.check()
        self.assertEqual(bl.local_path(self.root, 3), path)
        bl.download_anyway(self.root, 3, now=200)
        record = self.records()['3']
        self.assertEqual((record['status'], record['local_ignored'], record['local_ignored_path']), ('pending', True, str(path)))
        self.assertEqual(self.check()['ja_tenho'], 0)   # não volta a marcar
        with self.assertRaises(LookupError):
            bl.local_path(self.root, 3)
        with self.assertRaises(ValueError):
            bl.download_anyway(self.root, 1)

    def test_youtube_title_with_artist_and_title_swapped(self):
        track = {'position': 1, 'source': 'youtube', 'source_id': 'vid00000001', 'title': 'Teardrop',
                 'artists': [{'name': 'Massive Attack'}], 'artists_display': 'Massive Attack', 'duration_ms': 330000,
                 'alternate_reading': {'title': 'Massive Attack', 'artists': [{'name': 'Teardrop'}],
                                       'artists_display': 'Teardrop'}}
        self.root = self.playlist('Video', [track])
        touch(self.music / 'Teardrop - Massive Attack.mp3')
        self.assertEqual(self.check()['ja_tenho'], 1)
        self.assertEqual(self.records()['1']['source_id'], 'vid00000001')

    def test_only_the_requested_positions(self):
        touch(self.music / 'Underworld - Beautiful Burnout.mp3')
        touch(self.music / 'Massive Attack - Teardrop.mp3')
        result = self.check(positions=[3])
        self.assertEqual((result['conferidas'], result['ja_tenho']), (1, 1))
        self.assertEqual(list(self.records()), ['3'])

    def test_refused_while_a_round_is_running(self):
        touch(self.music / 'Massive Attack - Teardrop.mp3')
        with single_instance(self.root):
            with self.assertRaises(RuntimeError):
                self.check()

    def test_turned_off_checks_nothing(self):
        touch(self.music / 'Massive Attack - Teardrop.mp3')
        bl.change_config('ativo', False, self.config)
        self.assertEqual(self.check()['ativo'], False)
        self.assertFalse((self.root / 'progresso.json').exists())
        self.assertEqual(bl.describe({'ativo': False}), '')


class ConfigTests(unittest.TestCase):
    def test_default_add_remove_and_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'cfg' / 'biblioteca.json'
            self.assertEqual(bl.load_config(path), {'ativo': True, 'pastas': [str(Path.home() / 'Music')]})
            config = bl.change_config('adicionar', temp, path)
            self.assertIn(temp, config['pastas'])
            self.assertEqual(bl.change_config('adicionar', temp, path)['pastas'].count(temp), 1)
            self.assertNotIn(temp, bl.change_config('remover', temp, path)['pastas'])
            for bad in ('relativa/pasta', str(Path(temp) / 'nao-existe'), '', None):
                with self.assertRaises(ValueError):
                    bl.change_config('adicionar', bad, path)
            with self.assertRaises(ValueError):
                bl.change_config('ativo', 'sim', path)
            path.write_text('{"ativo": "x", "pastas": ["rel", 3, "/abs"]}')
            self.assertEqual(bl.load_config(path), {'ativo': True, 'pastas': ['/abs']})


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'precisa do ffmpeg')
class RealAudioTests(Base):
    """Arquivos de verdade: o codec e o MP3 320 CBR são conferidos no áudio, não no nome."""

    def setUp(self):
        super().setUp()
        self.validator = None   # AudioValidator de verdade

    def make(self, path, seconds, *codec):
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'sine=frequency=440:duration={seconds}',
                        '-ac', '2', '-ar', '44100', *codec, str(path)], check=True, timeout=60)
        return path

    def test_flac_and_mp3_320_count_mp3_128_does_not(self):
        tracks = [dict(TRACKS[0], duration_ms=20000), dict(TRACKS[2], duration_ms=20000),
                  dict(TRACKS[1], duration_ms=20000)]
        self.root = self.playlist('Real', tracks)
        flac = self.make(self.music / 'Underworld - Beautiful Burnout.flac', 20, '-c:a', 'flac')
        self.make(self.music / 'Massive Attack - Teardrop.mp3', 20, '-c:a', 'libmp3lame', '-b:a', '128k')
        mp3 = self.make(self.music / 'Fritz - Ghostrack (Black Strobe Remix).mp3', 21, '-c:a', 'libmp3lame', '-b:a', '320k')
        result = self.check()
        self.assertEqual((result['ja_tenho'], result['qualidade_menor']), (2, 1))
        records = self.records()
        self.assertEqual(records['1']['local_path'], str(flac))
        self.assertEqual(records['2']['local_path'], str(mp3))
        self.assertEqual(records['3']['local_lower_quality']['motivo'], 'MP3 128 kbps')


class DiscoExternoTests(Base):
    def setUp(self):
        super().setUp()
        self.hd = self.home / 'HD'
        touch(self.hd / 'Backup' / 'Underworld - Beautiful Burnout.wav')
        bl.change_config('adicionar', str(self.hd), self.config)

    def run_check(self, **kwargs):
        return bl.check(self.root, base=self.base, config_path=self.config, validator=self.validator, **kwargs)

    def record(self):
        return json.loads((self.root / 'progresso.json').read_text())['tracks']['1']

    def test_acha_no_hd_e_conta_so_o_que_faltava(self):
        first, second = self.run_check(), self.run_check()
        self.assertEqual((first['faltavam'], first['achadas_agora']), (3, 1))
        self.assertEqual((second['faltavam'], second['achadas_agora'], second['ja_tenho']), (2, 0, 1))
        self.assertIn('faltava(m), entre 1 arquivos de música: achei 1.', bl.describe_search(first))

    def test_hd_desconectado_nao_devolve_a_faixa_para_a_busca(self):
        self.run_check()
        self.hd.rename(self.home / 'desconectado')
        result = self.run_check()
        self.assertEqual((result['voltaram_para_busca'], result['pastas_ausentes']), (0, [str(self.hd)]))
        self.assertEqual(self.record()['status'], 'exists_in_other_library')
        self.assertIn('HD desconectado', bl.describe_search(result))

    def test_arquivo_apagado_com_o_hd_ligado_volta_para_a_busca(self):
        self.run_check()
        (self.hd / 'Backup' / 'Underworld - Beautiful Burnout.wav').unlink()
        self.assertEqual(self.run_check()['voltaram_para_busca'], 1)
        self.assertEqual(self.record()['status'], 'pending')

    def test_varredura_cortada_nao_desfaz_marca_de_arquivo_que_existe(self):
        self.run_check()
        with mock.patch.object(bl, 'scan', return_value=({}, {'arquivos': 9, 'completa': False})):
            self.assertEqual(self.run_check()['voltaram_para_busca'], 0)

    def test_pasta_de_outro_usuario_e_recusada_com_explicacao(self):
        with mock.patch.object(bl.os, 'access', return_value=False), self.assertRaisesRegex(ValueError, 'outro usuário'):
            bl.change_config('adicionar', str(self.music), self.config)

    def test_volume_do_macos_fora_da_configuracao(self):
        self.assertTrue(bl._unreachable('/Volumes/NaoExiste123/a/b.wav', []))
        self.assertFalse(bl._unreachable(str(self.music / 'a.wav'), []))

    def test_achada_mas_ainda_nao_pedida_tambem_e_conferida(self):
        self.assertTrue(bl.eligible(TRACKS[0], {'status': 'ready_pending'}))
        self.assertFalse(bl.eligible(TRACKS[0], {'status': 'queued', 'batch_id': 'b'}))


if __name__ == '__main__':
    unittest.main()
