"""Fresh-search command; offline by default and queue-preserving when searching."""
import argparse
import collections
import datetime
import json
from pathlib import Path
import time
import uuid


RESEARCHABLE_STATUSES = {
    'pending', 'notfound', 'search_error', 'ready_pending',
    'queued', 'queued_pending', 'downloading', 'transfer_failed', 'validation_failed',
}
REMOTE_QUEUE_STATUSES = {'queued', 'queued_pending', 'downloading'}


def parse_positions(value):
    try:
        positions = {int(part.strip()) for part in value.split(',') if part.strip()}
    except ValueError as error:
        raise argparse.ArgumentTypeError('use posições numéricas separadas por vírgula') from error
    if not positions:
        raise argparse.ArgumentTypeError('informe ao menos uma posição')
    return positions


def select_tracks(catalog, progress, statuses, positions=None):
    return [track for track in catalog
            if progress.get(str(track['position']), {}).get('status') in statuses
            and (positions is None or track['position'] in positions)
            and not track.get('version_requires_review')]


def classify_live_batch(batch, record):
    """Summarize one exact saved batch without changing it."""
    candidate = record.get('candidate') or {}
    filename = candidate.get('filename')
    transfers = batch.get('transfers', [])
    if filename:
        transfers = [item for item in transfers if item.get('filename') == filename]
    if len(transfers) != 1:
        return {'classification': 'unexpected_transfer_count', 'states': [],
                'bytes_transferred': 0, 'transfer_count': len(transfers)}
    transfer = transfers[0]
    state = str(transfer.get('state') or '')
    transferred = int(transfer.get('bytesTransferred') or 0)
    active = any(token in state for token in ('InProgress', 'Downloading', 'Transferring'))
    if 'Completed' in state and 'Succeeded' in state:
        classification = 'terminal_success'
    elif any(token in state for token in ('Rejected', 'Errored', 'Failed', 'Cancelled', 'Canceled', 'Aborted', 'TimedOut')) or ('Completed' in state and 'Succeeded' not in state):
        classification = 'terminal_failure'
    elif transferred > 0 or active:
        classification = 'active_transfer'
    elif state == 'Queued, Remotely' and transferred == 0:
        classification = 'queued_zero_bytes'
    else:
        classification = 'unknown_state'
    return {'classification': classification, 'states': [state],
            'bytes_transferred': transferred, 'transfer_count': 1}


def previous_candidate_keys(record):
    keys = set()
    candidates = list(record.get('candidates') or [])
    candidates.extend(attempt.get('candidate') or {} for attempt in record.get('attempts', []))
    if record.get('candidate'):
        candidates.append(record['candidate'])
    for candidate in candidates:
        username, filename, size = candidate.get('username'), candidate.get('filename'), candidate.get('size')
        if username and filename and size is not None:
            keys.add((username, filename, size))
    return keys


def query_texts(run_dir, position):
    pattern = f'{position:03d}-attempt*-request.json'
    return [json.loads(path.read_text(encoding='utf-8')).get('searchText')
            for path in sorted((run_dir / 'buscas').glob(pattern))]


