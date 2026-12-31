"""Cadastro manual: playlist criada a partir de faixas digitadas, sem link.

Uma faixa por linha, "Artista - Título", com a duração no fim se a pessoa souber:

    Jimi Jules, Modern Tales - Whisper To Me (Original Mix) 6:15

A duração é o que confere se um arquivo é mesmo aquela faixa. Sem ela, a faixa
entra em "Revisar" (como um vídeo do YouTube sem duração) e não é buscada até a
duração ser informada em "Editar". Downloads começam sempre desligados.
"""

import datetime
import hashlib
import re
import time
import uuid
from pathlib import Path

import atualizar_lista
import edicoes
import playlist_import
from runner import single_instance

SOURCE = 'manual'
MAX_TRACKS = 100
_SEPARATOR = re.compile(r'\s+[-–—]\s+')
_DURATION = re.compile(r'[\s|]+\(?((?:\d{1,2}:)?\d{1,3}:\d{2})\)?$')


class ManualImportError(playlist_import.ImportacaoError):
    """Erro do cadastro manual que pode ser mostrado ao usuário como está."""


def _split(text):
    parts = _SEPARATOR.split(text, maxsplit=1)
    return parts if len(parts) == 2 and all(part.strip() for part in parts) else None


def parse_line(line):
    """(artistas, título, duração em ms ou None) de uma linha digitada."""
    line = line.strip()
    found = _DURATION.search(line)
    parts = _split(line[:found.start()]) if found else None
    duration = edicoes.clean_duration(found.group(1)) if parts else None
    parts = parts or _split(line)   # "John Cage - 4:33": o fim é o título, não a duração
    if not parts:
        raise ValueError('use "Artista - Título", com espaço antes e depois do traço.')
    names, title = edicoes.clean_input(parts[0], parts[1])
    return names, title, duration


def identity(names, title):
    text = ' '.join((','.join(names) + ' - ' + title).casefold().split())
    return 'manual-' + hashlib.sha256(text.encode('utf-8')).hexdigest()[:20]


def build_track(position, names, title, duration):
    seconds = (duration or 0) // 1000
    return {
        'position': position, 'source': SOURCE, 'source_id': identity(names, title),
        'title': title, 'artists_display': ', '.join(names), 'artists': [{'name': name} for name in names],
        'album': None, 'duration_ms': duration or 0,
        'duration_display': f'{seconds // 60}:{seconds % 60:02d}' if duration else '',
        'search_query': names[0] + ' ' + title, 'title_reading': 'digitado',
        'review_reason': None if duration else 'sem_duracao', 'version_requires_review': not duration,
        'search_status': 'pending', 'download_status': 'not_started',
        'selected_candidate': None, 'local_audio_path': None,
    }


def parse_tracks(text):
    """Faixas do texto, sem repetidas. Linha errada: erro com o número dela, e nada é criado."""
    if not isinstance(text, str):
        raise ManualImportError('Digite as faixas, uma por linha.')
    tracks, seen, errors = [], set(), []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            names, title, duration = parse_line(line)
        except ValueError as exc:
            errors.append(f'Linha {number}: {exc}')
            continue
        track = build_track(len(tracks) + 1, names, title, duration)
        if track['source_id'] not in seen:
            seen.add(track['source_id'])
            tracks.append(track)
    if errors:
        more = f' (e mais {len(errors) - 3} linha(s) com erro)' if len(errors) > 3 else ''
        raise ManualImportError(' '.join(errors[:3]) + more)
    if not tracks:
        raise ManualImportError('Digite pelo menos uma faixa.')
    if len(tracks) > MAX_TRACKS:
        raise ManualImportError(f'São no máximo {MAX_TRACKS} faixas de cada vez.')
    return tracks


def create_project(base, name, text, destination, now=None, app_source=None, template=None):
    """Cria <base>/<nome>/ com as faixas digitadas e devolve o mesmo resumo das importações."""
    name = ' '.join(name.split()) if isinstance(name, str) else ''
    if not name:
        raise ManualImportError('Dê um nome para a playlist.')
    if len(name) > 80:
        raise ManualImportError('Nome longo demais: use até 80 caracteres.')
    playlist_import.check_destination(destination)
    tracks = parse_tracks(text)
    catalog = {
        'schema_version': 1, 'source': SOURCE, 'playlist_id': 'manual-' + uuid.uuid4().hex,
        'playlist_name': name, 'owner_display': '', 'source_url': None,
        'extracted_at': now or datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
        'expected_count_from_public_playlist': None, 'extracted_count': len(tracks),
        'unique_track_id_count': len(tracks), 'truncated_by_embed_limit': False,
        'audio_files_downloaded': 0, 'tracks': tracks,
    }
    return playlist_import.write_project(base, catalog, {'faixas_digitadas.json': {'texto': text}}, destination,
                                         app_source=app_source, template=template)


def add_tracks(root, text, now=None):
    """Acrescenta faixas digitadas no fim de uma playlist manual. As que já estão na lista são ignoradas."""
    root = Path(root)
    now = time.time() if now is None else now
    tracks = parse_tracks(text)
    try:
        lock = single_instance(root)
        lock.__enter__()
    except RuntimeError:
        raise ManualImportError('A playlist está numa rodada de downloads agora. Clique em Pausar, espere '
                                'alguns segundos e tente de novo.') from None
    try:
        current = atualizar_lista._read(root / 'playlist.json', None)
        if not isinstance(current, dict) or atualizar_lista.source_of(current) != SOURCE:
            raise ManualImportError('Só dá para digitar faixas em playlists criadas por cadastro manual.')
        known = {t.get('source_id') for t in current['tracks']}
        excluded = {t.get('source_id') for t in current['tracks'] if t.get('excluded')}
        for track in tracks:   # excluída e digitada de novo: entra como faixa nova
            original, n = track['source_id'], 1
            while track['source_id'] in excluded:
                n += 1
                track['source_id'] = f'{original}-{n}'
        repeated = sum(t['source_id'] in known for t in tracks)
        # Sem total na fonte, a comparação só acrescenta: nada é dado como "saiu da playlist".
        result = atualizar_lista.apply(root, current, {'tracks': tracks}, None, now)
        return {'novas': result['novas'], 'repetidas': repeated,
                'revisao': sum(t['version_requires_review'] for t in tracks if t['source_id'] not in known)}
    finally:
        lock.__exit__(None, None, None)
