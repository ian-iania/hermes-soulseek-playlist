"""Grava a conta Soulseek no slskd.yml e reinicia o slskd.

Usado pelo formulário "Conta Soulseek" do painel e por instalar.sh --trocar-conta.
A senha nunca é devolvida nem registrada em log.
"""

import json
import os
import re
import subprocess
import time
from pathlib import Path

CONFIG = Path.home() / 'Library/Application Support/slskd/slskd.yml'
SLSKD_ROOT = Path.home() / '.local/opt/slskd'


class ContaError(ValueError):
    """Erro que pode ser mostrado ao usuário como está."""


def validate(username, password):
    username = str(username or '').strip()
    password = str(password or '')
    if not username or not password:
        raise ContaError('Informe o nome de usuário e a senha.')
    if len(username) > 30:
        raise ContaError('O nome de usuário deve ter até 30 caracteres.')
    if any(ord(c) < 32 for c in username + password):
        raise ContaError('Nome ou senha com caractere inválido.')
    return username, password


def write_account(username, password, config=CONFIG):
    """Troca username/password no bloco soulseek: e mantém o resto do arquivo."""
    username, password = validate(username, password)
    path = Path(config)
    if not path.is_file():
        raise ContaError('Configuração do slskd não encontrada: rode o instalador.')
    text = path.read_text(encoding='utf-8')
    block = re.search(r'(?m)^soulseek:\n((?:[ ]+.*\n?)*)', text)
    if not block:
        raise ContaError('Seção soulseek não encontrada no slskd.yml.')
    body = block.group(1)
    for key, value in (('username', username), ('password', password)):
        line = '  ' + key + ': ' + json.dumps(value)
        body, count = re.subn(r'(?m)^  ' + key + r':.*$', lambda _: line, body)
        if not count:
            body = line + '\n' + body
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(text[:block.start(1)] + body + text[block.end(1):], encoding='utf-8')
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    return username


def current_username(config=CONFIG):
    try:
        text = Path(config).read_text(encoding='utf-8')
    except OSError:
        return None
    block = re.search(r'(?m)^soulseek:\n((?:[ ]+.*\n?)*)', text)
    match = re.search(r'(?m)^  username: (.+)$', block.group(1)) if block else None
    if not match or match.group(1).strip() in ('null', '~', ''):
        return None
    try:
        return json.loads(match.group(1))
    except ValueError:
        return match.group(1).strip().strip('"\'')


def slskd_binary(root=SLSKD_ROOT):
    """Binário do slskd da versão mais nova instalada."""
    def version(path):
        return tuple(int(part) if part.isdigit() else 0 for part in path.parent.name.split('.'))
    found = sorted((path for path in Path(root).glob('*/slskd') if path.is_file()), key=version)
    return found[-1] if found else None


def restart(binary=None, config=CONFIG, run=subprocess.run, popen=subprocess.Popen, sleep=time.sleep):
    """Para o slskd (se estiver rodando) e sobe de novo com a configuração atual."""
    binary = Path(binary) if binary else slskd_binary()
    if binary is None:
        raise ContaError('slskd não encontrado: rode o instalador.')
    data = Path(config).parent
    run(['pkill', '-f', str(binary)], check=False, capture_output=True)
    sleep(3)
    (data / 'logs').mkdir(parents=True, exist_ok=True)
    with (data / 'logs' / 'service.stdout.log').open('a') as out, (data / 'logs' / 'service.stderr.log').open('a') as err:
        popen([str(binary), '--app-dir', str(data), '--config', str(config), '--http-ip-address', '127.0.0.1',
               '--no-https'], cwd=str(binary.parent), stdout=out, stderr=err, stdin=subprocess.DEVNULL,
              start_new_session=True)


def stop(binary=None, run=subprocess.run, sleep=time.sleep):
    """Para o slskd (e com ele a conexão com o Soulseek), sem subir de novo."""
    binary = Path(binary) if binary else slskd_binary()
    if binary is None:
        raise ContaError('slskd não encontrado: rode o instalador.')
    run(['pkill', '-f', str(binary)], check=False, capture_output=True)
    sleep(2)


def change(username, password, config=CONFIG, **restart_kwargs):
    saved = write_account(username, password, config)
    restart(config=config, **restart_kwargs)
    return saved


# --- pastas compartilhadas (shares.directories) -------------------------------------------------

_SHARES = re.compile(r'(?m)^shares:[ ]*\n((?:[ ]+.*\n?|\n)*)')


def _unquote(value):
    value = value.strip()
    try:
        return json.loads(value)
    except ValueError:
        return value.strip('\'"')


def read_shares(config=CONFIG):
    """Pastas em shares.directories do slskd.yml (lista vazia se não houver)."""
    try:
        text = Path(config).read_text(encoding='utf-8')
    except OSError:
        return []
    block = _SHARES.search(text)
    if not block:
        return []
    found = []
    for line in block.group(1).splitlines():
        match = re.match(r'^    -[ ]+(.+?)\s*$', line)
        if match:
            found.append(_unquote(match.group(1)))
    return found


def write_shares(directories, config=CONFIG):
    """Troca a lista shares.directories e mantém o resto do arquivo. True se o arquivo mudou."""
    path = Path(config)
    if not path.is_file():
        raise ContaError('Configuração do slskd não encontrada: rode o instalador.')
    directories = list(dict.fromkeys(str(d) for d in directories))
    lines = ['  directories:'] + ['    - ' + json.dumps(d, ensure_ascii=False) for d in directories] \
        if directories else ['  directories: []']
    text = path.read_text(encoding='utf-8')
    block = _SHARES.search(text)
    if block:
        kept, skipping = [], False
        for line in block.group(1).splitlines():
            if re.match(r'^  directories:', line):
                skipping = True
                continue
            if skipping and re.match(r'^    ', line):
                continue
            skipping = False
            kept.append(line)
        body = '\n'.join(lines + kept) + '\n'
        new = text[:block.start(1)] + body + text[block.end(1):]
    else:
        new = text.rstrip('\n') + '\nshares:\n' + '\n'.join(lines) + '\n'
    if new == text:
        return False
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(new, encoding='utf-8')
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    return True
