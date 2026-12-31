"""Duração da versão completa (Extended/Original Mix) de uma faixa, sem depender do Soulseek.

A playlist do Spotify muitas vezes traz a edição curta (radio edit) de uma faixa de
pista. O app procura exatamente essa duração, e por isso baixa a curta. Este módulo
pergunta aos catálogos quais edições da MESMA gravação existem e devolve a completa:

1. Deezer e Apple Music (sem chave): mesma música, mesmo artista, mesmo remixador.
2. YouTube, só se os catálogos não tiverem uma edição mais longa.

Não vale pegar simplesmente a maior duração: aparecem sets, gravações ao vivo, trechos
de DJ mix ("Mixed") e remixes de outra pessoa. Essas saem antes da comparação.
O Soulseek não decide nada aqui; ele só fornece o arquivo depois.

Só leitura: nada é gravado nem baixado. Uso avulso:
    python3 duracao_real.py "Artista 1, Artista 2" "Título - Fulano Remix" 4:46
    python3 duracao_real.py --playlist "/caminho/da/playlist" [--abaixo-de 5:00]
"""

import json
import re
import sys
import time
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import nomes_alternativos as na

SAME_LENGTH_S = 6          # duas fontes com até 6 s de diferença falam da mesma edição
MIN_GAIN_S = 45            # menos que isso não é "versão completa", é outro corte da mesma
MAX_LENGTH_S = 15 * 60     # acima disso é set, não faixa
APPLE_INTERVAL_S = 3.1     # a busca da Apple aceita cerca de 20 pedidos por minuto
_last_apple = [0.0]

_VERSION = re.compile(r'\b(?:remix|rmx|mix|edit|version|dub|rework|vip|extended|original|radio|club|instrumental|'
                      r'acapella|bootleg|reprise|remaster(?:ed)?|live|mixed|cut|short|rerub|remode)\b', re.I)
# Não são a faixa inteira tocada uma vez: trecho de set, ao vivo, compilação mixada.
_NOT_A_TRACK = re.compile(r'\b(?:mixed|live|continuous|dj mix|dj set|liveset|full set|podcast|episode|radio ?show|'
                          r'resident|cut|preview|teaser|snippet|loop|slowed|reverb|sped up|nightcore|cover|'
                          r'karaoke|tutorial|remake|mashup)\b', re.I)
_GENERIC = {'remix', 'rmx', 'mix', 'edit', 'version', 'original', 'extended', 'club', 'radio', 'full', 'length',
            'album', 'single', 'short', 'remaster', 'remastered', 'digital', 'the', 'and', 'inch', '12', '7'}
_COMPLETE = re.compile(r'\b(?:extended|original mix|full length|12 ?(?:inch|"))', re.I)
_FEAT = re.compile(r'[\[(]\s*(?:feat|ft|with)\.?\s[^\])]*[\])]|\s(?:feat|ft)\.\s[^(\[]*', re.I)


def clock_text(seconds):
    return '%d:%02d' % divmod(round(seconds), 60)


def split_title(title):
    """Título -> (música, palavras que identificam a versão).

    "Rosea - D-Nox Extended Remix" e "Rosea (D-Nox Remix)" dão o mesmo resultado; "Dub" e
    "Instrumental" contam como outra versão."""
    value = _FEAT.sub(' ', str(title or ''))
    versions = []

    def keep(match):
        if _VERSION.search(match.group(0)):
            versions.append(match.group(0))
            return ' '
        return match.group(0)
    value = re.sub(r'\([^()]*\)|\[[^\[\]]*\]', keep, value)
    head, dash, tail = value.partition(' - ')
    if dash and _VERSION.search(tail):
        versions.append(tail)
        value = head
    words = {w for w in na.norm(' '.join(versions)).split()
             if w not in _GENERIC and not re.fullmatch(r'(?:19|20)\d\d', w)}
    return na.norm(value), frozenset(words)


def _alike(a, b):
    """Mesma palavra, tolerando erro de digitação do catálogo ("Trilucid" x "Triucid")."""
    return a == b or (min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.85)


def same_words(a, b):
    return all(any(_alike(x, y) for y in b) for x in a) and all(any(_alike(x, y) for y in a) for x in b)


def _names(track):
    return [n for n in (na.norm(x) for x in na._artist_names(track)) if n]


def _credits(artist, names):
    got = f' {na.norm(artist)} '
    return any(f' {n} ' in got or got.strip() and got in f' {n} ' for n in names)


