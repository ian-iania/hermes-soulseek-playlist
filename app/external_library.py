"""Conservative spreadsheet identity matching; does not verify external audio."""
import math
from matching import _title

def match_library_row(track, row):
    try:
        duration = float(row.get('duracao_s'))
        expected = float(track['duration_ms']) / 1000
    except (TypeError, ValueError, KeyError):
        return False
    if not math.isfinite(duration) or duration <= 0 or abs(duration - expected) > 6:
        return False
    artists = track.get('artists') or []
    primary = _title(artists[0]['name'] if artists else track.get('artists_display', '').split(',')[0])
    artist_fields = ' ' + _title(' '.join(str(row.get(k) or '') for k in
                                 ('artista_atual', 'artista_proposto', 'tag_artista_proposta'))) + ' '
    if not primary or ' ' + primary + ' ' not in artist_fields:
        return False
    titles = [row.get(k) for k in ('titulo_atual', 'titulo_proposto', 'tag_titulo_proposta')]
    titles.append(str(row.get('titulo_proposto') or '') + ' ' + str(row.get('mix_proposto') or ''))
    return _title(track['title']) in {_title(str(value)) for value in titles if value}
