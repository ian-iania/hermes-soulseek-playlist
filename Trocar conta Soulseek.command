#!/bin/bash
# Dê dois cliques para informar ou trocar a conta Soulseek usada pelo app.
cd "$(dirname "$0")" || exit 1
clear
echo "=============================================="
echo "  Conta Soulseek do Soulseek Playlist"
echo "  A senha não aparece enquanto você digita: é normal."
echo "=============================================="
bash ./instalar.sh --trocar-conta
echo
echo "Abra o painel (app 'Soulseek Playlist'): em até um minuto o aviso do topo"
echo "deve mudar para 'Soulseek conectado'. Se continuar 'desconectada', o nome"
echo "provavelmente já é de outra pessoa ou a senha está errada: rode de novo."
echo
read -r -p "Pressione Enter para fechar esta janela." _
