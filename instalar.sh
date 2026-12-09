#!/usr/bin/env bash
# instalar.sh — instala o app Soulseek-Playlist (e, se pedido, o Hermes) num Mac Apple Silicon.
#
# Uso, a partir da raiz do repositório:
#   bash instalar.sh [--dry-run] [--destino DIR] [--com-hermes] [--atualizar] [--abrir]
#
#   --atualizar  troca o código já instalado pelo do repositório (guarda o antigo
#                em tools/.backup-<data>); playlists, downloads e config ficam intactos
#   --abrir      abre o painel "Soulseek Playlist" ao final
#
# Variáveis opcionais (lidas do ambiente, nunca gravadas em log):
#   SOULSEEK_USUARIO, SOULSEEK_SENHA  conta Soulseek; sem elas, preencha no painel do slskd
#   SLSKD_VERSAO, SLSKD_SHA256        outra versão do slskd e o digest do zip osx-arm64
#
# O script pode ser rodado de novo: sem --atualizar, o que já existe é mantido.
set -euo pipefail
umask 077

PACOTE="$(cd "$(dirname "$0")" && pwd)"
DESTINO="$HOME/Music/Soulseek-Playlist"
DRY_RUN=0; COM_HERMES=0; INICIAR=0; ATUALIZAR=0
SLSKD_VERSAO="${SLSKD_VERSAO:-0.26.2}"
SLSKD_SHA256="${SLSKD_SHA256:-18d3ebf7760cd93296b61f640c87b383b41a142cd445a04a633d3b596313ef85}"
SLSKD_URL="https://github.com/slskd/slskd/releases/download/${SLSKD_VERSAO}/slskd-${SLSKD_VERSAO}-osx-arm64.zip"
SLSKD_DIR="$HOME/.local/opt/slskd/$SLSKD_VERSAO"
SLSKD_DADOS="$HOME/Library/Application Support/slskd"
SLSKD_APP="$HOME/Applications/slskd.app"
PAINEL_APP="$HOME/Applications/Soulseek Playlist.app"
PAINEL_PORTA=5031
KEYCHAIN_ITEM="slskd-painel-local"
HERMES_URL="https://hermes-agent.nousresearch.com/install.sh"
BREW=/opt/homebrew/bin/brew
PY=/opt/homebrew/bin/python3.12
PENDENCIAS=""

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --destino) DESTINO="$2"; shift ;;
    --com-hermes) COM_HERMES=1 ;;
    --iniciar-slskd|--abrir) INICIAR=1 ;;
    --atualizar) ATUALIZAR=1 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "Opção desconhecida: $1" >&2; exit 2 ;;
  esac
  shift
done

