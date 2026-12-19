# Problemas e soluções

Guia para quando algo não funciona como esperado. Cada problema mostra o que aparece na tela, por que acontece e o que fazer. Os comandos de diagnóstico só **leem** informações: não mudam nada e não mostram senhas.

O painel tem um link **Problemas?** no topo que abre esta página.

## Diagnóstico rápido

```mermaid
flowchart TD
    A[Algo não funciona] --> B{O que diz o topo do painel?}
    B -->|slskd fora do ar| C[Abra o app Garimpo Digital de novo]
    B -->|Conta desconectada| D{A mesma conta está aberta<br/>em outro programa Soulseek?}
    D -->|Sim| E[Feche o outro programa<br/>e clique em Reconectar]
    D -->|Não| F[Conta Soulseek: confira nome e senha<br/>ou crie outro nome]
    B -->|Soulseek conectado| G{O problema é na importação<br/>ou no download?}
    G -->|Importação| H[Playlist precisa ser pública<br/>veja Importação do Spotify]
    G -->|Download| I[Veja Faixas que não baixam]
```

---

## Conta Soulseek

### Reconexão automática

O nome e a senha ficam gravados no Mac desde a primeira conexão, em `~/Library/Application Support/slskd/slskd.yml`, um arquivo que só o seu usuário pode ler. Quando a conexão cai (por exemplo, porque o Mac dormiu), o painel reconecta sozinho, desde que haja músicas para buscar ou baixar:

1. Espera 30 segundos, para o próprio slskd tentar.
2. Reinicia o slskd, que entra de novo com a conta gravada. O topo mostra **"Reconectando … ao Soulseek…"**.
3. Se não der certo, tenta de novo depois de 2, 5, 10 e 15 minutos, e então a cada 30 minutos.

Se a conta cair de novo logo depois de reconectar, duas vezes seguidas, quase sempre ela está aberta em outro programa. Reconectar outra vez derrubaria esse programa, e os dois ficariam se derrubando. Por isso a reconexão automática pausa por 1 hora e o painel explica o motivo. O botão **Reconectar** desfaz a pausa na hora.

Com o Mac dormindo nada acontece: a reconexão vem quando ele acorda.

### "Conta Soulseek desconectada" depois de já ter funcionado

Se o painel estiver reconectando sozinho (veja acima), não é preciso fazer nada.

**O que acontece:** a conta conectou, as buscas começaram e depois tudo parou.

**Causa mais comum: a mesma conta aberta em outro lugar.** O Soulseek aceita **uma conexão por conta**. Quando outro programa entra com o mesmo nome (SoulseekQt, Nicotine+, outro computador, outro Mac com este app), o servidor derruba a conexão anterior. Um programa derruba o outro.

**O que fazer:**
1. Feche o outro programa Soulseek. Confira também se ele não está aberto em outro computador.
2. No topo do painel, clique em **Reconectar**. O slskd reinicia e, em até um minuto, o topo mostra **"Soulseek conectado"**.
3. Se algumas faixas ficaram em **"Erro na busca"**, clique em **Rebuscar agora**.

Para usar o SoulseekQt e este app ao mesmo tempo, crie uma conta para cada um. Para usar a mesma conta no outro programa por um tempo, clique em **Liberar** no topo do painel (o app desliga o slskd e não reconecta sozinho) e, depois, em **Reconectar o app**.

Outras causas, menos comuns: VPN, rede de empresa ou faculdade que bloqueia o Soulseek, ou Wi-Fi instável. Teste em outra rede (por exemplo, o roteador do celular).

### "Soulseek recusou a conexão: tentativas em pausa até HH:MM"

O servidor do Soulseek aceita a conexão e a fecha logo em seguida, ou a conta ficou 10 minutos seguidos sem conectar. Para não piorar um possível bloqueio temporário do servidor, o app desliga o slskd e tenta de novo sozinho depois de 30 min, 1 h, 2 h e 4 h (uma tentativa por vez). Se o SoulseekQt ou outro programa também não conecta na mesma rede, o problema não é do app: costuma ser bloqueio do servidor, do roteador ou do provedor e passa sozinho. Para testar outra rede, use o hotspot do celular. O botão **Tentar agora** tenta já; cada tentativa a mais pode alongar um bloqueio.

### "Conta Soulseek desconectada" desde o começo

**Causa:** o nome de usuário já pertence a outra pessoa e a senha não confere, ou a senha foi digitada errada.

**O que fazer:** clique em **Conta Soulseek**, informe a senha certa ou escolha outro nome (de preferência com números) e clique em **Salvar e conectar**. Uma conta nova é criada sozinha no primeiro acesso.

### "Nenhuma conta Soulseek configurada"

Clique em **Conta Soulseek** e informe nome e senha.

### "slskd fora do ar"

O slskd é o programa que conversa com a rede Soulseek. Ele para quando o Mac é desligado ou quando alguém o encerra.

