"""Importação do YouTube, com a página real da playlist de teste como exemplo fixo.

fixtures/youtube_playlist_br.json: ytInitialData (sem miniaturas e telemetria) da
playlist "Music - Tracks" vista do Brasil em 14/12/2026: 44 vídeos, 1 oculto.
fixtures/youtube_playlist_exterior.json: a mesma vista de fora do Brasil: 6
ocultos (os canais Topic têm licença por região).
"""

import io
import json
import tempfile
import unittest
from pathlib import Path

import playlist_import
import youtube_import as yi

HERE = Path(__file__).resolve().parent
PID = 'PLHsZ25_k2u49YTvlcOLtY6Ow2ZvzUU3gB'


def fixture(name):
    return json.loads((HERE / 'fixtures' / name).read_text(encoding='utf-8'))


def page(data):
    return ('<html><script nonce="x">var ytInitialData = ' + json.dumps(data, ensure_ascii=False)
            + ';</script><script>var outra = {};</script></html>')


def legacy_video(video_id, title, channel, seconds):
    """Formato antigo (até 2025): playlistVideoRenderer."""
    return {'playlistVideoRenderer': {
        'videoId': video_id, 'title': {'runs': [{'text': title}]},
        'shortBylineText': {'runs': [{'text': channel}]}, 'lengthSeconds': str(seconds),
        'navigationEndpoint': {'watchEndpoint': {'videoId': video_id}}}}


def legacy_page(videos, total=None, alerts=()):
    header = {'playlistHeaderRenderer': {'title': {'simpleText': 'Antiga'},
                                         'numVideosText': {'runs': [{'text': f'{total if total is not None else len(videos)} videos'}]}}}
    return {'alerts': [{'alertRenderer': {'text': {'simpleText': a}}} for a in alerts],
            'header': header,
            'metadata': {'playlistMetadataRenderer': {'title': 'Antiga'}},
            'contents': {'playlistVideoListRenderer': {'contents': videos}}}


class FakeOpener:
    def __init__(self, body):
        self.body, self.calls = body, []

    def __call__(self, request, timeout=None):
        self.calls.append(request.full_url)
        if self.body is None:
            raise OSError('offline')
        return io.BytesIO(self.body.encode('utf-8'))


class LinkTests(unittest.TestCase):
    def test_accepts_playlist_links_in_every_usual_form(self):
        for link in (f'https://www.youtube.com/playlist?list={PID}', f'https://youtube.com/playlist?list={PID}&si=abc',
                     f'https://m.youtube.com/playlist?list={PID}', f'https://music.youtube.com/playlist?list={PID}',
                     f'https://www.youtube.com/watch?v=707fql5qmgY&list={PID}&index=2',
                     f'https://youtu.be/707fql5qmgY?list={PID}', f'  {PID}  '):
            self.assertEqual(yi.parse_playlist_id(link), PID, link)

    def test_explains_links_that_are_not_importable_playlists(self):
        cases = {'https://www.youtube.com/watch?v=707fql5qmgY': 'vídeo',
                 'https://www.youtube.com/watch?v=707fql5qmgY&list=RD707fql5qmgY': 'Mix',
                 'https://www.youtube.com/playlist?list=LL': 'privadas',
                 'https://www.youtube.com/playlist?list=WL': 'privadas',
                 'https://example.com/playlist?list=' + PID: 'Link inválido'}
        for link, expected in cases.items():
            with self.assertRaises(yi.YoutubeImportError) as ctx:
                yi.parse_playlist_id(link)
            self.assertIn(expected, str(ctx.exception), link)

    def test_source_detection_dispatches_by_link(self):
        self.assertEqual(playlist_import.detect_source(f'https://www.youtube.com/playlist?list={PID}'), 'youtube')
        self.assertEqual(playlist_import.detect_source('https://open.spotify.com/playlist/' + 'A' * 22), 'spotify')
        with self.assertRaises(playlist_import.ImportacaoError) as ctx:
            playlist_import.detect_source('https://www.youtube.com/watch?v=707fql5qmgY')
        self.assertIn('vídeo', str(ctx.exception))  # mensagem específica, não "link inválido" genérico
        with self.assertRaises(playlist_import.ImportacaoError):
            playlist_import.detect_source('https://soundcloud.com/x/sets/y')


