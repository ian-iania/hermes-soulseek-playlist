#!/usr/bin/env bash
# Preflight SOMENTE LEITURA para a instalação padrão do Hermes (~/.hermes) neste Mac.
# Não instala nada, não lê valores de segredos. Grava o relatório em registro/preflight-<data>.txt.
# Uso: bash scripts/preflight-mac.sh
set -u
HL="$(cd "$(dirname "$0")/.." && pwd)"; mkdir -p "$HL/registro"
OUT="$HL/registro/preflight-$(date +%Y%m%d-%H%M%S).txt"
exec > >(tee "$OUT") 2>&1
ok(){ printf '  [OK]    %s\n' "$1"; }; warn(){ printf '  [ATEN]  %s\n' "$1"; }; bad(){ printf '  [FALTA] %s\n' "$1"; }

echo "== Sistema ($(date))"
[ "$(uname -s)" = Darwin ] && ok "macOS $(sw_vers -productVersion)" || bad "não é macOS"
[ "$(uname -m)" = arm64 ] && ok "Apple Silicon" || bad "arquitetura $(uname -m): o instalador macOS é só Apple Silicon"
echo "  usuário: $(whoami)   HOME: $HOME   shell: $SHELL"
free=$(df -g "$HOME" | awk 'NR==2{print $4}'); [ "${free:-0}" -ge 10 ] && ok "disco livre: ${free} GB" || bad "disco livre: ${free} GB (< 10 GB)"

echo "== Pré-requisitos oficiais (git, curl, tar, shasum)"
xcode-select -p >/dev/null 2>&1 && ok "Command Line Tools: $(xcode-select -p)" || bad "Command Line Tools ausentes → xcode-select --install"
for c in git curl tar shasum; do command -v $c >/dev/null && ok "$c" || bad "$c ausente"; done
echo "== Informativo (o instalador traz versões próprias)"
for c in brew node npm python3 uv rg ffmpeg codex claude; do command -v $c >/dev/null && echo "  - $c: $(command -v $c)" || echo "  - $c: ausente"; done

echo "== Instalação existente"
[ -e "$HOME/.hermes" ] && bad "~/.hermes JÁ EXISTE ($( [ -L "$HOME/.hermes" ] && echo "link → $(readlink "$HOME/.hermes")" || echo pasta)) — decidir antes" || ok "~/.hermes inexistente"
[ -e "$HOME/hermes-spike-home" ] && warn "~/hermes-spike-home existe (layout do spike antigo)"
command -v hermes >/dev/null && warn "hermes já no PATH: $(command -v hermes)" || ok "nenhum hermes no PATH"
ls -d /Applications/Hermes*.app "$HOME/Applications/Hermes"*.app 2>/dev/null | sed 's/^/  [ATEN]  app encontrado: /'
grep -ls 'hermes' "$HOME/.zshrc" "$HOME/.zprofile" 2>/dev/null | sed 's/^/  [ATEN]  menção a hermes em: /'

echo "== Credenciais que o Hermes pode adotar sozinho (só nomes)"
env | grep -E '^(ANTHROPIC|OPENAI|OPENROUTER|GEMINI|GOOGLE_API|NOUS|HERMES|CLAUDE|AWS|GH_|GITHUB_|COPILOT)[A-Z_]*=' | sed 's/=.*/=<definida>/; s/^/  [ATEN]  /'
for f in "$HOME/.claude/.credentials.json" "$HOME/.codex/auth.json"; do [ -e "$f" ] && warn "existe $f"; done
command -v gh >/dev/null && gh auth status >/dev/null 2>&1 && warn "gh autenticado → vira provedor 'copilot' no Hermes"

echo "== Rede"
for u in https://hermes-agent.nousresearch.com/install.sh https://github.com https://registry.npmjs.org https://pypi.org/simple/ https://auth.openai.com https://chatgpt.com; do
  code=$(curl -s -o /dev/null -m 10 -I -w '%{http_code}' "$u"); [ "$code" != 000 ] && ok "$u ($code)" || bad "$u inacessível"; done

echo; echo "Relatório: $OUT"
