"""Atualiza uma playlist antiga para as regras novas (pedido do painel).

Playlists guardam a própria cópia do código (<playlist>/app) e os próprios
critérios, então não mudam sozinhas quando o app é atualizado. Esta ação, só
quando o usuário pede:

1. guarda um backup (código, critérios, catálogo e progresso) em
   <playlist>/backups/regras-<data>/;
2. troca a cópia do código pela versão instalada;
3. leva para os critérios as regras novas do modelo (formatos sem perda +
   MP3 320, entrega em MP3 320 com a pasta "Sem perda", buscas de reserva,
   nomes de catálogo e troca de usuário quando a fila fica parada), sem
   mexer na pasta de destino nem na autorização;
4. pede "rebuscar" para as faixas que não foram achadas.

Faixas já prontas ficam como estão (inclusive em WAV). Roda com o lock da
playlist: se uma rodada estiver em andamento, nada muda e o erro diz para
pausar antes.
"""

import datetime
import json
import shutil
import time
from pathlib import Path

import retry_policy
import runner
from runner import atomic_json, single_instance

RULE_KEYS = ('format_preference', 'allowed_formats', 'excluded_formats', 'buscas_extras', 'nomes_alternativos',
             'trocar_fila_parada_minutos')


def has_new_rules(criteria):
    criteria = criteria or {}
    return (criteria.get('buscas_extras') is True and criteria.get('nomes_alternativos') is True
            and (criteria.get('delivery') or {}).get('output_format') == 'mp3_320'
            and runner.queue_switch_seconds(criteria) is not None)


def refresh_code(root, app_source, now=None):
    """Troca só a cópia do código da playlist (com backup), sem mexer nos critérios. Precisa do lock.
    Devolve False quando a cópia já é igual à instalada."""
    root, app_source = Path(root), Path(app_source)
    names = [p.name for p in app_source.glob('*.py') if not p.name.startswith('test_')]
    current = root / 'app'
    if all((current / n).is_file() and (current / n).read_bytes() == (app_source / n).read_bytes() for n in names):
        return False
    stamp = datetime.datetime.fromtimestamp(time.time() if now is None else now).strftime('%Y%m%d-%H%M%S')
    backup = root / 'backups' / ('codigo-' + stamp)
    if current.is_dir() and not backup.exists():
        shutil.copytree(current, backup / 'app', ignore=shutil.ignore_patterns('__pycache__'))
    _copy_code(root, app_source)
    return True


def _copy_code(root, app_source):
    fresh = root / 'app.novo'
    shutil.rmtree(fresh, ignore_errors=True)
    shutil.copytree(app_source, fresh, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'test_*.py', 'fixtures'))
    shutil.rmtree(root / 'app', ignore_errors=True)
    fresh.rename(root / 'app')


def update(root, app_source, template, now=None):
    root, app_source, template = Path(root), Path(app_source), Path(template)
    now = time.time() if now is None else now
    if not (app_source / 'runner.py').is_file():
        raise ValueError('Código do app não encontrado para atualizar a playlist.')
    new_rules = json.loads(template.read_text(encoding='utf-8'))
    if not has_new_rules(new_rules):
        raise ValueError('O modelo de critérios instalado não tem as regras novas.')
    try:
        lock = single_instance(root)
        lock.__enter__()
    except RuntimeError:
        raise ValueError('A playlist está numa rodada de downloads agora. Clique em Pausar, espere '
                         'alguns segundos e tente de novo.') from None
    try:
        criteria_path = root / 'criterios_busca.json'
        criteria = json.loads(criteria_path.read_text(encoding='utf-8'))
        stamp = datetime.datetime.fromtimestamp(now).strftime('%Y%m%d-%H%M%S')
        backup = root / 'backups' / ('regras-' + stamp)
        backup.mkdir(parents=True, exist_ok=False)
        if (root / 'app').is_dir():
            shutil.copytree(root / 'app', backup / 'app', ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('criterios_busca.json', 'playlist.json', 'progresso.json'):
            if (root / name).is_file():
                shutil.copy2(root / name, backup / name)
        _copy_code(root, app_source)
        for key in RULE_KEYS:
            criteria[key] = new_rules[key]
        delivery = dict(criteria.get('delivery') or {})
        delivery.update(new_rules['delivery'])
        criteria['delivery'] = delivery
        criteria['regras_atualizadas_em'] = now
        atomic_json(criteria_path, criteria)
    finally:
        lock.__exit__(None, None, None)
    retry_policy.request(root, 'todas')   # as não encontradas tentam de novo com as regras novas
    return {'ok': True, 'backup': str(backup)}
