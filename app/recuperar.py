"""Completa o log de eventos com o que o slskd já tinha gravado sobre cada download.

O slskd guarda em `transfers.db` todos os downloads, com a hora exata do pedido, do começo e do
fim, a velocidade e o motivo da falha. Isso vale para o passado (antes de existir o log) e também
para o presente: depois de cada rodada o painel pega dali o fim e a velocidade exatos.

Regras:
- o banco do slskd é aberto só para leitura, e o log só recebe acréscimos, com uma exceção: a hora
  de "baixada" montada a partir do `verified_at` é corrigida. O runner reconfere as faixas prontas e
  regrava esse campo a cada rodada, então ele diz quando foi a última conferência, não o download.
  A hora certa é o fim da transferência no slskd ou, sem ele, a do arquivo original. O valor antigo
  fica em `detalhes.conferida_em`;
- um download só entra se der para dizer com certeza de qual faixa ele é. O lote registrado na faixa
  basta. Sem ele (voltas antigas, que o progresso esqueceu), vale a busca que o originou ou usuário +
  arquivo, mas só dentro de uma volta que terminou e que teve pelo menos aquele número de tentativas:
  outra instalação do app no mesmo slskd pode ter baixado o mesmo arquivo;
- pode rodar quantas vezes for: o que já está no log (recuperado ou visto ao vivo) não entra de novo.

`origem: recuperado` = horário exato, gravado pelo slskd. O que é deduzido (faixa achada ou não em
buscas antigas) entra como `reconstruido`.
"""

import contextlib
import datetime
import json
import os
import shutil
import sqlite3
from collections import defaultdict
from pathlib import Path

import eventos

RULES = 2            # muda quando a regra de atribuição muda: o que foi recuperado é refeito uma vez
LIVE_WINDOW = 900   # segundos: um evento ao vivo pode ter sido notado depois do fato
_OUTCOMES = ('download_falhou', 'arquivo_reprovado', 'trocou_de_usuario', 'download_cancelado')
_COLUMNS = ('Id', 'BatchId', 'SearchId', 'Username', 'Filename', 'Size', 'StateDescription', 'RequestedAt',
            'StartedAt', 'EndedAt', 'BytesTransferred', 'AverageSpeed')


def _utc(value):
    """O slskd grava em UTC, sem dizer o fuso e com 7 casas de segundo em algumas versões."""
    if not value:
        return None
    text = str(value).replace('T', ' ').rstrip('Z')
    whole, _, fraction = text.partition('.')
    try:
        moment = datetime.datetime.strptime(whole, '%Y-%m-%d %H:%M:%S').replace(tzinfo=datetime.timezone.utc)
        return moment.timestamp() + (float('0.' + fraction) if fraction.isdigit() else 0)
    except ValueError:
        return None


def _key(value):
    return str(value).lower() if value else None


def transfers(database):
    """Downloads terminados que o slskd conhece, em ordem de pedido. [] se não houver banco."""
    path = Path(database)
    if not path.is_file():
        return []
    with contextlib.closing(sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True, timeout=5)) as connection:
        rows = connection.execute(
            'SELECT t.Id, t.BatchId, b.SearchId, t.Username, t.Filename, t.Size, t.StateDescription, t.RequestedAt, '
            't.StartedAt, t.EndedAt, t.BytesTransferred, t.AverageSpeed FROM Transfers t '
            "LEFT JOIN Batches b ON b.Id = t.BatchId WHERE t.Direction = 'Download'").fetchall()
    result = []
    for row in rows:
        item = dict(zip(_COLUMNS, row))
        item.update(pedido=_utc(item['RequestedAt']), comecou=_utc(item['StartedAt']), fim=_utc(item['EndedAt']))
        if item['pedido'] and item['fim'] and str(item['StateDescription'] or '').startswith('Completed'):
            result.append(item)
    return sorted(result, key=lambda item: item['pedido'])


