"""Offline conservative matching of slskd search-response dictionaries.

Extension/metadata are peer claims, not proof of fidelity. WAV is provisionally
PCM; .m4a is provisionally ALAC and may really contain AAC. Every selection needs
post-download codec validation; MP3 additionally needs verified 320-kbps CBR.
No bitrate-derived high-resolution claims are made. Input mappings are not edited.
"""

import math
import re
import unicodedata
from urllib.parse import unquote


def _positive(value):
    return (type(value) in (int, float) and math.isfinite(value) and value > 0)


def _number(value, default=0):
    if type(value) in (int, float) and math.isfinite(value) and value >= 0:
        return value
    return default


def _title(value):
    value = ''.join(c for c in unicodedata.normalize('NFKD', value.casefold())
                    if not unicodedata.combining(c))
    value = re.sub(r'[\W_]+', ' ', value).strip()
    # Remasterização é a mesma gravação: "Song - 2009 Remaster" = "Song (Remastered)" = "Song".
    value = re.sub(r'(?<=\w) (?:\d{4} )?(?:digital(?:ly)? )?remaster(?:ed)?(?: version)?(?: \d{4})?\b', ' ', value)
    value = re.sub(r'\s+', ' ', value).strip()
    base = re.sub(r' original(?: mix)?$', '', value)
    if re.search(r'\b(remix|edit|live|mixed|extended|radio|version|dub|mix)\b', base):
        return value
    return base


DEFAULT_TOLERANCE_MS = 6000


def duration_tolerance_ms(track):
    """Diferença de duração aceita (ms). Padrão 6 s; a faixa pode pedir outra
    (vídeos do YouTube que não são de canal oficial), limitada a 1–60 s."""
    value = track.get('duration_tolerance_ms')
    if type(value) not in (int, float) or not math.isfinite(value):
        return DEFAULT_TOLERANCE_MS
    return min(max(value, 1000), 60000)


def alternate_track(track):
    """A mesma faixa com artista e título trocados (leitura alternativa de um
    título de vídeo do YouTube), ou None."""
    alternate = track.get('alternate_reading')
    if not isinstance(alternate, dict) or not alternate.get('title'):
        return None
    return dict(track, title=alternate['title'], artists=alternate.get('artists') or [],
                artists_display=alternate.get('artists_display') or '', alternate_reading=None)


def accepted_titles(track):
    """Título da faixa e, quando ela foi trocada pela versão completa, os outros nomes da mesma
    gravação ("Extended Mix", "Original Mix"); a duração continua sendo conferida em todos."""
    titles = [track['title']] + [t for t in track.get('titulos_equivalentes') or [] if isinstance(t, str) and t]
    return list(dict.fromkeys(_title(t) for t in titles))


_VERSION_WORDS = re.compile(r'\b(?:remix|rmx|mix|edit|version|dub|rework|live|extended|radio|vip|'
                            r'instrumental|acapella|bootleg|remaster(?:ed)?|reprise|cut)\b', re.I)
_SCENE_TAG = re.compile(r'-(?:\([a-z0-9-]{2,16}\)|[a-z0-9]{2,8})$', re.I)


def strip_filename_noise(stem):
    """Tira do nome do arquivo o que não é título nem versão: [site ou selo],
    (320kbps), endereço de site e o sufixo de grupo dos nomes "de cena"
    (01-artista-titulo-web-2026-grp). Colchete com marcador de versão fica."""
    value = re.sub(r'\[([^\]]*)\]', lambda m: m.group(0) if _VERSION_WORDS.search(m.group(1)) else ' ', stem)
    value = re.sub(r'\(\s*\d{2,3}\s*kbps\s*\)', ' ', value, flags=re.I)
    value = re.sub(r'\(?\b(?:www\.)?[a-z0-9-]+\.(?:com|org|net|info|biz|ru|pl|de|fr|br|io|me|co|cc|to)\b\)?', ' ',
                   value, flags=re.I)
    value = value.strip()
    if ' ' not in value and ('_' in value or '--' in value):   # nome de cena: campos separados por "-"
        for _ in range(6):
            stripped = _SCENE_TAG.sub('', value)
            if stripped == value or '-' not in stripped:
                break
            value = stripped
    return value


def _filename_title(filename):
    stem = re.split(r'[\\/]', filename)[-1].rsplit('.', 1)[0]
    stem = strip_filename_noise(stem)
    stem = re.sub(r'^\d{1,3}\s*[-.)]\s*', '', stem)
    return _title(stem)


