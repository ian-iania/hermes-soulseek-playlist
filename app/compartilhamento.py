"""Compartilha no Soulseek as pastas de faixas prontas de todas as playlists.

O Soulseek é uma rede de troca: quem não compartilha nada costuma ser bloqueado ou
ignorado por outros usuários. Por padrão o app coloca no slskd.yml (shares.directories)
a pasta de entrega de cada playlist — só elas, nunca a pasta do app, Downloads ou
Incompletos. As pastas que o próprio usuário já tinha em shares ficam como estão; o app
só remove o que ele mesmo adicionou, e só quando o compartilhamento é desligado.
"""

import json
import re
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


def caminho_da_entrada(entry):
    """Caminho de uma entrada de shares do slskd: tira o '!'/'-' de exclusão e o apelido '[Apelido]'."""
    return re.sub(r'^\[[^\]]*\]', '', str(entry).lstrip('!-'))


def apelido(nome, usados):
    """O slskd exige apelido único por pasta; pastas com o mesmo nome final (ex.: 'Prontas para Rekordbox') colidem."""
    base = re.sub(r'[\[\]/\\]', ' ', nome).strip() or 'Playlist'
    candidato, n = base, 2
    while candidato.lower() in usados:
        candidato, n = f'{base} {n}', n + 1
    usados.add(candidato.lower())
    return candidato


def desejadas(roots):
    """[(pasta de entrega, nome da playlist)], sem repetir e sem aninhadas dentro de outra da lista."""
    entregas = {}
    for root in sorted(Path(r) for r in roots):
        pasta = pasta_de_entrega(root)
        if pasta is not None:
            entregas.setdefault(str(pasta), root.name)
    pastas = sorted(entregas)
    return [(f, entregas[f]) for f in pastas if not any(o != f and _dentro(f, o) for o in pastas)]


def sincronizar(base, roots, config=slskd_conta.CONFIG):
    """Deixa o slskd.yml de acordo com o estado. True se o arquivo mudou (slskd precisa reiniciar)."""
    estado = carregar(base)
    atuais = slskd_conta.read_shares(config)
    queridas = desejadas(roots)
    nossas = set(estado['gerenciadas']) | {p for p, _ in queridas}
    outros = [e for e in atuais if caminho_da_entrada(e) not in nossas]   # as do próprio usuário: intocadas
    if estado['ativo']:
        usados = {m.group(1).lower() for e in outros for m in [re.match(r'^\[([^\]]*)\]', e)] if m}
        usados |= {Path(caminho_da_entrada(e)).name.lower() for e in outros}
        novas = []
        for pasta, nome in queridas:
            if any(_dentro(pasta, caminho_da_entrada(e)) for e in outros):
                continue   # já coberta por uma pasta do usuário
            Path(pasta).mkdir(parents=True, exist_ok=True)
            novas.append((pasta, f'[{apelido(nome, usados)}]{pasta}'))
        final = outros + [entrada for _, entrada in novas]
        gerenciadas = sorted(p for p, _ in novas)
    else:
        final, gerenciadas = outros, []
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