class PageTests(unittest.TestCase):
    def test_regex_only_locates_the_json_block(self):
        data = fixture('youtube_playlist_br.json')
        self.assertEqual(yi.extract_initial_data(page(data)), data)
        self.assertEqual(yi.extract_initial_data('<script>window["ytInitialData"] = {"a": 1};</script>'), {'a': 1})
        for broken in ('<html>consent</html>', '<script>var ytInitialData = {quebrado;</script>'):
            with self.assertRaises(yi.YoutubeImportError):
                yi.extract_initial_data(broken)

    def test_real_page_from_brazil(self):
        data = fixture('youtube_playlist_br.json')
        info = yi.page_info(data)
        self.assertEqual((info['name'], info['owner'], info['total'], info['hidden']), ('Music - Tracks', 'andrey schner', 44, 1))
        catalog = yi.build_catalog(data, PID, 'link', 'agora')
        tracks = catalog['tracks']
        self.assertEqual((catalog['extracted_count'], catalog['hidden_unavailable_count'], catalog['source']), (43, 1, 'youtube'))
        self.assertFalse(catalog['truncated_by_embed_limit'])
        readings = [t['title_reading'] for t in tracks]
        self.assertEqual((readings.count('topic'), readings.count('artista_titulo'), readings.count('revisar')), (3, 35, 5))
        self.assertEqual([t['position'] for t in tracks if t['version_requires_review']], [20, 25, 26, 32, 41])
        by_position = {t['position']: t for t in tracks}
        first = by_position[1]  # canal "ARK - Topic"
        self.assertEqual((first['artists_display'], first['title'], first['duration_ms'], first['duration_tolerance_ms']),
                         ('ARK', '1 rue de la Rush', 308000, 6000))
        self.assertIsNone(first['alternate_reading'])
        self.assertEqual((first['source_id'], first['youtube_url']), ('707fql5qmgY', 'https://www.youtube.com/watch?v=707fql5qmgY'))
        self.assertNotIn('spotify_id', first)
        second = by_position[2]  # "Ark & Pit Spector - Wrong Way [THEMA035]"
        self.assertEqual((second['artists'], second['title'], second['duration_tolerance_ms']),
                         ([{'name': 'Ark'}, {'name': 'Pit Spector'}], 'Wrong Way', 15000))
        self.assertEqual(second['alternate_reading']['title'], 'Ark & Pit Spector')
        self.assertEqual(second['youtube_title'], 'Ark & Pit Spector - Wrong Way [THEMA035]')
        expected = {3: ('Ark', 'Sweet Chat Rio (Isolée Remix)'),            # (official audio)
                    5: ('Tiefschwarz', 'Ghostrack (Black Strobe Remix)'),    # espaço antes do parêntese
                    10: ('crowdpleaser, st plomb', 'LAST (ELIN REMIX)'),    # separador " : "
                    11: ('Joint Movement Project', 'Find A Love (The Salute To Spencer (Gemini) Kincy Mix)'),  # travessão
                    13: ('Light Blue File', 'Limpiaelmantel'),               # "A1." do vinil
                    23: ('Shonky', 'Puppet Master'),                         # "PREMIERE:"
                    34: ('Polygen', 'The Jazzman Asks'),                     # "(Germany, 1997)"
                    43: ('Tamion', 'Do the Devil Dance')}                    # "80s New Wave/Punk*"
        for position, (artists, title) in expected.items():
            self.assertEqual((by_position[position]['artists_display'], by_position[position]['title']), (artists, title), position)
        not_music = by_position[41]
        self.assertEqual((not_music['review_reason'], not_music['artists']), ('sem_artista', []))
        self.assertIn('Chatgpt ou Claude', not_music['title'])

    def test_same_playlist_seen_from_abroad_hides_regional_videos(self):
        catalog = yi.build_catalog(fixture('youtube_playlist_exterior.json'), PID, 'link', 'agora')
        self.assertEqual((catalog['extracted_count'], catalog['hidden_unavailable_count']), (38, 6))

    def test_old_page_format_still_works(self):
        data = legacy_page([legacy_video('aaaaaaaaaaa', 'Artista - Faixa (Original Mix)', 'Canal', 400),
                            legacy_video('bbbbbbbbbbb', 'Faixa Dois', 'Outro - Topic', 300)])
        catalog = yi.build_catalog(data, 'PLantiga', 'link', 'agora')
        self.assertEqual(catalog['playlist_name'], 'Antiga')
        self.assertEqual([(t['artists_display'], t['title'], t['duration_ms']) for t in catalog['tracks']],
                         [('Artista', 'Faixa (Original Mix)', 400000), ('Outro', 'Faixa Dois', 300000)])

    def test_reading_fewer_videos_than_announced_stops_instead_of_importing_half(self):
        data = legacy_page([legacy_video('aaaaaaaaaaa', 'A - B', 'C', 200)], total=3)
        with self.assertRaises(yi.YoutubeImportError) as ctx:
            yi.build_catalog(data, 'PLx', 'link', 'agora')
        self.assertIn('li 1 de 3', str(ctx.exception))

    def test_more_than_one_page_imports_the_first_100_and_says_so(self):
        videos = [legacy_video(f'v{n:010d}', f'Artista {n} - Faixa {n}', 'Canal', 200) for n in range(100)]
        catalog = yi.build_catalog(legacy_page(videos, total=150), 'PLx', 'link', 'agora')
        self.assertTrue(catalog['truncated_by_embed_limit'])
        self.assertEqual(catalog['extracted_count'], 100)

    def test_private_or_missing_playlist_says_it_must_not_be_private(self):
        data = legacy_page([], total=0, alerts=['The playlist does not exist.'])
        with self.assertRaises(yi.YoutubeImportError) as ctx:
            yi.build_catalog(data, 'PLx', 'link', 'agora')
        self.assertIn('pública ou não listada', str(ctx.exception))

    def test_long_videos_and_videos_without_duration_go_to_review(self):
        data = legacy_page([legacy_video('aaaaaaaaaaa', 'DJ - Live Set 2025', 'Canal', 2 * 3600),
                            legacy_video('bbbbbbbbbbb', 'DJ - Faixa', 'Canal', 0)])
        reasons = [t['review_reason'] for t in yi.build_catalog(data, 'PLx', 'l', 'a')['tracks']]
        self.assertEqual(reasons, ['video_longo', 'sem_duracao'])

    def test_title_cleanup_keeps_version_and_drops_noise(self):
        cases = {'Artist - Track (Official Video)': ('artista_titulo', 'Artist', 'Track'),
                 'Artist - Track (Extended Mix) [LABEL001]': ('artista_titulo', 'Artist', 'Track (Extended Mix)'),
                 'Artist feat. Singer - Track': ('artista_titulo', 'Artist feat. Singer', 'Track'),
                 'B1 Artist - Track': ('artista_titulo', 'Artist', 'Track'),
                 'Só um título': ('revisar', '', 'Só um título')}
        for title, expected in cases.items():
            self.assertEqual(yi.read_title(title, 'Canal'), expected, title)
        self.assertEqual(yi.split_artists('Artist feat. Singer'), [{'name': 'Artist'}, {'name': 'Singer'}])
        self.assertEqual(yi.parse_duration('1:02:03'), 3723000)
        self.assertEqual(yi.parse_duration('LIVE'), 0)


class CreateProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name) / 'base'
        self.app = Path(self.temp.name) / 'app'
        (self.app / 'fixtures').mkdir(parents=True)
        (self.app / 'runner.py').write_text('# runner')
        (self.app / 'test_runner.py').write_text('# teste')
        self.template = HERE.parent / 'templates' / 'criterios_busca.json'

    def tearDown(self):
        self.temp.cleanup()

    def create(self, body, link=None):
        opener = FakeOpener(body)
        summary = playlist_import.create_project(self.base, link or f'https://www.youtube.com/playlist?list={PID}',
                                                 Path(self.temp.name) / 'Musicas', opener=opener, now='agora',
                                                 app_source=self.app, template=self.template)
        return summary, opener

    def test_creates_project_like_spotify_with_downloads_disabled(self):
        summary, opener = self.create(page(fixture('youtube_playlist_br.json')))
        self.assertIn('hl=en', opener.calls[0])
        root = self.base / 'Music - Tracks'
        self.assertEqual((summary['fonte'], summary['faixas'], summary['indisponiveis'], summary['revisao']), ('youtube', 43, 1, 5))
        catalog = json.loads((root / 'playlist.json').read_text())
        self.assertEqual(catalog['source'], 'youtube')
        criteria = json.loads((root / 'criterios_busca.json').read_text())
        self.assertFalse(criteria['automatic_download_enabled'])
        self.assertEqual(criteria['playlist_id'], PID)
        self.assertTrue((root / 'app' / 'runner.py').exists())
        self.assertFalse((root / 'app' / 'test_runner.py').exists())
        self.assertFalse((root / 'app' / 'fixtures').exists())
        self.assertEqual(len(json.loads((root / 'originais' / 'youtube_videos.json').read_text())), 43)

    def test_offline_creates_nothing(self):
        with self.assertRaises(yi.YoutubeImportError):
            self.create(None)
        self.assertFalse(self.base.exists() and any(self.base.iterdir()))


if __name__ == '__main__':
    unittest.main()
