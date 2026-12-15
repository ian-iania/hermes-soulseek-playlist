"""Buscas de reserva e nomes alternativos para faixas que o Soulseek não achou.

Duas camadas, nesta ordem, só quando a busca principal não trouxe nenhum
arquivo aceitável:

1. Buscas de reserva (regras fixas, sem rede): a mesma faixa buscada sem a
   pontuação que quebra a busca ("Hello?Repeat", "L'il"), com o título curto
   (sem parênteses) e com o segundo artista.
2. Nomes alternativos vindos de catálogos (Deezer e MusicBrainz, sem chave;
   Discogs, com o token do usuário): só entram nomes do mesmo artista, com
   título parecido e duração compatível com a da faixa. Cada nome ainda
   precisa ser achado no Soulseek e aceito pelo matching para ser usado; o
   arquivo pronto sai com o nome oficial.

Nada aqui decide sozinho: os catálogos só sugerem, quem aceita é o matching.
"""

import json
import os
import re
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

CONFIG_PATH = Path.home() / 'Library' / 'Application Support' / 'soulseek-playlist' / 'catalogos.json'
USER_AGENT = 'SoulseekPlaylist/1.1 (+https://github.com/ian-iania/hermes-soulseek-playlist)'
DURATION_WINDOW_MS = 20000      # catálogo × faixa: a duração do vídeo é aproximada
MIN_TITLE_SIMILARITY = 0.75
MAX_ALTERNATIVES = 4
_last_musicbrainz = [0.0]       # MusicBrainz pede no máximo 1 pedido por segundo


# --- texto ------------------------------------------------------------------

def norm(value):
    value = ''.join(c for c in unicodedata.normalize('NFKD', str(value or '').casefold())
                    if not unicodedata.combining(c))
    return re.sub(r'[\W_]+', ' ', value).strip()


def short_title(title):
    """Título sem nada entre parênteses/colchetes (inclusive aninhados) e sem " - versão"."""
    value = str(title or '')
    previous = None
    while previous != value:
        previous = value
        value = re.sub(r'\s*[(\[][^()\[\]]*[)\]]', '', value)
    value = re.split(r'\s+-\s+', value)[0]
    return re.sub(r'\s+', ' ', value).strip() or str(title or '').strip()


def search_text(value):
    """Texto para a busca do Soulseek: sem pontuação que gruda nas palavras."""
    value = re.sub(r"[’'`´]", '', str(value or ''))           # L'il -> Lil
    value = re.sub(r'[?!¡¿"“”*:;|/\\+]', ' ', value)          # Hello?Repeat -> Hello Repeat
    value = re.sub(r'[()\[\]]', ' ', value)
    return re.sub(r'\s+', ' ', value).strip()


def _artist_names(track):
    names = [a.get('name', '') for a in (track.get('artists') or []) if a.get('name')]
    if not names:
        names = [a.strip() for a in str(track.get('artists_display') or '').split(',') if a.strip()]
    return names


def fallback_queries(track, used=()):
    """Buscas de reserva para a própria faixa, sem repetir as já feitas: a busca
    principal sem pontuação, artista + título curto e 2º artista + título curto."""
    names = _artist_names(track)
    if not names:
        return []
    short = short_title(track.get('title'))
    candidates = [search_text(q) for q in used if re.search(r"[?!¡¿\"“”*:;|/\\+’'`´]", q)]
    candidates += [search_text(names[0] + ' ' + short)]
    if len(names) > 1:
        candidates.append(search_text(names[1] + ' ' + short))
    key = lambda q: ' '.join(str(q).casefold().split())   # texto exato: "Hello?Repeat" ≠ "Hello Repeat"
    seen = {key(q) for q in used}
    result = []
    for query in candidates:
        if query and len(query.split()) >= 2 and key(query) not in seen:
            seen.add(key(query))
            result.append(query)
    return result


# --- configuração (token do Discogs) ----------------------------------------

def load_config(path=None):
    path = Path(path or CONFIG_PATH)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    token = os.environ.get('SOULSEEK_DISCOGS_TOKEN') or data.get('discogs_token')
    return {'discogs_token': token if isinstance(token, str) and token.strip() else None,
            'discogs_usuario': data.get('discogs_usuario')}


