"""Compartilha no Soulseek as pastas de faixas prontas de todas as playlists.

O Soulseek é uma rede de troca: quem não compartilha nada costuma ser bloqueado ou
ignorado por outros usuários. Por padrão o app coloca no slskd.yml (shares.directories)
a pasta de entrega de cada playlist — só elas, nunca a pasta do app, Downloads ou
Incompletos. As pastas que o próprio usuário já tinha em shares ficam como estão; o app
só remove o que ele mesmo adicionou, e só quando o compartilhamento é desligado.
"""

import json
from pathlib import Path

import runner
import slskd_conta

ARQUIVO = 'compartilhamento.json'


def carregar(base):
    try:
        data = json.loads((Path(base) / ARQUIVO).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    return {'ativo': data.get('ativo', True) is not False,
            'gerenciadas': [str(p) for p in data.get('gerenciadas', []) if isinstance(p, str)]}


def salvar(base, data):
    runner.atomic_json(Path(base) / ARQUIVO, {'ativo': bool(data['ativo']), 'gerenciadas': list(data['gerenciadas'])})


def pasta_de_entrega(root):
    """Mesma regra do runner: output_dir do criterios_busca.json ou 'Prontas para Rekordbox'."""
    try:
        criteria = json.loads((Path(root) / 'criterios_busca.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        criteria = {}
    output = criteria.get('output_dir')
    path = Path(output).expanduser() if output else Path(root) / 'Prontas para Rekordbox'
    return path if path.is_absolute() else None


def _dentro(filho, pai):
    try:
        Path(filho).relative_to(pai)
        return True
    except ValueError:
        return False


def desejadas(roots):
    """Pastas de entrega, sem repetir e sem aninhadas dentro de outra da lista."""
    folders = sorted({str(p) for p in (pasta_de_entrega(r) for r in roots) if p is not None})
    return [f for f in folders if not any(o != f and _dentro(f, o) for o in folders)]


def sincronizar(base, roots, config=slskd_conta.CONFIG):
    """Deixa o slskd.yml de acordo com o estado. True se o arquivo mudou (slskd precisa reiniciar)."""
    estado = carregar(base)
    atuais = slskd_conta.read_shares(config)
    if estado['ativo']:
        novas = [d for d in desejadas(roots) if not any(_dentro(d, a) for a in atuais)]
        for d in novas:
            Path(d).mkdir(parents=True, exist_ok=True)
        final = atuais + novas
        gerenciadas = sorted(set(estado['gerenciadas']) | set(novas))
    else:
        final = [a for a in atuais if a not in estado['gerenciadas']]
        gerenciadas = []
    mudou = slskd_conta.write_shares(final, config) if final != atuais else False
    if gerenciadas != estado['gerenciadas']:
        salvar(base, {'ativo': estado['ativo'], 'gerenciadas': gerenciadas})
    return mudou


def definir(base, ativo):
    estado = carregar(base)
    salvar(base, {'ativo': bool(ativo), 'gerenciadas': estado['gerenciadas']})


def resumo(base, config=slskd_conta.CONFIG):
    estado = carregar(base)
    return {'ativo': estado['ativo'], 'pastas': slskd_conta.read_shares(config)}
