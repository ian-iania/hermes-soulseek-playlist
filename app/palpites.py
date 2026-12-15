"""Palpite dos catálogos para vídeos do YouTube que ficaram em "Revisar".

Um vídeo sem artista no título ("Moodymann presents nuttn but magic") ou sem
duração não é buscado: falta o artista para a busca ou a duração para conferir
o arquivo. Logo depois da importação, o painel consulta os catálogos (Deezer e,
com o token, Discogs; com artista conhecido, também MusicBrainz) e guarda um
palpite em <playlist>/palpites.json. O painel mostra o palpite e o usuário
aceita com um clique (vira uma edição normal, com a duração do catálogo quando
o vídeo não tem) ou ignora. Nada é aplicado sozinho.

Regras do palpite (todas precisam valer):
- sem artista: o artista e quase todo o título do catálogo aparecem no título
  do vídeo, a versão é a mesma e a duração bate com a do vídeo (±20 s);
- sem duração: mesmo artista, título parecido e mesma versão (as regras dos
  nomes alternativos) e o catálogo informa uma duração entre 30 s e 20 min.

Playlists do Spotify não passam por aqui.
"""

import json
import re
import statistics
import time
from pathlib import Path

import nomes_alternativos as na
from runner import atomic_json

FILE = 'palpites.json'
REASONS = ('sem_artista', 'sem_duracao')
MAX_PER_CYCLE = 2                 # o worker consulta poucas faixas por ciclo (MusicBrainz: 1 pedido/s)
RETRY_AFTER_ERROR = 3600          # catálogos fora do ar: tenta de novo em 1 h
MIN_DURATION_MS, MAX_DURATION_MS = 30_000, 20 * 60_000
MIN_TITLE_COVERAGE = 0.75


def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def eligible(track):
    return (track.get('source') == 'youtube' and bool(track.get('version_requires_review'))
            and track.get('review_reason') in REASONS and not track.get('excluded')
            and not track.get('removed_from_source')
            and not track.get('edited_by_user'))


def _tokens(value):
    return set(na.norm(value).split())


def fits_video(entry, track):
    """Palpite para vídeo sem artista: tudo o que o catálogo diz precisa estar no título do vídeo."""
    video = _tokens(track.get('youtube_title') or track.get('title'))
    names = [a.get('name') for a in entry.get('artists') or [] if a.get('name')]
    if not names or not entry.get('title'):
        return False
    artist = _tokens(names[0])
    title = _tokens(na.short_title(entry['title']))
    if not artist or not artist <= video or not title or title <= artist:
        return False
    if len(title & video) / len(title) < MIN_TITLE_COVERAGE:
        return False
    if not na.same_version(entry['title'], track.get('title')):
        return False
    duration = int(track.get('duration_ms') or 0)
    if entry.get('duration_ms') and duration and abs(entry['duration_ms'] - duration) > na.DURATION_WINDOW_MS:
        return False
    return True


def _with_duration(entry):
    return bool(entry.get('duration_ms')) and MIN_DURATION_MS <= entry['duration_ms'] <= MAX_DURATION_MS


_FILLER = re.compile(r'\b(?:presents?|pres|feat(?:uring)?|ft)\b\.?', re.I)
_PRESENTS = re.compile(r'\s+(?:presents?|pres\.)\s+', re.I)


def video_queries(title):
    """Busca livre sem as palavras que atrapalham ("presents", "feat") e, quando o título é
    "Artista presents Título", a busca por artista e título separados."""
    title = str(title or '')
    free = na.search_text(_FILLER.sub(' ', re.sub(r'\.{2,}', ' ', title)))
    split = None
    parts = _PRESENTS.split(title, maxsplit=1)
    if len(parts) == 2:
        artist = na.search_text(parts[0])
        song = na.search_text(re.split(r'\s+(?:feat(?:uring)?|ft)\b', parts[1], flags=re.I)[0])
        if artist and song:
            split = (artist, song)
    return (free if len(free.split()) >= 2 else None), split


