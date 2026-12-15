"""Buscas de reserva, nomes de catálogo validados no Soulseek, nome de arquivo
tolerante e entrega em MP3 320 com cópia sem perda."""

import io
import json
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import matching
import nomes_alternativos as na
import runner


def track(position=1, title='Last (Elin aka Autorepeat Remix)', artists=('Crowdpleaser',), seconds=432, **extra):
    value = {'position': position, 'source': 'youtube', 'source_id': f'v{position:010d}', 'title': title,
             'artists': [{'name': a} for a in artists], 'artists_display': ', '.join(artists),
             'duration_ms': seconds * 1000, 'duration_tolerance_ms': 15000, 'version_requires_review': False}
    value.update(extra)
    return value


class FakeOpener:
    """Responde por trecho da URL; registra as chamadas e os cabeçalhos."""
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, request, timeout=None):
        self.calls.append((request.full_url, dict(request.header_items())))
        for fragment, body in self.routes.items():
            if fragment in request.full_url:
                if isinstance(body, Exception):
                    raise body
                return io.BytesIO(json.dumps(body).encode('utf-8'))
        raise OSError('sem rota: ' + request.full_url)


DEEZER = {'data': [
    {'title': 'Last (Elin aka Autorepeat Remix)', 'duration': 423, 'artist': {'name': 'Crowdpleaser'}},
    {'title': 'Last', 'duration': 326, 'artist': {'name': 'Crowdpleaser'}},              # duração longe demais
    {'title': 'Crowdpleaser', 'duration': 267, 'artist': {'name': "Autumn's Child"}},   # outro artista
]}
MUSICBRAINZ = {'recordings': [
    {'score': 100, 'title': 'Last (Elin aka Autorepeat remix)', 'length': 424000,
     'artist-credit': [{'name': 'Crowdpleaser', 'joinphrase': ' & '}, {'name': 'St. Plomb'}]},
    {'score': 40, 'title': 'Last', 'length': 432000, 'artist-credit': [{'name': 'Outro'}]}]}
DISCOGS_SEARCH = {'results': [{'id': 123}]}
DISCOGS_RELEASE = {'artists': [{'name': 'Crowdpleaser (2)'}], 'tracklist': [
    {'type_': 'track', 'title': 'Last (Elin Remix Extended)', 'duration': '7:10'},
    {'type_': 'heading', 'title': 'Lado B'}]}


class TextTests(unittest.TestCase):
    def test_search_text_and_short_title(self):
        self.assertEqual(na.search_text("Soul Mekanik L'il Silver Boogie Box"), 'Soul Mekanik Lil Silver Boogie Box')
        self.assertEqual(na.search_text('Hello?Repeat Soundsystem'), 'Hello Repeat Soundsystem')
        self.assertEqual(na.short_title('Find A Love (The Salute To Spencer (Gemini) Kincy Mix)'), 'Find A Love')
        self.assertEqual(na.short_title('Slow Escape - Original Mix'), 'Slow Escape')

    def test_fallback_queries_skip_what_was_already_searched(self):
        nested = track(title='Find A Love (The Salute To Spencer (Gemini) Kincy Mix)', artists=('Joint Movement Project',))
        self.assertEqual(na.fallback_queries(nested, ['Joint Movement Project Find A Love (The Salute To Spencer (Gemini) Kincy Mix)']),
                         ['Joint Movement Project Find A Love'])
        punct = track(title='Elevate Escalate', artists=('Hello?Repeat Soundsystem',))
        self.assertEqual(na.fallback_queries(punct, ['Hello?Repeat Soundsystem Elevate Escalate']),
                         ['Hello Repeat Soundsystem Elevate Escalate'])
        two = track(title='Wrong Way', artists=('Ark', 'Pit Spector'))
        self.assertEqual(na.fallback_queries(two, ['Ark Wrong Way']), ['Pit Spector Wrong Way'])
        self.assertEqual(na.fallback_queries(track(artists=()), []), [])


