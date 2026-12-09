"""Traduz o estado técnico das playlists no que o painel mostra ao usuário."""

import json
from collections import Counter
from pathlib import Path

import retry_policy

# status técnico -> (grupo, rótulo)
_GROUPS = {
    'completed_verified': ('pronta', 'Pronta'),
    'downloading': ('baixando', 'Baixando'),
    'queued': ('na_fila', 'Na fila do outro usuário'),
    'enqueue_intent': ('na_fila', 'Entrando na fila'),
    'enqueue_unknown': ('na_fila', 'Confirmando fila'),
    'ready_pending': ('na_fila', 'Achada, esperando vaga'),
    'queued_pending': ('fila_parada', 'Fila parada (outro usuário sem resposta)'),
    'pending': ('procurando', 'Ainda não buscada'),
    'dry_run': ('procurando', 'Ainda não buscada'),
    'needs_review': ('revisao', 'Revisar versão'),
    'exists_in_other_library': ('pulada', 'Já está na biblioteca'),
    'skipped_by_user': ('pulada', 'Pulada'),
    'not_selected': ('pulada', 'Fora do lote'),
}
_RETRY_LABEL = {'notfound': 'Não encontrada', 'transfer_failed': 'Download falhou',
                'validation_failed': 'Arquivo reprovado', 'search_error': 'Erro na busca'}
ACTIVE_GROUPS = {'procurando', 'na_fila', 'fila_parada', 'baixando'}
# Segmentos da barra de progresso (partes do todo), na ordem de leitura.
SEGMENTS = (('pronta', 'Prontas'), ('andamento', 'Em andamento'), ('aguardando_rebusca', 'Aguardando nova busca'),
            ('revisao', 'Revisar'), ('nao_encontrada', 'Não encontradas'), ('pulada', 'Puladas'))


def classify(record):
    """Grupo e rótulo de uma faixa a partir do seu registro no progresso.json."""
    status = (record or {}).get('status', 'pending')
    if status in retry_policy.RETRYABLE:
        label = _RETRY_LABEL[status]
        if record.get('retry_exhausted'):
            return 'nao_encontrada', label + ' (desistiu após 7 dias)'
        return 'aguardando_rebusca', label
    return _GROUPS.get(status, ('erro', 'Erro: ' + status))


def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def is_playlist(path):
    path = Path(path)
    return (path / 'playlist.json').is_file() and (path / 'criterios_busca.json').is_file()


def playlist_state(root, now, worker=None):
    """Resumo e faixas de uma playlist, prontos para o painel."""
    root = Path(root)
    catalog = _read(root / 'playlist.json', {})
    criteria = _read(root / 'criterios_busca.json', {})
    progress = (_read(root / 'progresso.json', {}) or {}).get('tracks') or {}
    tracks, groups, requeued = [], Counter(), 0
    next_retry = None
    for track in catalog.get('tracks', []):
        record = progress.get(str(track['position'])) or {}
        group, label = classify(record)
        retries = int(record.get('retry_count') or 0)
        if retries and group in ACTIVE_GROUPS:
            requeued += 1
        retry_at = record.get('next_retry_at') if group == 'aguardando_rebusca' else None
        if retry_at and (next_retry is None or retry_at < next_retry):
            next_retry = retry_at
        groups[group] += 1
        candidate = record.get('candidate') or {}
        tracks.append({
            'posicao': track['position'], 'titulo': track.get('title'), 'artistas': track.get('artists_display'),
            'duracao': track.get('duration_display'), 'grupo': group, 'rotulo': label,
            'status': record.get('status', 'pending'), 'tentativas_rebusca': retries,
            'proxima_busca': retry_at, 'formato': candidate.get('format'),
            'bytes': record.get('bytes_transferred') or 0, 'tamanho': candidate.get('size'),
            'arquivo': Path(record['final_path']).name if record.get('final_path') else None,
            'pode_rebuscar': group in ('aguardando_rebusca', 'nao_encontrada') or
                             (group in ('na_fila', 'fila_parada') and not record.get('bytes_transferred')
                              and bool(record.get('transfer_id'))),
        })
    authorized = (criteria.get('automatic_download_enabled') is True and
                  criteria.get('user_authorized_downloads') is True)
    paused = (root / 'PARAR').exists()
    total = len(tracks)
    segments = {
        'pronta': groups['pronta'],
        'andamento': sum(groups[g] for g in ACTIVE_GROUPS),
        'aguardando_rebusca': groups['aguardando_rebusca'],
        'revisao': groups['revisao'],
        'nao_encontrada': groups['nao_encontrada'] + groups['erro'],
        'pulada': groups['pulada'],
    }
    return {
        'pasta': root.name, 'nome': catalog.get('playlist_name') or root.name,
        'destino': criteria.get('output_dir') or str(root / 'Prontas para Rekordbox'),
        'cortada': bool(catalog.get('truncated_by_embed_limit')),
        'total_publico': catalog.get('expected_count_from_public_playlist'),
        'situacao': ('baixando_agora' if worker == root.name else
                     'pausada' if paused else 'ativa' if authorized else 'nao_iniciada'),
        'indicadores': {
            'total': total, 'prontas': groups['pronta'], 'baixando': groups['baixando'],
            'na_fila': groups['na_fila'] + groups['fila_parada'], 'fila_parada': groups['fila_parada'],
            'procurando': groups['procurando'], 'voltaram_fila': requeued,
            'aguardando_rebusca': groups['aguardando_rebusca'], 'nao_encontradas': segments['nao_encontrada'],
            'revisao': groups['revisao'], 'puladas': groups['pulada'],
        },
        'segmentos': [{'id': key, 'rotulo': label, 'valor': segments[key]} for key, label in SEGMENTS],
        'proxima_rebusca': next_retry,
        'faixas': tracks,
    }


def has_work(root):
    """Há algo para o runner fazer agora (buscar, enfileirar ou acompanhar)?"""
    progress_path = Path(root) / 'progresso.json'
    if not progress_path.exists():
        return True
    records = (_read(progress_path, {}) or {}).get('tracks') or {}
    return any(classify(record)[0] in ACTIVE_GROUPS for record in records.values())
