"""Traduz o estado técnico das playlists no que o painel mostra ao usuário."""

import json
from collections import Counter
from pathlib import Path

import atualizar_regras
import edicoes
import palpites
import retry_policy
import versao_completa

# status técnico -> (grupo, rótulo)
_GROUPS = {
    'completed_verified': ('pronta', 'Baixada'),
    'downloading': ('baixando', 'Baixando'),
    'queued': ('na_fila', 'Na fila do outro usuário'),
    'enqueue_intent': ('na_fila', 'Entrando na fila'),
    'enqueue_unknown': ('na_fila', 'Confirmando fila'),
    'ready_pending': ('na_fila', 'Achada, esperando vaga'),
    'queued_pending': ('fila_parada', 'Fila parada (outro usuário sem resposta)'),
    'pending': ('procurando', 'Ainda não procurada'),
    'dry_run': ('procurando', 'Ainda não procurada'),
    'needs_review': ('revisao', 'Revisar versão'),
    'exists_in_other_library': ('ja_tenho', 'Já está na biblioteca'),
    'skipped_by_user': ('pulada', 'Pulada'),
    'not_selected': ('pulada', 'Fora do lote'),
}
_RETRY_LABEL = {'notfound': 'Não encontrada', 'transfer_failed': 'Download falhou',
                'validation_failed': 'Arquivo reprovado', 'search_error': 'Erro na busca'}
ACTIVE_GROUPS = {'procurando', 'na_fila', 'fila_parada', 'baixando'}
# Segmentos da barra de progresso (partes do todo), na ordem de leitura.
SEGMENTS = (('pronta', 'Prontas'), ('ja_tenho', 'Já no computador'), ('andamento', 'Em andamento'),
            ('aguardando_rebusca', 'Aguardando nova busca'),
            ('revisao', 'Revisar'), ('nao_encontrada', 'Não encontradas'), ('pulada', 'Puladas'))

# Balanço da playlist: já no computador + baixadas + faltam = total. Cada faixa conta uma vez só, e o
# que falta é dividido pelo que vai acontecer com a faixa. (grupo, rótulo, ((saída, rótulo), ...))
MISSING = (
    ('andamento', 'Em andamento', (
        ('baixando', 'baixando agora'), ('na_fila', 'na fila'), ('fila_parada', 'em fila parada'))),
    ('busca', 'Esperando busca', (
        ('nao_procurada', 'ainda não procuradas'), ('rebuscando', 'voltaram para a busca'),
        ('nao_achada', 'não achadas até agora'), ('falhou', 'com download que falhou'),
        ('erro_busca', 'com erro na busca'))),
    ('paradas', 'Paradas, dependem de você', (
        ('revisar', 'para revisar'), ('nao_achada_fim', 'não achadas em 7 dias'),
        ('falhou_fim', 'falharam por 7 dias'), ('erro', 'com erro'), ('pulada', 'puladas'))),
)

_REVIEW_LABEL = {'sem_artista': 'Revisar: sem artista', 'video_longo': 'Revisar: vídeo longo (set?)',
                 'sem_duracao': 'Revisar: sem duração', 'versao_mixada': 'Revisar versão'}


# Em que parte do balanço cada situação entra. A Analytics usa as mesmas contas do painel.
PART = {'baixada': 'baixadas', 'ja_tenho': 'ja_tenho', **{part: key for key, _, parts in MISSING for part, _ in parts}}


def track_record(track, progress):
    """Registro da faixa no progresso; antes da primeira rodada, o que o runner vai decidir."""
    record = progress.get(str(track['position']))
    if record is None and track.get('version_requires_review'):
        return {'status': 'needs_review'}  # aparece em "Revisar" já na importação
    return record or {}


def classify(record):
    """Grupo e rótulo de uma faixa a partir do seu registro no progresso.json."""
    status = (record or {}).get('status', 'pending')
    if status in retry_policy.RETRYABLE:
        label = _RETRY_LABEL[status]
        if record.get('retry_exhausted'):
            return 'nao_encontrada', label + ' (desistiu após 7 dias)'
        return 'aguardando_rebusca', label
    return _GROUPS.get(status, ('erro', 'Erro: ' + status))


