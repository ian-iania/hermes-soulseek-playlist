#!/bin/bash
# Dê dois cliques neste arquivo para instalar (ou atualizar) o Soulseek Playlist.
# Não precisa de conta de administrador, Homebrew nem git.
cd "$(dirname "$0")" || exit 1
clear
echo "=============================================="
echo "  Instalando o Soulseek Playlist"
echo "  Leva de 5 a 15 minutos. Deixe esta janela aberta."
echo "=============================================="
opcoes=(--abrir)
if [ -d "$HOME/Music/Soulseek-Playlist/tools/canonical-app" ]; then
  echo "  Instalação anterior encontrada: vou atualizar (suas playlists ficam como estão)."
  opcoes+=(--atualizar)
fi
bash ./instalar.sh "${opcoes[@]}"
codigo=$?
echo
if [ "$codigo" -eq 0 ]; then
  echo "Pronto! O painel abriu no navegador. Da próxima vez, abra o app"
  echo "'Soulseek Playlist' pelo Launchpad ou pelo Spotlight (Command + espaço)."
else
  echo "A instalação parou. Leia as linhas marcadas com [VOCÊ] acima:"
  echo "elas dizem o que fazer. Depois, dê dois cliques neste arquivo de novo."
fi
echo
read -r -p "Pressione Enter para fechar esta janela." _