def matches(edition, track):
    """A edição do catálogo é a mesma gravação (música, artista e remixador)?"""
    title = edition['titulo']
    if _NOT_A_TRACK.search(title) or not _credits(edition['artista'], _names(track)):
        return False
    song, version = split_title(track.get('title'))
    other_song, other_version = split_title(title)
    return bool(song) and song == other_song and same_words(version, other_version)


def matches_video(edition, track):
    """Vídeo: o título é texto livre, então confere se música, artista e remixador estão nele."""
    title = edition['titulo']
    if _NOT_A_TRACK.search(title) or ' / ' in title:      # " / " = duas músicas no mesmo vídeo
        return False
    song, version = split_title(track.get('title'))
    text = f' {na.norm(title)} '
    if not song or f' {song} ' not in text or not _credits(title + ' ' + edition['artista'], _names(track)):
        return False
    if version:
        return all(any(_alike(w, t) for t in text.split()) for w in version)
    groups = [g for g in re.findall(r'\([^()]*\)|\[[^\[\]]*\]', title) if _VERSION.search(g)]
    rest = re.sub(r'\([^()]*\)|\[[^\[\]]*\]', ' ', title)
    return (not re.search(r'\b(?:remix|rmx|rework|dub|edit|bootleg|instrumental|acapella)\b', rest, re.I)
            and not any(set(na.norm(g).split()) - _GENERIC for g in groups))


# --- fontes -----------------------------------------------------------------

def _query(track):
    song, _ = split_title(track.get('title'))
    names = na._artist_names(track)
    return na.search_text((names[0] + ' ' if names else '') + song)


def _edition(source, artist, title, seconds, link=None):
    return {'fonte': source, 'artista': artist or '', 'titulo': title or '', 'segundos': seconds, 'link': link}


def deezer(track, opener=None):
    data = na._get('https://api.deezer.com/search?' + urlencode({'q': _query(track), 'limit': 50}), opener)
    if data.get('error'):
        raise RuntimeError('Deezer recusou o pedido')
    return [_edition('Deezer', (x.get('artist') or {}).get('name'), x.get('title'), int(x.get('duration') or 0),
                     x.get('link')) for x in data.get('data') or []]


def apple(track, opener=None, sleep=time.sleep, clock=time.monotonic):
    wait = APPLE_INTERVAL_S - (clock() - _last_apple[0])
    if _last_apple[0] and wait > 0:
        sleep(wait)
    _last_apple[0] = clock()
    data = na._get('https://itunes.apple.com/search?' + urlencode(
        {'term': _query(track), 'entity': 'song', 'limit': 50}), opener)
    return [_edition('Apple', x.get('artistName'), x.get('trackName'), (x.get('trackTimeMillis') or 0) / 1000,
                     x.get('trackViewUrl')) for x in data.get('results') or []]


def _videos(node):
    if isinstance(node, dict):
        if 'videoRenderer' in node:
            yield node['videoRenderer']
        for value in node.values():
            yield from _videos(value)
    elif isinstance(node, list):
        for value in node:
            yield from _videos(value)


