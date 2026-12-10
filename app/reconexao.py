"""Reconexão automática ao Soulseek.

A conta (nome e senha) já fica gravada no slskd.yml desde a primeira conexão.
O slskd tenta reconectar sozinho, mas espera até 5 minutos entre tentativas e
desiste quando o servidor o expulsa; depois que o Mac dorme, a conexão costuma
ficar caída. Esta política decide quando o painel deve pedir a reconexão:

- só quando há faixas para buscar ou baixar (quem chama verifica isso);
- dá 30 segundos para o próprio slskd se reconectar;
- depois reinicia o slskd, que entra de novo com a conta gravada. (Pedir só a
  reconexão, PUT /api/v0/server, exigiria dar à chave de API do app o papel de
  administrador do slskd; reiniciar funciona com a chave de leitura e escrita);
- espera cada vez mais entre tentativas;
- se a conta cair de novo logo depois de reconectar, duas vezes seguidas, quase
  sempre é a mesma conta aberta em outro programa Soulseek. Reconectar de novo
  derrubaria o outro programa, num empurra-empurra sem fim: a reconexão
  automática pausa por 1 hora e o painel avisa. O botão "Reconectar" desfaz a
  pausa.
"""

# Espera antes de cada tentativa, em segundos.
PLANO = (30, 120, 300, 600, 900)
DEPOIS = 1800                  # passado o plano: uma tentativa a cada 30 minutos
QUEDA_RAPIDA_SEGUNDOS = 600    # caiu menos de 10 min depois de uma reconexão automática
QUEDAS_PARA_PAUSAR = 2
PAUSA_SEGUNDOS = 3600
CARENCIA_SEGUNDOS = 90         # depois de o usuário reconectar ou trocar a conta, o slskd está subindo

MSG_OUTRO_PROGRAMA = ('A conta caiu de novo logo depois de reconectar. Quase sempre é a mesma conta aberta '
                      'em outro programa Soulseek (SoulseekQt, Nicotine+, outro computador). A reconexão '
                      'automática ficou pausada por 1 hora para não derrubar o outro programa. Feche-o e '
                      'clique em "Reconectar".')


class Reconexao:
    def __init__(self):
        self.reset()

    def reset(self, agora=None):
        """Estado inicial. Com `agora` (o usuário acabou de reconectar ou trocar a conta pelo
        painel), dá um tempo para o slskd subir antes de qualquer tentativa automática."""
        self.carencia_ate = agora + CARENCIA_SEGUNDOS if agora is not None else None
        self.tentativas = 0
        self.desde = None            # quando a queda atual foi notada
        self.ultima_tentativa = None
        self.reconectou_em = None    # última vez que uma tentativa automática deu certo
        self.quedas_rapidas = 0
        self.pausada_ate = None
        self.logado = None

    def observar(self, logado, agora):
        """Registra o estado atual da conta; chame a cada verificação do slskd."""
        if logado:
            if self.tentativas:
                self.reconectou_em = agora
            elif self.reconectou_em and agora - self.reconectou_em >= QUEDA_RAPIDA_SEGUNDOS:
                self.quedas_rapidas = 0  # ficou de pé: a última reconexão foi boa
            self.tentativas, self.desde, self.ultima_tentativa = 0, None, None
        elif self.logado or self.logado is None:
            # Acabou de cair (ou o painel acabou de abrir com a conta caída).
            self.desde = agora
            if self.logado and self.reconectou_em and agora - self.reconectou_em < QUEDA_RAPIDA_SEGUNDOS:
                self.quedas_rapidas += 1
                if self.quedas_rapidas >= QUEDAS_PARA_PAUSAR:
                    self.pausada_ate = agora + PAUSA_SEGUNDOS
            elif self.logado:
                self.quedas_rapidas = 0
        self.logado = bool(logado)

    def pausada(self, agora):
        return self.pausada_ate is not None and agora < self.pausada_ate

    def proxima(self):
        """Espera, em segundos, antes da próxima tentativa."""
        return PLANO[self.tentativas] if self.tentativas < len(PLANO) else DEPOIS

    def acao(self, agora):
        """'reiniciar' quando é hora de tentar; None se ainda não é hora ou está pausada."""
        if self.logado or self.pausada(agora):
            return None
        if self.carencia_ate is not None and agora < self.carencia_ate:
            return None
        if self.pausada_ate is not None:  # a pausa acabou: recomeça o plano
            self.pausada_ate, self.quedas_rapidas, self.tentativas = None, 0, 0
        espera = self.proxima()
        base = self.ultima_tentativa if self.ultima_tentativa is not None else (self.desde if self.desde is not None else agora)
        if agora - base < espera:
            return None
        self.tentativas += 1
        self.ultima_tentativa = agora
        return 'reiniciar'

    def resumo(self, agora):
        """O que o painel mostra ao usuário."""
        if self.logado:
            return None
        if self.pausada(agora):
            return {'estado': 'pausada', 'mensagem': MSG_OUTRO_PROGRAMA}
        if self.tentativas:
            return {'estado': 'tentando', 'tentativas': self.tentativas,
                    'mensagem': 'Reconectando automaticamente ao Soulseek…'}
        return None
