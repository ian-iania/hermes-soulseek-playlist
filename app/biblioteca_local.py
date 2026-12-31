"""Já tenho no computador? Confere as faixas de uma playlist com os arquivos do Mac.

Quando uma playlist entra (importação ou "Atualizar lista") ou quando o usuário
pede ("Conferir no computador"), o app varre as pastas de música e procura cada
faixa com as MESMAS regras usadas para aceitar um arquivo do Soulseek:

- nome do arquivo = título e versão exatos (com ou sem o artista e o número da
  faixa na frente), e o artista principal em algum ponto do caminho
  (``matching.py``);
- duração dentro da tolerância da faixa (6 s, ou a do vídeo do YouTube);
- qualidade conferida no arquivo de verdade (``AudioValidator.validate``):
  WAV/AIFF/FLAC/ALAC com 16 bits e 44,1 kHz ou mais, ou MP3 320 CBR em todos
  os quadros, e só os formatos aceitos pela playlist.

Achou: a faixa fica como ``exists_in_other_library`` com ``skip_download`` e o
caminho do arquivo (``local_path``); o runner já pula essas faixas sem buscar
nem baixar. Achou só em qualidade menor (MP3 192, AAC...): nada muda, a faixa é
baixada, e o painel avisa ("no computador só em MP3 192 kbps").

Nunca apaga, move ou altera arquivos do usuário: só lê. Faixas prontas, em
andamento ou excluídas não são tocadas. A varredura (parte demorada) acontece
antes do lock; as marcas são gravadas com o lock da playlist.
"""

import json
import os
import re
import subprocess
import time
from collections import Counter
from pathlib import Path

import matching
from runner import AudioValidator, Runner, atomic_json, single_instance, track_identity

CONFIG_PATH = Path.home() / 'Library' / 'Application Support' / 'soulseek-playlist' / 'biblioteca.json'
DEFAULT_FOLDERS = (Path.home() / 'Music',)
SOURCE = 'computador'          # external_library_source das marcas feitas aqui
AUDIO_FORMATS = {'wav': 'WAV', 'flac': 'FLAC', 'aif': 'AIFF', 'aiff': 'AIFF', 'm4a': 'ALAC', 'mp3': 'MP3'}
# Pacotes do macOS e bibliotecas de outros apps: nunca entra (podem ter centenas de milhares de arquivos).
SKIP_SUFFIXES = ('.app', '.musiclibrary', '.photoslibrary', '.tvlibrary', '.imovielibrary', '.fcpbundle',
                 '.logicx', '.band', '.bundle', '.framework', '.plugin', '.vst', '.vst3', '.component')
MAX_FILES = 300_000            # teto de arquivos de áudio vistos numa conferência
MAX_SECONDS = 300              # teto de tempo da varredura (HD externo com backup é lento)
TRACK_NUMBER = re.compile(r'^\d{1,3}\s+(?=\S)')
MAX_COPIES = 5                 # caminhos guardados por faixa (o melhor primeiro)
# Estados em que a faixa ainda vai ser buscada e pode ser trocada por "já tenho".
ELIGIBLE = {'pending', 'dry_run', 'notfound', 'search_error', 'transfer_failed', 'validation_failed',
            'local_conflict', 'not_selected', 'ready_pending'}


# Configuração ---------------------------------------------------------------

def load_config(path=None):
    """{'ativo': bool, 'pastas': [caminhos]}. Sem arquivo: ligado, com ~/Music."""
    path = Path(path or CONFIG_PATH)
    config = {'ativo': True, 'pastas': [str(folder) for folder in DEFAULT_FOLDERS]}
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return config
    if isinstance(saved, dict):
        if isinstance(saved.get('ativo'), bool):
            config['ativo'] = saved['ativo']
        if isinstance(saved.get('pastas'), list):
            config['pastas'] = [str(p) for p in saved['pastas'] if isinstance(p, str) and Path(p).is_absolute()]
    return config