def _index(root, tracks):
    """Como reconhecer os downloads de cada faixa: {lote: posição}, {busca: posição}, {(usuário, arquivo): posições}."""
    batches, searches, files = {}, {}, defaultdict(set)
    current = root / 'progresso.json'
    # Cópias de segurança do progresso têm lotes que o atual já esqueceu.
    for path in [current, *root.glob('progresso-antes-*.json'), *root.glob('backups/*/progresso.json')]:
        for key, record in ((eventos._read(path, {}) or {}).get('tracks') or {}).items():
            track = tracks.get(int(key)) if str(key).isdigit() else None
            if not track or (record.get('spotify_id') and record['spotify_id'] != track.get('spotify_id')):
                continue
            position = int(key)
            if record.get('batch_id'):
                batches[_key(record['batch_id'])] = position
            candidates = [record.get('candidate'), *(retry.get('candidate') for retry in record.get('retry_history') or [])]
            for attempt in record.get('attempts') or []:
                candidates.append(attempt.get('candidate'))
                if attempt.get('batch_id'):
                    batches[_key(attempt['batch_id'])] = position
            for candidate in candidates:
                if candidate and candidate.get('username') and candidate.get('filename'):
                    files[(candidate['username'], candidate['filename'])].add(position)
    folder = root / 'buscas'
    for path in [*folder.glob('*-state.json'), *folder.glob('historico/*/*-state.json')]:
        number = path.name.split('-', 1)[0]
        identifier = _key((eventos._read(path, {}) or {}).get('id'))
        if identifier and number.isdigit() and int(number) in tracks:
            searches[identifier] = int(number)
    return batches, searches, files


def _confirmed(records, entered, found):
    """Tira os downloads sem lote conhecido que não cabem numa volta encerrada da faixa."""
    kept, by_position = [], defaultdict(list)
    for position, item, certain in found:
        by_position[position].append((item, certain))
    for position, items in by_position.items():
        start = entered or 0
        kept += [(position, item) for item, certain in items if certain]
        for end, _, count, _, _ in _cycles(records.get(str(position)) or {})[:-1]:
            sure = sum(certain and start <= item['pedido'] < end for item, certain in items)
            guessed = [item for item, certain in items if not certain and start <= item['pedido'] < end]
            start = end
            if len(guessed) + sure <= count:
                kept += [(position, item) for item in guessed]
    return sorted(kept, key=lambda pair: pair[1]['pedido'])


def assign(roots, items):
    """{pasta: [(posição, download)]} só com os downloads de dono certo, e a lista dos que sobraram."""
    indexes, facts = [], {}
    for root in map(Path, roots):
        catalog = eventos._read(root / 'playlist.json', {}) or {}
        tracks = {int(track['position']): track for track in catalog.get('tracks') or []}
        indexes.append((root, _index(root, tracks)))
        facts[root] = ((eventos._read(root / 'progresso.json', {}) or {}).get('tracks') or {},
                       eventos._timestamp(catalog.get('extracted_at')))
    possible = defaultdict(list)
    for item in items:
        for level, key in enumerate((_key(item['BatchId']), _key(item['SearchId']), (item['Username'], item['Filename']))):
            found = set()
            for root, index in indexes:
                if key and key in index[level]:
                    found |= {(root, position) for position in (index[level][key] if level == 2 else [index[level][key]])}
            if len(found) == 1:
                root, position = found.pop()
                possible[root].append((position, item, level == 0))
                break
    owned = {root: _confirmed(*facts[root], found) for root, found in possible.items()}
    taken = {item['Id'] for pairs in owned.values() for _, item in pairs}
    return owned, [item for item in items if item['Id'] not in taken]


