"""Cria um projeto de playlist a partir de um link público do YouTube.

Lê a página pública da playlist (sem login, sem chave de API). Do YouTube só se
lê a lista (título do vídeo, canal, duração, id); nenhum áudio vem de lá.

Para aguentar mudanças de layout, a RegEx só localiza o bloco de dados
``ytInitialData`` (um JSON). Os vídeos são achados por uma varredura que procura
qualquer objeto com id de vídeo + título, sem depender do nome do bloco (o
YouTube já trocou ``playlistVideoRenderer`` por ``lockupViewModel``). A
quantidade lida é conferida com o "N videos" do cabeçalho.

O título de um vídeo é texto livre ("Artista - Título [CAT001]"). A separação
em artista e título segue regras simples e conservadoras; o que não se encaixa
vai para "Revisar", onde o usuário pode editar ou excluir a faixa.
"""

import argparse
import datetime
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

import playlist_import

PAGE_URL = 'https://www.youtube.com/playlist?list={id}&hl=en'
WATCH_URL = 'https://www.youtube.com/watch?v={id}'
USER_AGENT = 'Mozilla/5.0 (Macintosh)'
HOSTS = {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtu.be'}
_LIST_ID = re.compile(r'^[A-Za-z0-9_-]{12,64}$')
_VIDEO_ID = re.compile(r'^[A-Za-z0-9_-]{11}$')
PAGE_LIMIT = 100                    # a página pública entrega os 100 primeiros vídeos
LONG_VIDEO_MS = 20 * 60 * 1000      # vídeo mais longo que isso provavelmente é um set
TOPIC_TOLERANCE_MS = 6000           # canal "Artista - Topic": duração da faixa oficial
UPLOAD_TOLERANCE_MS = 15000         # upload comum (vinil, canal de fã): duração aproximada
NOT_FOUND = ('Playlist não encontrada: o YouTube só mostra a lista se ela for pública ou não listada. '
             'No YouTube, abra a playlist, clique no lápis ou em "…" e mude a visibilidade (pode voltar '
             'a privada depois da importação). Se já for pública, confira o link.')
CHANGED = 'O formato da página do YouTube mudou; não consegui ler a lista com segurança.'


class YoutubeImportError(playlist_import.ImportacaoError):
    """Erro que pode ser mostrado ao usuário como está."""


# --- link -------------------------------------------------------------------

def looks_like_youtube(link):
    parsed = urlparse(str(link or '').strip())
    return parsed.scheme in ('http', 'https') and (parsed.hostname or '') in HOSTS


def parse_playlist_id(link):
    """Aceita youtube.com/playlist?list=…, watch?v=…&list=…, youtu.be/…?list=…,
    music.youtube.com e o id puro (PL…/OLAK5uy_…)."""
    value = str(link or '').strip()
    if re.fullmatch(r'(?:PL|OLAK5uy_)[A-Za-z0-9_-]{10,62}', value):
        return value
    if not looks_like_youtube(value):
        raise YoutubeImportError('Link inválido: use o link de uma playlist do YouTube (youtube.com/playlist?list=…).')
    values = parse_qs(urlparse(value).query).get('list') or []
    playlist_id = values[0].strip() if values else ''
    if not playlist_id:
        raise YoutubeImportError('Este link é de um vídeo, não de uma playlist. Abra a playlist no YouTube e '
                                 'copie o link dela (youtube.com/playlist?list=…).')
    if playlist_id.startswith('RD'):
        raise YoutubeImportError('Este link é de um "Mix" automático do YouTube, que muda a cada vez. '
                                 'Salve os vídeos numa playlist sua (pública ou não listada) e use o link dela.')
    if playlist_id in ('LL', 'WL', 'LM'):
        raise YoutubeImportError('"Gostei", "Assistir mais tarde" e listas da biblioteca são privadas. '
                                 'Copie os vídeos para uma playlist pública ou não listada e use o link dela.')
    if not _LIST_ID.match(playlist_id):
        raise YoutubeImportError('Link inválido: o id da playlist do YouTube não foi reconhecido.')
    return playlist_id


# --- página -----------------------------------------------------------------

def fetch_page(playlist_id, opener=None, timeout=20):
    # CONSENT evita a página de consentimento de cookies que o YouTube mostra na Europa.
    request = Request(PAGE_URL.format(id=playlist_id),
                      headers={'User-Agent': USER_AGENT, 'Accept-Language': 'en-US,en;q=0.8',
                               'Cookie': 'CONSENT=YES+1'})
    try:
        with (opener or urlopen)(request, timeout=timeout) as response:
            return response.read().decode('utf-8', errors='replace')
    except Exception as exc:
        if getattr(exc, 'code', None) == 404:
            raise YoutubeImportError(NOT_FOUND) from None
        raise YoutubeImportError('Não foi possível acessar o YouTube (' + type(exc).__name__ + ').') from None


def extract_initial_data(page):
    """O único uso de RegEx sobre o HTML: achar o JSON ytInitialData."""
    match = re.search(r'(?:var\s+ytInitialData|window\["ytInitialData"\])\s*=\s*(\{.*?\});\s*</script>', page or '', re.S)
    if not match:
        raise YoutubeImportError(CHANGED)
    try:
        return json.loads(match.group(1))
    except ValueError:
        raise YoutubeImportError(CHANGED) from None


def text_of(value):
    """Texto de qualquer formato que o YouTube usa: str, {content}, {simpleText}, {runs:[{text}]}."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ('content', 'simpleText'):
            if isinstance(value.get(key), str):
                return value[key]
        if isinstance(value.get('runs'), list):
            return ''.join(run.get('text', '') for run in value['runs'] if isinstance(run, dict))
        for key in ('text', 'title'):
            if key in value:
                return text_of(value[key])
    return ''


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def _find(node, key):
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key:
                yield value
            yield from _find(value, key)
    elif isinstance(node, list):
        for value in node:
            yield from _find(value, key)


def parse_duration(text):
    """'5:08' -> 308000; '1:02:03' -> 3723000; outra coisa -> 0."""
    match = re.fullmatch(r'\s*(?:(\d+):)?(\d{1,2}):(\d{2})\s*', str(text or ''))
    if not match:
        return 0
    hours, minutes, seconds = int(match.group(1) or 0), int(match.group(2)), int(match.group(3))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000


def _video_title(node):
    if 'title' in node:
        title = text_of(node['title'])
        if title:
            return title
    metadata = node.get('metadata')
    if isinstance(metadata, dict):
        for inner in metadata.values():
            if isinstance(inner, dict) and 'title' in inner:
                return text_of(inner['title'])
    return ''


def _video_channel(node):
    for key in ('shortBylineText', 'longBylineText', 'ownerText'):
        if key in node:
            return text_of(node[key])
    for parts in _find(node.get('metadata'), 'metadataParts'):
        for part in parts if isinstance(parts, list) else []:
            text = text_of(part)
            if text:
                return text
    return ''


def _video_duration(node):
    seconds = node.get('lengthSeconds')
    if isinstance(seconds, (str, int)) and str(seconds).isdigit():
        return int(seconds) * 1000
    if 'lengthText' in node:
        return parse_duration(text_of(node['lengthText']))
    for badge in _find(node, 'thumbnailBadgeViewModel'):
        value = parse_duration(text_of(badge))
        if value:
            return value
    return 0


def find_videos(data):
    """Varredura tolerante: todo objeto com id de vídeo (11 caracteres) e título.

    Não segue um caminho fixo do JSON: funciona com o formato antigo
    (playlistVideoRenderer: videoId, title.runs, shortBylineText, lengthSeconds)
    e com o atual (lockupViewModel: contentId, metadata…title.content, badge).
    Objetos só com id (botões de "tocar") ficam de fora por não terem título.
    """
    videos = []

    def visit(node):
        if isinstance(node, dict):
            video_id = node.get('videoId') or node.get('contentId')
            kind = str(node.get('contentType') or '')
            if isinstance(video_id, str) and _VIDEO_ID.match(video_id) and (not kind or 'VIDEO' in kind):
                title = _video_title(node)
                if title:
                    videos.append({'video_id': video_id, 'title': title.strip(),
                                   'channel': _video_channel(node).strip(),
                                   'duration_ms': _video_duration(node)})
                    return  # não desce: dentro dele só há botões e miniaturas do mesmo vídeo
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(data)
    return videos


def page_info(data):
    """Nome, dono, total anunciado ("44 videos") e vídeos ocultos por indisponibilidade."""
    name = ''
    for meta in _find(data, 'playlistMetadataRenderer'):
        name = text_of(meta.get('title')) if isinstance(meta, dict) else ''
        if name:
            break
    if not name:
        for header in _find(data, 'pageHeaderViewModel'):
            name = text_of(header.get('title')) if isinstance(header, dict) else ''
            if name:
                break
    owner, total = '', None
    for header in _find(data, 'pageHeaderViewModel'):
        for text in _strings(header.get('metadata') if isinstance(header, dict) else None):
            if not owner and text.startswith('by '):
                owner = text[3:].strip()
            match = re.fullmatch(r'\s*([\d.,]+)\s+videos?\s*', text)
            if match and total is None:
                total = int(re.sub(r'[.,]', '', match.group(1)))
    if total is None:  # formato antigo do cabeçalho
        for text in _strings(list(_find(data, 'playlistHeaderRenderer'))):
            match = re.fullmatch(r'\s*([\d.,]+)\s+videos?\s*', text)
            if match:
                total = int(re.sub(r'[.,]', '', match.group(1)))
                break
    hidden = 0
    for text in _strings(list(_find(data, 'alerts'))):
        match = re.search(r'(\d+)\s+unavailable\s+videos?\s+(?:is|are)\s+hidden', text)
        if match:
            hidden = int(match.group(1))
    problems = ' '.join(text.casefold() for text in _strings(list(_find(data, 'alerts'))))
    return {'name': name.strip(), 'owner': owner, 'total': total, 'hidden': hidden, 'alerts': problems}


# --- artista e título -------------------------------------------------------

_NOISE = (
    r'\[[^\]]*\]',                                                         # [THEMA035], [Label]
    r'\(\s*(?:official\s*)?(?:audio|video|music\s*video|lyric\s*video|lyrics?|visuali[sz]er|hq|hd|4k|'
    r'free\s*download|out\s*now)\s*\)',                                    # (official audio)
    r'\(\s*official[^)]*\)',
    r'^\s*(?:premiere|exclusive|free\s*download|out\s*now)\s*[:|\-–—]\s*',   # PREMIERE: …
    r'^\s*[A-D][1-9]\s*[.)\-]?\s+(?=\S)',                                  # A1. (lado do vinil)
    r'\(\s*(?:[^()]*,\s*)?(?:19|20)\d\d\s*\)',                             # (Germany, 1997) / (1997)
    r'^[^\-–—*]{1,40}\*\s*',                                               # 80s New Wave/Punk* …
)
_SEPARATOR = re.compile(r'\s+[-–—]\s+|\s+:\s+|\s+\|\s+')
_ARTIST_SPLIT = re.compile(r'\s*,\s+|\s+&\s+|\s+(?:feat\.?|ft\.?|featuring)\s+', re.I)


def clean_title(title):
    value = str(title or '')
    for pattern in _NOISE:
        value = re.sub(pattern, ' ', value, flags=re.I)
    value = re.sub(r'(\S)\(', r'\1 (', value)            # "Ghostrack(Black Strobe Remix)"
    value = re.sub(r'\(\s+', '(', re.sub(r'\s+\)', ')', value))
    return re.sub(r'\s+', ' ', value).strip(' -–—|:')


def split_artists(value):
    names = [name.strip() for name in _ARTIST_SPLIT.split(value or '') if name and name.strip()]
    return [{'name': name} for name in names]


def read_title(video_title, channel):
    """Artista e título de um vídeo. Devolve (leitura, artista, título)."""
    if channel.endswith(' - Topic'):
        return 'topic', channel[:-len(' - Topic')].strip(), video_title.strip()
    cleaned = clean_title(video_title)
    parts = _SEPARATOR.split(cleaned, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return 'artista_titulo', parts[0].strip(), parts[1].strip()
    return 'revisar', '', cleaned or video_title.strip()


def build_track(position, video):
    reading, artist, title = read_title(video['title'], video['channel'])
    artists = split_artists(artist)
    duration = int(video['duration_ms'] or 0)
    reason = None
    if reading == 'revisar':
        reason = 'sem_artista'
    elif not duration:
        reason = 'sem_duracao'
    elif duration > LONG_VIDEO_MS:
        reason = 'video_longo'
    elif 'mixed' in title.casefold():
        reason = 'versao_mixada'
    alternate = None
    if reading == 'artista_titulo':
        # A busca do Soulseek não liga para a ordem das palavras, mas o matching liga:
        # guarda a leitura invertida para ser testada com as mesmas respostas.
        alternate = {'title': artist, 'artists': split_artists(title), 'artists_display': title}
    artists_display = ', '.join(a['name'] for a in artists)
    return {
        'position': position, 'source': 'youtube', 'source_id': video['video_id'],
        'youtube_url': WATCH_URL.format(id=video['video_id']), 'youtube_title': video['title'],
        'youtube_channel': video['channel'], 'title_reading': reading, 'review_reason': reason,
        'alternate_reading': alternate, 'title': title, 'artists_display': artists_display,
        'artists': artists, 'album': None, 'duration_ms': duration,
        'duration_display': f'{duration // 60000}:{(duration // 1000) % 60:02d}' if duration else '',
        'duration_tolerance_ms': TOPIC_TOLERANCE_MS if reading == 'topic' else UPLOAD_TOLERANCE_MS,
        'search_query': ((artists[0]['name'] + ' ') if artists else '') + title,
        'version_requires_review': reason is not None,
        'search_status': 'pending', 'download_status': 'not_started',
        'selected_candidate': None, 'local_audio_path': None,
    }


def build_catalog(data, playlist_id, source_url, now):
    info = page_info(data)
    videos = find_videos(data)
    if not videos:
        if any(word in info['alerts'] for word in ('private', 'does not exist', 'unavailable')):
            raise YoutubeImportError(NOT_FOUND)
        if info['total'] == 0:
            raise YoutubeImportError('A playlist do YouTube está vazia.')
        raise YoutubeImportError(CHANGED if info['total'] else NOT_FOUND)
    unique, seen = [], set()
    for video in videos:
        if video['video_id'] not in seen:
            seen.add(video['video_id'])
            unique.append(video)
    expected_visible = None if info['total'] is None else max(info['total'] - info['hidden'], 0)
    truncated = expected_visible is not None and expected_visible > PAGE_LIMIT
    if expected_visible is not None and not truncated and len(videos) != expected_visible:
        # Leu menos (ou mais) do que o YouTube anuncia: melhor parar do que importar pela metade.
        raise YoutubeImportError(f'{CHANGED} (li {len(videos)} de {expected_visible} vídeos)')
    unique = unique[:PAGE_LIMIT]
    tracks = [build_track(position, video) for position, video in enumerate(unique, 1)]
    return {
        'schema_version': 1, 'source': 'youtube', 'playlist_id': playlist_id,
        'playlist_name': info['name'] or playlist_id, 'owner_display': info['owner'],
        'source_url': source_url, 'extraction_url': PAGE_URL.format(id=playlist_id),
        'extracted_at': now, 'expected_count_from_public_playlist': info['total'],
        'hidden_unavailable_count': info['hidden'], 'extracted_count': len(tracks),
        'unique_track_id_count': len(seen), 'truncated_by_embed_limit': truncated,
        'audio_files_downloaded': 0, 'tracks': tracks,
    }


def fetch_catalog(link, opener=None, now=None):
    """Lê a playlist pelo link: (catálogo, dados brutos para originais/)."""
    playlist_id = parse_playlist_id(link)
    data = extract_initial_data(fetch_page(playlist_id, opener))
    now = now or datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    return build_catalog(data, playlist_id, str(link).strip(), now), {'youtube_videos.json': find_videos(data)}


def create_project(base, link, destination, opener=None, now=None, app_source=None, template=None):
    """Cria <base>/<nome>/ e devolve um resumo. Downloads começam desligados."""
    try:
        playlist_import.check_destination(destination)
    except playlist_import.ImportacaoError as exc:
        raise YoutubeImportError(str(exc)) from None
    catalog, originals = fetch_catalog(link, opener, now)
    try:
        return playlist_import.write_project(base, catalog, originals, destination,
                                             app_source=app_source, template=template)
    except playlist_import.ImportacaoError as exc:
        raise YoutubeImportError(str(exc)) from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--base', type=Path, default=Path.home() / 'Music/Soulseek-Playlist')
    parser.add_argument('--link', required=True)
    parser.add_argument('--destino', type=Path, required=True,
                        help='Pasta onde as faixas prontas serão salvas (uma subpasta por playlist).')
    args = parser.parse_args(argv)
    try:
        print(json.dumps(create_project(args.base, args.link, args.destino), ensure_ascii=False, indent=2))
        return 0
    except YoutubeImportError as exc:
        print(str(exc))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
