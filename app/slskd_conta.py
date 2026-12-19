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


KEYCHAIN_SERVICE = 'garimpo-soulseek'
_LOGIN_OK = re.compile(r'Logged in to the Soulseek server as (.+?)\s*$')


def keychain_get(username, run=subprocess.run):
    """Senha guardada no Keychain do macOS para este usuário Soulseek (None se não houver)."""
    try:
        result = run(['security', 'find-generic-password', '-a', username, '-s', KEYCHAIN_SERVICE, '-w'],
                     capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.rstrip('\n') or None if result.returncode == 0 else None


def keychain_set(username, password, run=subprocess.run):
    try:
        run(['security', 'add-generic-password', '-U', '-a', username, '-s', KEYCHAIN_SERVICE, '-w', password],
            capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        pass   # o Keychain é só uma cópia de segurança; a senha de uso fica no slskd.yml


def current_password(config=CONFIG):
    try:
        text = Path(config).read_text(encoding='utf-8')
    except OSError:
        return None
    block = re.search(r'(?m)^soulseek:\n((?:[ ]+.*\n?)*)', text)
    match = re.search(r'(?m)^  password: (.+)$', block.group(1)) if block else None
    if not match or match.group(1).strip() in ('null', '~', ''):
        return None
    try:
        return json.loads(match.group(1))
    except ValueError:
        return match.group(1).strip().strip('"\'')


def login_result(config=CONFIG, since=None):
    """Último resultado de login no log do slskd: ('ok', usuario), ('recusada', None) ou (None, None).

    ``since`` é um horário local 'YYYY-MM-DDTHH:MM:SS': só vale o que aparece depois dele.
    """
    logs = sorted((Path(config).parent / 'logs').glob('slskd-*.log'))
    if not logs:
        return None, None
    try:
        lines = logs[-1].read_text(encoding='utf-8', errors='replace').splitlines()[-400:]
    except OSError:
        return None, None
    for line in reversed(lines):
        stamp = line[1:20] if line.startswith('[') else ''
        if since and stamp and stamp < since:
            break
        if 'INVALIDPASS' in line:
            return 'recusada', None
        match = _LOGIN_OK.search(line)
        if match:
            return 'ok', match.group(1)
    return None, None


def _wait_login(config, since, sleep, clock, timeout):
    deadline = clock() + timeout
    while True:
        status, _ = login_result(config, since)
        if status or clock() >= deadline:
            return status
        sleep(2)


def change(username, password, config=CONFIG, verify=True, verify_timeout=30, run=subprocess.run,
           sleep=time.sleep, clock=time.monotonic, **restart_kwargs):
    """Troca a conta, reinicia o slskd e confere o login.

    Senha em branco com o mesmo usuário mantém a senha já salva. Se o Soulseek recusar a senha nova, volta
    sozinho para a conta anterior (nunca deixa uma senha errada sobrescrever uma que funcionava). Depois de um
    login confirmado, guarda uma cópia da senha no Keychain.
    """
    previous_user, previous_password = current_username(config), current_password(config)
    username = str(username or '').strip()
    if not str(password or '') and username and username == previous_user:
        password = previous_password or keychain_get(username, run) or ''
    username, password = validate(username, password)
    since = time.strftime('%Y-%m-%dT%H:%M:%S')
    saved = write_account(username, password, config)
    restart(config=config, run=run, sleep=sleep, **restart_kwargs)
    if not verify:
        return saved
    status = _wait_login(config, since, sleep, clock, verify_timeout)
    if status == 'ok':
        keychain_set(username, password, run)
    elif status == 'recusada':
        if previous_user and previous_password:
            write_account(previous_user, previous_password, config)
            restart(config=config, run=run, sleep=sleep, **restart_kwargs)
            raise ContaError(f'O Soulseek recusou a senha informada para "{username}". Mantive a conta anterior '
                             f'("{previous_user}"). Se o nome já é de outra pessoa, escolha outro.')
        raise ContaError(f'O Soulseek recusou a senha informada para "{username}". Confira a senha, '
                         'ou escolha outro nome (um nome novo cria a conta no primeiro acesso).')
    return saved


def restore_from_keychain(config=CONFIG, run=subprocess.run):
    """Se o Keychain guarda uma senha diferente da do slskd.yml para o mesmo usuário, devolve (usuario, senha)."""
    user, password = current_username(config), current_password(config)
    if not user:
        return None
    backup = keychain_get(user, run)
    return (user, backup) if backup and backup != password else None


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
