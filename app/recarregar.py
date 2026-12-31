"""Recarregar uma playlist que já está no app (botão "Recarregar").

Vai além do "Atualizar lista":

1. lê a playlist de novo na fonte; faixas novas entram;
2. faixas excluídas no app voltam, se ainda estiverem na playlist;
3. faixas prontas cujo arquivo foi apagado do disco voltam para a fila;
4. as que já existem (baixadas ou no computador) não são buscadas nem entram na fila;
5. as que não tinham sido achadas são buscadas de novo;
6. as curtas são conferidas nos catálogos (versao_completa.py), em segundo plano.

Se a pasta das prontas não está acessível (HD desconectado), nada é dado como apagado.
"""

import datetime
import json
import shutil
import time
from collections import Counter
from pathlib import Path

import atualizar_lista
import atualizar_regras
import biblioteca_local
import excluir_playlist
import retry_policy
import versao_completa
from runner import atomic_json, single_instance


def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def missing_files(root):
    """Faixas prontas (e ainda na lista) cujo arquivo não está mais no disco."""
    root = Path(root)
    tracks = {str(t['position']): t for t in (_read(root / 'playlist.json', {}) or {}).get('tracks') or []}
    records = (_read(root / 'progresso.json', {}) or {}).get('tracks') or {}
    folder = excluir_playlist.output_dir_of(root, _read(root / 'criterios_busca.json', {}))
    if not folder.is_dir():
        return []
    found = []
    for key, record in records.items():
        path = record.get('final_path')
        if (record.get('status') == 'completed_verified' and path and key in tracks
                and not tracks[key].get('removed_from_source') and Path(path).parent.is_dir()
                and not biblioteca_local._unreachable(path, []) and not Path(path).exists()):
            found.append(tracks[key])
    return found


def preview(root):
    """O que o Recarregar vai fazer, só com o que está no Mac (sem internet)."""
    tracks = (_read(Path(root) / 'playlist.json', {}) or {}).get('tracks') or []
    gone = missing_files(root)
    name = lambda t: f"{t.get('artists_display') or ''} - {t.get('title') or ''}"
    return {'excluidas': [name(t) for t in tracks if t.get('excluded')],
            'apagadas': [name(t) for t in gone if not t.get('excluded')],
            'curtas': sum(versao_completa.eligible(dict(t, excluded=False)) for t in tracks),
            'regras_novas': atualizar_regras.has_new_rules(_read(Path(root) / 'criterios_busca.json', {})),
            'pausada': (Path(root) / 'PARAR').exists()}


def run(root, app_source=None, fetch=None, api=None, now=None, restore_excluded=True):
    """Passos 1 a 5 (sem a conferência no computador, que é do painel). ValueError com texto para o usuário."""
    root, now = Path(root), time.time() if now is None else now
    summary = atualizar_lista.update(root, fetch=fetch, api=api, now=now, restore_excluded=restore_excluded)
    try:
        lock = single_instance(root)
        lock.__enter__()
    except RuntimeError:
        raise ValueError('Uma rodada de downloads começou no meio. A lista foi lida; clique em Recarregar de novo.') from None
    try:
        modern = atualizar_regras.has_new_rules(_read(root / 'criterios_busca.json', {}))
        if modern and app_source:
            summary['codigo_atualizado'] = atualizar_regras.refresh_code(root, app_source, now)
        gone = {str(t['position']) for t in missing_files(root) if not t.get('excluded')}
        progress = _read(root / 'progresso.json', {}) or {}
        records = progress.get('tracks') or {}
        if gone:
            backup = root / 'backups' / ('recarregar-' + datetime.datetime.fromtimestamp(now).strftime('%Y%m%d-%H%M%S'))
            backup.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / 'progresso.json', backup / 'progresso.json')
            for key in gone:
                records[key].pop('edicao_curta', None)
                versao_completa.requeue(records[key], root, now, 'manual_recarregar', api)
            progress['counts'] = dict(Counter(r.get('status') for r in records.values()))
            progress['updated_at'] = now
            atomic_json(root / 'progresso.json', progress)
        again = [r['position'] for r in records.values()
                 if r.get('status') in retry_policy.RETRYABLE and not r.get('skip_download')]
    finally:
        lock.__exit__(None, None, None)
    if again:
        retry_policy.request(root, again)
    summary.update(apagadas_de_volta=len(gone), rebuscadas=len(again), regras_novas=modern)
    return summary
