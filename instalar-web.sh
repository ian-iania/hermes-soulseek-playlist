#!/bin/bash
# Instalação (e atualização) em uma linha, para colar no Terminal:
#
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/ian-iania/hermes-soulseek-playlist/main/instalar-web.sh)"
#
# Baixa o código do GitHub para ~/.local/share/soulseek-playlist/codigo e roda o
# instalar.sh. Rodar de novo atualiza para a versão mais nova (playlists e músicas
# ficam como estão). Opções do instalar.sh vão depois de um "_":
#   /bin/bash -c "$(curl -fsSL …/instalar-web.sh)" _ --com-hermes
set -euo pipefail
umask 077

REPO="ian-iania/hermes-soulseek-playlist"
REF="${SOULSEEK_REF:-main}"
CODIGO="$HOME/.local/share/soulseek-playlist/codigo"

if [ "$(uname -s)" != Darwin ] || [ "$(uname -m)" != arm64 ]; then
  echo "Este app precisa de um Mac com chip Apple (M1 ou mais novo)." >&2
  exit 1
fi

echo "=============================================================="
echo "  Soulseek Playlist: instalação"
echo "  Leva de 5 a 15 minutos. Deixe esta janela aberta até o fim."
echo "=============================================================="
echo "Baixando a versão mais nova do app…"

tmp="$(mktemp -d)"
curl -fsSL --retry 3 "https://codeload.github.com/$REPO/tar.gz/$REF" -o "$tmp/codigo.tar.gz"
mkdir "$tmp/codigo"
tar -xzf "$tmp/codigo.tar.gz" -C "$tmp/codigo" --strip-components 1
if [ ! -f "$tmp/codigo/instalar.sh" ]; then
  echo "O download veio incompleto. Tente de novo em alguns minutos." >&2
  rm -rf "$tmp"
  exit 1
fi
mkdir -p "$(dirname "$CODIGO")"
rm -rf "$CODIGO.anterior"
if [ -d "$CODIGO" ]; then mv "$CODIGO" "$CODIGO.anterior"; fi
mv "$tmp/codigo" "$CODIGO"
rm -rf "$CODIGO.anterior" "$tmp"

opcoes=(--abrir)
if [ -d "$HOME/Music/Soulseek-Playlist/tools/canonical-app" ]; then
  echo "Instalação anterior encontrada: vou atualizar (suas playlists ficam como estão)."
  opcoes+=(--atualizar)
fi
exec bash "$CODIGO/instalar.sh" "${opcoes[@]}" "$@"