def save_config(config, path=None):
    path = Path(path or CONFIG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, {'ativo': bool(config['ativo']), 'pastas': list(config['pastas'])})
    return config


def change_config(action, value=None, path=None):
    """Pedido do painel: adicionar/remover uma pasta ou ligar/desligar a conferência."""
    config = load_config(path)
    if action == 'ativo':
        if not isinstance(value, bool):
            raise ValueError('Informe ativo: true ou false.')
        config['ativo'] = value
    elif action in ('adicionar', 'remover'):
        if not isinstance(value, str) or not value.strip():
            raise ValueError('Informe a pasta.')
        folder = Path(value.strip()).expanduser()
        if not folder.is_absolute():
            raise ValueError('Use o caminho completo da pasta.')
        text = str(folder).rstrip('/') or '/'
        if action == 'adicionar':
            if folder.is_symlink() or not folder.is_dir():
                raise ValueError('Pasta não encontrada: ' + text)
            if not _present(folder):
                raise ValueError('O macOS não deixa este usuário ler a pasta ' + text + '. Se ela é de outro usuário do Mac, '
                                 'copie as músicas para /Users/Shared ou para um HD externo e escolha essa pasta.')
            if text not in config['pastas']:
                config['pastas'].append(text)
        else:
            config['pastas'] = [p for p in config['pastas'] if p != text]
    else:
        raise ValueError('Ação desconhecida')
    return save_config(config, path)


def _present(folder):
    try:
        return Path(folder).is_dir() and os.access(folder, os.R_OK | os.X_OK)
    except OSError:   # disco com problema ou sem permissão
        return False


def missing_folders(config):
    """Pastas da configuração que não estão acessíveis agora (HD desconectado, pasta renomeada)."""
    return [folder for folder in config['pastas'] if not _present(folder)]


def _unreachable(path, missing):
    """O arquivo está num lugar que não dá para olhar agora? Então não dá para dizer que ele sumiu."""
    path = Path(path)
    if any(Path(folder) in path.parents for folder in missing):
        return True
    return path.parts[1:2] == ('Volumes',) and len(path.parts) > 3 and not _present(Path(*path.parts[:3]))