**O que fazer:** feche a aba do painel e abra o app **Garimpo Digital** de novo (Command + espaço, digite `Garimpo Digital`, Enter).

### Ver o que o slskd registrou

Cole no Terminal e mande o resultado para quem está ajudando:

```bash
echo "== slskd"; grep -iE "login|logged|disconnect|kick|password|server|error" "$HOME/Library/Application Support/slskd/logs/service.stdout.log" | tail -n 25; echo "== erros nas faixas"; grep -ho '"error_type": "[A-Za-z]*"' "$HOME/Music/Soulseek-Playlist/"*/progresso.json | sort | uniq -c
```

Como ler: um aviso de "kicked" ou de "logged in elsewhere" significa que a conta foi aberta em outro lugar; um aviso de senha inválida significa que o nome é de outra pessoa ou que a senha está errada.

---

## Importação do Spotify

### "Playlist não encontrada: o Spotify só mostra a lista se ela for pública"

**Causa:** o app lê a playlist **sem login**, pela página pública que o Spotify usa para incorporar playlists em sites. Uma playlist privada não aparece para quem não está logado: o Spotify responde "página não encontrada" para ela.

**O que fazer:**
1. No Spotify, abra a playlist, clique em **"…"** e escolha **"Tornar pública"**.
2. Importe de novo no painel.
3. Depois da importação, se quiser, volte a playlist para privada. O app só precisa dela pública **enquanto monta a lista**. Os downloads usam a lista já salva no Mac.

Se a playlist for de outra pessoa e você não puder torná-la pública, copie as faixas para uma playlist sua: selecione todas (Command + A), clique com o botão direito, escolha **Adicionar à playlist** → **Nova playlist** e torne essa nova pública.

**Como conferir antes de importar:** abra `https://open.spotify.com/embed/playlist/<ID>` numa janela anônima do navegador (o ID é o trecho depois de `/playlist/` no link). Se aparecer o player com as faixas, o app consegue importar.

A mesma mensagem aparece se o link estiver incompleto ou se a playlist tiver sido apagada.

### "O Spotify só entrega as 100 primeiras faixas"

A página pública do Spotify mostra no máximo 100 faixas. O painel avisa quantas foram importadas e quantas a playlist tem de verdade.

**O que fazer:** divida a playlist em partes de até 100 faixas no Spotify e importe cada parte.

### "O formato da página do Spotify mudou"

Isto, sim, indica que o Spotify mudou a página e o app precisa de atualização. Avise quem mantém o projeto e, depois da correção, atualize colando de novo a linha de instalação.

### "Link inválido"

Use o link da playlist: no Spotify, **"…"** → **Compartilhar** → **Copiar link da playlist**. Links de álbum, artista ou música não funcionam.

---

## Importação do YouTube

Do YouTube o app só lê a lista de vídeos (título, canal e duração); as músicas vêm sempre do Soulseek.

### "Playlist não encontrada: o YouTube só mostra a lista se ela for pública ou não listada"

**O que fazer:** no YouTube, abra a playlist, clique no lápis (ou em **"…"**) e mude a visibilidade para **Pública** ou **Não listada**. Importe de novo. Depois pode voltar a privada.

"Gostei", "Assistir mais tarde" e as listas da biblioteca são sempre privadas: copie os vídeos para uma playlist sua.

### "Este link é de um vídeo, não de uma playlist" / "Mix automático"

Use o link da própria playlist (`youtube.com/playlist?list=…`). Um "Mix" (link com `list=RD…`) é gerado pelo YouTube e muda a cada vez: salve os vídeos numa playlist sua e use o link dela.

### "N vídeos indisponíveis ficaram de fora"

Vídeos apagados, privados ou bloqueados no Brasil não aparecem para quem não está logado. Canais oficiais ("Artista - Topic") às vezes são bloqueados por região. Nada a fazer no app; se quiser a música, adicione-a de novo à playlist (por outro vídeo) e importe de novo, ou ponha o nome numa playlist do Spotify.

### Muitas faixas em "Revisar"

O título de um vídeo é texto livre. O app separa artista e título quando o vídeo segue o padrão "Artista - Título"; os outros ficam em **Revisar** e não são buscados. Para cada um:
- **Usar palpite:** quando os catálogos reconhecem o vídeo, a faixa mostra "Palpite: Artista – Título". Um clique aplica o palpite (com a duração do catálogo, se o vídeo não tem duração) e a faixa volta para a busca.
- **Editar:** informe artista e título (mantenha a versão, como "(Original Mix)"). Se o vídeo não informa a duração, preencha também a duração (minutos:segundos); sem ela não dá para conferir o arquivo. A faixa volta para a fila com o novo nome.
- **Excluir:** para vídeos que não são música (ou sets inteiros). Digite `excluir` e aperte **Enter**.

Vídeos com mais de 20 minutos vão para "Revisar" porque costumam ser sets, não faixas.

### Faixa achada com artista e título invertidos