def funnel_exit(record):
    """Situação da faixa no balanço ('baixada', 'ja_tenho' ou o motivo de ainda faltar). Uma faixa, uma saída."""
    record = record or {}
    status, group = record.get('status', 'pending'), classify(record)[0]
    if status in ('transfer_failed', 'validation_failed'):   # foi achada; o que falhou foi o arquivo
        return 'falhou_fim' if record.get('retry_exhausted') else 'falhou'
    if status in retry_policy.RETRYABLE:
        if record.get('retry_exhausted'):
            return 'nao_achada_fim'
        return 'erro_busca' if status == 'search_error' else 'nao_achada'
    if group == 'procurando':   # quem já falhou e voltou não é "ainda não procurada"
        return 'rebuscando' if int(record.get('retry_count') or 0) else 'nao_procurada'
    return {'pronta': 'baixada', 'revisao': 'revisar'}.get(group, group)


def balance(exits):
    """O balanço a partir da contagem de saídas de todas as faixas da lista."""
    groups = []
    for key, label, parts in MISSING:
        items = [{'id': part, 'rotulo': text, 'valor': exits[part]} for part, text in parts if exits[part]]
        if items:
            groups.append({'id': key, 'rotulo': label, 'valor': sum(item['valor'] for item in items), 'saidas': items})
    total, have, done = sum(exits.values()), exits['ja_tenho'], exits['baixada']
    return {'total': total, 'ja_tenho': have, 'baixadas': done, 'faltam': total - have - done, 'grupos': groups}


def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def _alternative_label(track, candidate):
    """'Artista - Título (Deezer)' quando a faixa foi achada pelo nome de um catálogo."""
    if candidate.get('reading') != 'alternativa':
        return None
    alternatives = track.get('alternativas') or []
    index = candidate.get('alternativa')
    if not isinstance(index, int) or not 0 <= index < len(alternatives):
        return None
    alt = alternatives[index]
    return f"{alt.get('artists_display') or ''} - {alt.get('title') or ''} ({alt.get('fonte') or 'catálogo'})"


def _long_version(track, record):
    """Faixa trocada pela versão completa: o que era e onde está o arquivo curto."""
    version = track.get('versao_completa')
    if not version:
        return None
    waiting = record.get('edicao_curta')
    return {'duracao_curta': (version.get('curta') or {}).get('duration_display'), 'fontes': version.get('fontes') or [],
            'link': version.get('link'), 'curta_no_disco': bool(waiting), 'erro_lixeira': (waiting or {}).get('erro'),
            'curta_na_lixeira': bool(record.get('curta_na_lixeira')),
            'pode_voltar': record.get('status') != 'completed_verified'}


def is_playlist(path):
    path = Path(path)
    return (path / 'playlist.json').is_file() and (path / 'criterios_busca.json').is_file()


