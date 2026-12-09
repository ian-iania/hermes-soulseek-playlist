"""Cria um projeto de playlist a partir de um link público do Spotify.

Lê a página pública de embed (sem login, sem chave de API). O embed entrega no
máximo 100 faixas; a página normal da playlist informa o total real
(meta music:song_count), então o corte é detectado e registrado. Só playlists
públicas funcionam: privadas não têm página pública.
"""

import argparse
import datetime
import html
import json
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

EMBED_URL = 'https://open.spotify.com/embed/playlist/{id}'
PAGE_URL = 'https://open.spotify.com/playlist/{id}'
# Com um User-Agent curto o Spotify devolve HTML pronto (com as metas); com o de
# um navegador completo devolve uma página montada por JavaScript, sem o total.
USER_AGENTS = ('Mozilla/5.0 (Macintosh)',
               'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 '
               '(KHTML, like Gecko) Version/17.0 Safari/605.1.15')
_ID = re.compile(r'^[A-Za-z0-9]{22}$')
NOT_FOUND = ('Playlist não encontrada: o Spotify só mostra a lista se ela for pública. '
             'No Spotify, abra a playlist, clique em "…" e escolha "Tornar pública" (pode voltar a '
             'privada depois da importação). Se já for pública, confira o link.')


class SpotifyImportError(ValueError):
    """Erro que pode ser mostrado ao usuário como está."""


def parse_playlist_id(link):
    """Aceita URL (com /intl-xx/, ?si=…), URI spotify:playlist:<id> ou o id puro."""
    value = str(link or '').strip()
    if _ID.match(value):
        return value
    match = re.fullmatch(r'spotify:playlist:([A-Za-z0-9]{22})', value)
    if match:
        return match.group(1)
    parsed = urlparse(value)
    if parsed.scheme in ('http', 'https') and parsed.hostname in ('open.spotify.com', 'play.spotify.com'):
        parts = [part for part in parsed.path.split('/') if part]
        if 'playlist' in parts:
            index = parts.index('playlist')
            if index + 1 < len(parts) and _ID.match(parts[index + 1]):
                return parts[index + 1]
    raise SpotifyImportError('Link inválido: use o link de uma playlist do Spotify (open.spotify.com/playlist/…).')


def fetch_text(url, opener=None, timeout=20, user_agent=USER_AGENTS[0]):
    request = Request(url, headers={'User-Agent': user_agent, 'Accept-Language': 'pt-BR,pt;q=0.9,en;q=0.8'})
    try:
        with (opener or urlopen)(request, timeout=timeout) as response:
            return response.read().decode('utf-8', errors='replace')
    except Exception as exc:
        status = getattr(exc, 'code', None)
        if status == 404:
            raise SpotifyImportError(NOT_FOUND) from None
        raise SpotifyImportError('Não foi possível acessar o Spotify (' + type(exc).__name__ + ').') from None


def parse_embed(page):
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not match:
        raise SpotifyImportError('O Spotify não devolveu a lista. A playlist é pública?')
    try:
        props = json.loads(match.group(1))['props']['pageProps']
    except (ValueError, KeyError, TypeError):
        raise SpotifyImportError('O formato da página do Spotify mudou; não consegui ler a lista.') from None
    # Playlist privada, apagada ou link errado: o embed responde 200 com uma
    # página "Page not found" (status 404 dentro dos dados), não um erro HTTP.
    if isinstance(props, dict) and str(props.get('status')) == '404':
        raise SpotifyImportError(NOT_FOUND)
    try:
        entity = props['state']['data']['entity']
    except (ValueError, KeyError, TypeError):
        raise SpotifyImportError('O formato da página do Spotify mudou; não consegui ler a lista.') from None
    if not isinstance(entity.get('trackList'), list):
        raise SpotifyImportError('A página do Spotify não trouxe faixas.')
    return entity


def parse_song_count(page):
    match = re.search(r'<meta[^>]+name="music:song_count"[^>]+content="(\d+)"', page or '')
    return int(match.group(1)) if match else None


def fetch_song_count(playlist_id, opener=None):
    """Total real de faixas, pela página pública. None se não der para saber."""
    for user_agent in USER_AGENTS:
        try:
            count = parse_song_count(fetch_text(PAGE_URL.format(id=playlist_id), opener, user_agent=user_agent))
        except SpotifyImportError:
            continue
        if count is not None:
            return count
    return None


def _artists(subtitle):
    names = [name.strip() for name in re.split(r',\s+', html.unescape(subtitle or '')) if name.strip()]
    return [{'name': name} for name in names]


