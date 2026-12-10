import unittest

import reconexao as rx


class ReconexaoTests(unittest.TestCase):
    def test_gives_slskd_time_then_restarts_with_growing_waits(self):
        r = rx.Reconexao()
        r.observar(True, 0)
        r.observar(False, 100)               # o Mac dormiu
        self.assertIsNone(r.acao(110))       # o próprio slskd tenta primeiro
        self.assertEqual(r.acao(130), 'reiniciar')
        self.assertEqual(r.resumo(130)['estado'], 'tentando')
        self.assertIsNone(r.acao(200))
        self.assertEqual(r.acao(250), 'reiniciar')
        self.assertIsNone(r.acao(500))
        self.assertEqual(r.acao(550), 'reiniciar')

    def test_success_resets_the_plan(self):
        r = rx.Reconexao()
        r.observar(False, 0)
        r.acao(30)
        r.observar(True, 40)
        self.assertIsNone(r.resumo(40))
        r.observar(False, 5000)
        self.assertIsNone(r.acao(5000))
        self.assertEqual(r.acao(5030), 'reiniciar')

    def test_quick_drops_after_reconnecting_pause_to_avoid_fighting_another_client(self):
        r = rx.Reconexao()
        r.observar(True, 0)
        for start in (100, 300):             # reconecta e cai de novo em menos de 10 min, duas vezes
            r.observar(False, start)
            self.assertEqual(r.acao(start + 30), 'reiniciar')
            r.observar(True, start + 40)
        r.observar(False, 400)
        self.assertIsNone(r.acao(430))
        self.assertEqual(r.resumo(430)['estado'], 'pausada')
        self.assertIn('outro programa', r.resumo(430)['mensagem'])
        self.assertEqual(r.acao(400 + rx.PAUSA_SEGUNDOS + 30), 'reiniciar')  # a pausa acaba sozinha

    def test_a_reconnection_that_holds_does_not_count_as_quick_drop(self):
        r = rx.Reconexao()
        r.observar(True, 0)
        r.observar(False, 100)
        r.acao(130)
        r.observar(True, 140)
        r.observar(True, 2000)               # ficou de pé por mais de 10 min
        r.observar(False, 3000)
        r.acao(3030)
        r.observar(True, 3040)
        r.observar(False, 3100)
        self.assertEqual(r.acao(3130), 'reiniciar')

    def test_manual_reconnect_clears_pause_and_gives_slskd_time_to_start(self):
        r = rx.Reconexao()
        r.pausada_ate = 10_000
        r.reset(agora=50)
        r.observar(False, 50)
        self.assertIsNone(r.acao(100))
        self.assertEqual(r.acao(50 + rx.CARENCIA_SEGUNDOS), 'reiniciar')

    def test_plan_settles_on_a_slow_pace(self):
        r = rx.Reconexao()
        r.observar(False, 0)
        t = 0
        for espera in rx.PLANO:
            t += espera
            self.assertEqual(r.acao(t), 'reiniciar')
        self.assertIsNone(r.acao(t + 60))
        self.assertEqual(r.acao(t + rx.DEPOIS), 'reiniciar')


if __name__ == '__main__':
    unittest.main()