passo()  { printf '\n== %s\n' "$*"; }
ok()     { printf '  [OK]    %s\n' "$*"; }
aviso()  { printf '  [ATEN]  %s\n' "$*"; }
humano() { printf '  [VOCÊ]  %s\n' "$*"; PENDENCIAS="${PENDENCIAS}  - $*
"; }
run()    { if [ "$DRY_RUN" = 1 ]; then printf '  [dry-run] %s\n' "$*"; else "$@"; fi; }
fim() {
  passo "Pendências que só você pode fazer"
  if [ -n "$PENDENCIAS" ]; then printf '%s' "$PENDENCIAS"; else echo "  nenhuma"; fi
}
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"; fim' EXIT

# 1. Sistema -------------------------------------------------------------------
passo "1. Sistema"
[ "$(uname -s)" = Darwin ] || { echo "Este script é só para macOS." >&2; exit 1; }
[ "$(uname -m)" = arm64 ]  || { echo "Este script é só para Apple Silicon (o app usa /opt/homebrew)." >&2; exit 1; }
ok "macOS $(sw_vers -productVersion), Apple Silicon, usuário $(whoami)"
livre=$(df -g "$HOME" | awk 'NR==2{print $4}')
if [ "${livre:-0}" -lt 10 ]; then aviso "só ${livre} GB livres; WAV ocupa ~50 MB por faixa"; else ok "${livre} GB livres"; fi

# 2. Command Line Tools ---------------------------------------------------------
passo "2. Command Line Tools da Apple"
if xcode-select -p >/dev/null 2>&1; then ok "$(xcode-select -p)"; else
  humano "Rode 'xcode-select --install', conclua a janela do macOS e rode este script de novo."
  exit 1
fi

# 3. Homebrew ------------------------------------------------------------------
passo "3. Homebrew"
if [ -x "$BREW" ]; then ok "$("$BREW" --version | head -1)"; else
  humano "Instale o Homebrew pelo comando oficial de https://brew.sh (pede a senha do Mac) e rode este script de novo."
  exit 1
fi

# 4. Python e ffmpeg -----------------------------------------------------------
passo "4. Python 3.12 e ffmpeg"
for formula in python@3.12 ffmpeg; do
  if "$BREW" list --versions "$formula" >/dev/null 2>&1; then
    ok "$("$BREW" list --versions "$formula")"
  else
    run "$BREW" install "$formula"
  fi
done
for bin in /opt/homebrew/bin/ffmpeg /opt/homebrew/bin/ffprobe "$PY"; do
  if [ -x "$bin" ]; then ok "$bin"
  elif [ "$DRY_RUN" = 1 ]; then printf '  [dry-run] %s seria instalado pelo Homebrew\n' "$bin"
  else echo "Falta $bin" >&2; exit 1; fi
done

# 5. Código do app -------------------------------------------------------------
passo "5. Código do app em $DESTINO"
[ -f "$PACOTE/app/runner.py" ] || { echo "Repositório incompleto: falta app/runner.py em $PACOTE" >&2; exit 1; }
run mkdir -p "$DESTINO/tools" "$DESTINO/Downloads" "$DESTINO/Incompletos" "$DESTINO/operations"
BACKUP="$DESTINO/tools/.backup-$(date +%Y%m%d-%H%M%S)"
copiar() {  # copia arquivo ou pasta, sem __pycache__
  if [ -d "$1" ]; then mkdir -p "$2" && tar -C "$1" --exclude __pycache__ -cf - . | tar -C "$2" -xf -
  else cp "$1" "$2"; fi
}
instalar_item() {  # instalar_item ORIGEM DESTINO NOME
  local origem="$1" alvo="$2" nome="$3"
  if [ ! -e "$alvo" ]; then
    if [ "$DRY_RUN" = 1 ]; then printf '  [dry-run] copiar %s\n' "$nome"; else copiar "$origem" "$alvo"; ok "$nome instalado"; fi
  elif diff -rq -x __pycache__ "$origem" "$alvo" >/dev/null 2>&1; then
    ok "$nome já está atualizado"
  elif [ "$ATUALIZAR" = 1 ]; then
    if [ "$DRY_RUN" = 1 ]; then printf '  [dry-run] atualizar %s (o antigo vai para %s)\n' "$nome" "$BACKUP"; return; fi
    mkdir -p "$BACKUP" && mv "$alvo" "$BACKUP/$(basename "$alvo")" && copiar "$origem" "$alvo"
    ok "$nome atualizado (versão anterior em ${BACKUP#"$DESTINO"/})"
  else
    aviso "$nome difere do repositório; mantido. Use --atualizar para trocar."
    return 1
  fi
}
# O código do app e o painel andam juntos: com uma instalação anterior diferente,
# nada é copiado até o usuário pedir --atualizar.
if ! instalar_item "$PACOTE/app" "$DESTINO/tools/canonical-app" "tools/canonical-app"; then
  humano "Já existe uma instalação anterior em $DESTINO. Rode de novo com: bash instalar.sh --atualizar"
  exit 1
fi
for f in run_playlist_monitor.py test_run_playlist_monitor.py painel.py test_painel.py; do
  instalar_item "$PACOTE/tools/$f" "$DESTINO/tools/$f" "tools/$f" || true
done
instalar_item "$PACOTE/tools/painel" "$DESTINO/tools/painel" "tools/painel" || true
instalar_item "$PACOTE/templates" "$DESTINO/tools/templates" "tools/templates" || true
instalar_item "$PACOTE/hermes/HERMES.md" "$DESTINO/.hermes.md" ".hermes.md (contexto que o Hermes lê nesta pasta)" || true
if [ -x "$DESTINO/.venv/bin/python" ]; then ok "venv já existe"; else run "$PY" -m venv "$DESTINO/.venv"; fi
run "$DESTINO/.venv/bin/python" -m pip install --quiet --upgrade pip
run "$DESTINO/.venv/bin/python" -m pip install --quiet -r "$PACOTE/requirements.txt"

passo "5b. Testes offline (sem rede, sem downloads)"
if [ "$DRY_RUN" = 1 ]; then
  printf '  [dry-run] python -m unittest (canonical-app, monitor e painel)\n'
else
  (cd "$DESTINO/tools/canonical-app" && "$DESTINO/.venv/bin/python" -m unittest -q) && ok "canonical-app"
  (cd "$DESTINO/tools" && "$DESTINO/.venv/bin/python" -m unittest -q test_run_playlist_monitor test_painel) && ok "monitor e painel"
fi

# 6. slskd ----------------------------------------------------------------------
passo "6. slskd $SLSKD_VERSAO"
if [ -x "$SLSKD_DIR/slskd" ]; then ok "já instalado em $SLSKD_DIR"; else
  run curl -fL --retry 3 -o "$TMP/slskd.zip" "$SLSKD_URL"
  if [ "$DRY_RUN" = 0 ]; then
    obtido=$(shasum -a 256 "$TMP/slskd.zip" | awk '{print $1}')
    [ "$obtido" = "$SLSKD_SHA256" ] || { echo "SHA-256 do slskd não confere: $obtido" >&2; exit 1; }
    ok "SHA-256 confere"
  fi
  run mkdir -p "$SLSKD_DIR"
  run unzip -q "$TMP/slskd.zip" -d "$SLSKD_DIR"
  run chmod +x "$SLSKD_DIR/slskd"
  run xattr -dr com.apple.quarantine "$SLSKD_DIR" || true
fi

# 7. Configuração do slskd -----------------------------------------------------
passo "7. Configuração do slskd"
if [ -f "$SLSKD_DADOS/slskd.yml" ]; then
  ok "slskd.yml já existe; mantido (credenciais e chave da API preservadas)"
else
  run mkdir -p "$SLSKD_DADOS/logs"
  if [ "$DRY_RUN" = 1 ]; then
    printf '  [dry-run] gerar slskd.yml com senha do painel e chave de API aleatórias\n'
  else
    senha_painel=$(openssl rand -base64 30 | tr -dc 'A-Za-z0-9' | head -c 32)
    chave_api=$(openssl rand -hex 32)
    SENHA_PAINEL="$senha_painel" CHAVE_API="$chave_api" DESTINO="$DESTINO" \
    SAIDA="$SLSKD_DADOS/slskd.yml" "$PY" - <<'PYCONF'
import json, os
q = json.dumps
user = os.environ.get('SOULSEEK_USUARIO') or None
pwd = os.environ.get('SOULSEEK_SENHA') or None
dest = os.environ['DESTINO']
cfg = f"""instance_name: musicas-local
remote_configuration: true
remote_file_management: false
flags:
  no_logo: true
  no_version_check: true
  no_connect: false
directories:
  downloads: {q(dest + '/Downloads')}
  incomplete: {q(dest + '/Incompletos')}
shares:
  directories: []
web:
  port: 5030
  ip_address: 127.0.0.1
  https:
    disabled: true
  authentication:
    disabled: false
    username: admin
    password: {q(os.environ['SENHA_PAINEL'])}
    api_keys:
      playlist_local:
        key: {q(os.environ['CHAVE_API'])}
        role: readwrite
        cidr: 127.0.0.1/32
soulseek:
  username: {q(user) if user else 'null'}
  password: {q(pwd) if pwd else 'null'}
  listen_port: 50300
logger:
  no_color: true
retention:
  logs: 7
"""
path = os.environ['SAIDA']
with open(path, 'w', encoding='utf-8') as f:
    f.write(cfg)
os.chmod(path, 0o600)
PYCONF
    security add-generic-password -U -a admin -s "$KEYCHAIN_ITEM" -w "$senha_painel" >/dev/null
    unset senha_painel chave_api
    ok "slskd.yml criado (chmod 600); senha do painel no Keychain, item '$KEYCHAIN_ITEM'"
  fi
  if [ -z "${SOULSEEK_USUARIO:-}" ]; then
    humano "Abra http://127.0.0.1:5030 (usuário admin; senha: security find-generic-password -s $KEYCHAIN_ITEM -w), vá em Options e informe a conta Soulseek. Um nome novo cria a conta no primeiro login."
  fi
fi

# 8. Lançador do slskd ---------------------------------------------------------
passo "8. Lançador ~/Applications/slskd.app"
if [ -d "$SLSKD_APP" ]; then ok "já existe"; else
  run mkdir -p "$SLSKD_APP/Contents/MacOS"
  if [ "$DRY_RUN" = 0 ]; then
    cat > "$SLSKD_APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>slskd</string>
  <key>CFBundleIdentifier</key><string>local.slskd.launcher</string>
  <key>CFBundleVersion</key><string>${SLSKD_VERSAO}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>slskd-launcher</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PLIST
    cat > "$SLSKD_APP/Contents/MacOS/slskd-launcher" <<LAUNCH
#!/bin/bash
set -eu
umask 077
BIN="\$HOME/.local/opt/slskd/${SLSKD_VERSAO}"
DATA="\$HOME/Library/Application Support/slskd"
if ! /usr/bin/curl --silent --fail http://127.0.0.1:5030/ >/dev/null; then
  cd "\$BIN"
  /usr/bin/nohup "\$BIN/slskd" --app-dir "\$DATA" --config "\$DATA/slskd.yml" --http-ip-address 127.0.0.1 --no-https >"\$DATA/logs/service.stdout.log" 2>"\$DATA/logs/service.stderr.log" </dev/null &
fi
for i in {1..30}; do
  if /usr/bin/curl --silent --fail http://127.0.0.1:5030/ >/dev/null; then
    /usr/bin/open 'http://127.0.0.1:5030/'
    exit 0
  fi
  /bin/sleep 1
done
/usr/bin/osascript -e 'display alert "slskd não iniciou" message "Consulte os logs em Library/Application Support/slskd/logs."'
exit 1
LAUNCH
    chmod 700 "$SLSKD_APP/Contents/MacOS/slskd-launcher"
  fi
  ok "criado; não inicia no login do macOS"
fi

# 8b. Painel --------------------------------------------------------------------
passo "8b. App ~/Applications/Soulseek Playlist.app (painel)"
if [ -d "$PAINEL_APP" ] && [ "$ATUALIZAR" = 0 ]; then ok "já existe"; else
  run mkdir -p "$PAINEL_APP/Contents/MacOS"
  if [ "$DRY_RUN" = 0 ]; then
    cat > "$PAINEL_APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Soulseek Playlist</string>
  <key>CFBundleIdentifier</key><string>local.soulseek-playlist.painel</string>
  <key>CFBundleVersion</key><string>1.1</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>soulseek-playlist</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PLIST
    {
      echo '#!/bin/bash'
      echo '# Sobe o slskd e o painel, se preciso, e abre o painel no navegador.'
      echo 'set -u'
      printf 'BASE=%q\n' "$DESTINO"
      printf 'SLSKD_BIN=%q\n' "$SLSKD_DIR"
      printf 'PORTA=%q\n' "$PAINEL_PORTA"
      cat <<'LAUNCH'
DATA="$HOME/Library/Application Support/slskd"
umask 077
mkdir -p "$BASE/operations" "$DATA/logs"
if ! /usr/bin/curl --silent --fail http://127.0.0.1:5030/ >/dev/null; then
  (cd "$SLSKD_BIN" && /usr/bin/nohup "$SLSKD_BIN/slskd" --app-dir "$DATA" --config "$DATA/slskd.yml" \
    --http-ip-address 127.0.0.1 --no-https >>"$DATA/logs/service.stdout.log" 2>>"$DATA/logs/service.stderr.log" </dev/null &)
fi
if ! /usr/bin/curl --silent --fail "http://127.0.0.1:$PORTA/api/estado" >/dev/null; then
  /usr/bin/nohup "$BASE/.venv/bin/python" "$BASE/tools/painel.py" --base "$BASE" --port "$PORTA" \
    >>"$BASE/operations/painel.log" 2>&1 </dev/null &
fi
for _ in $(seq 1 30); do
  if /usr/bin/curl --silent --fail "http://127.0.0.1:$PORTA/api/estado" >/dev/null; then
    /usr/bin/open "http://127.0.0.1:$PORTA/"
    exit 0
  fi
  /bin/sleep 1
done
/usr/bin/osascript -e 'display alert "O painel não iniciou" message "Veja operations/painel.log na pasta Soulseek-Playlist."'
exit 1
LAUNCH
    } > "$PAINEL_APP/Contents/MacOS/soulseek-playlist"
    chmod 700 "$PAINEL_APP/Contents/MacOS/soulseek-playlist"
  fi
  ok "criado; abre o painel em http://127.0.0.1:$PAINEL_PORTA (só local), sobe o slskd se preciso"
fi
if [ "$INICIAR" = 1 ]; then run open "$PAINEL_APP"; fi

# 9. Hermes (opcional) ---------------------------------------------------------
passo "9. Hermes Agent"
if [ "$COM_HERMES" = 0 ]; then
  ok "pulado (use --com-hermes para instalar)"
elif command -v hermes >/dev/null 2>&1 || [ -d "$HOME/.hermes" ]; then
  ok "já instalado; nada alterado"
else
  run curl -fsSL "$HERMES_URL" -o "$TMP/hermes-install.sh"
  if [ "$DRY_RUN" = 0 ]; then
    ok "instalador baixado; SHA-256 $(shasum -a 256 "$TMP/hermes-install.sh" | awk '{print $1}')"
    flags=""
    for flag in --non-interactive --include-desktop; do
      if bash "$TMP/hermes-install.sh" --help 2>&1 | grep -q -- "$flag"; then flags="$flags $flag"; else aviso "instalador não oferece $flag"; fi
    done
    # shellcheck disable=SC2086
    bash "$TMP/hermes-install.sh" $flags
  fi
  humano "Numa aba nova do Terminal: 'cd $DESTINO && hermes model' → 'ChatGPT or Codex Subscription' e conclua o login no navegador (hermes/RUNBOOK.md, passo 4)."
  humano "Aplique a aprovação manual e a lista de bloqueio (hermes/RUNBOOK.md, passo 5). Nunca use 'hermes -z' nem '--yolo'."
fi

passo "Resumo"
ok "App em $DESTINO (python: $DESTINO/.venv/bin/python)"
ok "slskd em $SLSKD_DIR; painel e API em http://127.0.0.1:5030 (só local)"
echo "  Próximo passo: abra o app Soulseek Playlist (em ~/Applications), conecte a conta"
echo "  Soulseek no painel do slskd e importe uma playlist pelo link do Spotify."
echo "  Com o Hermes: cd \"$DESTINO\" && hermes --tui  (ele segue o .hermes.md)."
echo "  Sem o Hermes: siga hermes/HERMES.md, seção \"Criar uma playlist nova\"."
