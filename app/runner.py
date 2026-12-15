"""Finite, resumable slskd playlist runner; no work on import."""
import argparse
import signal
import sys
import csv
import fcntl
from contextlib import contextmanager
import io
import hashlib
import json
import re
import shutil
import os
import subprocess
import time
import unicodedata
from pathlib import Path
import uuid
from urllib.parse import quote
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from collections import Counter


_SEARCH_VERSION_MARKER = re.compile(
    r'\b(?:original|extended|radio|club|single|album|remix|rework|edit|mix|'
    r'remaster(?:ed)?|version|live|dub|instrumental|acoustic|feat(?:uring)?)\b', re.I)


def _search_core_title(title):
    """Drop version-only suffixes for search terms; never changes match validation."""
    original = str(title or '').strip()
    core = original
    bracketed = re.search(r'\s*[\[(]([^\]\)]*)[\])]\s*$', core)
    if bracketed and _SEARCH_VERSION_MARKER.search(bracketed.group(1)):
        core = core[:bracketed.start()].strip()
    parts = re.split(r'\s+-\s+', core)
    if len(parts) > 1:
        for index, suffix in enumerate(parts[1:], 1):
            if _SEARCH_VERSION_MARKER.search(suffix):
                core = ' - '.join(parts[:index]).strip()
                break
    return core or original


def build_search_queries(track):
    """Build a broad artist/title query and a transliterated title-only fallback."""
    artists = track.get('artists') or []
    artist = artists[0].get('name', '') if artists else track.get('artists_display', '').split(',')[0].strip()
    core = _search_core_title(track.get('title', ''))
    artist_query = ' '.join(part.strip() for part in (artist, core) if part and part.strip())
    title_query = ''.join(character for character in unicodedata.normalize('NFKD', core)
                          if not unicodedata.combining(character)).strip()
    queries = []
    for query in (artist_query, title_query):
        query = re.sub(r'\s+', ' ', query).strip()
        if query and query not in queries:
            queries.append(query)
    return queries


EDIT_REQUEST_FILE = 'EDICOES.json'   # pedido de edição/exclusão do painel (ver edicoes.py)
RETRY_REQUEST_FILE = 'REBUSCAR.json'  # pedido de "rebuscar agora" (ver retry_policy.py)


def track_identity(track):
    """Campo e valor que identificam a faixa no progresso.json.

    Spotify continua com ``spotify_id`` (progresso antigo intacto); outras fontes
    (YouTube) usam ``source_id``."""
    if track.get('spotify_id'):
        return 'spotify_id', track['spotify_id']
    return 'source_id', track.get('source_id')


def record_identity(record):
    return record.get('spotify_id') or record.get('source_id')


def external_id(track):
    """Identificador mostrado no slskd para o download."""
    field, value = track_identity(track)
    if field == 'spotify_id':
        return 'spotify:track:' + value
    source = track.get('source') or 'externo'
    return f'{source}:video:{value}' if source == 'youtube' else f'{source}:{value}'


def duration_tolerance_seconds(track):
    from matching import duration_tolerance_ms
    return duration_tolerance_ms(track) / 1000


def reading_track(track, candidate):
    """A faixa como o arquivo escolhido a leu (artista/título trocados quando o
    matching casou pela leitura alternativa de um título de vídeo)."""
    if (candidate or {}).get('reading') == 'alternate':
        from matching import alternate_track
        flipped = alternate_track(track)
        if flipped is not None:
            return flipped
    if (candidate or {}).get('reading') == 'alternativa':
        alternatives = track.get('alternativas') or []
        index = candidate.get('alternativa')
        if isinstance(index, int) and 0 <= index < len(alternatives):
            return alternative_track(track, alternatives[index])
    return track


def alternative_track(track, alternative):
    """A faixa com o nome alternativo (oficial) de um catálogo; duração da faixa original."""
    return dict(track, title=alternative['title'], artists=alternative.get('artists') or [],
                artists_display=alternative.get('artists_display') or '', alternate_reading=None,
                alternativas=None, version_requires_review=False)


STALLED_USER_SECONDS = 24 * 3600   # usuário que deixou a fila parada vai para o fim da lista por 24 h


def queue_switch_seconds(criteria):
    """Minutos sem nenhum byte numa fila remota antes de trocar de usuário (só nas regras novas)."""
    value = (criteria or {}).get('trocar_fila_parada_minutos')
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value * 60


def stalled_users(record, now):
    """Usuários que deixaram esta faixa parada na fila nas últimas 24 h."""
    return {item.get('usuario') for item in record.get('usuarios_parados') or []
            if now - float(item.get('em') or 0) < STALLED_USER_SECONDS}