def _cycles(record):
    """Voltas da faixa: [(fim, situação, tentativas, erros, motivo da volta)]; a atual tem fim infinito."""
    result = [(eventos._timestamp(retry.get('at')) or 0, retry.get('status'), retry.get('attempts') or 0,
               retry.get('errors') or [], retry.get('reason')) for retry in record.get('retry_history') or []]
    result.append((float('inf'), record.get('status'), len(record.get('attempts') or []), record.get('errors') or [], None))
    return result


def _transfer_events(track, item, phase, reason):
    base = dict(eventos._track_data(track), usuario=item['Username'], tamanho=item['Size'],
                formato=(Path(str(item['Filename']).replace('\\', '/')).suffix[1:].upper() or None), transferencia=item['Id'])
    state, result = str(item['StateDescription']), []

    def add(name, ts, **data):
        result.append(eventos._event(name, ts, 'recuperado', **dict(base, **data)))
    add('download_pedido', item['pedido'])
    if item['comecou'] and item['BytesTransferred']:
        add('download_comecou', item['comecou'])
    if 'Succeeded' in state:
        add('transferencia_terminou', item['fim'], velocidade=round(item['AverageSpeed'] or 0) or None)
        if phase == 'validation_failed':
            add('arquivo_reprovado', item['fim'])
    elif phase == 'fila_parada':
        add('trocou_de_usuario', item['fim'])
    elif 'Cancelled' in state:
        add('download_cancelado', item['fim'], motivo=reason)
    else:
        add('download_falhou', item['fim'], motivo=state)
    return result


def _kind(name):
    return 'desfecho' if name in _OUTCOMES else name


def _fix_finish(root, records, log, by_position):
    """Corrige a hora das "baixada" reconstruídas. Devolve quantas mudaram; reescreve o arquivo de uma vez só."""
    changed = 0
    for event in log:
        if event['evento'] != 'baixada' or event['origem'] != 'reconstruido' or 'conferida_em' in (event.get('detalhes') or {}):
            continue
        ends = [item['fim'] for item in by_position.get(event.get('posicao'), [])
                if item['Username'] == event.get('usuario') and 'Succeeded' in str(item['StateDescription']) and item['fim'] <= event['ts'] + 5]
        source = 'slskd'
        if not ends:
            path, source = (records.get(str(event.get('posicao'))) or {}).get('source_path'), 'arquivo'
            with contextlib.suppress(OSError, TypeError):
                ends = [ts for ts in [os.stat(path).st_mtime] if 0 < ts <= event['ts'] + 5]
        if ends:
            fixed = eventos._event('baixada', max(ends), 'reconstruido')
            event['detalhes'] = dict(event.get('detalhes') or {}, conferida_em=event['hora'], fonte_da_hora=source)
            event.update(ts=fixed['ts'], hora=fixed['hora'])
            changed += 1
    if changed:
        _rewrite(root, log)
    return changed


def _rewrite(root, log):
    path = root / eventos.LOG_FILE
    partial = path.with_name(path.name + '.parcial')
    partial.write_text(''.join(json.dumps(event, ensure_ascii=False) + '\n' for event in log), encoding='utf-8')
    os.replace(partial, path)


def _start_over(root, log):
    """Regra nova: tira o que a regra antiga recuperou ou deduziu. O que foi visto ao vivo não é tocado."""
    kept = [event for event in log if event['origem'] != 'recuperado'
            and not (event['origem'] == 'reconstruido' and event['evento'] in ('achada', 'nao_achada'))]
    for event in kept:
        details = event.get('detalhes') or {}
        if event['evento'] == 'baixada' and event['origem'] == 'reconstruido' and 'conferida_em' in details:
            original = eventos._event('baixada', eventos._timestamp(details['conferida_em']), 'reconstruido')
            event.update(ts=original['ts'], hora=original['hora'], detalhes={})
    shutil.copy2(root / eventos.LOG_FILE, root / f'eventos-antes-da-regra-{RULES}.jsonl')
    _rewrite(root, kept)
    return kept


