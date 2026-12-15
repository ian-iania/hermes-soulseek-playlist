"""Excluir uma playlist inteira do app e, se o usuário quiser, os arquivos dela no disco.

Ação destrutiva e sem volta, então as regras são estritas:

- só atua em uma pasta que seja filha direta da base e tenha playlist.json; pasta
  que seja link simbólico é recusada;
- arquivos prontos: apaga só o que o próprio app entregou (os caminhos gravados em
  progresso.json: MP3/WAV final e cópia "Sem perda"), cada um conferido como arquivo
  comum, sem link simbólico e dentro da pasta de destino. Arquivos que o usuário
  colocou na mesma pasta ficam; a pasta de destino só é removida se sobrar vazia;
- downloads do slskd: apaga a pasta Downloads/<playlist> da base;
- transferências ainda ativas ou registradas no slskd são canceladas (e removidas da
  fila dele) quando a API está disponível;
- roda com o lock da playlist: durante uma rodada de downloads, nada é feito e o erro
  pede para pausar antes;
- sem "apagar arquivos", os arquivos prontos ficam. Se a pasta de destino estiver
  dentro da pasta da playlist (o padrão antigo), só o resto da pasta é removido.
"""

import json
import os
import shutil
from pathlib import Path

from runner import Runner, single_instance


def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def _inside(child, parent):
    try:
        Path(child).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


def _tree_size(path):
    """(arquivos, bytes) de uma árvore, sem seguir links simbólicos."""
    files = total = 0
    stack = [Path(path)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        files += 1
                        total += entry.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return files, total


def output_dir_of(root, criteria):
    value = (criteria or {}).get('output_dir')
    return Path(value).expanduser() if value else Path(root) / 'Prontas para Rekordbox'


def check_root(base, root):
    base, root = Path(base), Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('A pasta da playlist não é uma pasta comum; nada foi apagado.')
    if root.resolve().parent != base.resolve() or not (root / 'playlist.json').is_file():
        raise ValueError('Esta pasta não é uma playlist do app; nada foi apagado.')


def _delivered_files(root, output_dir):
    """Arquivos entregues registrados no progresso: [(caminho, tipo)], só os que passam nas conferências."""
    progress = (_read(root / 'progresso.json', {}) or {}).get('tracks') or {}
    found, seen = [], set()
    for record in progress.values():
        candidates = [(record.get('final_path'), 'pronta'), ((record.get('lossless_copy') or {}).get('path'), 'sem_perda')]
        for value, kind in candidates:
            if not value or value in seen:
                continue
            seen.add(value)
            path = Path(value)
            if path.is_symlink() or not path.is_file() or not _inside(path, output_dir):
                continue
            found.append((path, kind))
    return found


def plan(base, root):
    """O que seria apagado, para o painel mostrar antes de o usuário confirmar."""
    base, root = Path(base), Path(root)
    check_root(base, root)
    criteria = _read(root / 'criterios_busca.json', {}) or {}
    output_dir = output_dir_of(root, criteria)
    delivered = _delivered_files(root, output_dir)
    sizes = {'pronta': [0, 0], 'sem_perda': [0, 0]}
    for path, kind in delivered:
        sizes[kind][0] += 1
        sizes[kind][1] += path.stat().st_size
    downloads = base / 'Downloads' / root.name
    dl_files, dl_bytes = _tree_size(downloads) if downloads.is_dir() and not downloads.is_symlink() else (0, 0)
    own_files, own_bytes = _tree_size(root)
    inside = _inside(output_dir, root)
    if inside:   # os prontos estão dentro da pasta da playlist: não contam duas vezes
        own_bytes -= sum(b for _, b in sizes.values())
        own_files -= sum(n for n, _ in sizes.values())
    progress = (_read(root / 'progresso.json', {}) or {}).get('tracks') or {}
    active = sum(1 for r in progress.values() if Runner.active(r))
    return {'nome': (_read(root / 'playlist.json', {}) or {}).get('playlist_name') or root.name, 'pasta': root.name,
            'destino': str(output_dir), 'destino_dentro_da_playlist': inside,
            'prontas': {'arquivos': sizes['pronta'][0], 'bytes': sizes['pronta'][1]},
            'sem_perda': {'arquivos': sizes['sem_perda'][0], 'bytes': sizes['sem_perda'][1]},
            'downloads': {'arquivos': dl_files, 'bytes': dl_bytes, 'pasta': str(downloads)},
            'dados_da_playlist': {'arquivos': own_files, 'bytes': own_bytes},
            'transferencias_ativas': active}


def _remove_if_empty(folder):
    try:
        Path(folder).rmdir()
        return True
    except OSError:
        return False


def delete(base, root, delete_files, api=None):
    """Apaga a playlist (e, se pedido, os arquivos). Devolve o resumo do que foi feito."""
    base, root = Path(base), Path(root)
    check_root(base, root)
    try:
        lock = single_instance(root)
        lock.__enter__()
    except RuntimeError:
        raise ValueError('A playlist está numa rodada de downloads agora. Clique em Pausar, espere '
                         'alguns segundos e tente de novo.') from None
    summary = {'nome': (_read(root / 'playlist.json', {}) or {}).get('playlist_name') or root.name,
               'arquivos_apagados': 0, 'bytes_apagados': 0, 'pastas_mantidas': [], 'transferencias_canceladas': 0,
               'arquivos_mantidos': delete_files is False}
    try:
        criteria = _read(root / 'criterios_busca.json', {}) or {}
        output_dir = output_dir_of(root, criteria)
        progress = (_read(root / 'progresso.json', {}) or {}).get('tracks') or {}
        if api is not None:   # cancela e remove da fila do slskd o que ainda estiver lá
            for record in progress.values():
                if record.get('transfer_id') and (record.get('candidate') or {}).get('username'):
                    try:
                        api.cancel(record['candidate']['username'], record['transfer_id'])
                        summary['transferencias_canceladas'] += 1
                    except Exception:
                        pass
        inside = _inside(output_dir, root)
        if delete_files:
            delivered = _delivered_files(root, output_dir)
            for path, _ in delivered:
                size = path.stat().st_size
                path.unlink()
                summary['arquivos_apagados'] += 1
                summary['bytes_apagados'] += size
            lossless = output_dir / str((criteria.get('delivery') or {}).get('lossless_subfolder') or 'Sem perda')
            if lossless.is_dir() and not lossless.is_symlink():
                _remove_if_empty(lossless)
            if output_dir.is_dir() and not inside:
                if not _remove_if_empty(output_dir):
                    summary['pastas_mantidas'].append(str(output_dir))   # tem arquivos que não são do app
            downloads = base / 'Downloads' / root.name
            if downloads.is_dir() and not downloads.is_symlink() and _inside(downloads, base / 'Downloads'):
                files, size = _tree_size(downloads)
                shutil.rmtree(downloads)
                summary['arquivos_apagados'] += files
                summary['bytes_apagados'] += size
        preserve = None   # pasta de destino dentro da playlist que precisa sobreviver
        if inside:
            top = output_dir.resolve().relative_to(root.resolve()).parts
            leftovers = output_dir.is_dir() and any(p.is_file() or p.is_symlink() for p in output_dir.rglob('*'))
            if top and (not delete_files or leftovers):
                preserve = top[0]
        if preserve:   # apaga só o resto da pasta da playlist
            for child in root.iterdir():
                if child.name == preserve:
                    continue
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            summary['pastas_mantidas'].append(str(root / preserve))
        else:
            shutil.rmtree(root)
    finally:
        lock.__exit__(None, None, None)
    return summary
