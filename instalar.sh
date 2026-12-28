#!/usr/bin/env bash
# instalar.sh — instala o app Soulseek-Playlist (e, se pedido, o Hermes) num Mac Apple Silicon.
#
# Uso, a partir da raiz do repositório:
#   bash instalar.sh [--dry-run] [--destino DIR] [--com-hermes] [--atualizar] [--abrir]
#                    [--sem-homebrew | --com-homebrew] [--trocar-conta]
#
#   --atualizar     troca o código já instalado pelo do repositório (guarda o antigo
#                   em tools/.backup-<data>); playlists, downloads e config ficam intactos
#   --abrir         abre o painel "Garimpo Digital" ao final
#   --sem-homebrew  não usa Homebrew nem Command Line Tools: baixa Python e ffmpeg
#                   prontos para ~/.local/opt/soulseek-playlist (funciona em conta
#                   comum, sem administrador). Padrão quando o Homebrew não está
#                   instalado ou não é deste usuário.
#   --trocar-conta  só troca a conta Soulseek no slskd.yml e reinicia o slskd
#                   (o painel tem o mesmo recurso no botão "Conta Soulseek")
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
PAINEL_APP="$HOME/Applications/Garimpo Digital.app"
PAINEL_PORTA=5031
KEYCHAIN_ITEM="slskd-painel-local"
HERMES_URL="https://hermes-agent.nousresearch.com/install.sh"
BREW=/opt/homebrew/bin/brew
PY=/opt/homebrew/bin/python3.12
# Modo sem administrador: Python e ffmpeg prontos, conferidos por SHA-256.
FERRAMENTAS="$HOME/.local/opt/soulseek-playlist"
PY_VERSAO="3.12.16"; PY_TAG="20261208"
PY_SHA256="2489be68bae32f9537f3eea1942f975db9dde5d7b75da35e94adca97657e3c90"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/cpython-${PY_VERSAO}%2B${PY_TAG}-aarch64-apple-darwin-install_only.tar.gz"
FFMPEG_URL="https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1"
FFMPEG_SHA256="1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1"
FFPROBE_SHA256="6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd"
MODO=""; TROCAR_CONTA=0
PENDENCIAS=""

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --destino) DESTINO="$2"; shift ;;
    --com-hermes) COM_HERMES=1 ;;
    --iniciar-slskd|--abrir) INICIAR=1 ;;
    --atualizar) ATUALIZAR=1 ;;
    --sem-homebrew) MODO=usuario ;;
    --com-homebrew) MODO=homebrew ;;
    --trocar-conta) TROCAR_CONTA=1 ;;
    -h|--help) sed -n '2,23p' "$0"; exit 0 ;;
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
baixar_conferido() {  # baixar_conferido URL SHA256 DESTINO
  curl -fL --retry 3 --progress-bar -o "$3" "$1"
  local obtido
  obtido=$(shasum -a 256 "$3" | awk '{print $1}')
  [ "$obtido" = "$2" ] || { echo "SHA-256 não confere para $1 (obtido $obtido)" >&2; exit 1; }
}
pedir_conta() {  # pergunta a conta Soulseek no Terminal; senha não aparece na tela
  echo
  echo "  Conta Soulseek: se você ainda não tem, invente um nome e uma senha agora;"
  echo "  a conta é criada no primeiro login. Se o nome já for de outra pessoa,"
  echo "  o painel vai mostrar 'desconectada' e você troca no botão 'Conta Soulseek'."
  local usuario senha senha2
  read -r -p "  Nome de usuário Soulseek (Enter para pular): " usuario
  [ -n "$usuario" ] || return 0
  while true; do
    read -r -s -p "  Senha: " senha; echo
    read -r -s -p "  Repita a senha: " senha2; echo
    [ -n "$senha" ] && [ "$senha" = "$senha2" ] && break
    echo "  As senhas não conferem (ou estão vazias). Tente de novo."
  done
  export SOULSEEK_USUARIO="$usuario" SOULSEEK_SENHA="$senha"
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

if [ -z "$MODO" ]; then
  # Homebrew só serve se for deste usuário (a pasta do Homebrew precisa aceitar gravação).
  if [ -x "$BREW" ] && [ -w "$(dirname "$(dirname "$BREW")")" ]; then MODO=homebrew; else MODO=usuario; fi
fi
if [ "$MODO" = usuario ]; then
  PY="$FERRAMENTAS/python/bin/python3.12"
  ok "modo sem administrador: Python e ffmpeg vão para ${FERRAMENTAS/#$HOME/~}"
else
  ok "modo Homebrew"
fi

# Só trocar a conta Soulseek -----------------------------------------------------
if [ "$TROCAR_CONTA" = 1 ]; then
  passo "Trocar a conta Soulseek"
  [ -f "$SLSKD_DADOS/slskd.yml" ] || { echo "slskd.yml não encontrado: instale primeiro." >&2; exit 1; }
  [ -t 0 ] || { echo "Rode no Terminal: a senha é digitada aqui." >&2; exit 1; }
  pedir_conta
  [ -n "${SOULSEEK_USUARIO:-}" ] || { echo "Nada mudou."; exit 0; }
  PYTROCA="$DESTINO/.venv/bin/python"; [ -x "$PYTROCA" ] || PYTROCA="$PY"
  APP_DIR="$DESTINO/tools/canonical-app"; [ -f "$APP_DIR/slskd_conta.py" ] || APP_DIR="$PACOTE/app"
  APP_DIR="$APP_DIR" "$PYTROCA" - <<'PYCONTA'
import os, sys
sys.path.insert(0, os.environ['APP_DIR'])
import slskd_conta
try:
    slskd_conta.change(os.environ['SOULSEEK_USUARIO'], os.environ['SOULSEEK_SENHA'])
except slskd_conta.ContaError as exc:
    raise SystemExit(str(exc))
PYCONTA
  ok "conta Soulseek gravada e slskd reiniciado"
  exit 0
fi

# 2. Command Line Tools ---------------------------------------------------------
passo "2. Command Line Tools da Apple"
if [ "$MODO" = usuario ]; then ok "não são necessárias neste modo"
elif xcode-select -p >/dev/null 2>&1; then ok "$(xcode-select -p)"; else
  humano "Rode 'xcode-select --install', conclua a janela do macOS e rode este script de novo. Sem administrador? Use --sem-homebrew."
  exit 1
fi

# 3. Homebrew ------------------------------------------------------------------
passo "3. Homebrew"
if [ "$MODO" = usuario ]; then ok "não é necessário neste modo"
elif [ -x "$BREW" ]; then ok "$("$BREW" --version | head -1)"; else
  humano "Instale o Homebrew pelo comando oficial de https://brew.sh (pede a senha de administrador) e rode este script de novo, ou use --sem-homebrew."
  exit 1
fi

# 4. Python e ffmpeg -----------------------------------------------------------
passo "4. Python 3.12 e ffmpeg"
if [ "$MODO" = usuario ]; then
  run mkdir -p "$FERRAMENTAS/ffmpeg"
  if [ -x "$PY" ]; then ok "Python já instalado ($("$PY" --version 2>&1))"; else
    if [ "$DRY_RUN" = 1 ]; then printf '  [dry-run] baixar Python %s e conferir o SHA-256\n' "$PY_VERSAO"; else
      echo "  Baixando o Python $PY_VERSAO (~20 MB)…"
      baixar_conferido "$PY_URL" "$PY_SHA256" "$TMP/python.tar.gz"
      tar -xzf "$TMP/python.tar.gz" -C "$FERRAMENTAS"
      ok "Python $("$PY" --version 2>&1 | awk '{print $2}') instalado, SHA-256 conferido"
    fi
  fi
  for ferramenta in ffmpeg ffprobe; do
    if [ -x "$FERRAMENTAS/ffmpeg/$ferramenta" ]; then ok "$ferramenta já instalado"; continue; fi
    if [ "$DRY_RUN" = 1 ]; then printf '  [dry-run] baixar %s e conferir o SHA-256\n' "$ferramenta"; continue; fi
    soma="$FFMPEG_SHA256"; [ "$ferramenta" = ffprobe ] && soma="$FFPROBE_SHA256"
    echo "  Baixando o $ferramenta (~25 MB)…"
    baixar_conferido "$FFMPEG_URL/$ferramenta.zip" "$soma" "$TMP/$ferramenta.zip"
    unzip -o -q "$TMP/$ferramenta.zip" -d "$FERRAMENTAS/ffmpeg"
    chmod 755 "$FERRAMENTAS/ffmpeg/$ferramenta"
    xattr -d com.apple.quarantine "$FERRAMENTAS/ffmpeg/$ferramenta" 2>/dev/null || true
    ok "$ferramenta instalado, SHA-256 conferido"
  done
else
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
fi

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
  if [ -z "${SOULSEEK_USUARIO:-}" ] && [ -t 0 ] && [ "$DRY_RUN" = 0 ]; then pedir_conta; fi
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
    humano "Informe a conta Soulseek no painel, botão 'Conta Soulseek' no topo. Um nome novo cria a conta no primeiro acesso."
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
passo "8b. App ~/Applications/Garimpo Digital.app (painel)"
# O app se chamava "Soulseek Playlist". Só o lançador que este instalador criou (confere pelo identificador) é trocado.
ANTIGO_APP="$HOME/Applications/Soulseek Playlist.app"
if [ -f "$ANTIGO_APP/Contents/Info.plist" ] && grep -q 'local.soulseek-playlist.painel' "$ANTIGO_APP/Contents/Info.plist"; then
  if [ "$DRY_RUN" = 1 ]; then printf '  [dry-run] remover o lançador antigo %s (agora: Garimpo Digital)\n' "$ANTIGO_APP"
  else rm -rf "$ANTIGO_APP"; ok "lançador antigo 'Soulseek Playlist' trocado por 'Garimpo Digital'"; fi
fi
if [ -d "$PAINEL_APP" ] && [ "$ATUALIZAR" = 0 ]; then ok "já existe"; else
  run mkdir -p "$PAINEL_APP/Contents/MacOS" "$PAINEL_APP/Contents/Resources"
  run cp "$PACOTE/tools/painel/marca/garimpo.icns" "$PAINEL_APP/Contents/Resources/garimpo.icns" || true
  if [ "$DRY_RUN" = 0 ]; then
    cat > "$PAINEL_APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Garimpo Digital</string>
  <key>CFBundleIdentifier</key><string>local.soulseek-playlist.painel</string>
  <key>CFBundleVersion</key><string>1.2</string>
  <key>CFBundleIconFile</key><string>garimpo</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>garimpo-digital</string>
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
    } > "$PAINEL_APP/Contents/MacOS/garimpo-digital"
    chmod 700 "$PAINEL_APP/Contents/MacOS/garimpo-digital"
  fi
  ok "criado; abre o painel em http://127.0.0.1:$PAINEL_PORTA (só local), sobe o slskd se preciso"
