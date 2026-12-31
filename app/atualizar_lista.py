"""Atualizar a lista de uma playlist já importada (pedido do painel).

Lê a playlist de novo pelo link guardado (Spotify ou YouTube) e compara faixa a
faixa pela identificação da fonte (id do Spotify ou do vídeo), nunca pelo nome:

- faixas novas entram no fim, com números novos; as que já existiam mantêm o
  número (o progresso, os downloads e os arquivos prontos continuam valendo);
- faixas prontas ou em andamento não são tocadas;
- faixas que saíram da playlist ficam marcadas ("saiu da playlist") e param de
  ser buscadas; arquivos prontos continuam no disco. Se voltarem à playlist,
  voltam para a busca;
- se a fonte só entregou parte da lista (limite de 100) ou não informou o total,
  nenhuma faixa é considerada "saída": só as novas entram.

Antes de mudar, guarda um backup em <playlist>/backups/lista-<data>/. Roda com o
lock da playlist: durante uma rodada de downloads, nada muda e o erro pede para
pausar antes. A leitura da fonte acontece antes do lock (é a parte demorada).
"""

import datetime
import json
import shutil
import time
from collections import Counter
from pathlib import Path

import playlist_import
import versao_completa
from runner import Runner, atomic_json, single_instance, track_identity

DEFAULT_LINKS = {'spotify': 'https://open.spotify.com/playlist/{id}',
                 'youtube': 'https://www.youtube.com/playlist?list={id}'}


def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def source_of(catalog):
    return catalog.get('source') or 'spotify'


def link_of(catalog):
    source = source_of(catalog)
    return catalog.get('source_url') or DEFAULT_LINKS[source].format(id=catalog['playlist_id'])


def complete(fresh):
    """A fonte entregou a lista inteira? Só então dá para dizer que uma faixa saiu."""
    return (fresh.get('expected_count_from_public_playlist') is not None
            and not fresh.get('truncated_by_embed_limit'))


def plan(current, fresh, restore_excluded=False):
    """O que muda: novas (faixas do catálogo novo), saídas e voltas (faixas do catálogo atual)."""
    known = {track_identity(t) for t in current.get('tracks') or []}
    present = {track_identity(t) for t in fresh.get('tracks') or []}
    added = [t for t in fresh.get('tracks') or [] if track_identity(t) not in known]
    removed, returned, restored = [], [], []
    for track in current.get('tracks') or []:
        here = track_identity(track) in present
        if track.get('excluded'):
            if restore_excluded and here:   # só no "Recarregar"; no "Atualizar lista" continua excluída
                restored.append(track)
            continue
        if track.get('removed_from_source') and here:
            returned.append(track)
        elif not track.get('removed_from_source') and not here and complete(fresh):
            removed.append(track)
    return {'added': added, 'removed': removed, 'returned': returned, 'restored': restored, 'complete': complete(fresh)}


def _backup(root, now):
    stamp = datetime.datetime.fromtimestamp(now).strftime('%Y%m%d-%H%M%S')
    backup, n = root / 'backups' / ('lista-' + stamp), 1
    while backup.exists():   # dois cliques no mesmo segundo não podem se atropelar
        n += 1
        backup = root / 'backups' / f'lista-{stamp}-{n}'
    backup.mkdir(parents=True)
    for name in ('playlist.json', 'progresso.json'):
        if (root / name).is_file():
            shutil.copy2(root / name, backup / name)
    return backup, stamp


def supports_removal(root):
    """A cópia do código da playlist sabe pular faixas que saíram da lista?
    Playlists antigas têm o runner antigo, que continuaria buscando essas faixas."""
    runner_file = Path(root) / 'app' / 'runner.py'
    try:
        return 'removed_from_source' in runner_file.read_text(encoding='utf-8')
    except OSError:
        return True