@contextmanager
def single_instance(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(root / '.runner.lock', os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Outro runner já está ativo') from None
        yield
    finally:
        os.close(descriptor)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


class ApiError(RuntimeError):
    def __init__(self, status=None):
        self.status = status
        super().__init__('Falha na API local' + (f' HTTP {status}' if status else ''))


def make_local_api(config_path=None, opener=None):
    # This function is called only after BOTH explicit authorization gates.
    config_path = config_path or Path.home() / 'Library/Application Support/slskd/slskd.yml'
    key = None
    with Path(config_path).open(encoding='utf-8') as stream:
        for line in stream:
            match = re.fullmatch(r'        key: (.+)\n?', line)
            if match:
                key = json.loads(match.group(1))
                break
    if not isinstance(key, str) or not key:
        raise ValueError('Chave de API não encontrada no campo esperado')
    opener = opener or urlopen

    def transport(method, path, payload):
        request = Request('http://127.0.0.1:5030/api/v0/' + path,
                          data=json.dumps(payload).encode('utf-8') if payload is not None else None,
                          headers={'X-API-Key': key, 'Content-Type': 'application/json', 'Accept': 'application/json'},
                          method=method)
        try:
            with opener(request, timeout=20) as response:
                content = response.read()
                return json.loads(content) if content else None
        except HTTPError as exc:
            raise ApiError(exc.code) from None
        except (URLError, TimeoutError, OSError):
            raise ApiError() from None
    return ApiClient(transport)


class ApiClient:
    """Transport injection keeps tests offline. Paths are relative to /api/v0/."""
    def __init__(self, transport, playlist_folder='Prog 2026'):
        self.transport = transport
        self.playlist_folder = playlist_folder

    def request(self, method, path, payload=None):
        return self.transport(method, path, payload)

    def batch(self, batch_id):
        return self.request('GET', 'transfers/downloads/batches/' + quote(batch_id, safe=''))

    def search(self, query, prefix, sleep=time.sleep, clock=time.monotonic, timeout=60, response_limit=250):
        search_id = str(uuid.uuid4())
        payload = {'id': search_id, 'searchText': query, 'searchTimeout': 15000,
                   'responseLimit': int(response_limit), 'fileLimit': 20000, 'filterResponses': True,
                   'maximumPeerQueueLength': 1000000, 'minimumPeerUploadSpeed': 0,
                   'minimumResponseFileCount': 1}
        atomic_json(str(prefix) + '-request.json', payload)
        state = self.request('POST', 'searches', payload)
        atomic_json(str(prefix) + '-search.json', state)
        start = clock()
        while not state.get('isComplete'):
            sleep(1)
            state = self.request('GET', 'searches/' + search_id)
            if clock() - start >= timeout:
                self.request('PUT', 'searches/' + search_id)
                state = self.request('GET', 'searches/' + search_id)
                break
        atomic_json(str(prefix) + '-state.json', state)
        responses = self.request('GET', 'searches/' + search_id + '/responses')
        atomic_json(str(prefix) + '-responses.json', responses)
        return {'id': search_id, 'state': state, 'responses': responses}

    def logged_in(self):
        """True/False conforme o slskd está logado no Soulseek; False se o slskd não responde;
        None se a resposta não diz (o chamador então não presume desconexão)."""
        try:
            state = self.request('GET', 'application')
        except ApiError:
            return False
        server = state.get('server') if isinstance(state, dict) else None
        if not isinstance(server, dict) or 'isLoggedIn' not in server:
            return None
        return bool(server['isLoggedIn'])

    def cancel(self, username, transfer_id):
        """Cancela e remove um download da fila do slskd (DELETE transfers/downloads/{username}/{id})."""
        return self.request('DELETE', 'transfers/downloads/' + quote(username, safe='') + '/'
                            + quote(transfer_id, safe='') + '?remove=true')

    def enqueue(self, candidate, search_id, track, batch_id=None):
        batch_id = batch_id or str(uuid.uuid4())
        payload = {
            'id': batch_id, 'searchId': search_id, 'username': candidate['username'],
            'files': [{'filename': candidate['filename'], 'size': candidate['size']}],
            'options': {'destination': f"{self.playlist_folder}/{track['position']:03d}",
                        'externalId': external_id(track)}}
        self.request('POST', 'transfers/downloads/batches', payload)
        return self.batch(batch_id)


def verify_cbr320(path):
    """Parse all MPEG-1 Layer III frames; ffprobe average bitrate isn't CBR proof."""
    data = Path(path).read_bytes()
    offset, end, frames = 0, len(data), 0
    if data.startswith(b'ID3'):
        if len(data) < 10 or any(b & 128 for b in data[6:10]):
            raise ValueError('ID3 inválido')
        size = 0
        for byte in data[6:10]:
            size = (size << 7) | byte
        offset = 10 + size + (10 if data[5] & 16 else 0)
    if end >= 128 and data[-128:-125] == b'TAG':
        end -= 128
    while offset < end:
        if offset + 4 > end:
            raise ValueError('Frame MP3 truncado')
        header = int.from_bytes(data[offset:offset + 4], 'big')
        if (header >> 21 != 0x7ff or (header >> 19) & 3 != 3 or
                (header >> 17) & 3 != 1 or (header >> 12) & 15 != 14):
            raise ValueError('MP3 não é MPEG1 Layer3 CBR320 em todos os frames')
        index = (header >> 10) & 3
        if index == 3:
            raise ValueError('Sample rate MP3 inválida')
        rate = (44100, 48000, 32000)[index]
        length = 144000 * 320 // rate + ((header >> 9) & 1)
        offset += length
        frames += 1
        if offset > end:
            raise ValueError('Frame MP3 incompleto')
    if frames < 10:
        raise ValueError('Poucos frames MP3 para validação')
    return frames


USER_TOOLS = Path.home() / '.local/opt/soulseek-playlist'


def find_tool(name):
    """Caminho do ffmpeg/ffprobe: variável SOULSEEK_FFMPEG/SOULSEEK_FFPROBE, a cópia
    instalada na pasta do usuário (modo sem administrador), o Homebrew ou o PATH."""
    candidates = [os.environ.get('SOULSEEK_' + name.upper()),
                  str(USER_TOOLS / 'ffmpeg' / name), '/opt/homebrew/bin/' + name,
                  '/usr/local/bin/' + name, shutil.which(name)]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return '/opt/homebrew/bin/' + name


class AudioValidator:
    def __init__(self, command=subprocess.run, ffmpeg=None, ffprobe=None):
        self.command = command
        self.ffmpeg, self.ffprobe = ffmpeg or find_tool('ffmpeg'), ffprobe or find_tool('ffprobe')

    @staticmethod
    def file_hash(path):
        digest = hashlib.sha256()
        with Path(path).open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        return digest.hexdigest()

    def pcm_hash(self, path):
        result = self.command([self.ffmpeg, '-v', 'error', '-xerror', '-i', str(path), '-map', '0:a:0',
                               '-c:a', 'pcm_s16le', '-f', 'hash', '-hash', 'sha256', '-'],
                              check=True, capture_output=True, text=True, timeout=300)
        return result.stdout.strip()

    def deliver(self, source, candidate, track, output_dir, profile, existing=None, delivery=None):
        source = Path(source)
        info = self.validate(source, candidate, track)
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        name = f"{track['position']:03d} - {track.get('artists_display', '')} - {track['title']}"
        name = re.sub(r'[\x00-\x1f/\\\\:]', '_', name)[:200]
        # Entrega "mp3_320" (playlists novas): tudo sai em MP3 320; fonte sem perda é
        # convertida e o original vai para a subpasta "Sem perda". Sem isso: WAV, como sempre.
        mp3_out = (delivery or {}).get('output_format') == 'mp3_320' or info['format'] == 'MP3'
        target = output_dir / (name + ('.mp3' if mp3_out else '.wav'))
        source_hash = self.file_hash(source)
        if existing and existing.get('final_path'):
            target = Path(existing['final_path'])
            if target.resolve().parent != output_dir.resolve() or not target.is_file() or target.is_symlink():
                raise ValueError('Caminho final fora do destino ou ausente')
            final_hash = self.file_hash(target)
            final_info = self.validate(target, {'format': 'MP3' if target.suffix.lower() == '.mp3' else 'WAV',
                                                'size': target.stat().st_size}, track)
            if existing.get('source_sha256') and existing.get('final_sha256'):
                if existing['source_sha256'] != source_hash or existing['final_sha256'] != final_hash:
                    raise ValueError('Hashes da retomada não correspondem')
            elif not (existing.get('bit_perfect_pcm_verified') and info['bits'] == 16 and
                      final_info['bits'] == 16 and info['sample_rate'] == final_info['sample_rate'] == 44100 and
                      info['channels'] == final_info['channels'] == 2 and
                      self.pcm_hash(source) == self.pcm_hash(target)):
                raise ValueError('Primeiro arquivo não tem igualdade PCM verificada')
            result = dict(existing)
            result.update(source_audio=info, final_audio=final_info, source_sha256=source_hash,
                          final_sha256=final_hash, converted=info['format'] != 'MP3')
            return result
        if target.exists():
            raise ValueError('Arquivo final existente sem proveniência verificada')
        partial = target.with_name(target.stem + '.partial' + target.suffix)
        command = []
        try:
            if info['format'] == 'MP3':
                shutil.copyfile(source, partial)
            elif mp3_out:   # sem perda -> MP3 320 CBR (nunca a partir de outro MP3)
                command = [self.ffmpeg, '-v', 'error', '-xerror', '-y', '-i', str(source), '-map', '0:a:0', '-vn',
                           '-c:a', 'libmp3lame', '-b:a', '320k', '-ar', '44100', '-ac', '2',
                           '-id3v2_version', '3', '-f', 'mp3', str(partial)]
                self.command(command, check=True, capture_output=True, text=True, timeout=300)
            else:
                command = [self.ffmpeg, '-v', 'error', '-xerror', '-y', '-i', str(source), '-map', '0:a:0', '-vn']
                if info['bits'] > 16:
                    command += ['-af', 'aresample=osf=s16:dither_method=triangular']
                command += ['-c:a', profile['codec'], '-ar', str(profile['sample_rate_hz']),
                            '-ac', str(profile['channels']), str(partial)]
                self.command(command, check=True, capture_output=True, text=True, timeout=300)
            final_info = self.validate(partial, {'format': 'MP3' if mp3_out else 'WAV',
                                                  'size': partial.stat().st_size}, track)
            if not mp3_out and (final_info['codec'] != profile['codec'] or
                    final_info['sample_rate'] != profile['sample_rate_hz'] or final_info['channels'] != profile['channels']):
                raise ValueError('WAV final não corresponde ao perfil')
            os.replace(partial, target)
        finally:
            partial.unlink(missing_ok=True)
        lossless = None
        if mp3_out and info['format'] != 'MP3' and (delivery or {}).get('keep_lossless_original', True):
            folder = output_dir / str((delivery or {}).get('lossless_subfolder') or 'Sem perda')
            folder.mkdir(parents=True, exist_ok=True)
            copy = folder / (name + source.suffix.lower())
            if not copy.exists():
                partial_copy = copy.with_name(copy.stem + '.partial' + copy.suffix)
                shutil.copyfile(source, partial_copy)
                os.replace(partial_copy, copy)
            lossless = {'path': str(copy), 'format': info['format'], 'sample_rate': info['sample_rate'], 'bits': info['bits']}
        result = {'source_path': str(source), 'final_path': str(target), 'source_sha256': source_hash,
                  'final_sha256': self.file_hash(target), 'source_audio': info, 'final_audio': final_info,
                  'converted': info['format'] != 'MP3',
                  'conversion': {'command': ' '.join(command), 'profile': profile,
                                 'resolution_changed': info['bits'] != 16 or info['sample_rate'] != profile['sample_rate_hz'],
                                 'compatibility': 'provisional_XDJ_model_unknown'}}
        if delivery is not None:   # só no modo novo: o registro das playlists antigas não muda
            result['conversion']['output'] = 'mp3_320' if mp3_out else 'wav'
            result['lossless_copy'] = lossless
        return result

    def probe(self, path):
        result = self.command([self.ffprobe, '-v', 'error', '-show_streams', '-show_format',
                               '-of', 'json', str(path)], check=True, capture_output=True, text=True, timeout=120)
        return json.loads(result.stdout)

    def validate(self, path, candidate, track):
        path = Path(path)
        if not path.is_file() or path.is_symlink() or path.stat().st_size != int(candidate['size']):
            raise ValueError('Tamanho/original ausente ou diferente')
        data = self.probe(path)
        streams = [s for s in data.get('streams', []) if s.get('codec_type') == 'audio']
        if len(streams) != 1:
            raise ValueError('Esperado exatamente um fluxo de áudio')
        stream = streams[0]
        codec = stream.get('codec_name', '')
        duration = float(stream.get('duration') or data.get('format', {}).get('duration') or 0)
        if not duration or abs(duration - track['duration_ms'] / 1000) > duration_tolerance_seconds(track):
            raise ValueError('Duração não corresponde à versão exata')
        rate = int(stream.get('sample_rate') or 0)
        bits = int(stream.get('bits_per_raw_sample') or stream.get('bits_per_sample') or 0)
        fmt = candidate['format'].upper()
        allowed = {'WAV': codec.startswith('pcm_s'), 'AIFF': codec.startswith('pcm_s'),
                   'FLAC': codec == 'flac', 'ALAC': codec == 'alac'}
        if fmt == 'MP3':
            if codec != 'mp3':
                raise ValueError('MP3 anunciado contém outro codec')
            verify_cbr320(path)
        elif not allowed.get(fmt, False) or bits < 16 or rate < 44100:
            raise ValueError('Codec/resolução real não é a fonte lossless solicitada')
        self.command([self.ffmpeg, '-v', 'error', '-xerror', '-i', str(path), '-map', '0:a:0',
                      '-f', 'null', '-'], check=True, capture_output=True, text=True, timeout=300)
        return {'codec': codec, 'duration': duration, 'sample_rate': rate, 'bits': bits,
                'channels': int(stream.get('channels') or 0), 'format': fmt}


class Runner:
    def __init__(self, root, tracks, criteria, api=None, matcher=None, validator=None,
                 clock=time.time, sleep=time.sleep, max_outstanding=8, stall_timeout=180, max_wait=600,
                 alternatives=None):
        self.root, self.tracks, self.criteria = Path(root), tracks, criteria
        self.alternatives = alternatives  # fornecedor de nomes alternativos (padrão: catálogos)
        self.api, self.matcher = api, matcher
        self.disconnected = False
        if isinstance(self.api, ApiClient):
            self.api.playlist_folder = self.root.name
        from matching import format_order, playlist_candidates
        self.format_preference = format_order(criteria.get('format_preference'))
        self.search_query_strategy = criteria.get('search_query_strategy', 'format_specific')
        self.search_response_limit = int(criteria.get('search_response_limit', 250))
        if not 1 <= self.search_response_limit <= 250:
            raise ValueError('search_response_limit deve estar entre 1 e 250')
        if self.search_query_strategy not in ('format_specific', 'broad_core_title', 'broad_artist_core'):
            raise ValueError('search_query_strategy não suportada')
        if self.matcher is None:
            self.matcher = lambda track, responses: playlist_candidates(
                track, responses, self.format_preference)
        self.validator = validator or AudioValidator()
        self.clock, self.sleep = clock, sleep
        self.max_outstanding, self.stall_timeout, self.max_wait = max_outstanding, stall_timeout, max_wait
        output_dir = criteria.get('output_dir')
        if output_dir and not Path(output_dir).expanduser().is_absolute():
            raise ValueError('output_dir deve ser um caminho absoluto')
        self.output_dir = Path(output_dir).expanduser() if output_dir else self.root / 'Prontas para Rekordbox'
        self.switch_after = queue_switch_seconds(criteria)
        self.stopped = False

    def summary(self, records):
        return {'schema_version': 1, 'total': len(self.tracks), 'tracks': records,
                'soulseek_disconnected': bool(self.disconnected),
                'counts': dict(Counter(r['status'] for r in records.values())),
                'already_in_external_library': sum(bool(r.get('exists_in_other_library')) for r in records.values()),
                'covered_count': sum(r['status'] == 'completed_verified' or bool(r.get('exists_in_other_library')) for r in records.values()),
                'downloaded_verified': sum(r['status'] == 'completed_verified' and bool(r.get('download_verified')) for r in records.values()),
                'converted': sum(r['status'] == 'completed_verified' and bool(r.get('download_verified') and r.get('converted')) for r in records.values())}

    def run(self, download=False, limit=None, positions=None):
        if not download:
            return self._run(download=False, limit=limit, positions=positions)
        with single_instance(self.root):
            previous = {s: signal.signal(s, self.request_stop) for s in (signal.SIGTERM, signal.SIGINT)}
            try:
                return self._run(download=True, limit=limit, positions=positions)
            finally:
                try:
                    if hasattr(self, 'records'):
                        self.save()
                finally:
                    for signum, handler in previous.items():
                        signal.signal(signum, handler)

    def request_stop(self, signum=None, frame=None):
        self.stopped = True

    def _run(self, download=False, limit=None, positions=None):
        if download and self.criteria.get('automatic_download_enabled') is not True:
            raise PermissionError('automatic_download_enabled deve ser true; --download sozinho não autoriza')
        selected = self.tracks
        if positions is not None:
            requested = {int(position) for position in positions}
            available = {int(track['position']) for track in self.tracks}
            if not requested or requested - available:
                raise ValueError('positions vazias ou fora da playlist')
            selected = [track for track in self.tracks if int(track['position']) in requested]
        if limit is not None:
            selected = selected[:limit]
        records = {}
        for t in self.tracks:
            field, value = track_identity(t)
            records[str(t['position'])] = {
                'position': t['position'], field: value,
                'status': ('skipped_by_user' if t.get('excluded') or t.get('removed_from_source') else
                           'needs_review' if t.get('version_requires_review') else 'dry_run')}
        if not download:
            selected_positions = {int(track['position']) for track in selected}
            for track in self.tracks:
                if int(track['position']) not in selected_positions:
                    records[str(track['position'])]['status'] = 'not_selected'
            return self.summary(records)
        if self.api is None:
            raise ValueError('API é obrigatória para download')
        if self.matcher is None:
            from matching import playlist_candidates
            self.matcher = lambda track, responses: playlist_candidates(
                track, responses, self.format_preference)
        saved_path = self.root / 'progresso.json'
        if saved_path.exists():
            saved = json.loads(saved_path.read_text(encoding='utf-8'))
            for key, record in saved['tracks'].items():
                if key not in records or record_identity(record) != record_identity(records[key]):
                    raise ValueError('Playlist mudou; progresso não corresponde')
                records[key] = record
        seed_path = self.root / 'primeiro_download.json'
        if seed_path.exists():
            seed = json.loads(seed_path.read_text(encoding='utf-8'))
            key = str(seed['position'])
            if key in records and not records[key].get('batch_id'):
                record = records[key]
                record.update(seed)
                record['candidate'] = self.compact(seed['candidate'])
                record['candidate']['search_id'] = seed['search_id']
                record['status'] = 'queued'
                record['enqueue_confirmed'] = True  # Parent already queued this exact seed batch.
                record['download_verified'] = False  # Revalidate, don't trust the flag.
        for record in records.values():
            if record['status'] == 'dry_run':
                record['status'] = 'pending'
        self.records = records
        self.save()
        for track in selected:
            if self.stop_requested():
                break
            record = records[str(track['position'])]
            if track.get('excluded') or track.get('removed_from_source'):  # excluída no painel / saiu da playlist
                record['skip_download'] = True
                record['removed_by_user' if track.get('excluded') else 'removed_from_source'] = True
                if record['status'] != 'completed_verified':
                    record['status'] = 'skipped_by_user'
                continue
            if record.get('exists_in_other_library'):
                record['skip_download'] = True
                if record['status'] != 'completed_verified':
                    record['status'] = 'exists_in_other_library'
                continue
            if record.get('skip_download'):
                if record['status'] != 'completed_verified':
                    record['status'] = 'skipped_by_user'
                continue
            if track.get('version_requires_review'):
                record['status'] = 'needs_review'
                continue
            if record.get('batch_id'):
                self.poll(track, record)
                if record.get('batch_id') or record['status'] != 'ready_pending':
                    continue   # só segue quando trocou de usuário (fila parada): enfileira o próximo já
            if record['status'] == 'pending':
                try:
                    pool = self.find_candidates(track)
                except Exception as exc:
                    if self.soulseek_offline():
                        # A conta caiu (outro programa entrou com ela, rede...). Não é erro da
                        # faixa: ela continua "pendente" e o lote para; o painel retoma quando
                        # a conta voltar, em vez de marcar a lista inteira como erro.
                        record.pop('error_type', None)
                        self.disconnected = True
                        self.save()
                        break
                    record['status'] = 'search_error'
                    record['error_type'] = type(exc).__name__
                    self.save()
                    continue
                record['candidates'] = pool
                if not pool:
                    record['status'] = 'notfound'
                    self.save()
                    continue
                record['status'] = 'ready_pending'
            self.poll_active(selected)
            self.fill_slots(selected)
        deadline = self.clock() + self.max_wait
        next_login_check = self.clock() + 60
        while self.clock() < deadline and not self.stop_requested() and not self.disconnected:
            if self.clock() >= next_login_check:
                # Conta caiu durante a espera (Mac dormiu, outro programa...): encerra a rodada para
                # o painel reconectar, em vez de esperar até o fim do prazo.
                next_login_check = self.clock() + 60
                if self.soulseek_offline():
                    self.disconnected = True
                    break
            self.poll_active(selected)
            self.fill_slots(selected)
            if not any(self.active(records[str(t['position'])]) and
                       records[str(t['position'])]['status'] != 'queued_pending' for t in selected):
                break
            self.sleep(min(2, max(0, deadline - self.clock())))
        for track in selected:
            record = records[str(track['position'])]
            if self.active(record):
                record['status'] = 'queued_pending'
        self.save()
        return self.summary(records)

    def soulseek_offline(self):
        check = getattr(self.api, 'logged_in', None)
        return bool(check) and check() is False

    def stop_requested(self):
        # Um pedido do painel (editar/excluir ou rebuscar agora) encerra a rodada para ser aplicado logo.
        return (self.stopped or (self.root / 'PARAR').exists() or (self.root / EDIT_REQUEST_FILE).exists()
                or (self.root / RETRY_REQUEST_FILE).exists())

    @staticmethod
    def active(record):
        return bool(record.get('batch_id')) and record['status'] in (
            'queued', 'downloading', 'queued_pending', 'enqueue_intent', 'enqueue_unknown')

    def poll_active(self, selected):
        for track in selected:
            record = self.records[str(track['position'])]
            if self.active(record) and record['status'] != 'queued_pending':
                self.poll(track, record)

    def fill_slots(self, selected):
        for track in selected:
            record = self.records[str(track['position'])]
            while record['status'] == 'ready_pending' and not self.stop_requested():
                if sum(self.active(r) for r in self.records.values()) >= self.max_outstanding:
                    return
                attempted = {(a['candidate']['username'], a['candidate']['filename']) for a in record.get('attempts', [])}
                remaining = [c for c in record['candidates']
                             if c['format'].upper() in self.format_preference
                             and (c['username'], c['filename']) not in attempted]
                if record.get('usuarios_parados'):   # quem deixou a fila parada fica por último (ordem estável)
                    stalled = stalled_users(record, self.clock())
                    remaining.sort(key=lambda c: c['username'] in stalled)
                safe = [c for c in remaining if not self.source_path(track, c).exists() and
                        not self.source_path(track, c).is_symlink()]
                if remaining and not safe:
                    record['status'] = record.get('last_failure_status', 'local_conflict')
                    break
                remaining = safe
                if not remaining or len(attempted) >= 4:
                    record['status'] = record.get('last_failure_status', 'transfer_failed')
                    break
                record['candidate'] = remaining[0]
                record['batch_id'] = str(uuid.uuid4())
                record['status'] = 'enqueue_intent'
                record['last_progress_at'] = self.clock()
                record['bytes_transferred'] = 0
                record.setdefault('attempts', []).append({'batch_id': record['batch_id'], 'candidate': record['candidate']})
                self.save()  # Durable intent BEFORE the side effect.
                try:
                    batch = self.api.enqueue(record['candidate'], record['candidate']['search_id'],
                                             track, batch_id=record['batch_id'])
                except Exception as exc:
                    record['status'] = 'enqueue_unknown'
                    record['error_type'] = type(exc).__name__
                    self.save()
                    break
                record['status'] = 'queued'
                record['enqueue_confirmed'] = True
                self.apply_batch(track, record, batch)
                self.save()

    def fail_candidate(self, record, status, reason):
        record['download_verified'] = False
        record['last_failure_status'] = status
        record.setdefault('errors', []).append({'phase': status, 'reason': reason})
        record['status'] = 'ready_pending' if record.get('candidates') else status

    def save(self):
        snapshot = self.summary(self.records)
        snapshot['updated_at'] = self.clock()
        atomic_json(self.root / 'progresso.json', snapshot)
        buffer = io.StringIO(newline='')
        fields = ['position', 'spotify_id'] + (['source_id'] if any('source_id' in r for r in self.records.values()) else []) + ['status', 'download_verified', 'converted', 'final_path',
                  'exists_in_other_library', 'skip_download', 'external_library_source', 'external_library_rows']
        writer = csv.DictWriter(buffer, fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(self.records.values())
        path = self.root / 'relatorio.csv'
        temporary = path.with_suffix('.csv.tmp')
        with temporary.open('w', encoding='utf-8', newline='') as stream:
            stream.write(buffer.getvalue())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)

    @staticmethod
    def compact(candidate):
        return {key: value for key, value in candidate.items() if key != 'peer'}

    def find_candidates(self, track):
        artists = track.get('artists') or []
        artist = artists[0]['name'] if artists else track.get('artists_display', '').split(',')[0].strip()
        title = re.sub(r'\s+-\s+Original$', '', track['title'], flags=re.I)
        base_query = (artist + ' ' + title).strip()
        prefix = self.root / 'buscas' / f"{track['position']:03d}"
        pool = []
        complete = True
        query_suffix = {'MP3': 'mp3 320', 'WAV': 'wav', 'FLAC': 'flac',
                        'AIFF': 'aiff', 'ALAC': 'alac'}

        used_queries = []
        self._responses_by_query = {}   # buscas de reserva e nomes alternativos reaproveitam respostas idênticas

        def batch(query, attempt, expected_format=None):
            nonlocal complete
            used_queries.append(query)
            attempt_prefix = Path(str(prefix) + f'-attempt{attempt}')
            caches = [prefix, attempt_prefix] if attempt == 1 else [attempt_prefix]
            result = None
            for cache in caches:
                state_path = Path(str(cache) + '-state.json')
                response_path = Path(str(cache) + '-responses.json')
                if state_path.exists() and response_path.exists():
                    state = json.loads(state_path.read_text(encoding='utf-8'))
                    request_path = Path(str(cache) + '-request.json')
                    request_matches = True
                    if self.search_query_strategy == 'broad_core_title':
                        if not request_path.exists():
                            request_matches = False
                        else:
                            cached_request = json.loads(request_path.read_text(encoding='utf-8'))
                            request_matches = cached_request.get('searchText') == query
                    if state.get('isComplete') and request_matches:
                        result = {'id': state['id'], 'state': state,
                                  'responses': json.loads(response_path.read_text(encoding='utf-8'))}
                        break
            if result is None:
                result = self.api.search(query, attempt_prefix, sleep=self.sleep,
                                         response_limit=self.search_response_limit)
            if result['state'].get('isComplete'):
                self._responses_by_query[query] = result
            complete = complete and bool(result['state'].get('isComplete'))
            if complete:
                pool.extend(dict(self.compact(c), search_id=result['id'])
                            for c in self.matcher(track, result['responses'])
                            if (expected_format is None or c['format'].upper() == expected_format)
                            and c['format'].upper() in self.format_preference)

        if self.search_query_strategy in ('broad_core_title', 'broad_artist_core'):
            queries = build_search_queries(track)
            if not queries:
                raise ValueError('Não foi possível montar termos de busca')
            if self.search_query_strategy == 'broad_artist_core':
                queries = queries[:1]
            for attempt, query in enumerate(queries, start=1):
                if not complete:
                    break
                batch(query, attempt)
        else:
            for attempt, format_name in enumerate(self.format_preference, start=1):
                if not complete:
                    break
                suffix = query_suffix[format_name]
                batch(base_query + ' ' + suffix, attempt, format_name)
        if not complete:
            raise RuntimeError('Busca não concluiu; fallback de qualidade bloqueado')
        tiers = {name: i for i, name in enumerate(self.format_preference)}
        pool.sort(key=lambda c: (tiers[c['format'].upper()], c['rank']))
        unique = {}
        for candidate in pool:
            unique.setdefault((candidate['username'], candidate['filename'], candidate['size']), candidate)
        result = list(unique.values())
        # Só em playlists criadas com os critérios novos (as antigas seguem como sempre).
        # Vídeo do YouTube: o título é escrito à mão, então o nome do catálogo vem logo depois do
        # original; no Spotify o nome já é o da gravadora e o catálogo fica por último.
        steps = [('buscas_extras', lambda: self.extra_searches(track, used_queries)),
                 ('nomes_alternativos', lambda: self.alternative_names(track))]
        if track.get('source') == 'youtube':
            steps.reverse()
        for flag, step in steps:
            if not result and self.criteria.get(flag) is True:
                result = step()
        return result

    def search_and_match(self, match_track, query, tag, **mark):
        """Uma busca a mais no Soulseek (com cache conferido pelo texto) e o matching."""
        prefix = self.root / 'buscas' / f"{match_track['position']:03d}-{tag}"
        paths = [Path(str(prefix) + suffix) for suffix in ('-state.json', '-responses.json', '-request.json')]
        cache = getattr(self, '_responses_by_query', None)
        if cache is None:
            cache = self._responses_by_query = {}
        result = cache.get(query)   # mesma busca já feita nesta rodada: não pergunta de novo ao Soulseek
        if result is None and all(path.exists() for path in paths):
            state = json.loads(paths[0].read_text(encoding='utf-8'))
            if state.get('isComplete') and json.loads(paths[2].read_text(encoding='utf-8')).get('searchText') == query:
                result = {'id': state['id'], 'state': state,
                          'responses': json.loads(paths[1].read_text(encoding='utf-8'))}
        if result is None:
            result = self.api.search(query, prefix, sleep=self.sleep, response_limit=self.search_response_limit)
        if not result['state'].get('isComplete'):
            return []
        cache[query] = result
        found = [dict(self.compact(c), search_id=result['id'], **mark)
                 for c in self.matcher(match_track, result['responses'])
                 if c['format'].upper() in self.format_preference]
        tiers = {name: i for i, name in enumerate(self.format_preference)}
        found.sort(key=lambda c: (tiers[c['format'].upper()], c['rank']))
        unique = {}
        for candidate in found:
            unique.setdefault((candidate['username'], candidate['filename'], candidate['size']), candidate)
        return list(unique.values())

    def extra_searches(self, track, used_queries):
        """Buscas de reserva: sem pontuação, título curto, segundo artista."""
        import nomes_alternativos
        for index, query in enumerate(nomes_alternativos.fallback_queries(track, used_queries), start=1):
            found = self.search_and_match(track, query, f'extra{index}')
            if found:
                return found
        return []

    def alternative_names(self, track):
        """Nomes de catálogo (Deezer, MusicBrainz, Discogs), cada um validado no Soulseek."""
        import nomes_alternativos
        alternatives = track.get('alternativas')
        if alternatives is None:   # consulta os catálogos uma vez por faixa
            try:
                alternatives = (self.alternatives or nomes_alternativos.suggest)(track)
            except Exception:
                alternatives = []
            track['alternativas'] = alternatives
            track['alternativas_consultadas_em'] = self.clock()
            self.persist_track(track)
        found = []
        for index, alternative in enumerate(alternatives[:nomes_alternativos.MAX_ALTERNATIVES]):
            if not nomes_alternativos.plausible(alternative, track):
                alternative['verificada'] = False   # sugestão guardada por uma regra mais antiga: não usa
                continue
            found = self.search_and_match(alternative_track(track, alternative), nomes_alternativos.query_for(alternative),
                                          f'alt{index + 1}', reading='alternativa', alternativa=index)
            alternative['verificada'] = bool(found)
            if found:
                break
        if alternatives:
            self.persist_track(track)
        return found

    def persist_track(self, track):
        """Grava no playlist.json o que a faixa aprendeu (nomes alternativos). Roda com o lock."""
        path = self.root / 'playlist.json'
        try:
            catalog = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        for index, item in enumerate(catalog.get('tracks') or []):
            if item.get('position') == track['position']:
                catalog['tracks'][index] = track
                atomic_json(path, catalog)
                return

    def poll(self, track, record):
        try:
            try:
                batch = self.api.batch(record['batch_id'])
            except ApiError as exc:
                if exc.status != 404 or record.get('enqueue_confirmed') or self.stop_requested():
                    raise
                # The durable UUID was never confirmed. Replay only after definite absence.
                batch = self.api.enqueue(record['candidate'], record['candidate']['search_id'],
                                         track, batch_id=record['batch_id'])
            record['enqueue_confirmed'] = True
        except Exception as exc:
            record['status'] = 'queued_pending'
            record['download_verified'] = False
            record['error_type'] = type(exc).__name__
            self.save()
            return
        self.apply_batch(track, record, batch)
        self.save()

    def switch_user(self, track, record):
        """Fila remota parada sem nenhum byte e outro usuário com o arquivo: cancela e
        passa para o próximo candidato. Devolve True se trocou."""
        stuck = record['candidate'].get('username')
        attempted = {(a['candidate']['username'], a['candidate']['filename']) for a in record.get('attempts', [])}
        avoid = stalled_users(record, self.clock()) | {stuck}
        others = [c for c in record.get('candidates') or []
                  if c['format'].upper() in self.format_preference and c['username'] not in avoid
                  and (c['username'], c['filename']) not in attempted]
        cancel = getattr(self.api, 'cancel', None)
        if not others or len(attempted) >= 4 or cancel is None or not record.get('transfer_id'):
            return False
        try:
            cancel(stuck, record['transfer_id'])
        except ApiError as exc:
            if exc.status != 404:
                return False   # não conseguiu cancelar: não arrisca baixar a faixa duas vezes
        except Exception:
            return False
        now = self.clock()
        record.setdefault('usuarios_parados', []).append(
            {'usuario': stuck, 'em': now, 'arquivo': record['candidate'].get('filename')})
        record.setdefault('errors', []).append(
            {'phase': 'fila_parada', 'reason': f'{stuck} sem enviar nada; trocando de usuário'})
        record['trocas_de_usuario'] = int(record.get('trocas_de_usuario') or 0) + 1
        for key in ('batch_id', 'transfer_id', 'transfer_state', 'bytes_transferred', 'enqueue_confirmed',
                    'last_progress_at', 'error_type'):
            record.pop(key, None)
        record['status'] = 'ready_pending'
        return True

    def source_path(self, track, candidate):
        filename = candidate['filename'].replace('\\', '/').rsplit('/', 1)[-1]
        source_dir = self.root.parent / 'Downloads' / self.root.name / f"{track['position']:03d}"
        source = source_dir / filename
        if not filename or filename in ('.', '..') or source.resolve().parent != source_dir.resolve():
            raise ValueError('Arquivo fora do diretório de download')
        return source

    def apply_batch(self, track, record, batch):
        candidate = record['candidate']
        transfers = [t for t in batch.get('transfers', []) if t.get('filename') == candidate['filename']]
        if len(transfers) != 1:
            record['status'] = 'queued_pending'
            return
        transfer = transfers[0]
        record['transfer_id'] = transfer.get('id')
        record['transfer_state'] = transfer.get('state')
        transferred = transfer.get('bytesTransferred', 0)
        if transferred > record.get('bytes_transferred', 0):
            record['last_progress_at'] = self.clock()
        record['bytes_transferred'] = transferred
        state = transfer.get('state', '')
        if any(token in state for token in ('Errored', 'Rejected', 'Cancelled', 'Canceled', 'Failed', 'Aborted', 'TimedOut')) or ('Completed' in state and 'Succeeded' not in state):
            self.fail_candidate(record, 'transfer_failed', state)
            return
        if 'Succeeded' not in state or 'Completed' not in state:
            elapsed = self.clock() - record.setdefault('last_progress_at', self.clock())
            if (not transferred and self.switch_after is not None and elapsed >= self.switch_after
                    and self.switch_user(track, record)):
                return
            record['status'] = 'queued_pending' if elapsed >= self.stall_timeout else 'downloading' if transferred else 'queued'
            return
        source = self.source_path(track, candidate)
        profile = self.criteria['delivery']['portable_copy_profile']
        try:
            kwargs = {'delivery': self.criteria['delivery']} if self.criteria['delivery'].get('output_format') else {}
            result = self.validator.deliver(source, candidate, reading_track(track, candidate), self.output_dir,
                                            profile, existing=record if record.get('final_path') else None, **kwargs)
        except Exception as exc:
            self.fail_candidate(record, 'validation_failed', type(exc).__name__)
            return
        record.update(result)
        record['status'] = 'completed_verified'
        record['download_verified'] = True
        record['acceptance_status'] = 'audio_verified_device_profile_pending'
        record['device_compatibility_verified'] = False
        record['verified_at'] = self.clock()
        atomic_json(self.root / 'metadados' / f"{track['position']:03d}.json", record)


def main(argv=None, api_factory=None):
    parser = argparse.ArgumentParser(description='Lote finito slskd; padrão offline, sem downloads.')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--positions', type=int, nargs='+')
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error('--limit deve ser positivo')
    if args.positions is not None and any(position < 1 for position in args.positions):
        parser.error('--positions deve conter posições positivas')
    try:
        tracks = json.loads((args.root / 'playlist.json').read_text(encoding='utf-8'))['tracks']
        criteria = json.loads((args.root / 'criterios_busca.json').read_text(encoding='utf-8'))
        if args.download and criteria.get('automatic_download_enabled') is not True:
            raise PermissionError('Downloads não autorizados em criterios_busca.json')
        api = (api_factory or make_local_api)() if args.download else None
        result = Runner(args.root, tracks, criteria, api=api).run(
            download=args.download, limit=args.limit, positions=args.positions)
        print(json.dumps({k: v for k, v in result.items() if k != 'tracks'}, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print('Runner interrompido: ' + type(exc).__name__ + '; consulte os estados locais.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
