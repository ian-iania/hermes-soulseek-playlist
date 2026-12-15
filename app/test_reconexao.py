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


class DisjuntorTests(unittest.TestCase):
    def fora_ate(self, r, inicio, fim, passo=30):
        for t in range(inicio, fim, passo):
            r.observar(False, t)

    def test_breaker_trips_after_ten_minutes_out_and_waits_with_growing_pauses(self):
        r = rx.Reconexao()
        r.observar(False, 1000)
        self.assertFalse(r.deve_desligar(1000 + 599))
        self.assertTrue(r.deve_desligar(1000 + 600))
        self.assertEqual(r.iniciar_espera(1600), 1800)
        self.assertTrue(r.em_espera(1600 + 1799))
        self.assertEqual(r.resumo(1700)['estado'], 'espera')
        self.assertTrue(r.espera_terminou(1600 + 1800))
        r.depois_da_espera(3400)
        self.assertIsNone(r.espera_ate)
        r.observar(False, 3400)           # continua fora: recomeça a contar
        self.assertFalse(r.deve_desligar(3400 + 599))
        self.assertTrue(r.deve_desligar(4000))
        self.assertEqual([r.iniciar_espera(0), r.iniciar_espera(0), r.iniciar_espera(0), r.iniciar_espera(0)],
                         [3600, 7200, 14400, 14400])

    def test_login_resets_the_breaker_level(self):
        r = rx.Reconexao()
        r.observar(False, 0)
        r.iniciar_espera(600)
        r.depois_da_espera(2400)
        r.observar(True, 2500)
        self.assertEqual(r.nivel_espera, 0)
        self.assertIsNone(r.resumo(2500))

    def test_does_not_trip_while_paused_for_another_program_or_when_logged_in(self):
        r = rx.Reconexao()
        r.observar(True, 0)
        self.assertFalse(r.deve_desligar(5000))
        r.pausada_ate = 9000
        r.logado, r.desde = False, 0
        self.assertFalse(r.deve_desligar(5000))

    def test_manual_reconnect_clears_the_wait(self):
        r = rx.Reconexao()
        r.observar(False, 0)
        r.iniciar_espera(600)
        r.reset(700)
        self.assertEqual((r.espera_ate, r.nivel_espera), (None, 0))


if __name__ == '__main__':
    unittest.main()