def apply(root, current, fresh, originals, now, api=None, can_remove=True, restore_excluded=False):
    """Aplica o plano no catálogo e no progresso (já com o lock). Devolve o resumo."""
    changes = plan(current, fresh, restore_excluded)
    postponed = 0
    if not can_remove:   # saídas só valem quando o runner da playlist entende; as novas entram sempre
        postponed, changes['removed'] = len(changes['removed']), []
    summary = {'novas': len(changes['added']), 'sairam': len(changes['removed']), 'saidas_adiadas': postponed,
               'voltaram': len(changes['returned']), 'excluidas_de_volta': len(changes['restored']), 'lista_completa': changes['complete'],
               'total_na_fonte': fresh.get('expected_count_from_public_playlist'),
               'lidas': len(fresh.get('tracks') or [])}
    if not (changes['added'] or changes['removed'] or changes['returned'] or changes['restored']):
        current['last_list_check_at'] = now
        atomic_json(root / 'playlist.json', current)
        return dict(summary, backup=None)
    backup, stamp = _backup(root, now)
    progress_path = root / 'progresso.json'
    progress = _read(progress_path, None)
    records = (progress or {}).get('tracks') if isinstance(progress, dict) else None
    next_position = max([int(t['position']) for t in current['tracks']] or [0]) + 1
    for track in changes['added']:
        current['tracks'].append(dict(track, position=next_position, added_by_list_update_at=now))
        next_position += 1
    for track in changes['removed']:
        track['removed_from_source'] = True
        track['removed_from_source_at'] = now
        if records is None:
            continue
        key = str(track['position'])
        record = records.get(key)
        if record is None:
            field, value = track_identity(track)
            record = records[key] = {'position': track['position'], field: value}
        if record.get('status') == 'completed_verified':
            record['removed_from_source'] = True
            continue
        if Runner.active(record) and api is not None and record.get('transfer_id'):
            try:   # para de baixar o que saiu da playlist
                api.cancel(record['candidate']['username'], record['transfer_id'])
            except Exception:
                pass
        record.update(skip_download=True, removed_from_source=True, status='skipped_by_user')
        record.pop('next_retry_at', None)
    for track in changes['returned']:
        track.pop('removed_from_source', None)
        track.pop('removed_from_source_at', None)
        record = (records or {}).get(str(track['position']))
        if record is not None and record.get('removed_from_source'):
            record.pop('removed_from_source', None)
            if record.get('status') != 'completed_verified':
                for key in ('skip_download', 'next_retry_at', 'retry_exhausted', 'first_failed_at'):
                    record.pop(key, None)
                record['status'] = 'pending'
    for track in changes['restored']:
        track.pop('excluded', None)
        track.pop('excluded_at', None)
        track.pop('removed_from_source', None)
        track.pop('removed_from_source_at', None)
        track['restored_at'] = now
        record = (records or {}).get(str(track['position']))
        if record is not None:
            for key in ('skip_download', 'removed_by_user', 'removed_from_source'):
                record.pop(key, None)
            if record.get('status') != 'completed_verified':
                versao_completa.requeue(record, root, now, 'manual_recarregar')
    if originals:
        folder = root / 'originais'
        folder.mkdir(exist_ok=True)
        for name, data in originals.items():
            stem, _, ext = name.rpartition('.')
            (folder / f'{stem}-{stamp}.{ext}').write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n',
                                                          encoding='utf-8')
    current.setdefault('list_updates', []).append(dict(summary, at=now))
    current['last_list_check_at'] = now
    atomic_json(root / 'playlist.json', current)
    if records is not None:
        progress['tracks'] = records
        progress['total'] = len(current['tracks'])
        progress['counts'] = dict(Counter(r.get('status') for r in records.values()))
        progress['updated_at'] = now
        atomic_json(progress_path, progress)
    return dict(summary, backup=str(backup))


def update(root, opener=None, now=None, api=None, fetch=None, restore_excluded=False):
    """Lê a lista de novo e aplica as mudanças. ValueError com texto para o usuário."""
    root = Path(root)
    now = time.time() if now is None else now
    current = _read(root / 'playlist.json', None)
    if not isinstance(current, dict) or not current.get('playlist_id'):
        raise ValueError('Esta pasta não tem o link da playlist (playlist.json sem playlist_id).')
    source = source_of(current)
    if source == 'manual':
        raise ValueError('Esta playlist foi digitada, não tem link para ler de novo. Use "Adicionar faixas".')
    try:
        fresh, originals = (fetch or playlist_import.fetch_catalog)(source, link_of(current), opener=opener)
    except playlist_import.ImportacaoError as exc:
        raise ValueError(str(exc)) from None
    if fresh.get('playlist_id') != current['playlist_id'] or source_of(fresh) != source:
        raise ValueError('O link guardado não corresponde a esta playlist; nada foi alterado.')
    try:
        lock = single_instance(root)
        lock.__enter__()
    except RuntimeError:
        raise ValueError('A playlist está numa rodada de downloads agora. Clique em Pausar, espere '
                         'alguns segundos e tente de novo.') from None
    try:
        current = _read(root / 'playlist.json', current)   # relido com o lock
        return apply(root, current, fresh, originals, now, api=api, can_remove=supports_removal(root),
                     restore_excluded=restore_excluded)
    finally:
        lock.__exit__(None, None, None)
