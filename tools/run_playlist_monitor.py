#!/usr/bin/env python3
"""Run one playlist's authorized Soulseek batch and emit 15-minute snapshots."""

import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
import time


def progress_snapshot(root):
    path = Path(root) / 'progresso.json'
    if not path.exists():
        return {'total': 0, 'counts': {}, 'downloaded_verified': 0}
    payload = json.loads(path.read_text(encoding='utf-8'))
    tracks = payload.get('tracks') or {}
    records = tracks.values() if isinstance(tracks, dict) else tracks
    records = list(records)
    counts = dict(sorted(Counter(record.get('status', 'unknown') for record in records).items()))
    verified = sum(record.get('status') == 'completed_verified' and
                   record.get('download_verified') is True for record in records)
    return {'total': len(records), 'counts': counts, 'downloaded_verified': verified}


def should_continue(root, limit=None, positions=None):
    path = Path(root) / 'progresso.json'
    if not path.exists():
        return False
    payload = json.loads(path.read_text(encoding='utf-8'))
    tracks = payload.get('tracks') or {}
    records = list(tracks.values()) if isinstance(tracks, dict) else list(tracks)
    records.sort(key=lambda record: record.get('position', 0))
    if positions is not None:
        requested = {int(position) for position in positions}
        records = [record for record in records if int(record.get('position', 0)) in requested]
    if limit is not None:
        records = records[:limit]
    unfinished = {'pending', 'ready_pending', 'queued', 'queued_pending', 'downloading'}
    return any(record.get('status') in unfinished for record in records)


def ensure_download_authorized(criteria):
    if (criteria.get('automatic_download_enabled') is not True or
            criteria.get('user_authorized_downloads') is not True):
        raise PermissionError('Os dois controles explícitos de download devem estar ativados')


def emit(event, **data):
    print(json.dumps({'event': event, 'timestamp': datetime.now().astimezone().isoformat(timespec='seconds'),
                      **data}, ensure_ascii=False), flush=True)


def run(root, interval_seconds=900, limit=None, positions=None):
    root = Path(root).expanduser().resolve()
    criteria = json.loads((root / 'criterios_busca.json').read_text(encoding='utf-8'))
    ensure_download_authorized(criteria)
    runner = root / 'app' / 'runner.py'
    if not runner.is_file():
        raise FileNotFoundError('app/runner.py não encontrado no projeto')
    if interval_seconds <= 0:
        raise ValueError('interval_seconds deve ser positivo')
    command = [sys.executable, str(runner), '--root', str(root), '--download']
    if limit is not None:
        if limit < 1:
            raise ValueError('limit deve ser positivo')
        command.extend(['--limit', str(limit)])
    if positions is not None:
        if not positions or any(int(position) < 1 for position in positions):
            raise ValueError('positions deve conter posições positivas')
        command.append('--positions')
        command.extend(str(int(position)) for position in positions)
    operations = root / 'operations'
    operations.mkdir(mode=0o700, parents=True, exist_ok=True)
    log_path = operations / ('runner-' + datetime.now().astimezone().strftime('%Y%m%d-%H%M%S%z') + '.log')
    emit('started', root=str(root), interval_seconds=interval_seconds,
         limit=limit, positions=positions, progress=progress_snapshot(root), log=str(log_path))
    next_update = time.monotonic() + interval_seconds
    with log_path.open('a', encoding='utf-8') as log:
        process = None
        try:
            while True:
                process = subprocess.Popen(command, cwd=root, stdout=log, stderr=subprocess.STDOUT)
                emit('runner_started', progress=progress_snapshot(root), log=str(log_path))
                while process.poll() is None:
                    time.sleep(min(5, max(0.1, next_update - time.monotonic())))
                    if time.monotonic() >= next_update:
                        emit('progress', progress=progress_snapshot(root), log=str(log_path))
                        next_update += interval_seconds
                code = process.wait()
                if code != 0:
                    emit('runner_failed', exit_code=code, progress=progress_snapshot(root),
                         log=str(log_path))
                    return code
                if not should_continue(root, limit, positions):
                    emit('finished', exit_code=0, progress=progress_snapshot(root), log=str(log_path))
                    return 0
                emit('runner_cycle_finished', progress=progress_snapshot(root), log=str(log_path))
                resume_at = time.monotonic() + 120
                while time.monotonic() < resume_at:
                    if (root / 'PARAR').exists():
                        emit('stopped', exit_code=0, progress=progress_snapshot(root),
                             log=str(log_path))
                        return 0
                    time.sleep(min(5, max(0.1, min(resume_at, next_update) - time.monotonic())))
                    if time.monotonic() >= next_update:
                        emit('progress', progress=progress_snapshot(root), log=str(log_path))
                        next_update += interval_seconds
        except KeyboardInterrupt:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            code = process.returncode if process is not None else 130
            emit('stopped', exit_code=code, progress=progress_snapshot(root),
                 log=str(log_path))
            return code or 130


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--interval-seconds', type=int, default=900)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--positions', type=int, nargs='+')
    args = parser.parse_args(argv)
    try:
        return run(args.root, args.interval_seconds, args.limit, args.positions)
    except Exception as exc:
        emit('refused_or_failed', error=type(exc).__name__, detail=str(exc))
        return 2


if __name__ == '__main__':
    sys.exit(main())