def build_catalog(entity, playlist_id, song_count, source_url, now):
    tracks = []
    seen = set()
    for item in entity['trackList']:
        uri = item.get('uri') or ''
        spotify_id = uri.rsplit(':', 1)[-1]
        if not uri.startswith('spotify:track:') or not _ID.match(spotify_id) or spotify_id in seen:
            continue  # episódios, faixas locais e repetidas ficam de fora
        duration = int(item.get('duration') or 0)
        if duration <= 0:
            continue
        seen.add(spotify_id)
        title = html.unescape(item.get('title') or '').strip()
        artists_display = html.unescape(item.get('subtitle') or '').strip()
        position = len(tracks) + 1
        tracks.append({
            'position': position, 'spotify_id': spotify_id, 'spotify_uri': uri,
            'spotify_url': 'https://open.spotify.com/track/' + spotify_id,
            'playlist_entry_uid': item.get('uid'), 'title': title,
            'artists_display': artists_display, 'artists': _artists(artists_display),
            'album': None, 'duration_ms': duration,
            'duration_display': f'{duration // 60000}:{(duration // 1000) % 60:02d}',
            'explicit': item.get('isExplicit'),
            'search_query': (artists_display.split(',')[0] + ' ' + title).strip(),
            'version_requires_review': 'mixed' in title.casefold(),
            'search_status': 'pending', 'download_status': 'not_started',
            'selected_candidate': None, 'local_audio_path': None,
        })
    if not tracks:
        raise SpotifyImportError('A playlist não tem faixas que possam ser buscadas.')
    truncated = song_count is not None and song_count > len(entity['trackList'])
    return {
        'schema_version': 1, 'playlist_id': playlist_id,
        'playlist_name': html.unescape(entity.get('name') or playlist_id),
        'owner_display': html.unescape(entity.get('subtitle') or ''),
        'source_url': source_url, 'extraction_url': EMBED_URL.format(id=playlist_id),
        'extracted_at': now, 'expected_count_from_public_playlist': song_count,
        'extracted_count': len(tracks), 'unique_track_id_count': len(seen),
        'truncated_by_embed_limit': truncated, 'audio_files_downloaded': 0, 'tracks': tracks,
    }


def safe_folder_name(name, fallback):
    value = re.sub(r'[\x00-\x1f/\\:]+', ' ', str(name or '')).strip().strip('.')
    value = re.sub(r'\s+', ' ', value)[:80].strip()
    return value or fallback


def create_project(base, link, destination, opener=None, now=None, app_source=None, template=None):
    """Cria <base>/<nome>/ e devolve um resumo. Downloads começam desligados."""
    base = Path(base).expanduser().resolve()
    destination = Path(destination).expanduser()
    if not destination.is_absolute():
        raise SpotifyImportError('Escolha uma pasta de destino (caminho completo).')
    playlist_id = parse_playlist_id(link)
    embed_page = fetch_text(EMBED_URL.format(id=playlist_id), opener)
    entity = parse_embed(embed_page)
    song_count = fetch_song_count(playlist_id, opener)
    now = now or datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    catalog = build_catalog(entity, playlist_id, song_count, str(link).strip(), now)
    name = safe_folder_name(catalog['playlist_name'], playlist_id)
    root = base / name
    if root.exists():
        raise SpotifyImportError(f'Já existe uma playlist chamada "{name}" nesta pasta.')
    app_source = Path(app_source) if app_source else Path(__file__).resolve().parent
    template = Path(template) if template else _find_template(base)
    criteria = json.loads(template.read_text(encoding='utf-8'))
    output_dir = destination / name
    criteria.update(playlist_id=playlist_id, playlist_name=catalog['playlist_name'],
                    status='imported_downloads_disabled', output_dir=str(output_dir),
                    automatic_download_enabled=False, user_authorized_downloads=False)
    root.mkdir(parents=True)
    try:
        (root / 'originais').mkdir()
        (root / 'originais' / 'spotify_embed.json').write_text(
            json.dumps(entity, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (root / 'playlist.json').write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (root / 'criterios_busca.json').write_text(json.dumps(criteria, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        shutil.copytree(app_source, root / 'app',
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'test_*.py'))
        output_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return {'pasta': name, 'caminho': str(root), 'nome': catalog['playlist_name'],
            'faixas': catalog['extracted_count'], 'total_publico': song_count,
            'cortada': catalog['truncated_by_embed_limit'],
            'revisao': sum(t['version_requires_review'] for t in catalog['tracks']),
            'destino': str(output_dir)}


def _find_template(base):
    for candidate in (base / 'tools' / 'templates' / 'criterios_busca.json',
                      Path(__file__).resolve().parent.parent / 'templates' / 'criterios_busca.json'):
        if candidate.is_file():
            return candidate
    raise SpotifyImportError('Modelo criterios_busca.json não encontrado.')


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
    except SpotifyImportError as exc:
        print(str(exc))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