def youtube(track, opener=None):
    """Página pública de resultados, como o app já faz com playlists do YouTube."""
    query = na.search_text(' '.join(na._artist_names(track)[:2]) + ' ' + str(track.get('title') or ''))
    request = Request('https://www.youtube.com/results?' + urlencode({'search_query': query}),
                      headers={'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'en'})
    with (opener or urlopen)(request, timeout=20) as response:
        page = response.read().decode('utf-8', 'replace')
    found = re.search(r'var ytInitialData = (\{.*?\});</script>', page, re.S)
    if not found:
        raise RuntimeError('YouTube não devolveu resultados legíveis')
    result = []
    for video in _videos(json.loads(found.group(1))):
        length = na._duration_text((video.get('lengthText') or {}).get('simpleText'))
        title = ''.join(r.get('text', '') for r in (video.get('title') or {}).get('runs') or [])
        owner = ''.join(r.get('text', '') for r in (video.get('ownerText') or {}).get('runs') or [])
        if length:
            result.append(_edition('YouTube', owner, title, length / 1000,
                                   'https://www.youtube.com/watch?v=' + str(video.get('videoId'))))
    return result


# --- decisão ----------------------------------------------------------------

def _witnesses(group):
    """Quem afirma a duração: cada catálogo conta uma vez; no YouTube, cada canal."""
    return {(e['fonte'], na.norm(e['artista']) if e['fonte'] == 'YouTube' else '') for e in group}


def _confidence(group):
    """alta: um catálogo chama de Extended/Original, ou os dois catálogos concordam ("Club Mix": no máximo media).
    media: um catálogo só, sem dizer que é a completa, ou 2 canais do YouTube / canal oficial.
    baixa: um vídeo só, de canal comum."""
    catalogs = {e['fonte'] for e in group} - {'YouTube'}
    only_club = all(re.search(r'\bclub\b', e['titulo'], re.I) for e in group)   # pode ser outra mixagem
    if catalogs and not only_club and (len(catalogs) > 1 or any(_COMPLETE.search(e['titulo']) for e in group)):
        return 'alta'
    if catalogs or len(_witnesses(group)) > 1 or any(e['artista'].endswith(' - Topic') for e in group):
        return 'media'
    return 'baixa'


def choose(editions, base_seconds):
    """A edição completa entre as que já são da mesma gravação, ou None."""
    longer = sorted((e for e in editions if base_seconds + MIN_GAIN_S <= e['segundos'] <= MAX_LENGTH_S),
                    key=lambda e: e['segundos'])
    groups = []
    for edition in longer:
        if groups and edition['segundos'] - groups[-1][0]['segundos'] <= SAME_LENGTH_S:
            groups[-1].append(edition)
        else:
            groups.append([edition])
    if not groups:
        return None
    # Confiança primeiro, depois a mais longa: um vídeo solto de 9:00 não vence a Extended do catálogo.
    order = {'alta': 2, 'media': 1, 'baixa': 0}
    # No YouTube a duração do vídeo varia alguns segundos: mais canais concordando vale mais.
    best = max(groups, key=lambda g: (order[_confidence(g)],
                                      len(_witnesses(g)) if {e['fonte'] for e in g} == {'YouTube'} else 0,
                                      g[0]['segundos']))
    reference = next((e for source in ('Deezer', 'Apple') for e in best if e['fonte'] == source), None)
    lengths = [e['segundos'] for e in best]
    seconds = reference['segundos'] if reference else sorted(lengths)[len(lengths) // 2]
    return {'segundos': round(seconds), 'confianca': _confidence(best),
            'fontes': sorted({e['fonte'] for e in best}), 'testemunhas': len(_witnesses(best)),
            'titulo': (reference or best[0])['titulo'], 'link': (reference or best[0])['link'],
            'titulos': sorted({e['titulo'] for e in best}),
            'titulos_catalogo': sorted({e['titulo'] for e in best if e['fonte'] != 'YouTube'})}


def find(track, sources=None):
    """{'status': 'completa'|'sem_versao_longa'|'sem_resposta', ...} para a faixa.

    "sem_resposta" (rede fora do ar) é diferente de "sem versão longa": deve ser tentada de novo."""
    base = int(track.get('duration_ms') or 0) / 1000
    if not base:
        return {'status': 'sem_resposta', 'erros': ['faixa sem duração de partida']}
    sources = sources or {'catalogos': [deezer, apple], 'videos': [youtube]}
    errors, answered = [], 0
    for kind, accept in (('catalogos', matches), ('videos', matches_video)):
        editions = []
        for source in sources.get(kind) or []:
            try:
                found = source(track)
            except Exception as exc:      # uma fonte fora do ar não impede as outras
                errors.append(f'{getattr(source, "__name__", kind)}: {type(exc).__name__}')
                continue
            answered += 1
            editions += [e for e in found if e['segundos'] and accept(e, track)]
        best = choose(editions, base)
        if best:
            return dict(best, status='completa', duracao_atual=round(base), erros=errors)
    return {'status': 'sem_resposta' if errors else 'sem_versao_longa', 'duracao_atual': round(base), 'erros': errors}


def main(arguments):
    if arguments[:1] == ['--playlist'] and len(arguments) in (2, 4):
        limit = na._duration_text(arguments[3]) if len(arguments) == 4 else 5 * 60_000
        catalog = json.loads((Path(arguments[1]) / 'playlist.json').read_text(encoding='utf-8'))
        tracks = [t for t in catalog['tracks'] if 0 < int(t.get('duration_ms') or 0) < limit]
    elif len(arguments) == 3 and na._duration_text(arguments[2]):
        tracks = [{'artists_display': arguments[0], 'title': arguments[1], 'duration_ms': na._duration_text(arguments[2])}]
    else:
        print(__doc__)
        return 2
    for track in tracks:
        result = find(track)
        now = clock_text(track['duration_ms'] / 1000)
        label = f"{track.get('artists_display')} - {track.get('title')}"
        if result['status'] == 'completa':
            print(f"{now} -> {clock_text(result['segundos'])} | {result['confianca']} | {'+'.join(result['fontes'])}"
                  f" | {label} | {result['titulo']}", flush=True)
        else:
            print(f"{now} -> ?    | {result['status']} {' '.join(result['erros'])} | {label}", flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