def candidates(track, responses):
    """Return eligible candidates sorted by ascending ``rank`` tuple.

    Format order: WAV, FLAC, AIFF, provisional ALAC, MP3. Within a format,
    prefer claimed bit depth/sample rate, free slot, shorter queue, then speed.
    Unknown technical metadata ranks below known values. Artist links determine
    the primary artist; only absent links fall back to comma-separated display.
    A filename must be exactly title/version, optionally prefixed by the primary
    artist or the complete ordered artist list and a simple track number. No
    fuzzy matching, folder-based title matching, or arbitrary suffix stripping.
    ``source_file`` and ``peer`` retain the original mappings for downstream use.
    """
    if track.get('version_requires_review') or not _positive(track.get('duration_ms')):
        return []
    results = _candidates(track, responses)
    flipped = alternate_track(track)
    if flipped is not None:
        # Título de vídeo é "Artista - Título" por costume, não por regra: testa também a
        # leitura invertida com as mesmas respostas; as demais exigências continuam valendo.
        seen = {(c['username'], c['filename']) for c in results}
        for candidate in _candidates(flipped, responses):
            if (candidate['username'], candidate['filename']) not in seen:
                candidate['reading'] = 'alternate'
                results.append(candidate)
        results.sort(key=lambda candidate: candidate['rank'])
    return results


def _candidates(track, responses):
    names = [_title(a['name']) for a in (track.get('artists') or []) if a.get('name')]
    if not names:
        names = [_title(a) for a in track.get('artists_display', '').split(',') if a.strip()]
    if not names:
        return []
    tolerance = duration_tolerance_ms(track)
    formats = {'wav': 'WAV', 'flac': 'FLAC', 'aif': 'AIFF',
               'aiff': 'AIFF', 'm4a': 'ALAC', 'mp3': 'MP3'}
    priority = {'WAV': 0, 'FLAC': 1, 'AIFF': 2, 'ALAC': 3, 'MP3': 4}
    titles = {prefix + target for target in accepted_titles(track)
              for prefix in [''] + [' '.join(names[:count]) + ' ' for count in range(1, len(names) + 1)]}
    results = []
    for peer in responses:
        if not isinstance(peer.get('username'), str) or not peer['username'].strip():
            continue
        for file in peer.get('files', []):
            filename = file.get('filename')
            if not isinstance(filename, str) or not filename:
                continue
            format_name = formats.get(filename.rsplit('.', 1)[-1].casefold())
            if not format_name:
                continue
            if format_name == 'MP3' and (file.get('bitRate') != 320
                                         or file.get('isVariableBitRate') is True):
                continue
            if any(ord(c) < 32 for c in filename):
                continue
            if any(part.strip() in ('.', '..')
                   for part in re.split(r'[\\/]', unquote(filename))):
                continue
            if not _positive(file.get('size')):
                continue
            if not _positive(file.get('length')):
                continue
            if file.get('isLocked', False):
                continue
            if abs(file['length'] * 1000 - track['duration_ms']) > tolerance:
                continue
            if _filename_title(filename) not in titles:
                continue
            if (' ' + names[0] + ' ') not in (' ' + _title(filename) + ' '):
                continue
            results.append(dict(username=peer['username'], filename=filename,
                                size=file['size'], format=format_name,
                                length=file['length'], rank=(priority[format_name],
                                    -_number(file.get('bitDepth')),
                                    -_number(file.get('sampleRate')),
                                    peer.get('hasFreeUploadSlot') is not True,
                                    _number(peer.get('queueLength'), float('inf')),
                                    -_number(peer.get('uploadSpeed'))),
                                source_file=file, peer=peer))
    unique = {}
    for candidate in sorted(results, key=lambda candidate: candidate['rank']):
        unique.setdefault((candidate['username'], candidate['filename']), candidate)
    return list(unique.values())


def format_order(preferences=None):
    """Normalize a playlist's ordered formats; unknown entries fail closed."""
    if preferences is None:
        preferences = ['WAV', 'FLAC', 'AIFF', 'ALAC', 'MP3_CBR_320']
    if isinstance(preferences, str):
        preferences = [preferences]
    if not isinstance(preferences, (list, tuple)) or not preferences:
        raise ValueError('format_preference deve ser uma lista não vazia')
    aliases = {'MP3': 'MP3', 'MP3_CBR_320': 'MP3', 'WAV': 'WAV', 'WAV_PCM': 'WAV',
               'AIFF': 'AIFF', 'AIFF_PCM': 'AIFF', 'FLAC': 'FLAC', 'ALAC': 'ALAC'}
    result = []
    for value in preferences:
        if not isinstance(value, str) or value.upper() not in aliases:
            raise ValueError('Formato não suportado em format_preference')
        normalized = aliases[value.upper()]
        if normalized not in result:
            result.append(normalized)
    if not result:
        raise ValueError('format_preference não contém formatos utilizáveis')
    return result


def playlist_candidates(track, responses, preferences=None):
    """Filter/rank matches using the playlist's ordered allowed formats."""
    order = format_order(preferences)
    priority = {name: index for index, name in enumerate(order)}
    pool = [candidate for candidate in candidates(track, responses)
            if candidate['format'].upper() in priority]
    return sorted(pool, key=lambda candidate:
                  (priority[candidate['format'].upper()], candidate['rank'][1:]))
