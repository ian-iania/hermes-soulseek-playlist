"""Métricas da página Analytics, calculadas na hora a partir do que já está gravado.

Duas fontes, porque cada uma sabe uma coisa:
- progresso.json: o que foi baixado, de quem e em que tentativa (a hora vem do log). Vale para todo o passado.
- eventos.jsonl: espera, transferência e falhas, ao vivo ou recuperados do slskd (recuperar.py). Os
  números que dependem dele vêm com a quantidade de casos e com `log_desde`, o download mais antigo.

Nada aqui grava nem altera dados.
"""

import datetime
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import eventos
import painel_estado

MIN_TRANSFER_SECONDS = 4   # o log olha a cada 2 s: abaixo disso a velocidade seria chute
_FAILURES = ('download_falhou', 'arquivo_reprovado', 'trocou_de_usuario')


def _times(values):
    """Média, mediana e quantidade. A média sozinha engana: uma faixa que levou dias puxa tudo."""
    values = [value for value in values if value is not None and value >= 0]
    if not values:
        return {'media': None, 'mediana': None, 'casos': 0}
    return {'media': round(statistics.fmean(values), 1), 'mediana': round(statistics.median(values), 1), 'casos': len(values)}


def _reason(event):
    if event['evento'] in ('trocou_de_usuario', 'download_cancelado'):
        return 'Fila parada: o usuário não começou a enviar'
    if event['evento'] == 'arquivo_reprovado':
        return 'Arquivo reprovado na conferência'
    text = str(event.get('motivo') or '')
    for token, label in (('Rejected', 'O usuário recusou o envio'), ('TimedOut', 'Tempo esgotado'),
                         ('Cancel', 'Transferência cancelada'), ('Aborted', 'Transferência interrompida'),
                         ('Errored', 'Erro na transferência')):
        if token in text:
            return label
    return 'Outro erro na transferência'


def attempts(events):
    """Pedidos de download de uma faixa, do pedido ao desfecho (None = ainda aberto)."""
    result, current = [], None
    for event in events:
        name = event['evento']
        if name == 'download_pedido':
            current = {'usuario': event.get('usuario'), 'tamanho': event.get('tamanho'), 'pedido': event['ts'],
                       'comecou': None, 'terminou': None, 'velocidade': None, 'fim': None, 'desfecho': None, 'motivo': None}
            result.append(current)
        elif name == 'download_comecou' and current:
            current['comecou'] = event['ts']
        elif name == 'transferencia_terminou':
            target = next((a for a in reversed(result) if a['terminou'] is None and a['usuario'] == event.get('usuario')
                           and a['pedido'] <= event['ts'] + 5), None)
            if target:   # o outro usuário entregou; a conferência do arquivo ainda pode reprovar
                target.update(terminou=event['ts'], velocidade=event.get('velocidade'))
        elif name == 'download_cancelado' and event.get('motivo') != 'fila_remota_parada':
            if current and current['desfecho'] is None:
                current.update(desfecho='cancelado', fim=event['ts'])
        elif name in _FAILURES or name == 'download_cancelado':
            # pelo usuário: dois pedidos podem ser notados na mesma olhada, antes das falhas deles
            target = next((a for a in result if a['desfecho'] is None and a['usuario'] == event.get('usuario')), None)
            if target:
                target.update(desfecho='falhou', fim=event['ts'], motivo=_reason(event))
        elif name == 'baixada' and current and current['desfecho'] is None:
            current.update(desfecho='baixada', fim=event['ts'])
        elif name in ('voltou_para_busca', 'editada', 'excluida') and current and current['desfecho'] is None:
            if event.get('motivo') == 'fila_remota_parada':
                current.update(desfecho='falhou', fim=event['ts'], motivo='Fila parada: o usuário não começou a enviar')
            else:   # quem desistiu fomos nós, não o outro usuário
                current.update(desfecho='cancelado', fim=event['ts'])
    for item in result[:-1]:   # chegou inteiro, mas o app pediu outro: o arquivo não serviu
        if item['terminou'] and item['desfecho'] in (None, 'cancelado'):
            item.update(desfecho='falhou', fim=item['terminou'], motivo='Arquivo reprovado na conferência')
    for item in result:   # chegou inteiro e nada disse que foi reprovado: o usuário entregou
        if item['terminou'] and item['desfecho'] in (None, 'cancelado'):
            item.update(desfecho='baixada', fim=item['terminou'])
    return result