Alguns vídeos vêm como "Título - Artista". O app testa as duas leituras com o mesmo resultado de busca e mostra "achada com artista e título invertidos" no detalhe. O arquivo pronto sai com o nome na ordem certa.

### "O formato da página do YouTube mudou"

O app parou para não importar a lista pela metade (leu menos vídeos do que o YouTube anuncia). Avise quem mantém o projeto e, depois da correção, atualize colando de novo a linha de instalação.

### Faixa "não encontrada" mesmo existindo no YouTube

As causas mais comuns, em ordem: o Soulseek só tem a música em MP3 abaixo de 320 (recusado de propósito); existe outra versão com outra duração (radio edit; recusada de propósito); o nome no vídeo é diferente do oficial. Para o último caso o app procura o nome oficial no Deezer, no MusicBrainz e, com token, no Discogs (botão **Catálogos**). Se ainda assim não achar, use **Editar** com o nome que aparece no Discogs ou no Beatport.

---

## Editar e excluir faixas

- **"Esta faixa está na fila ou baixando"**: só dá para editar uma faixa que não está em andamento. Espere terminar ou falhar, ou exclua.
- **"A alteração entra assim que a rodada terminar"**: a playlist estava numa rodada de downloads. A faixa mostra "alteração pendente" até ser aplicada (em playlists novas, em segundos; nas criadas antes desta versão, em até uns 10 minutos).
- Excluir não apaga arquivos já prontos no disco e não muda a numeração das outras faixas.

---

## Faixas que não baixam

O Soulseek é uma rede de pessoas compartilhando arquivos dos próprios computadores. Uma faixa só baixa se alguém que a tem estiver online naquele momento, por isso parte da lista demora mais.

| O que aparece na faixa | O que significa | O que fazer |
| --- | --- | --- |
| Ainda não buscada | Esperando a vez | Nada; o app busca uma faixa por vez. |
| Na fila do outro usuário | A pessoa que tem o arquivo está atendendo outros downloads | Esperar. Nas playlists novas, se nada começar em 30 min e outra pessoa tiver o arquivo, o app troca de usuário sozinho ("trocou de usuário 1×" no detalhe). Sem outra fonte, depois de 6 horas o app cancela e busca de novo. |
| Fila parada (outro usuário sem resposta) | A pessoa saiu da rede no meio | O app volta a tentar sozinho. |
| Não encontrada ↻ | Ninguém online tinha a faixa no formato aceito | O app tenta de novo em 30 min, 1 h, 2 h, 4 h e depois a cada 6 h, por 7 dias. **Rebuscar agora** força uma nova busca na hora. |
| Erro na busca ↻ | O slskd recusou a busca, quase sempre porque a conta estava desconectada | Confira se o topo diz "Soulseek conectado" e clique em **Rebuscar agora**. |
| Download falhou ↻ / Arquivo reprovado ↻ | O download caiu ou o arquivo baixado não passou na verificação de áudio | O app procura outra fonte sozinho. |
| Revisar versão | O título tem "Mixed" (versão emendada de DJ mix) e o app não escolhe sozinho | Procure a versão desejada manualmente ou retire a faixa da playlist. |
| Não encontrada (desistiu após 7 dias) | Ninguém compartilhou a faixa nesse período | Clique em **Rebuscar** na linha da faixa para mais 7 dias, ou procure em outra loja. |

Desde a versão com o botão **Reconectar**, se a conta cair no meio do lote, o app **pausa** as buscas e mantém as faixas como "Ainda não buscada". Ele retoma sozinho quando a conta volta, em vez de marcar a lista inteira como "Erro na busca".

### Tudo parado, mas a conta está conectada

- **O Mac dormiu?** Com a tampa fechada ou o Mac em repouso, os downloads param. Quando o Mac acorda, o painel reconecta a conta sozinho e os downloads continuam.
- **A playlist está pausada?** Se aparecer o botão **Retomar**, clique nele.
- **Outra playlist está sendo processada?** O painel trabalha uma playlist por vez; o topo mostra "Trabalhando em: …".

---

## Instalação e painel

| O que aparece | O que fazer |
| --- | --- |
| No Terminal: `command not found` ou nada acontece | A linha foi copiada pela metade. Copie de novo, do `/bin/bash` até o último `"`. |
| A instalação parou | Leia as linhas marcadas com **[VOCÊ]** no Terminal: elas dizem o que fazer. Depois, cole a linha de instalação de novo. |
| "O painel não iniciou" | Mande para quem está ajudando o arquivo `painel.log`, em **Música** → **Soulseek-Playlist** → **operations**. |
| "runner terminou com código …" no topo | Mande o arquivo `painel-runner-<data>.log`, que fica na pasta `operations` dentro da pasta da playlist em **Música** → **Soulseek-Playlist**. |

## Pedir ajuda

Mande para quem está ajudando:
1. Uma foto ou captura da tela do painel.
2. O resultado do comando de [Ver o que o slskd registrou](#ver-o-que-o-slskd-registrou).
3. Se houver, o arquivo de log citado na mensagem de erro.