def complete(root, owned):
    """Acrescenta ao log da playlist o que falta. Devolve os eventos novos."""
    root = Path(root)
    with eventos._lock:
        log = eventos.read(root)
        state = eventos._read(root / eventos.STATE_FILE, None)
        if isinstance(state, dict) and state.get('recuperacao') != RULES:
            if any(event['origem'] == 'recuperado' for event in log):
                log = _start_over(root, log)
            eventos.atomic_json(root / eventos.STATE_FILE, dict(state, recuperacao=RULES))
        catalog = eventos._read(root / 'playlist.json', {}) or {}
        records = (eventos._read(root / 'progresso.json', {}) or {}).get('tracks') or {}
        tracks = {int(track['position']): track for track in catalog.get('tracks') or []}
        done = {(event.get('transferencia'), event['evento']) for event in log if event.get('transferencia')}
        live = defaultdict(list)
        for event in log:
            if event['origem'] in ('observado', 'exato'):
                live[(_kind(event['evento']), event.get('posicao'), event.get('usuario'))].append(event['ts'])
        by_position, new = defaultdict(list), []
        for position, item in owned:
            by_position[position].append(item)
        _fix_finish(root, records, log, by_position)
        for position, items in by_position.items():
            start = 0
            for end, _, count, errors, reason in _cycles(records.get(str(position)) or {}):
                mine = [item for item in items if start <= item['pedido'] < end]
                start = end
                for index, item in enumerate(mine):
                    # O erro só é atribuído quando todos os downloads da volta estão aqui, na mesma ordem.
                    phase = errors[index].get('phase') if len(mine) == count and index < len(errors) else None
                    for event in _transfer_events(tracks[position], item, phase, reason if item is mine[-1] else None):
                        if (event['transferencia'], event['evento']) in done:
                            continue
                        seen = live[(_kind(event['evento']), position, item['Username'])]
                        match = next((ts for ts in seen if -5 <= ts - event['ts'] <= LIVE_WINDOW), None)
                        if match is not None:   # já visto ao vivo
                            seen.remove(match)
                            continue
                        new.append(event)
        if not any(event['evento'] in ('achada', 'nao_achada') and event['origem'] == 'reconstruido' for event in log):
            new += _outcomes(tracks, records, log, by_position)
        new.sort(key=lambda event: event['ts'])
        eventos._append(root / eventos.LOG_FILE, new)
        return new


def _outcomes(tracks, records, log, by_position):
    """Resultado das buscas antigas, volta por volta: pediu download = achou; terminou "não encontrada" = não achou."""
    searches, seen, result = defaultdict(list), defaultdict(list), []
    for event in log:
        if event['evento'] == 'busca':
            searches[event.get('posicao')].append(event['ts'] + (event.get('duracao_s') or 0))
        elif event['evento'] in ('achada', 'nao_achada'):
            seen[event.get('posicao')].append(event['ts'])
    for position, track in tracks.items():
        start = 0
        for end, status, _, _, _ in _cycles(records.get(str(position)) or {}):
            inside = [ts for ts in seen[position] if start <= ts < end]
            asked = [item['pedido'] for item in by_position.get(position, []) if start <= item['pedido'] < end]
            searched = [ts for ts in searches[position] if start <= ts < end]
            start = end
            if inside:
                continue
            if asked:
                result.append(eventos._event('achada', min(asked), 'reconstruido', **eventos._track_data(track)))
            elif status == 'notfound' and searched:
                result.append(eventos._event('nao_achada', max(searched), 'reconstruido', **eventos._track_data(track)))
    return result


def run(roots, database, only=None):
    """Completa o log das playlists (ou só da `only`). A atribuição olha todas, para não errar o dono."""
    owned, orphans = assign(roots, transfers(database))
    added = {Path(root).name: len(complete(root, owned.get(Path(root), [])))
             for root in roots if only is None or Path(root) == Path(only)}
    return {'novos': added, 'sem_dono': len(orphans)}