fi
# Painel antigo ainda rodando: ele continuaria servindo o código velho (o lançador só sobe
# o painel se não houver um). Para só o processo que escuta na porta do painel e que é o
# painel.py deste app; o lançador sobe o novo logo em seguida.
if [ "$DRY_RUN" = 0 ]; then
  for pid in $(/usr/sbin/lsof -ti "tcp:$PAINEL_PORTA" -sTCP:LISTEN 2>/dev/null); do
    if /bin/ps -o command= -p "$pid" 2>/dev/null | grep -q "tools/painel.py"; then
      kill "$pid" 2>/dev/null && ok "painel anterior encerrado (o novo sobe em seguida)"
      for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    fi
  done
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
ok "App em $DESTINO (python: $DESTINO/.venv/bin/python; modo $MODO)"
ok "slskd em $SLSKD_DIR; painel e API em http://127.0.0.1:5030 (só local)"
echo "  Próximo passo: abra o app Garimpo Digital (em ~/Applications), conecte a conta"
echo "  Soulseek no painel do slskd e importe uma playlist pelo link do Spotify."
echo "  Com o Hermes: cd \"$DESTINO\" && hermes --tui  (ele segue o .hermes.md)."
echo "  Sem o Hermes: siga hermes/HERMES.md, seção \"Criar uma playlist nova\"."