def _series(stamps, start, now):
    """Baixadas por dia; por mês quando o período passa de uns três meses. Dias sem nada aparecem como zero."""
    if not stamps:
        return {'por': 'dia', 'pontos': []}
    first = datetime.date.fromtimestamp(start if start is not None else min(stamps))
    last = datetime.date.fromtimestamp(now)
    if (last - first).days > 92:
        count = Counter(datetime.date.fromtimestamp(ts).strftime('%Y-%m') for ts in stamps)
        points, year, month = [], first.year, first.month
        while (year, month) <= (last.year, last.month):
            key = f'{year}-{month:02d}'
            points.append({'quando': key, 'valor': count[key]})
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return {'por': 'mes', 'pontos': points}
    count = Counter(datetime.date.fromtimestamp(ts) for ts in stamps)
    days = [first + datetime.timedelta(days=i) for i in range((last - first).days + 1)]
    return {'por': 'dia', 'pontos': [{'quando': day.isoformat(), 'valor': count[day]} for day in days]}


def _drops(base, since):
    """Quedas da conexão: só conta quem estava conectado (abrir o app desconectado não é queda)."""
    connected, drops = False, 0
    for event in eventos.read(base, eventos.SOULSEEK_FILE):
        if event['evento'] == 'soulseek_desconectou':
            if connected and event.get('motivo') != 'liberado_pelo_usuario' and event['ts'] >= since:
                drops += 1
            connected = False
        elif event['evento'] in ('soulseek_conectou', 'painel_abriu'):
            connected = event['evento'] == 'soulseek_conectou'
    return drops


