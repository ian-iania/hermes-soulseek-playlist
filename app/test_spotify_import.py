import io
import json
import tempfile
import unittest
from pathlib import Path

import spotify_import as si

PID = 'A' * 22


def embed_page(tracks, name='Minha &amp; Playlist'):
    data = {'props': {'pageProps': {'state': {'data': {'entity': {
        'name': name, 'subtitle': 'Dono', 'id': PID, 'trackList': tracks}}}}}}
    return '<html><script id="__NEXT_DATA__" type="application/json">' + json.dumps(data) + '</script></html>'


def track(n, title='Faixa', artists='Artista', duration=200000, kind='track'):
    return {'uri': f'spotify:{kind}:' + str(n) * 22, 'uid': 'u' + str(n), 'title': title,
            'subtitle': artists, 'duration': duration, 'isExplicit': False}


class FakeOpener:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def __call__(self, request, timeout=None):
        self.calls.append((request.full_url, request.get_header('User-agent')))
        body = self.pages(request.full_url, request.get_header('User-agent'))
        if body is None:
            raise OSError('offline')
        return io.BytesIO(body.encode('utf-8'))


class ParseTests(unittest.TestCase):
    def test_accepts_urls_uris_and_ids(self):
        for link in (f'https://open.spotify.com/playlist/{PID}?si=x', f'https://open.spotify.com/intl-pt/playlist/{PID}',
                     f'spotify:playlist:{PID}', PID, f'  {PID}  '):
            self.assertEqual(si.parse_playlist_id(link), PID)

    def test_rejects_other_links(self):
        for link in ('', 'https://example.com/playlist/' + PID, f'https://open.spotify.com/album/{PID}',
                     'https://open.spotify.com/playlist/curto'):
            with self.assertRaises(si.SpotifyImportError):
                si.parse_playlist_id(link)

    def test_song_count_meta(self):
        self.assertEqual(si.parse_song_count('<meta name="music:song_count" content="150"/>'), 150)
        self.assertIsNone(si.parse_song_count('<html></html>'))

    def test_embed_without_data_is_a_clear_error(self):
        with self.assertRaises(si.SpotifyImportError):
            si.parse_embed('<html>login</html>')

    def test_private_or_missing_playlist_says_it_must_be_public(self):
        # Formato real (dez/2026): o embed responde 200 com status 404 dentro dos dados.
        data = {'props': {'pageProps': {'status': 404, 'title': 'Page not found'}}}
        page = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(data) + '</script>'
        with self.assertRaises(si.SpotifyImportError) as ctx:
            si.parse_embed(page)
        self.assertIn('pública', str(ctx.exception))
        self.assertNotIn('formato', str(ctx.exception))


class CatalogTests(unittest.TestCase):
    def test_builds_runner_fields_and_skips_non_tracks(self):
        entity = si.parse_embed(embed_page([
            track(1, 'Song - Extended Mix', 'A, B &amp; C'), track(2, kind='episode'),
            track(3, duration=0), track(1), track(4, 'Live Set (Mixed)')]))
        catalog = si.build_catalog(entity, PID, 5, 'link', 'agora')
        self.assertEqual(catalog['playlist_name'], 'Minha & Playlist')
        self.assertEqual([t['position'] for t in catalog['tracks']], [1, 2])
        first = catalog['tracks'][0]
        self.assertEqual(first['artists'], [{'name': 'A'}, {'name': 'B & C'}])
        self.assertEqual(first['spotify_id'], '1' * 22)
        self.assertFalse(first['version_requires_review'])
        self.assertTrue(catalog['tracks'][1]['version_requires_review'])
        self.assertFalse(catalog['truncated_by_embed_limit'])

    def test_truncation_compares_public_total_with_embed_list(self):
        entity = si.parse_embed(embed_page([track(n) for n in range(1, 4)]))
        self.assertTrue(si.build_catalog(entity, PID, 150, 'l', 'a')['truncated_by_embed_limit'])
        self.assertFalse(si.build_catalog(entity, PID, None, 'l', 'a')['truncated_by_embed_limit'])

    def test_folder_name_is_safe(self):
        self.assertEqual(si.safe_folder_name('a/b:c\x01 d', 'x'), 'a b c d')
        self.assertEqual(si.safe_folder_name(' .. ', 'fallback'), 'fallback')


class CreateProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name) / 'base'
        self.app = Path(self.temp.name) / 'app'
        self.app.mkdir()
        (self.app / 'runner.py').write_text('# runner')
        (self.app / 'test_runner.py').write_text('# teste')
        self.template = Path(__file__).resolve().parent.parent / 'templates' / 'criterios_busca.json'

    def tearDown(self):
        self.temp.cleanup()

    def pages(self, url, user_agent):
        if '/embed/' in url:
            return embed_page([track(1), track(2)])
        # Só o User-Agent curto recebe a página com a meta do total.
        return '<meta name="music:song_count" content="2"/>' if user_agent == si.USER_AGENTS[0] else '<html/>'

    def create(self, destination=None, pages=None):
        return si.create_project(self.base, PID, destination or Path(self.temp.name) / 'Musicas',
                                 opener=FakeOpener(pages or self.pages), now='agora',
                                 app_source=self.app, template=self.template)

    def test_creates_isolated_project_with_downloads_disabled(self):
        summary = self.create()
        root = self.base / 'Minha & Playlist'
        self.assertEqual(summary['faixas'], 2)
        self.assertEqual(summary['total_publico'], 2)
        self.assertFalse(summary['cortada'])
        criteria = json.loads((root / 'criterios_busca.json').read_text())
        self.assertFalse(criteria['automatic_download_enabled'])
        self.assertFalse(criteria['user_authorized_downloads'])
        self.assertEqual(criteria['output_dir'], str(Path(self.temp.name) / 'Musicas' / 'Minha & Playlist'))
        self.assertTrue(Path(criteria['output_dir']).is_dir())
        self.assertTrue((root / 'app' / 'runner.py').exists())
        self.assertFalse((root / 'app' / 'test_runner.py').exists())
        self.assertTrue((root / 'originais' / 'spotify_embed.json').exists())

    def test_refuses_existing_name_and_relative_destination(self):
        self.create()
        with self.assertRaises(si.SpotifyImportError):
            self.create()
        with self.assertRaises(si.SpotifyImportError):
            self.create(destination=Path('relativa'))

    def test_public_page_offline_means_unknown_total_not_truncated(self):
        summary = self.create(pages=lambda url, ua: embed_page([track(1)]) if '/embed/' in url else None)
        self.assertIsNone(summary['total_publico'])
        self.assertFalse(summary['cortada'])

    def test_embed_offline_creates_nothing(self):
        with self.assertRaises(si.SpotifyImportError):
            self.create(pages=lambda url, ua: None)
        self.assertFalse(self.base.exists() and any(self.base.iterdir()))


if __name__ == '__main__':
    unittest.main()
