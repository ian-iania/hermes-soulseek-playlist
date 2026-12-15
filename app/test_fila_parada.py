"""Troca de usuário quando a fila remota fica parada sem nenhum byte."""
import json
import tempfile
import unittest
from pathlib import Path

import atualizar_regras
import painel_estado
import runner

NEW_RULES = {'automatic_download_enabled': True, 'format_preference': ['WAV', 'MP3'],
             'trocar_fila_parada_minutos': 30}


def candidate(user, fmt='WAV', rank=0):
    return {'username': user, 'filename': rf'Music\{user}.{fmt.lower()}', 'size': 1, 'format': fmt,
            'rank': [rank], 'search_id': 'sid'}


class Slskd:
    """slskd falso: toda transferência fica 'Queued, Remotely' sem nenhum byte."""

    def __init__(self, cancel_status=None):
        self.posts, self.deletes, self.cancel_status = [], [], cancel_status

    def __call__(self, method, path, payload):
        if method == 'POST':
            self.posts.append(payload)
            return {'batch': {'id': payload['id']}}
        if method == 'DELETE':
            self.deletes.append(path)
            if self.cancel_status:
                raise runner.ApiError(self.cancel_status)
            return None
        batch = next(p for p in self.posts if p['id'] == path.rsplit('/', 1)[-1])
        return {'id': batch['id'], 'transfers': [dict(batch['files'][0], id='t-' + batch['username'],
                                                      state='Queued, Remotely', bytesTransferred=0)]}