def _skip_reason(source_status, live_batch):
    if not live_batch:
        return None
    classification = live_batch['classification']
    if classification == 'active_transfer':
        return 'skipped_active_transfer'
    if classification in ('unexpected_transfer_count', 'unknown_state', 'batch_read_error'):
        return 'skipped_batch_state_unknown'
    if source_status in REMOTE_QUEUE_STATUSES and classification == 'terminal_success':
        return 'skipped_terminal_success_pending_validation'
    if source_status in REMOTE_QUEUE_STATUSES and classification not in (
            'queued_zero_bytes', 'terminal_failure', 'batch_not_found'):
        return 'skipped_batch_state_unknown'
    if source_status == 'transfer_failed' and classification not in ('terminal_failure', 'batch_not_found'):
        return 'skipped_batch_state_unknown'
    if source_status == 'validation_failed' and classification not in (
            'terminal_success', 'terminal_failure', 'batch_not_found'):
        return 'skipped_batch_state_unknown'
    return None


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Refaz buscas amplas das pendências sem alterar filas ou downloads.')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--search', action='store_true')
    parser.add_argument('--notfound-only', action='store_true', help='Search only tracks currently marked notfound.')
    parser.add_argument('--positions', type=parse_positions,
                        help='Comma-separated playlist positions for a bounded search batch.')
    args = parser.parse_args()
    root = args.root.resolve()
    snapshot = json.loads((root / 'progresso.json').read_text(encoding='utf-8'))
    catalog = json.loads((root / 'playlist.json').read_text(encoding='utf-8'))['tracks']
    progress = snapshot['tracks']
    statuses = {'notfound'} if args.notfound_only else RESEARCHABLE_STATUSES
    selected = select_tracks(catalog, progress, statuses, args.positions)
    if not args.search:
        print(json.dumps({'mode': 'offline_dry_run', 'selected': len(selected),
                          'positions': [track['position'] for track in selected]}, ensure_ascii=False, indent=2))
    else:
        from runner import ApiError, Runner, atomic_json, make_local_api, single_instance
        with single_instance(root):
            api = make_local_api()
            application = api.request('GET', 'application')
            if not application.get('server', {}).get('isLoggedIn'):
                raise SystemExit('A conta Soulseek não está conectada.')
            stamp = datetime.datetime.now().astimezone().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]
            run_dir = root / 'rebuscas' / stamp
            run_dir.mkdir(parents=True, mode=0o700)
            criteria = json.loads((root / 'criterios_busca.json').read_text(encoding='utf-8'))
            searcher = Runner(run_dir, catalog, criteria, api=api)
            records = {}
            for track in selected:
                position = str(track['position'])
                prior = progress[position]
                records[position] = {
                    'position': track['position'], 'title': track['title'],
                    'artists_display': track['artists_display'], 'source_status': prior.get('status'),
                    'status': 'pending', 'candidate_count': 0, 'new_candidate_count': 0,
                }
            report = {
                'run_id': stamp, 'mode': 'fresh_broad_search_only', 'started_at': time.time(),
                'selected_count': len(selected), 'run_directory': str(run_dir),
                'query_strategy': criteria.get('search_query_strategy', 'format_specific'),
                'search_response_limit': searcher.search_response_limit,
                'format_preference': searcher.format_preference,
                'queue_changes': False, 'progress_changes': False, 'tracks': records,
                'counts': dict(collections.Counter(item['status'] for item in records.values())),
            }
            atomic_json(run_dir / 'progresso-anterior.json', snapshot)
            atomic_json(run_dir / 'relatorio.json', report)
            atomic_json(root / 'ultima_rebusca.json', {'run_directory': str(run_dir), 'report': str(run_dir / 'relatorio.json')})
            print(json.dumps({'event': 'started', 'selected_count': len(selected),
                              'run_directory': str(run_dir)}, ensure_ascii=False), flush=True)
            try:
                for track in selected:
                    if (root / 'PARAR').exists():
                        report['stopped_by_user'] = True
                        break
                    key = str(track['position'])
                    record = records[key]
                    prior = progress[key]
                    source_status = prior.get('status')
                    record['status'] = 'searching'
                    live_batch = None
                    if prior.get('batch_id'):
                        try:
                            live_batch = classify_live_batch(api.batch(prior['batch_id']), prior)
                        except ApiError as error:
                            live_batch = {'classification': 'batch_not_found' if error.status == 404 else 'batch_read_error',
                                          'states': [], 'bytes_transferred': 0, 'error_type': type(error).__name__}
                        except Exception as error:
                            live_batch = {'classification': 'batch_read_error', 'states': [],
                                          'bytes_transferred': 0, 'error_type': type(error).__name__}
                        record['live_batch'] = live_batch
                    skip_reason = _skip_reason(source_status, live_batch)
                    if skip_reason:
                        record['status'] = skip_reason
                        report['counts'] = dict(collections.Counter(item['status'] for item in records.values()))
                        report['updated_at'] = time.time()
                        atomic_json(run_dir / 'relatorio.json', report)
                        print(json.dumps({'event': skip_reason, 'position': track['position']}, ensure_ascii=False), flush=True)
                        continue
                    report['counts'] = dict(collections.Counter(item['status'] for item in records.values()))
                    atomic_json(run_dir / 'relatorio.json', report)
                    print(json.dumps({'event': 'searching', 'position': track['position'],
                                      'title': track['title']}, ensure_ascii=False), flush=True)
                    try:
                        pool = searcher.find_candidates(track)
                        known = previous_candidate_keys(prior)
                        new_candidates = [candidate for candidate in pool
                                          if (candidate.get('username'), candidate.get('filename'), candidate.get('size')) not in known]
                        record.update(
                            status='searched', candidates=pool, candidate_count=len(pool),
                            new_candidates=new_candidates, new_candidate_count=len(new_candidates),
                            candidate_formats=dict(collections.Counter(candidate['format'] for candidate in pool)),
                            new_candidate_formats=dict(collections.Counter(candidate['format'] for candidate in new_candidates)),
                            queries=query_texts(run_dir, track['position']), finished_at=time.time(),
                        )
                    except Exception as error:
                        record.update(status='search_error', error_type=type(error).__name__,
                                      queries=query_texts(run_dir, track['position']), finished_at=time.time())
                    report['counts'] = dict(collections.Counter(item['status'] for item in records.values()))
                    report['updated_at'] = time.time()
                    atomic_json(run_dir / 'relatorio.json', report)
                    print(json.dumps({'event': record['status'], 'position': track['position'],
                                      'candidates': record.get('candidate_count', 0),
                                      'new_candidates': record.get('new_candidate_count', 0)},
                                     ensure_ascii=False), flush=True)
            except KeyboardInterrupt:
                report['interrupted'] = True
            finally:
                report['ended_at'] = time.time()
                report['counts'] = dict(collections.Counter(item['status'] for item in records.values()))
                atomic_json(run_dir / 'relatorio.json', report)
            print(json.dumps({key: value for key, value in report.items() if key != 'tracks'},
                             ensure_ascii=False, indent=2), flush=True)
