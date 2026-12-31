import unittest

import duracao_real as dr


def track(artists, title, length):
    minutes, seconds = length.split(':')
    return {'artists_display': artists, 'title': title, 'duration_ms': (int(minutes) * 60 + int(seconds)) * 1000}


def ed(source, artist, title, length):
    minutes, seconds = length.split(':')
    return dr._edition(source, artist, title, int(minutes) * 60 + int(seconds))


def find(t, catalogs=(), videos=()):
    return dr.find(t, {'catalogos': [lambda _: list(catalogs)], 'videos': [lambda _: list(videos)]})


class RealCases(unittest.TestCase):
    """Respostas reais dos catálogos em 31/12/2026."""

    def check(self, result, length, confidence):
        self.assertEqual((result['status'], dr.clock_text(result['segundos']), result['confianca']),
                         ('completa', length, confidence))

    def test_other_remixer_is_not_the_long_version(self):
        self.check(find(track('Kamilo Sanclemente, André Moret', 'Spectre', '4:24'), [
            ed('Deezer', 'Kamilo Sanclemente', 'Spectre (Extended Mix)', '7:41'),
            ed('Deezer', 'Kamilo Sanclemente', 'Spectre', '4:24'),
            ed('Deezer', 'Kamilo Sanclemente', 'Spectre (D-Nox & Beckers Extended Mix)', '6:36')]), '7:41', 'alta')

    def test_dj_mix_excerpt_is_ignored(self):
        self.check(find(track('Juan Pablo Torrez, Kamilo Sanclemente',
                              'Deep Truth - Hernan Cattaneo & Marcelo Vasami Remix', '4:31'), [
            ed('Apple', 'Juan Pablo Torrez & Kamilo Sanclemente',
               'Deep Truth (Hernan Cattaneo & Marcelo Vasami Extended Mix) [Mixed]', '9:46'),
            ed('Apple', 'Juan Pablo Torrez & Kamilo Sanclemente',
               'Deep Truth (Hernan Cattaneo & Marcelo Vasami Extended Mix)', '7:52')]), '7:52', 'alta')

    def test_catalog_typo_in_remixer(self):
        self.check(find(track('Kamilo Sanclemente, Giovanny Aparicio, Trilucid', 'Innocense - Trilucid Remix', '4:13'),
                        [ed('Deezer', 'Kamilo Sanclemente', 'Innocense (Triucid Extended Remix)', '7:33')]), '7:33', 'alta')

    def test_same_title_without_extended_label(self):
        self.check(find(track('Kamilo Sanclemente', 'Balaphonia', '4:11'),
                        [ed('Apple', 'Kamilo Sanclemente & Sebastian Valencia (COL)', 'Balaphonia', '8:20')]), '8:20', 'media')

    def test_youtube_only_when_catalogs_have_no_long_version(self):
        rosea = track('Artic White, D-Nox, Kamilo Sanclemente', 'Rosea - D-Nox, Kamilo Sanclemente Remix', '4:46')
        self.check(find(rosea, [
            ed('Deezer', 'Artic White', 'Rosea (D-Nox, Kamilo Sanclemente Remix)', '4:46'),
            ed('Apple', 'Artic White', 'Rosea (D-Nox, Kamilo Sanclemente Remix) [Mixed]', '6:37')], [
            ed('YouTube', 'DeepProgVibes', 'Artic White - Rosea (D-Nox & Kamilo Sanclemente remix) [Sprout]', '7:18'),
            ed('YouTube', 'Sprout', 'Rosea D-Nox, Kamilo Sanclemente Extended Remix | Sprout Music', '7:18'),
            ed('YouTube', 'Dan', 'Artic White - Rosea (D-Nox & Kamilo Sanclemente Remix) / Cut Resident 796', '6:36'),
            ed('YouTube', 'Kamilo Sanclemente - Topic', 'No Regrets (Artic White Extended Remix)', '8:44')]), '7:18', 'media')


class Rules(unittest.TestCase):
    def test_longest_is_not_enough(self):
        t = track('Sébastien Léger, Roy Rosenfeld', 'All Night Long', '2:56')
        found = find(t, [ed('Deezer', 'Sébastien Léger', 'All Night Long (Extended Mix)', '7:41'),
                         ed('Deezer', 'Roy Rosenfeld', 'All Night Long (Live from Cordoba)', '14:58'),
                         ed('Deezer', 'Marsh', 'All Night Long (Extended Mix)', '8:30'),
                         ed('Deezer', 'Sébastien Léger', 'All Night Long', '326:58')])
        self.assertEqual(found['segundos'], 461)

    def test_no_long_version(self):
        self.assertEqual(find(track('A', 'B', '4:00'), [ed('Deezer', 'A', 'B', '4:02')])['status'], 'sem_versao_longa')

    def test_small_difference_is_not_a_long_version(self):
        self.assertEqual(find(track('A', 'B', '6:00'), [ed('Deezer', 'A', 'B (Extended Mix)', '6:30')])['status'],
                         'sem_versao_longa')

    def test_dub_is_another_version(self):
        self.assertEqual(find(track('A', 'B', '4:00'), [ed('Deezer', 'A', 'B (Dub Mix)', '7:00')])['status'],
                         'sem_versao_longa')

    def test_offline_is_not_the_same_as_no_long_version(self):
        def broken(_):
            raise OSError
        self.assertEqual(dr.find(track('A', 'B', '4:00'), {'catalogos': [broken], 'videos': [lambda _: []]})['status'],
                         'sem_resposta')

    def test_single_common_video_has_low_confidence(self):
        self.assertEqual(find(track('Artist', 'Song', '4:00'), (), [ed('YouTube', 'x', 'Artist - Song', '7:00')])['confianca'],
                         'baixa')

    def test_video_of_a_remix_does_not_answer_for_the_original(self):
        for title in ('Artist - Song (Fulano Remix)', 'Artist - Song Fulano Remix',
                      'Game Instrumental Soundtrack - Song - Artist', 'Artist - Song / Other Song (1996)'):
            self.assertEqual(find(track('Artist', 'Song', '4:00'), (), [ed('YouTube', 'x', title, '7:00')])['status'],
                             'sem_versao_longa')


if __name__ == '__main__':
    unittest.main()