class CatalogTests(unittest.TestCase):
    def opener(self, **override):
        routes = {'api.deezer.com': DEEZER, 'musicbrainz.org': MUSICBRAINZ,
                  'database/search': DISCOGS_SEARCH, 'releases/123': DISCOGS_RELEASE}
        routes.update(override)
        return FakeOpener(routes)

    def test_suggest_keeps_only_same_artist_similar_title_and_compatible_duration(self):
        found = na.suggest(track(title='LAST (ELIN REMIX)'), config={'discogs_token': None},
                           opener=self.opener(), sleep=lambda _: None)
        # o MusicBrainz trouxe o mesmo nome (só muda a caixa): entra uma vez só
        self.assertEqual([(f['fonte'], f['title']) for f in found], [('Deezer', 'Last (Elin aka Autorepeat Remix)')])
        recordings = na.musicbrainz('Crowdpleaser', 'Last', self.opener(), sleep=lambda _: None)
        self.assertEqual([r['artists'] for r in recordings], [[{'name': 'Crowdpleaser'}, {'name': 'St. Plomb'}]])  # score < 80 fora

    def test_discogs_only_with_token_and_sends_it_as_header(self):
        opener = self.opener()
        found = na.suggest(track(title='LAST (ELIN REMIX)'), config={'discogs_token': 'T' * 40}, opener=opener, sleep=lambda _: None)
        self.assertIn(('Discogs', 'Last (Elin Remix Extended)'), [(f['fonte'], f['title']) for f in found])
        discogs = [h for url, h in opener.calls if 'discogs.com' in url]
        self.assertTrue(discogs and all(h.get('Authorization') == 'Discogs token=' + 'T' * 40 for h in discogs))
        self.assertTrue(all('token' not in url for url, _ in opener.calls))   # nunca na URL
        self.assertEqual(found[-1]['artists'], [{'name': 'Crowdpleaser'}])   # "(2)" do Discogs sai

    def test_a_catalog_offline_does_not_stop_the_others(self):
        found = na.suggest(track(title='LAST (ELIN REMIX)'), config={'discogs_token': None},
                           opener=self.opener(**{'api.deezer.com': OSError('fora')}), sleep=lambda _: None)
        self.assertEqual([f['fonte'] for f in found], ['MusicBrainz'])

    def test_current_name_is_not_suggested_again(self):
        found = na.suggest(track(title='Last (Elin aka Autorepeat Remix)'), config={'discogs_token': None},
                           opener=self.opener(), sleep=lambda _: None)
        self.assertEqual([f['fonte'] for f in found], [])

    def test_identity_and_config_file_is_private(self):
        opener = FakeOpener({'oauth/identity': {'username': 'persival'}})
        self.assertEqual(na.discogs_identity('x' * 40, opener), 'persival')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'sub' / 'catalogos.json'
            na.save_config('segredo' * 5, 'persival', path=path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(na.load_config(path), {'discogs_token': 'segredo' * 5, 'discogs_usuario': 'persival'})
            na.save_config(None, path=path)
            self.assertIsNone(na.load_config(path)['discogs_token'])


class FilenameNoiseTests(unittest.TestCase):
    def test_noise_goes_away_but_version_markers_stay(self):
        cases = {r'x\03-footclan-home_alone-tr.mp3': 'footclan home alone',
                 r'x\Footclan - Home Alone (Original Mix) [Fides] [rawmuzik.com].aiff': 'footclan home alone',
                 r'x\Le Grande Boofont - Bulbous (320kbps).mp3': 'le grande boofont bulbous',
                 r'x\A - Last (Elin aka Autorepeat Remix) [www.dj-promo.org].mp3': 'a last elin aka autorepeat remix',
                 r'x\Artist - Track [Extended Mix].wav': 'artist track extended mix',
                 r'x\01 - Slow Escape.flac': 'slow escape'}
        for filename, expected in cases.items():
            self.assertEqual(matching._filename_title(filename), expected, filename)


class Api:
    """slskd falso: cada busca devolve os arquivos da tabela cujas palavras estão todas na busca."""
    def __init__(self, files):
        self.files, self.queries = files, []

    def search(self, query, prefix, sleep=None, response_limit=None):
        self.queries.append(query)
        words = query.casefold().split()   # como o Soulseek: cada termo, como digitado, dentro do caminho
        files = [f for f in self.files if all(w in f['filename'].casefold() for w in words)]
        result = {'id': 's' + str(len(self.queries)), 'state': {'id': 's' + str(len(self.queries)), 'isComplete': True},
                  'responses': [{'username': 'peer', 'hasFreeUploadSlot': True, 'queueLength': 0, 'files': files}]}
        runner.atomic_json(str(prefix) + '-request.json', {'searchText': query})
        runner.atomic_json(str(prefix) + '-state.json', result['state'])
        runner.atomic_json(str(prefix) + '-responses.json', result['responses'])
        return result

    def logged_in(self):
        return True


def wav(name, seconds):
    return {'filename': 'Music\\' + name, 'size': 50_000_000, 'length': seconds, 'bitDepth': 16, 'sampleRate': 44100}


class RunnerFlowTests(unittest.TestCase):
    CRITERIA = {'search_query_strategy': 'broad_artist_core', 'format_preference': ['WAV', 'MP3_CBR_320'],
                'buscas_extras': True, 'nomes_alternativos': True}

    def run_find(self, temp, item, files, criteria=None, alternatives=None):
        root = Path(temp) / 'Lista'
        root.mkdir(exist_ok=True)
        (root / 'playlist.json').write_text(json.dumps({'tracks': [item]}))
        api = Api(files)
        batch = runner.Runner(root, [item], criteria or self.CRITERIA, api=api, alternatives=alternatives)
        return batch.find_candidates(item), api, root

    def test_fallback_search_finds_what_punctuation_hid(self):
        consulted = []
        with tempfile.TemporaryDirectory() as temp:
            item = track(title='Elevate Escalate', artists=('Hello?Repeat Soundsystem',), seconds=484,
                         source='spotify', spotify_id='sp1')
            found, api, _ = self.run_find(temp, item, [wav('Hello Repeat Soundsystem - Elevate Escalate.wav', 484)],
                                          alternatives=lambda t: consulted.append(t) or [])
            self.assertEqual(api.queries, ['Hello?Repeat Soundsystem Elevate Escalate', 'Hello Repeat Soundsystem Elevate Escalate'])
            self.assertEqual(len(found), 1)
            self.assertEqual(consulted, [])   # Spotify: catálogo só depois das buscas de reserva

    def test_youtube_tries_the_catalog_name_before_the_fallback_searches(self):
        official = {'artists': [{'name': 'Hello?Repeat Soundsystem'}], 'artists_display': 'Hello?Repeat Soundsystem',
                    'title': 'Elevate Escalate (Original Mix)', 'duration_ms': 484000, 'fonte': 'Discogs'}
        order = []
        with tempfile.TemporaryDirectory() as temp:
            item = track(title='Elevate Escalate', artists=('Hello?Repeat Soundsystem',), seconds=484)
            files = [wav('Hello Repeat Soundsystem - Elevate Escalate.wav', 484)]
            found, api, _ = self.run_find(temp, item, files, alternatives=lambda t: order.append('catalogo') or [official])
            self.assertEqual(order, ['catalogo'])
            self.assertEqual(api.queries, ['Hello?Repeat Soundsystem Elevate Escalate',
                                           'Hello Repeat Soundsystem Elevate Escalate'])
            self.assertEqual((found[0]['reading'], found[0]['alternativa']), ('alternativa', 0))

    def test_catalog_name_is_validated_in_soulseek_persisted_and_used_for_the_file_name(self):
        official = {'artists': [{'name': 'Soul Mekanik'}], 'artists_display': 'Soul Mekanik',
                    'title': 'Lil Silver Boogie Box (Illegal 303 Version)', 'duration_ms': 444000, 'fonte': 'Deezer'}
        with tempfile.TemporaryDirectory() as temp:
            item = track(title="L'il Silver Boogie Box (Illegal 303 Mix)", artists=('Soul Mekanik',), seconds=436)
            files = [wav('Soul Mekanik - Lil Silver Boogie Box (Illegal 303 Version).wav', 441)]
            found, api, root = self.run_find(temp, item, files, alternatives=lambda t: [official])
            self.assertEqual(api.queries[-1], 'Soul Mekanik Lil Silver Boogie Box')
            self.assertEqual((found[0]['reading'], found[0]['alternativa']), ('alternativa', 0))
            saved = json.loads((root / 'playlist.json').read_text())['tracks'][0]
            self.assertTrue(saved['alternativas'][0]['verificada'])
            named = runner.reading_track(saved, found[0])
            self.assertEqual(named['title'], 'Lil Silver Boogie Box (Illegal 303 Version)')
            self.assertEqual(named['duration_ms'], 436000)   # a duração continua a da faixa

    def test_catalog_is_consulted_once_and_unverified_names_are_kept_out(self):
        calls = []
        wrong = {'artists': [{'name': 'Soul Mekanik'}], 'artists_display': 'Soul Mekanik',
                 'title': 'Lil Silver Boogie Box (Outra Versao)', 'duration_ms': 436000, 'fonte': 'Deezer'}
        with tempfile.TemporaryDirectory() as temp:
            item = track(title="L'il Silver Boogie Box (Illegal 303 Mix)", artists=('Soul Mekanik',), seconds=436)
            files = [wav('Soul Mekanik - Lil Silver Boogie Box (Illegal 303 Version).wav', 441)]
            found, _, root = self.run_find(temp, item, files, alternatives=lambda t: calls.append(1) or [wrong])
            self.assertEqual(found, [])
            saved = json.loads((root / 'playlist.json').read_text())['tracks'][0]
            self.assertFalse(saved['alternativas'][0]['verificada'])
            runner.Runner(root, [saved], self.CRITERIA, api=Api(files), alternatives=lambda t: calls.append(1) or []).find_candidates(saved)
            self.assertEqual(len(calls), 1)

    def test_old_criteria_keep_the_old_behaviour(self):
        with tempfile.TemporaryDirectory() as temp:
            item = track(title='Elevate Escalate', artists=('Hello?Repeat Soundsystem',), seconds=484)
            found, api, _ = self.run_find(temp, item, [wav('Hello Repeat Soundsystem - Elevate Escalate.wav', 484)],
                                          criteria={'search_query_strategy': 'broad_artist_core'})
            self.assertEqual((found, api.queries), ([], ['Hello?Repeat Soundsystem Elevate Escalate']))


class Mp3DeliveryTests(unittest.TestCase):
    DELIVERY = {'output_format': 'mp3_320', 'keep_lossless_original': True, 'lossless_subfolder': 'Sem perda'}
    PROFILE = {'codec': 'pcm_s16le', 'sample_rate_hz': 44100, 'channels': 2}

    def make_flac(self, folder):
        source = Path(folder) / 'origem.flac'
        subprocess.run([runner.find_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3',
                        '-c:a', 'flac', '-sample_fmt', 's32', '-ar', '48000', '-ac', '2', str(source)], check=True)
        return source

    def test_lossless_source_becomes_verified_mp3_320_and_the_original_is_kept(self):
        with tempfile.TemporaryDirectory() as temp:
            source = self.make_flac(temp)
            item = {'position': 7, 'artists_display': 'Oshana', 'title': 'Above We Soar', 'duration_ms': 3000}
            result = runner.AudioValidator().deliver(source, {'format': 'FLAC', 'size': source.stat().st_size}, item,
                                                     Path(temp) / 'Prontas', self.PROFILE, delivery=self.DELIVERY)
            final = Path(result['final_path'])
            self.assertEqual(final.name, '007 - Oshana - Above We Soar.mp3')
            self.assertGreater(runner.verify_cbr320(final), 10)
            self.assertEqual(result['final_audio']['format'], 'MP3')
            self.assertEqual(result['lossless_copy']['format'], 'FLAC')
            copy = Path(result['lossless_copy']['path'])
            self.assertEqual((copy.parent.name, copy.name), ('Sem perda', '007 - Oshana - Above We Soar.flac'))
            self.assertEqual(copy.read_bytes(), source.read_bytes())
            resumed = runner.AudioValidator().deliver(source, {'format': 'FLAC', 'size': source.stat().st_size}, item,
                                                      Path(temp) / 'Prontas', self.PROFILE, existing=result,
                                                      delivery=self.DELIVERY)
            self.assertEqual(resumed['final_sha256'], result['final_sha256'])

    def test_without_the_new_delivery_lossless_still_becomes_wav(self):
        with tempfile.TemporaryDirectory() as temp:
            source = self.make_flac(temp)
            item = {'position': 1, 'artists_display': 'A', 'title': 'T', 'duration_ms': 3000}
            result = runner.AudioValidator().deliver(source, {'format': 'FLAC', 'size': source.stat().st_size}, item,
                                                     Path(temp) / 'Prontas', self.PROFILE)
            self.assertTrue(result['final_path'].endswith('.wav'))
            self.assertNotIn('lossless_copy', result)
            self.assertFalse((Path(temp) / 'Prontas' / 'Sem perda').exists())


class TemplateTests(unittest.TestCase):
    def test_new_playlists_accept_lossless_never_mp3_below_320_and_deliver_mp3(self):
        template = json.loads((Path(__file__).resolve().parent.parent / 'templates' / 'criterios_busca.json').read_text())
        self.assertEqual(matching.format_order(template['format_preference']), ['WAV', 'FLAC', 'AIFF', 'ALAC', 'MP3'])
        self.assertEqual(template['mp3']['required_bitrate_kbps'], 320)
        self.assertEqual(template['delivery']['output_format'], 'mp3_320')
        self.assertTrue(template['buscas_extras'] and template['nomes_alternativos'])
        low = matching.playlist_candidates(
            {'title': 'T', 'artists': [{'name': 'A'}], 'duration_ms': 300000},
            [{'username': 'p', 'files': [{'filename': 'A - T.mp3', 'size': 1, 'length': 300, 'bitRate': 256}]}],
            template['format_preference'])
        self.assertEqual(low, [])


if __name__ == '__main__':
    unittest.main()


class PainelStateTests(unittest.TestCase):
    def test_panel_shows_lossless_copy_catalog_name_and_mp3_output(self):
        import painel_estado
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'L'
            root.mkdir()
            alt = {'artists_display': 'Soul Mekanik', 'title': 'Lil Silver Boogie Box (Illegal 303 Version)', 'fonte': 'Deezer'}
            (root / 'playlist.json').write_text(json.dumps({'tracks': [track(1, alternativas=[alt])]}))
            (root / 'criterios_busca.json').write_text(json.dumps({'delivery': {'output_format': 'mp3_320'}}))
            (root / 'progresso.json').write_text(json.dumps({'tracks': {'1': {
                'position': 1, 'status': 'completed_verified', 'final_path': '/x/001.mp3',
                'candidate': {'format': 'FLAC', 'reading': 'alternativa', 'alternativa': 0},
                'lossless_copy': {'path': '/x/Sem perda/001.flac', 'format': 'FLAC'}}}}))
            state = painel_estado.playlist_state(root, 0)
            faixa = state['faixas'][0]
            self.assertTrue(state['entrega_mp3'])
            self.assertEqual(faixa['sem_perda'], 'FLAC')
            self.assertEqual(faixa['nome_alternativo'], 'Soul Mekanik - Lil Silver Boogie Box (Illegal 303 Version) (Deezer)')


class SameVersionTests(unittest.TestCase):
    def test_suggestion_must_be_the_same_version(self):
        cases = [('Sweet Chat Rio (Isolée Rmx)', 'Sweet Chat Rio (Isolée Remix)', True),
                 ('Sweet Chat Rio (Dimbiman Remix)', 'Sweet Chat Rio (Isolée Remix)', False),
                 ('Last (Elin aka Autorepeat Remix)', 'LAST (ELIN REMIX)', True),
                 ('Lil Silver Boogie Box (Illegal 303 Version)', "L'il Silver Boogie Box (Illegal 303 Mix)", True),
                 ('Find A Love (The Spencer Kincy Tribute Mix)', 'Find A Love (The Salute To Spencer (Gemini) Kincy Mix)', True),
                 ('Wrong Way (Original Mix)', 'Wrong Way', True),
                 ('Wrong Way (Someone Remix)', 'Wrong Way', False),
                 ('Ghostrack (Radio Slave Remix)', 'Ghostrack (Black Strobe Remix)', False)]
        for candidate, original, expected in cases:
            self.assertEqual(na.same_version(candidate, original), expected, (candidate, original))

    def test_other_remix_without_duration_is_not_suggested_nor_used(self):
        other = {'artists': [{'name': 'Ark'}], 'artists_display': 'Ark', 'title': 'Sweet Chat Rio (Dimbiman Remix)',
                 'duration_ms': None, 'fonte': 'Discogs'}
        item = track(title='Sweet Chat Rio (Isolée Remix)', artists=('Ark',), seconds=395, alternativas=[other])
        self.assertFalse(na.plausible(other, item))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'L'
            root.mkdir()
            (root / 'playlist.json').write_text(json.dumps({'tracks': [item]}))
            api = Api([wav('Ark - Sweet Chat Rio (Dimbiman Remix).wav', 395)])
            found = runner.Runner(root, [item], RunnerFlowTests.CRITERIA, api=api).find_candidates(item)
            self.assertEqual(found, [])
            self.assertNotIn('Ark Sweet Chat Rio Dimbiman Remix', api.queries)
            self.assertFalse(json.loads((root / 'playlist.json').read_text())['tracks'][0]['alternativas'][0]['verificada'])


class ReuseTests(unittest.TestCase):
    def test_identical_queries_reuse_the_same_soulseek_answer(self):
        same_short = {'artists': [{'name': 'Ark'}], 'artists_display': 'Ark', 'title': 'Sweet Chat Rio (Isolée Rmx)',
                      'duration_ms': None, 'fonte': 'Discogs'}
        item = track(title='Sweet Chat Rio (Isolée Remix)', artists=('Ark',), seconds=395, alternativas=[same_short])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'L'
            root.mkdir()
            (root / 'playlist.json').write_text(json.dumps({'tracks': [item]}))
            api = Api([wav('Ark - Sweet Chat Rio (Isolee Rmx).wav', 395)])
            found = runner.Runner(root, [item], RunnerFlowTests.CRITERIA, api=api).find_candidates(item)
            self.assertEqual(api.queries, ['Ark Sweet Chat Rio'])   # a sugestão usou a resposta da busca principal
            self.assertEqual([c['reading'] for c in found], ['alternativa'])


class RemasterTests(unittest.TestCase):
    def test_remaster_is_the_same_version_but_other_versions_are_not(self):
        spotify = {'title': 'West End girls - 2018 Remaster', 'artists': [{'name': 'Pet Shop Boys'}], 'duration_ms': 300000}
        for name, accepted in (('Pet Shop Boys - West End Girls.mp3', True),
                               ('Pet Shop Boys - West End Girls (Remastered).mp3', True),
                               ('Pet Shop Boys - West End Girls (2001 Remaster).mp3', True),
                               ('Pet Shop Boys - West End Girls (Extended Mix).mp3', False)):
            found = matching.candidates(spotify, [{'username': 'p', 'files': [
                {'filename': 'Music\\' + name, 'size': 1, 'length': 300, 'bitRate': 320}]}])
            self.assertEqual(bool(found), accepted, name)
        self.assertEqual(matching._title('Remaster Of Puppets'), 'remaster of puppets')


class UpdateRulesTests(unittest.TestCase):
    def setUp(self):
        import atualizar_regras
        self.mod = atualizar_regras
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.root = base / 'Antiga'
        (self.root / 'app').mkdir(parents=True)
        (self.root / 'app' / 'runner.py').write_text('# runner antigo')
        self.old_criteria = {'format_preference': ['MP3_CBR_320', 'WAV', 'AIFF'], 'output_dir': '/x/Prontas/Antiga',
                             'automatic_download_enabled': True, 'user_authorized_downloads': True,
                             'delivery': {'portable_copy_profile': {'codec': 'pcm_s16le'}, 'mp3_output_format': 'MP3'}}
        (self.root / 'criterios_busca.json').write_text(json.dumps(self.old_criteria))
        (self.root / 'playlist.json').write_text(json.dumps({'tracks': []}))
        (self.root / 'progresso.json').write_text(json.dumps({'tracks': {'1': {'position': 1, 'status': 'notfound'}}}))
        self.app = base / 'app-novo'
        self.app.mkdir()
        (self.app / 'runner.py').write_text('# runner novo')
        (self.app / 'test_runner.py').write_text('# teste')
        self.template = Path(__file__).resolve().parent.parent / 'templates' / 'criterios_busca.json'

    def tearDown(self):
        self.temp.cleanup()

    def test_update_backs_up_swaps_code_merges_rules_and_asks_for_retry(self):
        self.assertFalse(self.mod.has_new_rules(self.old_criteria))
        result = self.mod.update(self.root, self.app, self.template, now=0)
        backup = Path(result['backup'])
        self.assertEqual((backup / 'app' / 'runner.py').read_text(), '# runner antigo')
        self.assertEqual(json.loads((backup / 'criterios_busca.json').read_text()), self.old_criteria)
        self.assertEqual((self.root / 'app' / 'runner.py').read_text(), '# runner novo')
        self.assertFalse((self.root / 'app' / 'test_runner.py').exists())
        criteria = json.loads((self.root / 'criterios_busca.json').read_text())
        self.assertTrue(self.mod.has_new_rules(criteria))
        self.assertEqual((criteria['output_dir'], criteria['automatic_download_enabled']), ('/x/Prontas/Antiga', True))
        self.assertEqual(criteria['delivery']['portable_copy_profile'], {'codec': 'pcm_s16le', 'sample_rate_hz': 44100,
                         'channels': 2, 'status': 'conservative_provisional_profile_until_device_model_known',
                         'resolution_changes_must_be_logged': True, 'dither_when_reducing_bit_depth': True})
        self.assertEqual(json.loads((self.root / 'REBUSCAR.json').read_text())['positions'], 'todas')

    def test_refuses_while_a_round_is_running_and_changes_nothing(self):
        with runner.single_instance(self.root):
            with self.assertRaises(ValueError) as ctx:
                self.mod.update(self.root, self.app, self.template)
        self.assertIn('Pausar', str(ctx.exception))
        self.assertEqual((self.root / 'app' / 'runner.py').read_text(), '# runner antigo')
        self.assertFalse((self.root / 'backups').exists())