def save_config(token, usuario=None, path=None):
    """Grava o token num arquivo só do usuário (chmod 600). None apaga."""
    path = Path(path or CONFIG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    if token is None:
        path.unlink(missing_ok=True)
        return
    temporary = path.with_name(path.name + '.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
        json.dump({'discogs_token': token, 'discogs_usuario': usuario}, stream)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


# --- catálogos --------------------------------------------------------------

def _get(url, opener=None, headers=None, timeout=15):
    request = Request(url, headers=dict({'User-Agent': USER_AGENT, 'Accept': 'application/json'}, **(headers or {})))
    with (opener or urlopen)(request, timeout=timeout) as response:
        return json.loads(response.read().decode('utf-8'))


def discogs_identity(token, opener=None):
    """Nome do usuário dono do token (confere se o token funciona)."""
    data = _get('https://api.discogs.com/oauth/identity', opener, {'Authorization': 'Discogs token=' + token})
    return data.get('username')


def _entry(artists, title, duration_ms, source):
    artists = [re.sub(r'\s*\(\d+\)$', '', a).strip() for a in artists if a and a.strip()]
    return {'artists': [{'name': a} for a in artists], 'artists_display': ', '.join(artists),
            'title': str(title or '').strip(), 'duration_ms': duration_ms or None, 'fonte': source}


def _duration_text(value):
    match = re.fullmatch(r'\s*(?:(\d+):)?(\d{1,2}):(\d{2})\s*', str(value or ''))
    if not match:
        return None
    return ((int(match.group(1) or 0) * 60 + int(match.group(2))) * 60 + int(match.group(3))) * 1000


def deezer(artist, title, opener=None):
    query = f'artist:"{artist}" track:"{title}"'
    data = _get('https://api.deezer.com/search?' + urlencode({'q': query, 'limit': 10}), opener)
    if not data.get('data'):   # a busca avançada às vezes não acha; tenta a simples
        data = _get('https://api.deezer.com/search?' + urlencode({'q': f'{artist} {title}', 'limit': 10}), opener)
    return [_entry([(item.get('artist') or {}).get('name', '')], item.get('title'),
                   int(item.get('duration') or 0) * 1000, 'Deezer') for item in data.get('data') or []]


def deezer_text(text, opener=None):
    """Busca livre no Deezer (título de vídeo sem artista separado)."""
    data = _get('https://api.deezer.com/search?' + urlencode({'q': text, 'limit': 10}), opener)
    return [_entry([(item.get('artist') or {}).get('name', '')], item.get('title'),
                   int(item.get('duration') or 0) * 1000, 'Deezer') for item in data.get('data') or []]


def musicbrainz(artist, title, opener=None, sleep=time.sleep, clock=time.monotonic):
    wait = 1.1 - (clock() - _last_musicbrainz[0])
    if wait > 0:
        sleep(wait)
    _last_musicbrainz[0] = clock()
    query = f'artist:"{artist}" AND recording:"{title}"'
    data = _get('https://musicbrainz.org/ws/2/recording?' + urlencode({'query': query, 'fmt': 'json', 'limit': 10}), opener)
    result = []
    for item in data.get('recordings') or []:
        if int(item.get('score') or 0) < 80:
            continue
        artists = [credit.get('name') or (credit.get('artist') or {}).get('name', '')
                   for credit in item.get('artist-credit') or [] if isinstance(credit, dict)]
        result.append(_entry(artists, item.get('title'), item.get('length'), 'MusicBrainz'))
    return result


def discogs(artist, title, token, opener=None, releases=3, text=None):
    """Faixas dos lançamentos achados. Com text, busca livre (título de vídeo sem artista)."""
    headers = {'Authorization': 'Discogs token=' + token}
    query = {'q': text} if text else {'artist': artist, 'track': title}
    params = urlencode(dict(query, type='release', per_page=releases))
    found = _get('https://api.discogs.com/database/search?' + params, opener, headers)
    result = []
    for release in (found.get('results') or [])[:releases]:
        data = _get('https://api.discogs.com/releases/' + quote(str(release.get('id'))), opener, headers)
        release_artists = [a.get('anv') or a.get('name', '') for a in data.get('artists') or []]
        for item in data.get('tracklist') or []:
            if item.get('type_', 'track') != 'track':
                continue
            artists = [a.get('anv') or a.get('name', '') for a in item.get('artists') or []] or release_artists
            result.append(_entry(artists, item.get('title'), _duration_text(item.get('duration')), 'Discogs'))
    return result


# --- sugestões --------------------------------------------------------------

def _same_artist(candidate, names):
    wanted = {norm(n) for n in names if norm(n)}
    for name in (a['name'] for a in candidate['artists']):
        got = norm(name)
        if not got:
            continue
        for want in wanted:
            if got == want or f' {want} ' in f' {got} ' or f' {got} ' in f' {want} ':
                return True
            a, b = set(got.split()), set(want.split())
            if len(a & b) / max(len(a | b), 1) >= 0.5:
                return True
    return False


_GENERIC_VERSION = {'remix', 'rmx', 'mix', 'edit', 'version', 'original', 'extended', 'club', 'radio', 'dub',
                    'rework', 'vip', 'the', 'aka', 'feat', 'ft', 'and', 'of', 'a', 'mixed', 'instrumental', 'vocal',
                    'inch', '12', '7', 'single', 'album', 'remaster', 'remastered', 'version', 'versions', 'mixes'}


def version_words(title):
    """Palavras que identificam a versão: o que vem entre parênteses/colchetes ou
    depois de " - ", sem as palavras genéricas (remix, mix, edit, original…)."""
    value = str(title or '')
    parts, outside, depth, current = [], [], 0, []
    for char in value:                       # grupos de fora, respeitando parênteses aninhados
        if char in '([':
            depth += 1
            if depth == 1:
                current = []
                continue
        elif char in ')]' and depth:
            depth -= 1
            if depth == 0:
                parts.append(''.join(current))
                continue
        (current if depth else outside).append(char)
    parts += re.split(r'\s+-\s+', ''.join(outside))[1:]
    words = set()
    for part in parts:
        words |= {w for w in norm(part).split() if w not in _GENERIC_VERSION and not w.isdigit() or w in ('303', '909', '808')}
    return words


def same_version(candidate_title, original_title):
    """A sugestão é a mesma versão? "Isolée Remix" ≈ "Isolée Rmx"; ≠ "Dimbiman Remix".
    Sem versão no original, a sugestão também não pode trazer um remixador."""
    original, candidate = version_words(original_title), version_words(candidate_title)
    if not original:
        return not candidate
    return bool(original & candidate)


def plausible(candidate, track):
    """Mesmo artista, título parecido, mesma versão e duração compatível."""
    names = _artist_names(track)
    if not candidate['title'] or not names or not _same_artist(candidate, names):
        return False
    similarity = SequenceMatcher(None, norm(short_title(candidate['title'])), norm(short_title(track.get('title')))).ratio()
    if similarity < MIN_TITLE_SIMILARITY or not same_version(candidate['title'], track.get('title')):
        return False
    duration = int(track.get('duration_ms') or 0)
    if candidate['duration_ms'] and duration and abs(candidate['duration_ms'] - duration) > DURATION_WINDOW_MS:
        return False
    return True


def suggest(track, config=None, opener=None, sleep=time.sleep):
    """Nomes alternativos plausíveis para a faixa, dos catálogos. Falha de rede = lista vazia."""
    names = _artist_names(track)
    if not names or not track.get('title'):
        return []
    config = config if config is not None else load_config()
    artist, title = names[0], short_title(track['title'])
    sources = [lambda: deezer(artist, title, opener),
               lambda: musicbrainz(artist, title, opener, sleep=sleep)]
    if config.get('discogs_token'):
        sources.append(lambda: discogs(artist, title, config['discogs_token'], opener))
    current = (norm(names[0]), norm(track.get('title')))
    duration = int(track.get('duration_ms') or 0)
    found, seen = [], {current}
    for source in sources:
        try:
            entries = source()
        except Exception:
            continue   # catálogo fora do ar ou limite de pedidos: segue sem ele
        for entry in entries:
            key = (norm(entry['artists'][0]['name']) if entry['artists'] else '', norm(entry['title']))
            if key in seen or not plausible(entry, track):
                continue
            seen.add(key)
            found.append(entry)
    found.sort(key=lambda e: abs((e['duration_ms'] or duration) - duration) if duration else 0)
    return found[:MAX_ALTERNATIVES]


def query_for(alternative):
    """Busca do Soulseek para um nome alternativo: artista + título curto (o matching confere a versão)."""
    names = [a['name'] for a in alternative.get('artists') or []]
    return search_text((names[0] + ' ' if names else '') + short_title(alternative.get('title')))
