"""Parte comum da importação de playlists (Spotify e YouTube).

Cada fonte transforma o link num catálogo (o mesmo formato de playlist.json) e
este módulo cria a pasta da playlist: catálogo, critérios de busca com downloads
desligados, cópia do código do app e pasta de destino das faixas prontas.
"""

import json
import re
import shutil
from pathlib import Path


class ImportacaoError(ValueError):
    """Erro de importação que pode ser mostrado ao usuário como está."""


def safe_folder_name(name, fallback):
    value = re.sub(r'[\x00-\x1f/\\:]+', ' ', str(name or '')).strip().strip('.')
    value = re.sub(r'\s+', ' ', value)[:80].strip()
    return value or fallback


def find_template(base):
    for candidate in (Path(base) / 'tools' / 'templates' / 'criterios_busca.json',
                      Path(__file__).resolve().parent.parent / 'templates' / 'criterios_busca.json'):
        if candidate.is_file():
            return candidate
    raise ImportacaoError('Modelo criterios_busca.json não encontrado.')


def check_destination(destination):
    destination = Path(destination).expanduser()
    if not destination.is_absolute():
        raise ImportacaoError('Escolha uma pasta de destino (caminho completo).')
    return destination


def write_project(base, catalog, originals, destination, app_source=None, template=None):
    """Cria <base>/<nome>/ com o catálogo pronto. Downloads começam desligados.

    ``originals`` mapeia nome de arquivo -> dados brutos da fonte (guardados em
    originais/ para auditoria). Se algo falhar no meio, nada fica para trás.
    """
    base = Path(base).expanduser().resolve()
    destination = check_destination(destination)
    name = safe_folder_name(catalog['playlist_name'], catalog['playlist_id'])
    root = base / name
    if root.exists():
        raise ImportacaoError(f'Já existe uma playlist chamada "{name}" nesta pasta.')
    app_source = Path(app_source) if app_source else Path(__file__).resolve().parent
    template = Path(template) if template else find_template(base)
    criteria = json.loads(template.read_text(encoding='utf-8'))
    output_dir = destination / name
    criteria.update(playlist_id=catalog['playlist_id'], playlist_name=catalog['playlist_name'],
                    status='imported_downloads_disabled', output_dir=str(output_dir),
                    automatic_download_enabled=False, user_authorized_downloads=False)
    root.mkdir(parents=True)
    try:
        (root / 'originais').mkdir()
        for filename, data in originals.items():
            (root / 'originais' / filename).write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (root / 'playlist.json').write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (root / 'criterios_busca.json').write_text(json.dumps(criteria, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        shutil.copytree(app_source, root / 'app',
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'test_*.py', 'fixtures'))
        output_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return {'pasta': name, 'caminho': str(root), 'nome': catalog['playlist_name'],
            'fonte': catalog.get('source', 'spotify'),
            'faixas': catalog['extracted_count'], 'total_publico': catalog.get('expected_count_from_public_playlist'),
            'cortada': bool(catalog.get('truncated_by_embed_limit')),
            'indisponiveis': int(catalog.get('hidden_unavailable_count') or 0),
            'revisao': sum(bool(t.get('version_requires_review')) for t in catalog['tracks']),
            'destino': str(output_dir)}


def detect_source(link):
    """'youtube' ou 'spotify', pelo link. Erro amigável para qualquer outra coisa."""
    import spotify_import
    import youtube_import
    try:
        youtube_import.parse_playlist_id(link)
        return 'youtube'
    except youtube_import.YoutubeImportError:
        if youtube_import.looks_like_youtube(link):
            raise  # é do YouTube, mas não é uma playlist que dá para importar: mensagem específica
    try:
        spotify_import.parse_playlist_id(link)
        return 'spotify'
    except spotify_import.SpotifyImportError:
        pass
    raise ImportacaoError('Link inválido: cole o link de uma playlist do Spotify (open.spotify.com/playlist/…) '
                          'ou do YouTube (youtube.com/playlist?list=…).')


def create_project(base, link, destination, opener=None, now=None, app_source=None, template=None):
    """Importa a playlist do link (Spotify ou YouTube) e cria o projeto."""
    import spotify_import
    import youtube_import
    module = youtube_import if detect_source(link) == 'youtube' else spotify_import
    return module.create_project(base, link, destination, opener=opener, now=now,
                                 app_source=app_source, template=template)


def _module(source):
    import spotify_import
    import youtube_import
    return youtube_import if source == 'youtube' else spotify_import


def link_identity(link):
    """(fonte, id da playlist) de um link, ou erro amigável."""
    source = detect_source(link)
    return source, _module(source).parse_playlist_id(link)


def find_existing(base, link):
    """Pasta de uma playlist já importada com este link (mesma fonte e mesmo id), ou None."""
    try:
        source, playlist_id = link_identity(link)
    except ImportacaoError:
        return None
    for root in sorted(Path(base).expanduser().iterdir()) if Path(base).expanduser().is_dir() else []:
        try:
            catalog = json.loads((root / 'playlist.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if (catalog.get('source') or 'spotify') == source and catalog.get('playlist_id') == playlist_id:
            return root.name
    return None


def fetch_catalog(source, link, opener=None, now=None):
    """Lê de novo a playlist (para atualizar a lista): (catálogo, dados brutos)."""
    return _module(source).fetch_catalog(link, opener=opener, now=now)