def playlist_folders(base):
    """Pastas de entrega de todas as playlists (sempre conferidas: são músicas que o app já baixou)."""
    found = []
    base = Path(base)
    if not base.is_dir():
        return found
    for root in sorted(base.iterdir()):
        try:
            criteria = json.loads((root / 'criterios_busca.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        output = criteria.get('output_dir') if isinstance(criteria, dict) else None
        folder = Path(output) if output and Path(output).is_absolute() else root / 'Prontas para Rekordbox'
        if folder.is_dir() and str(folder) not in found:
            found.append(str(folder))
    return found


def folders_to_scan(base, config):
    """Pastas da configuração + pastas de entrega, sem repetir pastas que já estão dentro de outra.

    Compara pelo caminho real (no macOS /var é um atalho para /private/var), mas devolve o
    caminho como o usuário o conhece: é ele que aparece no painel e no "Mostrar no Finder"."""
    unique = {}
    for text in list(config['pastas']) + playlist_folders(base):
        folder = Path(os.path.abspath(text))
        if folder.is_dir() and not folder.is_symlink():
            unique.setdefault(folder.resolve(), folder)
    chosen = []
    for real in sorted(unique, key=lambda f: len(f.parts)):
        if not any(real == top or top in real.parents for top in chosen):
            chosen.append(real)
    return [unique[real] for real in chosen]


def excluded_folders(base):
    """Nunca conta como "já tenho": downloads crus (ainda não validados) e incompletos do slskd."""
    base = Path(base).resolve()
    return {base / 'Downloads', base / 'Incompletos'}


# Varredura ------------------------------------------------------------------

def scan(folders, excluded=(), clock=time.monotonic, max_files=MAX_FILES, max_seconds=MAX_SECONDS):
    """Índice título-do-arquivo -> [(caminho, caminho relativo com a pasta de cima)].

    Só lê nomes (rápido): o áudio é conferido depois, apenas nos arquivos que
    casam com alguma faixa. Não segue links simbólicos nem entra em pacotes."""
    excluded = {Path(p).resolve() for p in excluded}
    index, files, start, complete = {}, 0, clock(), True
    for top in folders:
        top = Path(top)
        for current, dirs, names in os.walk(top, followlinks=False):
            here = Path(current)
            dirs[:] = sorted(d for d in dirs if not d.startswith('.') and not d.lower().endswith(SKIP_SUFFIXES)
                             and (here / d).resolve() not in excluded)
            for name in names:
                if name.startswith('.') or name.rsplit('.', 1)[-1].casefold() not in AUDIO_FORMATS:
                    continue
                if name.rsplit('.', 1)[0].endswith('.partial'):
                    continue   # arquivo pela metade de uma entrega do app
                path = here / name
                if path.is_symlink():
                    continue
                files += 1
                relative = top.name + '/' + str(path.relative_to(top))
                entry = (str(path), relative)
                keys = {matching._filename_title(name)}
                # Apple Music/iTunes: "03 Título.m4a" dentro de Artista/Álbum (número sem separador).
                bare = TRACK_NUMBER.sub('', name)
                if bare != name:
                    keys.add(matching._filename_title(bare))
                for key in keys:
                    index.setdefault(key, []).append(entry)
                if files >= max_files or clock() - start > max_seconds:
                    return index, {'arquivos': files, 'completa': False}
    return index, {'arquivos': files, 'completa': complete}


# Comparação -----------------------------------------------------------------

def _artist_names(track):
    names = [matching._title(a['name']) for a in (track.get('artists') or []) if a.get('name')]
    if not names:
        names = [matching._title(a) for a in str(track.get('artists_display') or '').split(',') if a.strip()]
    return [name for name in names if name]


def readings(track):
    """A faixa e, para títulos de vídeo, a leitura com artista e título invertidos."""
    result = [track]
    flipped = matching.alternate_track(track)
    if flipped is not None:
        result.append(flipped)
    return result


def name_matches(track, index):
    """Arquivos cujo nome casa com a faixa pelas regras do matching: [(caminho, leitura)]."""
    found, seen = [], set()
    for reading in readings(track):
        names = _artist_names(reading)
        if not names or not reading.get('title'):
            continue
        keys = [prefix + target for target in matching.accepted_titles(reading)
                for prefix in [''] + [' '.join(names[:n]) + ' ' for n in range(1, len(names) + 1)]]
        for key in keys:
            for path, relative in index.get(key, ()):
                if path in seen or (' ' + names[0] + ' ') not in (' ' + matching._title(relative) + ' '):
                    continue
                seen.add(path)
                found.append((path, reading))
    return found


def _quality_label(validator, path, fmt):
    """Por que o arquivo não serve, em poucas palavras ("MP3 192 kbps", "AAC (com perda)")."""
    try:
        data = validator.probe(path)
        stream = next(s for s in data.get('streams', []) if s.get('codec_type') == 'audio')
    except Exception:
        return 'qualidade não confirmada'
    codec = str(stream.get('codec_name') or '')
    if codec == 'mp3':
        rate = int(float(stream.get('bit_rate') or data.get('format', {}).get('bit_rate') or 0)) // 1000
        return f'MP3 {rate} kbps' if rate and rate < 320 else 'MP3 com taxa variável (não é 320 CBR)'
    if not (codec.startswith('pcm_') or codec in ('flac', 'alac')):
        return (codec.upper() or fmt) + ' (com perda)'
    bits = int(stream.get('bits_per_raw_sample') or stream.get('bits_per_sample') or 0)
    rate = int(stream.get('sample_rate') or 0)
    if bits and rate:
        return f'{fmt} {bits} bits / {rate / 1000:g} kHz (abaixo de 16 bits / 44,1 kHz)'
    return f'{fmt} que não passou na conferência'


def evaluate(path, track, formats, validator, cache=None):
    """('ok', formato) | ('inferior', motivo) | None (não é esta faixa ou não deu para ler)."""
    key = (path, track.get('duration_ms'), track.get('duration_tolerance_ms'))
    if cache is not None and key in cache:
        return cache[key]
    fmt = AUDIO_FORMATS.get(path.rsplit('.', 1)[-1].casefold())
    result = None
    try:
        size = Path(path).stat().st_size
        validator.validate(path, {'format': fmt, 'size': size}, track)
        result = ('ok', fmt) if fmt in formats else ('inferior', f'{fmt} (formato não aceito nesta playlist)')
    except ValueError as exc:
        message = str(exc)
        if not ('Duração' in message or 'Tamanho' in message or 'fluxo de áudio' in message):
            result = ('inferior', _quality_label(validator, path, fmt))
    except (OSError, subprocess.SubprocessError):
        result = None   # arquivo ilegível ou ffmpeg ausente: não marca nada
    if cache is not None:
        cache[key] = result
    return result


def match_track(track, index, formats, validator, cache=None):
    """{'ok': [cópias aceitas, a melhor primeiro], 'inferior': {'path', 'motivo'} ou None}."""
    if track.get('version_requires_review') or not matching._positive(track.get('duration_ms')):
        return {'ok': [], 'inferior': None}
    order = {name: i for i, name in enumerate(formats)}
    accepted, lower = [], None
    for path, reading in name_matches(track, index):
        result = evaluate(path, reading, formats, validator, cache)
        if result is None:
            continue
        if result[0] == 'ok':
            accepted.append({'path': path, 'format': result[1]})
        elif lower is None:
            lower = {'path': path, 'motivo': result[1]}
    accepted.sort(key=lambda copy: (order.get(copy['format'], 99), copy['path']))
    return {'ok': accepted[:MAX_COPIES], 'inferior': lower}


# Estado da playlist ---------------------------------------------------------

def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def eligible(track, record):
    """A faixa pode ser conferida (e trocada por "já tenho")?"""
    if track.get('excluded') or track.get('removed_from_source') or track.get('version_requires_review'):
        return False
    if record is None:
        return True
    if record.get('local_ignored') or Runner.active(record):
        return False
    if record.get('status') == 'exists_in_other_library':
        return record.get('external_library_source') == SOURCE   # só as marcas feitas aqui são refeitas
    return record.get('status', 'pending') in ELIGIBLE and not record.get('skip_download')


def _formats(criteria):
    try:
        return matching.format_order((criteria or {}).get('format_preference'))
    except ValueError:
        return matching.format_order(None)


def _clear_mark(record):
    for key in ('exists_in_other_library', 'skip_download', 'external_library_source', 'local_path',
                'local_format', 'local_copies', 'local_checked_at'):
        record.pop(key, None)


def check(root, base=None, config_path=None, validator=None, now=None, positions=None, folders=None,
          clock=time.monotonic):
    """Confere a playlist com o computador e grava as marcas. Devolve o resumo para o painel.

    RuntimeError se uma rodada de downloads estiver em andamento nesta playlist."""
    root = Path(root)
    base = Path(base) if base else root.parent
    now = time.time() if now is None else now
    config = load_config(config_path)
    if folders is None:
        if not config['ativo']:
            return {'ativo': False, 'conferidas': 0, 'ja_tenho': 0, 'qualidade_menor': 0, 'voltaram_para_busca': 0}
        folders = folders_to_scan(base, config)
    catalog = _read(root / 'playlist.json', {}) or {}
    criteria = _read(root / 'criterios_busca.json', {}) or {}
    progress = _read(root / 'progresso.json', None)
    records = (progress or {}).get('tracks') if isinstance(progress, dict) else None
    wanted = {int(p) for p in positions} if positions is not None else None
    tracks = [t for t in catalog.get('tracks') or []
              if (wanted is None or int(t['position']) in wanted)
              and eligible(t, (records or {}).get(str(t['position'])))]
    summary = {'ativo': True, 'conferidas': len(tracks), 'ja_tenho': 0, 'qualidade_menor': 0,
               'voltaram_para_busca': 0, 'arquivos_no_computador': 0, 'varredura_completa': True,
               'pastas': [str(f) for f in folders], 'pastas_ausentes': missing_folders(config),
               'faltavam': sum((records or {}).get(str(t['position']), {}).get('external_library_source') != SOURCE
                               for t in tracks), 'achadas_agora': 0}
    if not tracks:
        return summary
    # Parte demorada, sem o lock: varrer e conferir o áudio dos arquivos que casam pelo nome.
    index, stats = scan(folders, excluded_folders(base), clock=clock)
    summary.update(arquivos_no_computador=stats['arquivos'], varredura_completa=stats['completa'])
    validator = validator or AudioValidator()
    formats, cache = _formats(criteria), {}
    results = {int(t['position']): match_track(t, index, formats, validator, cache) for t in tracks}
    with single_instance(root):
        catalog = _read(root / 'playlist.json', catalog) or catalog   # relidos com o lock
        progress = _read(root / 'progresso.json', None)
        records = (progress or {}).get('tracks') if isinstance(progress, dict) else None
        records = dict(records or {})
        changed = False
        for track in catalog.get('tracks') or []:
            position = int(track['position'])
            if position not in results:
                continue
            key = str(position)
            record = records.get(key)
            if not eligible(track, record):
                continue   # mudou enquanto varria (por exemplo, entrou na fila)
            found = results[position]
            if record is None and not (found['ok'] or found['inferior']):
                continue
            if record is None:
                field, value = track_identity(track)
                record = records[key] = {'position': position, field: value, 'status': 'pending'}
            had_mark = record.get('external_library_source') == SOURCE
            if found['ok']:
                best = found['ok'][0]
                record.update(exists_in_other_library=True, skip_download=True, status='exists_in_other_library',
                              external_library_source=SOURCE, local_path=best['path'], local_format=best['format'],
                              local_copies=[copy['path'] for copy in found['ok']], local_checked_at=now)
                for stale in ('next_retry_at', 'retry_exhausted', 'local_lower_quality', 'error_type'):
                    record.pop(stale, None)
                summary['ja_tenho'] += 1
                summary['achadas_agora'] += not had_mark
            else:
                path = record.get('local_path') or ''
                if had_mark and (_unreachable(path, summary['pastas_ausentes'])
                                 or (not stats['completa'] and Path(path).is_file())):
                    summary['ja_tenho'] += 1   # HD desconectado ou varredura cortada: a marca fica
                    continue
                if had_mark:   # o arquivo sumiu ou mudou: volta para a busca
                    _clear_mark(record)
                    record['status'] = 'pending'
                    summary['voltaram_para_busca'] += 1
                if found['inferior']:
                    record['local_lower_quality'] = dict(found['inferior'], em=now)
                    summary['qualidade_menor'] += 1
                else:
                    record.pop('local_lower_quality', None)
            changed = True
        if changed:
            if not isinstance(progress, dict):
                progress = {'schema_version': 1}
            progress['tracks'] = records
            progress['total'] = len(catalog.get('tracks') or [])
            progress['counts'] = dict(Counter(r.get('status') for r in records.values()))
            progress['updated_at'] = now
            atomic_json(root / 'progresso.json', progress)
        catalog['local_library_check'] = {k: summary[k] for k in
                                          ('conferidas', 'ja_tenho', 'qualidade_menor', 'voltaram_para_busca',
                                           'arquivos_no_computador', 'varredura_completa')}
        catalog['local_library_check']['em'] = now
        atomic_json(root / 'playlist.json', catalog)
    return summary


def _record(root, position):
    progress = _read(Path(root) / 'progresso.json', {}) or {}
    return progress, (progress.get('tracks') or {}).get(str(position))


def local_path(root, position):
    """Caminho do arquivo que o app achou no computador para esta faixa (só o que ele mesmo gravou)."""
    _, record = _record(root, position)
    path = (record or {}).get('local_path') if (record or {}).get('external_library_source') == SOURCE else None
    if not path or not Path(path).is_file():
        raise LookupError('O arquivo não está mais nesse lugar. Clique em "Conferir no computador" para procurar de novo.')
    return Path(path)


def download_anyway(root, position, now=None):
    """O usuário quer baixar mesmo tendo no computador: tira a marca e não volta a marcar esta faixa."""
    root = Path(root)
    try:
        lock = single_instance(root)
        lock.__enter__()
    except RuntimeError:
        raise ValueError('A playlist está numa rodada de downloads agora. Tente de novo em alguns segundos.') from None
    try:
        progress, record = _record(root, position)
        if not record or record.get('external_library_source') != SOURCE:
            raise ValueError('Esta faixa não está marcada como "já no computador".')
        previous = record.get('local_path')
        _clear_mark(record)
        record.update(status='pending', local_ignored=True, local_ignored_path=previous,
                      local_ignored_at=time.time() if now is None else now)
        progress['counts'] = dict(Counter(r.get('status') for r in progress['tracks'].values()))
        atomic_json(root / 'progresso.json', progress)
    finally:
        lock.__exit__(None, None, None)
    return {'ok': True}


def describe_search(summary):
    """O que a procura das faixas que faltavam encontrou, para "Atualizar lista" e "Conferir no computador"."""
    if not summary or not summary.get('ativo', True):
        return 'A procura no computador está desligada (botão "Biblioteca", no topo).'
    missing, found = summary.get('faltavam', 0), summary.get('achadas_agora', 0)
    if not missing:
        parts = ['Nenhuma faixa em falta para procurar no computador.']
    else:
        parts = [f"Procurei no computador {missing} faixa(s) que faltava(m), entre {summary.get('arquivos_no_computador', 0)} "
                 'arquivos de música: ' + (f'achei {found}.' if found else 'não achei nenhuma.')]
    if summary.get('qualidade_menor'):
        parts.append(f"{summary['qualidade_menor']} existe(m) só em qualidade menor e continua(m) na busca.")
    if summary.get('voltaram_para_busca'):
        parts.append(f"{summary['voltaram_para_busca']} não está(ão) mais no computador e voltou(aram) para a busca.")
    if summary.get('pastas_ausentes'):
        parts.append('Não consegui olhar: ' + ', '.join(summary['pastas_ausentes']) + ' (HD desconectado ou sem permissão?).')
    if not summary.get('varredura_completa', True):
        parts.append('São arquivos demais para uma vez só: a procura parou no limite. Escolha pastas menores em "Biblioteca".')
    return ' '.join(parts)


def describe(summary):
    """Uma frase para o usuário."""
    if not summary or not summary.get('ativo', True):
        return ''
    def count(n, one, many):
        return f'{n} ' + (one if n == 1 else many)
    parts = []
    if summary.get('ja_tenho'):
        parts.append(count(summary['ja_tenho'], 'faixa já está no seu computador e não será baixada',
                           'faixas já estão no seu computador e não serão baixadas'))
    if summary.get('qualidade_menor'):
        parts.append(count(summary['qualidade_menor'], 'está no computador só em qualidade menor e será baixada',
                           'estão no computador só em qualidade menor e serão baixadas'))
    if summary.get('voltaram_para_busca'):
        parts.append(count(summary['voltaram_para_busca'], 'não está mais no computador e voltou para a busca',
                           'não estão mais no computador e voltaram para a busca'))
    if not parts:
        return 'Nenhuma destas faixas está no seu computador.' if summary.get('conferidas') else ''
    return '; '.join(parts) + '.'