class QueueSwitchTests(unittest.TestCase):
    def track(self):
        return {'position': 1, 'spotify_id': 'fixture1', 'title': 'Fixture', 'artists_display': 'Test Artist',
                'duration_ms': 1000, 'version_requires_review': False}

    def run_twice(self, temp, criteria, candidates, minutes, slskd=None):
        slskd = slskd or Slskd()
        clock = [1000.0]
        searches = []

        def make():
            batch = runner.Runner(Path(temp), [self.track()], criteria, api=runner.ApiClient(slskd),
                                  matcher=lambda *a: [], clock=lambda: clock[0], max_wait=0)
            batch.find_candidates = lambda track: searches.append(1) or [dict(c) for c in candidates]
            return batch

        first = make().run(download=True)
        clock[0] += minutes * 60
        second = make().run(download=True)
        return first, second, slskd, searches

    def test_stalled_queue_moves_to_the_next_user_after_the_set_minutes(self):
        with tempfile.TemporaryDirectory() as temp:
            first, second, slskd, searches = self.run_twice(
                temp, NEW_RULES, [candidate('parado'), candidate('outro')], minutes=31)
            self.assertEqual(first['counts'], {'queued_pending': 1})
            self.assertEqual([p['username'] for p in slskd.posts], ['parado', 'outro'])
            self.assertEqual(slskd.deletes, ['transfers/downloads/parado/t-parado?remove=true'])
            record = second['tracks']['1']
            self.assertEqual(record['candidate']['username'], 'outro')
            self.assertEqual(record['trocas_de_usuario'], 1)
            self.assertEqual(record['usuarios_parados'][0]['usuario'], 'parado')
            self.assertEqual(len(searches), 1)   # não busca de novo: usa os candidatos que já tinha

    def test_waits_until_the_set_minutes(self):
        with tempfile.TemporaryDirectory() as temp:
            _, second, slskd, _ = self.run_twice(temp, NEW_RULES, [candidate('parado'), candidate('outro')],
                                                minutes=29)
            self.assertEqual([p['username'] for p in slskd.posts], ['parado'])
            self.assertEqual(slskd.deletes, [])
            self.assertEqual(second['counts'], {'queued_pending': 1})

    def test_keeps_the_queue_when_nobody_else_has_the_file(self):
        with tempfile.TemporaryDirectory() as temp:
            # Outro arquivo do mesmo usuário não conta: ele também não está respondendo.
            other_file = dict(candidate('parado'), filename=r'Music\parado-2.wav')
            _, second, slskd, _ = self.run_twice(temp, NEW_RULES, [candidate('parado'), other_file], minutes=60)
            self.assertEqual(slskd.deletes, [])
            self.assertEqual(second['tracks']['1']['candidate']['username'], 'parado')
            self.assertEqual(second['counts'], {'queued_pending': 1})

    def test_does_not_switch_when_cancel_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            _, second, slskd, _ = self.run_twice(temp, NEW_RULES, [candidate('parado'), candidate('outro')],
                                                minutes=60, slskd=Slskd(cancel_status=500))
            self.assertEqual([p['username'] for p in slskd.posts], ['parado'])   # nunca baixa duas vezes
            self.assertEqual(second['tracks']['1']['candidate']['username'], 'parado')

    def test_cancel_404_still_switches(self):
        with tempfile.TemporaryDirectory() as temp:
            _, second, slskd, _ = self.run_twice(temp, NEW_RULES, [candidate('parado'), candidate('outro')],
                                                minutes=60, slskd=Slskd(cancel_status=404))
            self.assertEqual(second['tracks']['1']['candidate']['username'], 'outro')

    def test_old_rules_keep_the_old_behaviour(self):
        old = {k: v for k, v in NEW_RULES.items() if k != 'trocar_fila_parada_minutos'}
        with tempfile.TemporaryDirectory() as temp:
            _, second, slskd, _ = self.run_twice(temp, old, [candidate('parado'), candidate('outro')], minutes=600)
            self.assertEqual(slskd.deletes, [])
            self.assertNotIn('usuarios_parados', second['tracks']['1'])

    def test_stalled_user_goes_last_after_a_new_search(self):
        record = {'usuarios_parados': [{'usuario': 'parado', 'em': 1000.0}]}
        self.assertEqual(runner.stalled_users(record, 1000.0 + 3600), {'parado'})
        self.assertEqual(runner.stalled_users(record, 1000.0 + 25 * 3600), set())
        slskd = Slskd()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            batch = runner.Runner(root, [self.track()], NEW_RULES, api=runner.ApiClient(slskd),
                                  matcher=lambda *a: [], clock=lambda: 2000.0, max_wait=0)
            batch.find_candidates = lambda track: [candidate('parado'), candidate('outro')]
            progress = {'schema_version': 1, 'total': 1, 'tracks': {'1': {
                'position': 1, 'spotify_id': 'fixture1', 'status': 'pending',
                'usuarios_parados': [{'usuario': 'parado', 'em': 1000.0}]}}}
            (root / 'progresso.json').write_text(json.dumps(progress))
            batch.run(download=True)
            self.assertEqual([p['username'] for p in slskd.posts], ['outro'])

    def test_switch_limit_is_four_attempts(self):
        users = ['u1', 'u2', 'u3', 'u4', 'u5']
        slskd, clock = Slskd(), [0.0]
        with tempfile.TemporaryDirectory() as temp:
            for _ in range(6):
                batch = runner.Runner(Path(temp), [self.track()], NEW_RULES, api=runner.ApiClient(slskd),
                                      matcher=lambda *a: [], clock=lambda: clock[0], max_wait=0)
                batch.find_candidates = lambda track: [candidate(u) for u in users]
                batch.run(download=True)
                clock[0] += 31 * 60
            self.assertEqual([p['username'] for p in slskd.posts], users[:4])
            self.assertEqual(len(slskd.deletes), 3)


class PanelAndRulesTests(unittest.TestCase):
    def test_new_rules_include_the_queue_switch(self):
        template = json.loads((Path(__file__).resolve().parent.parent / 'templates' /
                               'criterios_busca.json').read_text(encoding='utf-8'))
        self.assertEqual(template['trocar_fila_parada_minutos'], 30)
        self.assertTrue(atualizar_regras.has_new_rules(template))
        self.assertIn('trocar_fila_parada_minutos', atualizar_regras.RULE_KEYS)
        without = {k: v for k, v in template.items() if k != 'trocar_fila_parada_minutos'}
        self.assertFalse(atualizar_regras.has_new_rules(without))

    def test_panel_shows_how_many_times_it_switched(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'Lista'
            root.mkdir()
            (root / 'playlist.json').write_text(json.dumps({'tracks': [
                {'position': 1, 'spotify_id': 'a', 'title': 'T', 'artists_display': 'A'}]}))
            (root / 'criterios_busca.json').write_text('{}')
            (root / 'progresso.json').write_text(json.dumps({'tracks': {'1': {
                'position': 1, 'spotify_id': 'a', 'status': 'queued', 'trocas_de_usuario': 2,
                'candidate': {'username': 'x', 'format': 'WAV'}}}}))
            faixa = painel_estado.playlist_state(root, 0)['faixas'][0]
            self.assertEqual(faixa['trocas_usuario'], 2)


if __name__ == '__main__':
    unittest.main()
