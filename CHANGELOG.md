# Histórico de versões

## 1.1.1

- **Disjuntor da conexão**: se a conta Soulseek fica 10 minutos seguidos sem conectar (servidor que fecha a conexão, bloqueio de IP, rede ruim), o app desliga o slskd, que sozinho ficaria tentando sem parar, e só tenta de novo depois de 30 min, 1 h, 2 h e 4 h (uma tentativa por vez). O topo mostra "tentativas em pausa até HH:MM" e o botão **Tentar agora**. Isso evita agravar um bloqueio temporário do servidor.

## 1.1.0

- **Liberar Soulseek**: botão no topo do painel para usar a mesma conta em outro programa (SoulseekQt, Nicotine+). Desliga o slskd, pausa a reconexão automática e mostra "Soulseek liberado"; **Reconectar o app** volta a conectar. Recusa durante uma rodada de downloads.

## 1.0.1

- Corrige a atualização por cima de um painel que já estava aberto: o painel antigo continuava rodando e mostrava `{{NOME}}` no lugar do nome. O instalador agora encerra o painel anterior (só o processo deste app, na porta do painel) antes de abrir o novo, e a página nunca mostra o marcador cru.

## 1.0.0 — Garimpo Digital

Primeira versão publicada com o nome Garimpo Digital (antes, Soulseek Playlist).

- **Playlists do YouTube** além das do Spotify, com separação conservadora de artista e título e tolerância de duração.
- **Atualizar lista**: lê a playlist de novo e acrescenta só as faixas novas; as que saíram deixam de ser buscadas; prontas nunca são tocadas; backup antes de mudar. Importar de novo um link já existente oferece essa atualização em vez de duplicar.
- **Excluir playlist**: apaga a playlist do app e, se escolhido, os arquivos prontos e baixados que o app registrou, com prévia e confirmação digitada. Permanente (sem Lixeira).
- **Como usar**: guia dentro do app (botão violeta no alto), com diagramas e dúvidas comuns.
- Aviso "Nada foi baixado ainda" depois de importar, para o usuário saber que falta clicar em **Iniciar downloads**.
- Catálogos de nomes (Deezer, MusicBrainz e Discogs opcional), buscas de reserva e entrega em MP3 320 com cópia "Sem perda".
- Novo instalador: `~/Applications/Garimpo Digital.app` (o lançador antigo é removido).

Para atualizar, cole de novo a linha de instalação do README.
