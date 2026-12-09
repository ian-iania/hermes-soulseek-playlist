"""Select fresh candidates only; actual downloaded codec still needs verification."""

def eligible_sources(record, pool, stalled_peers=()):
    old = record.get('candidate', {})
    lossless = {'WAV', 'FLAC', 'AIFF', 'ALAC'}
    blocked = set(stalled_peers) | {old.get('username')}
    blocked.update(a['candidate'].get('username') for a in record.get('attempts', []))
    result = []
    for candidate in pool:
        if candidate.get('username') in blocked:
            continue
        if old.get('format') in lossless:
            if candidate['format'] not in lossless:
                continue
            old_audio = old.get('source_file', {})
            audio = candidate.get('source_file', {})
            if any(old_audio.get(field) and (audio.get(field) or 0) < old_audio[field]
                   for field in ('bitDepth', 'sampleRate')):
                continue
        result.append(candidate)
    return result