def compute(base, roots, now, dias=None):
    since = now - dias * 86400 if dias else 0
    exits = Counter()
    downloads, tries, searches, outcomes, lists = [], [], [], Counter(), []
    log_start = None
    for root in roots:
        root = Path(root)
        catalog = painel_estado._read(root / 'playlist.json', {}) or {}
        records = (painel_estado._read(root / 'progresso.json', {}) or {}).get('tracks') or {}
        entered = eventos._timestamp(catalog.get('extracted_at'))
        log = eventos.read(root)
        # Hora do download: a do log. O verified_at muda a cada reconferência e só serve quando não há outra.
        finished = {event.get('posicao'): event['ts'] for event in log if event['evento'] == 'baixada'}
        mine, stock = [], Counter()
        for track in catalog.get('tracks') or []:
            if track.get('excluded'):
                continue
            record = records.get(str(track.get('position'))) or {}
            leak = painel_estado.funnel_exit(painel_estado.track_record(track, records))   # a mesma conta do painel
            stock[leak] += 1
            if leak != 'baixada':
                continue
            candidate, done = record.get('candidate') or {}, finished.get(track.get('position')) or eventos._timestamp(record.get('verified_at'))
            start = eventos._timestamp(track.get('added_by_list_update_at')) or entered
            mine.append({'ts': done, 'usuario': candidate.get('username'), 'tamanho': candidate.get('size') or 0,
                         'formato': (candidate.get('format') or '').upper() or None, 'playlist': root.name,
                         'voltas': int(record.get('retry_count') or 0),
                         'demora': done - start if done and start else None})
        # sem data (muito antigas) só entram quando o período é "desde o começo"
        mine = [item for item in mine if (item['ts'] or 0) >= since]
        by_track = defaultdict(list)
        for event in log:
            if event['evento'] == 'download_pedido':
                log_start = min(log_start or event['ts'], event['ts'])
            if event['evento'] == 'busca' and event['ts'] >= since:
                searches.append(event.get('duracao_s'))
            if event['evento'] in ('achada', 'nao_achada') and event['ts'] >= since:
                outcomes[event['evento']] += 1
            if event.get('posicao') is not None:
                by_track[event['posicao']].append(event)
        for events in by_track.values():
            tries += [item for item in attempts(events) if item['pedido'] >= since]
        exits.update(stock)
        balance = painel_estado.balance(stock)
        downloads += mine
        lists.append({'pasta': root.name, 'nome': catalog.get('playlist_name') or root.name,
                      'fonte': catalog.get('source') or 'spotify', 'dono': catalog.get('owner_display') or None,
                      'entrou': entered, 'faixas': balance['total'], 'baixadas': balance['baixadas'],
                      'ja_tenho': balance['ja_tenho'], 'faltam': balance['faltam'], 'baixadas_no_periodo': len(mine),
                      'demora': _times([item['demora'] for item in mine]),
                      'ultima': max((item['ts'] for item in mine if item['ts']), default=None)})

    users = defaultdict(lambda: {'musicas': 0, 'bytes': 0, 'playlists': set(), 'ultima': None, 'entregues': 0,
                                 'falhas': 0, 'esperas': [], 'velocidades': []})
    for item in downloads:
        if item['usuario']:
            user = users[item['usuario']]
            user['musicas'] += 1
            user['bytes'] += item['tamanho']
            user['playlists'].add(item['playlist'])
            user['ultima'] = max(user['ultima'] or 0, item['ts'] or 0) or None
    waits, transfers, reasons = [], [], Counter()
    for item in tries:
        user = users[item['usuario']] if item['usuario'] else None
        if item['comecou']:
            waits.append(item['comecou'] - item['pedido'])
            if user:
                user['esperas'].append(waits[-1])
        if item['desfecho'] == 'baixada':
            if user:
                user['entregues'] += 1
            if item['comecou']:
                seconds = max(0, (item['terminou'] or item['fim']) - item['comecou'])
                transfers.append(seconds)
                if user and item['velocidade']:
                    user['velocidades'].append(item['velocidade'])
                elif user and item['tamanho'] and seconds >= MIN_TRANSFER_SECONDS:
                    user['velocidades'].append(item['tamanho'] / seconds)
        elif item['desfecho'] == 'falhou':
            reasons[item['motivo']] += 1
            if user:
                user['falhas'] += 1
    known = len(downloads)
    total = painel_estado.balance(exits)
    ranking = [{'usuario': name, 'musicas': user['musicas'], 'parte': user['musicas'] / known if known else 0,
                'bytes': user['bytes'], 'playlists': len(user['playlists']), 'ultima': user['ultima'],
                'entregues': user['entregues'], 'tentativas': user['entregues'] + user['falhas'],
                'espera': _times(user['esperas'])['mediana'], 'velocidade': _times(user['velocidades'])['mediana']}
               for name, user in users.items() if user['musicas'] or user['falhas'] or user['entregues']]
    ranking.sort(key=lambda user: (-user['musicas'], -user['entregues'], user['tentativas'], user['usuario'].casefold()))
    suppliers = [user for user in ranking if user['musicas']]

    stamps = [item['ts'] for item in downloads if item['ts']]
    hours = Counter(datetime.datetime.fromtimestamp(ts).hour for ts in stamps)
    rounds = Counter(min(item['voltas'], 4) for item in downloads)
    delivered = sum(item['desfecho'] == 'baixada' for item in tries)
    return {
        'dias': dias, 'agora': now, 'log_desde': log_start,
        'agora_na_lista': {'playlists': len(roots), 'faixas': total['total'], 'baixadas': total['baixadas'],
                           'ja_tenho': total['ja_tenho'], 'faltam': total['faltam'], 'grupos': total['grupos'], 'voce_tem': total['baixadas'] + total['ja_tenho']},
        'periodo': {'baixadas': len(downloads), 'bytes': sum(item['tamanho'] for item in downloads),
                    'sem_usuario': sum(not item['usuario'] for item in downloads),
                    'usuarios': len(suppliers), 'cinco_maiores': sum(user['parte'] for user in suppliers[:5])},
        'tempos': {'ate_baixar': _times([item['demora'] for item in downloads]), 'espera': _times(waits),
                   'transferencia': _times(transfers), 'busca': _times(searches)},
        'pedidos': {'entregues': delivered, 'falhas': sum(reasons.values())},
        'buscas': {'feitas': len(searches), 'achou': outcomes['achada'], 'nao_achou': outcomes['nao_achada']},
        'quedas': _drops(base, since),
        'por_data': _series(stamps, since or None, now),
        'por_hora': [hours[hour] for hour in range(24)],
        'por_volta': [rounds[index] for index in range(5)],
        'formatos': [{'formato': name, 'valor': count} for name, count in
                     Counter(item['formato'] or 'sem registro' for item in downloads).most_common()],
        'falhas': [{'motivo': name, 'valor': count} for name, count in reasons.most_common()],
        'usuarios': ranking, 'playlists': lists,
    }