def _sources(track, config, opener, sleep):
    """(consultas, regra) para o motivo da revisão."""
    token = config.get('discogs_token')
    if track.get('review_reason') == 'sem_artista':
        free, split = video_queries(track.get('title') or track.get('youtube_title'))
        calls = []
        if free:
            calls.append(lambda: na.deezer_text(free, opener))
            if token:
                calls.append(lambda: na.discogs(None, None, token, opener, text=free))
        if split:
            calls.append(lambda: na.deezer(split[0], split[1], opener))
            if token:
                calls.append(lambda: na.discogs(split[0], split[1], token, opener))
        return calls, lambda entry: fits_video(entry, track)
    names = na._artist_names(track)
    if not names or not track.get('title'):
        return [], None
    artist, title = names[0], na.short_title(track['title'])
    calls = [lambda: na.deezer(artist, title, opener), lambda: na.musicbrainz(artist, title, opener, sleep=sleep)]
    if token:
        calls.append(lambda: na.discogs(artist, title, token, opener))
    return calls, lambda entry: na.plausible(entry, track) and _with_duration(entry)


def guess(track, config=None, opener=None, sleep=time.sleep):
    """(palpite ou None, algum catálogo respondeu?)."""
    config = config if config is not None else na.load_config()
    calls, accept = _sources(track, config, opener, sleep)
    answered, groups = False, {}
    for call in calls:
        try:
            entries = call()
        except Exception:
            continue      # catálogo fora do ar ou limite de pedidos: segue com os outros
        answered = True
        for entry in entries:
            if not accept(entry):
                continue
            key = (na.norm(entry['artists'][0]['name']), na.norm(entry['title']))
            groups.setdefault(key, []).append(entry)
    if not groups:
        return None, answered
    # Mais catálogos concordando primeiro; empate: o que informa duração.
    best = max(groups.values(), key=lambda g: (len({e['fonte'] for e in g}), any(_with_duration(e) for e in g)))
    first = best[0]
    durations = [e['duration_ms'] for e in best if _with_duration(e)]
    guess_value = {'artists': [a['name'] for a in first['artists']], 'artists_display': first['artists_display'],
                   'title': first['title'], 'fontes': sorted({e['fonte'] for e in best}),
                   'duration_ms': int(statistics.median(durations)) if durations else None}
    if track.get('review_reason') == 'sem_duracao' and not guess_value['duration_ms']:
        return None, answered
    return guess_value, answered


def _current(entry, track, now):
    """O que já está guardado ainda vale (mesmo título; erro recente)?"""
    if not entry or entry.get('titulo') != track.get('title'):
        return False
    if entry.get('erro_em') is not None:
        return now - float(entry['erro_em']) < RETRY_AFTER_ERROR
    return True


def update(root, now=None, limit=MAX_PER_CYCLE, config=None, opener=None, sleep=time.sleep):
    """Consulta os catálogos para até `limit` faixas ainda sem palpite. Devolve quantas consultou."""
    root = Path(root)
    now = time.time() if now is None else now
    catalog = _read(root / 'playlist.json', {}) or {}
    tracks = [t for t in catalog.get('tracks') or [] if eligible(t)]
    if not tracks:
        return 0
    data = _read(root / FILE, {}) or {}
    stored = data.setdefault('faixas', {})
    done = 0
    for track in tracks:
        key = str(track['position'])
        if _current(stored.get(key), track, now):
            continue
        if done >= limit:
            break
        value, answered = guess(track, config=config, opener=opener, sleep=sleep)
        stored[key] = ({'titulo': track.get('title'), 'consultado_em': now, 'palpite': value} if answered
                       else {'titulo': track.get('title'), 'erro_em': now})
        done += 1
    if done:
        atomic_json(root / FILE, data)
    return done


def load(root):
    return (_read(Path(root) / FILE, {}) or {}).get('faixas') or {}


def for_track(stored, track):
    """Palpite a mostrar no painel para esta faixa (ou None)."""
    entry = stored.get(str(track.get('position')))
    if not eligible(track) or not entry or entry.get('titulo') != track.get('title'):
        return None
    return entry.get('palpite')