def playlist_state(root, now, worker=None):
    """Resumo e faixas de uma playlist, prontos para o painel."""
    root = Path(root)
    catalog = _read(root / 'playlist.json', {})
    criteria = _read(root / 'criterios_busca.json', {})
    progress = (_read(root / 'progresso.json', {}) or {}).get('tracks') or {}
    tracks, groups, exits, requeued = [], Counter(), Counter(), 0
    next_retry = None
    pending = edicoes.pending_positions(root)
    guesses = palpites.load(root)
    versions = versao_completa.load(root)
    retry_request = (_read(root / retry_policy.REQUEST_FILE, {}) or {}).get('positions')
    retry_all = retry_request == 'todas'
    retry_positions = set(retry_request) if isinstance(retry_request, list) else set()
    for track in catalog.get('tracks', []):
        if track.get('excluded'):
            continue  # excluída pelo usuário: some do painel e das contagens
        record = track_record(track, progress)
        group, label = classify(record)
        if group == 'revisao' and track.get('review_reason') in _REVIEW_LABEL:
            label = _REVIEW_LABEL[track['review_reason']]
        if track.get('removed_from_source') and group == 'pulada':
            label = 'Saiu da playlist'
        no_computador = record.get('external_library_source') == 'computador' and group == 'ja_tenho'
        if no_computador:
            label = 'Já tenho no computador'
        lower = record.get('local_lower_quality') if group != 'pronta' else None
        retries = int(record.get('retry_count') or 0)
        if retries and group in ACTIVE_GROUPS:
            requeued += 1
            if group == 'procurando':
                label = 'Voltou para a busca'
        retry_at = record.get('next_retry_at') if group == 'aguardando_rebusca' else None
        if retry_at and (next_retry is None or retry_at < next_retry):
            next_retry = retry_at
        groups[group] += 1
        leak = funnel_exit(record)
        exits[leak] += 1
        candidate = record.get('candidate') or {}
        tracks.append({
            'posicao': track['position'], 'titulo': track.get('title'), 'artistas': track.get('artists_display'),
            'duracao': track.get('duration_display'), 'grupo': group, 'rotulo': label, 'saida': leak, 'parte': PART[leak],
            'status': record.get('status', 'pending'), 'tentativas_rebusca': retries,
            'proxima_busca': retry_at, 'formato': candidate.get('format'),
            'bytes': record.get('bytes_transferred') or 0, 'tamanho': candidate.get('size'),
            'fonte': track.get('source') or catalog.get('source') or 'spotify',
            'link': track.get('youtube_url') or track.get('spotify_url'),
            'titulo_video': track.get('youtube_title'), 'canal': track.get('youtube_channel'),
            'leitura': track.get('title_reading'), 'editada': bool(track.get('edited_by_user')),
            'leitura_invertida': candidate.get('reading') == 'alternate',
            'pendente': track['position'] in pending,
            'rebusca_pendente': (retry_all and group in ('aguardando_rebusca', 'nao_encontrada', 'fila_parada'))
                                or track['position'] in retry_positions,
            'pode_editar': edicoes.edit_blocker(track, record) is None, 'pode_excluir': True,
            'sem_perda': (record.get('lossless_copy') or {}).get('format'),
            'nome_alternativo': _alternative_label(track, candidate),
            'trocas_usuario': int(record.get('trocas_de_usuario') or 0),
            'saiu_da_playlist': bool(track.get('removed_from_source')),
            'nova_na_lista': bool(track.get('added_by_list_update_at')),
            'versao_oferta': versao_completa.offer(versions, track),
            'versao_trocada': _long_version(track, record),
            'palpite': palpites.for_track(guesses, track) if group == 'revisao' else None,
            'sem_duracao': not int(track.get('duration_ms') or 0),
            'arquivo': Path(record['final_path']).name if record.get('final_path') else None,
            'arquivo_local': record.get('local_path') if no_computador else None,
            'formato_local': record.get('local_format') if no_computador else None,
            'copias_locais': len(record.get('local_copies') or []) if no_computador else 0,
            'qualidade_menor_local': ({'caminho': lower.get('path'), 'motivo': lower.get('motivo')}
                                      if isinstance(lower, dict) else None),
            'baixar_mesmo_assim': bool(record.get('local_ignored')),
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
        'ja_tenho': groups['ja_tenho'],
    }
    return {
        'pasta': root.name, 'nome': catalog.get('playlist_name') or root.name,
        'fonte': catalog.get('source') or 'spotify',
        'indisponiveis': int(catalog.get('hidden_unavailable_count') or 0),
        'excluidas': sum(bool(t.get('excluded')) for t in catalog.get('tracks', [])),
        'entrega_mp3': (criteria.get('delivery') or {}).get('output_format') == 'mp3_320',
        'regras_novas': atualizar_regras.has_new_rules(criteria),
        'lista_verificada_em': catalog.get('last_list_check_at'),
        'biblioteca_conferida': catalog.get('local_library_check'),
        'ultima_atualizacao_lista': (catalog.get('list_updates') or [None])[-1],
        'rebusca_pendente': retry_request is not None,
        'versoes_conferindo': versao_completa.progress(root, catalog.get('tracks') or []),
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
            'revisao': groups['revisao'], 'puladas': groups['pulada'], 'ja_tenho': groups['ja_tenho'],
            'voce_tem': groups['pronta'] + groups['ja_tenho'],
        },
        'balanco': balance(exits),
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
    if any(classify(record)[0] in ACTIVE_GROUPS for record in records.values()):
        return True
    # Faixa do catálogo ainda sem registro (ex.: progresso criado só por uma exclusão).
    catalog = _read(Path(root) / 'playlist.json', {}) or {}
    return any(str(t.get('position')) not in records and not t.get('excluded')
               and not t.get('version_requires_review') for t in catalog.get('tracks') or [])
