# Histórico de versões

## 1.13.0

- O painel ganhou capas gráficas, progresso por origem e menus por faixa. Biblioteca e conta ficam em **Configurações**. As ações secundárias da playlist ficam em **Mais ações**.
- **Ouvir e classificar** abre o player com forma de onda, saltos de tempo e volume. O áudio vem de arquivos disponíveis no Mac.
- O editor lateral permite escolher gênero e tags e avançar para a próxima pendência. As escolhas ficam neste navegador, sem alterar os arquivos.
- A atualização usa o instalador existente. Não é preciso recriar playlists ou alterar suas regras para usar o painel.

## 1.12.0

- **Cadastro manual**: em **+ Nova playlist**, a opção **Digitar as faixas** cria uma playlist sem link do Spotify ou do YouTube. Uma faixa por linha, no formato `Artista - Título (versão) 6:15`.
- A duração é opcional. Sem ela, a faixa fica em "Revisar" e não é buscada até você informar a duração em **Editar**.
- **Adicionar faixas** acrescenta músicas a uma playlist digitada; as que já estão na lista são ignoradas.
- Como nas importações, os downloads começam desligados.

## 1.11.0

- **Versão completa**: o Spotify costuma listar a edição curta (2:56) de uma faixa que existe inteira (7:41), e o app buscava a curta. Agora as faixas do Spotify com menos de 5 minutos são conferidas no Deezer e na Apple Music e, se eles não tiverem, no YouTube. Só vale a mesma música, do mesmo artista e com o mesmo remixador; ao vivo, sets e trechos mixados ficam de fora. Com fonte segura a troca é automática; na dúvida, o painel oferece e espera; fonte fraca é ignorada.
- A curta só vai para a Lixeira depois que a completa chegar e for conferida. Antes disso, "Ficar com a curta" desfaz a troca.
- **Recarregar**: lê a playlist de novo, traz de volta as faixas excluídas, põe na fila as que foram apagadas do disco, busca de novo as não achadas e confere as curtas. O que já existe não é buscado. A cópia do código da playlist é atualizada, com backup.
- Playlists que já estavam no app só mudam quando você clica em Recarregar.

## 1.10.0

- **Marca nova**: símbolo em forma de G, em que a barra amarela é a faixa encontrada. Está no topo das páginas, no ícone da aba e no ícone do app no Mac. Arquivos em `docs/marca`.
- **Visual novo** no painel, na Analytics e no guia: fundo quase preto no modo escuro do sistema, claro no modo claro, e um só amarelo para a ação principal e para o que foi baixado. O verde fica só para "conectado".
- O foco do teclado aparece em todos os botões, e os pares de cor de texto têm contraste de pelo menos 4,5:1 nos dois modos.
- Correção: em janelas de até 1440 px, os botões Editar e Excluir da lista de faixas podiam sair da tela.
- Nenhuma regra de busca, download ou conferência mudou.

## 1.9.1

- **Números que somam**: o funil mostrava "A baixar 50" mesmo com 40 já baixadas, porque cada etapa era acumulada. No lugar, o balanço divide a playlist em **já no computador + baixadas + faltam**, que sempre dão o total, e diz por que cada faixa ainda falta.
- **Analytics com a mesma conta do painel**: total, já no computador, baixadas e faltam, no geral e por playlist, com linha de total. Abre em "Tudo", e os números que não somam o total dizem por quê.
- Os filtros da lista são as mesmas partes do balanço, com a quantidade em cada um.
- **Histórico recuperado refeito**: downloads feitos por outra instalação do app no mesmo Mac tinham entrado em algumas faixas. São retirados do log, e as datas afetadas são corrigidas.
- A barra da esquerda mostra quantas você já tem também nas playlists com "falta iniciar os downloads".

## 1.9.0

- **Atualizar lista também procura no disco**: além de ler a playlist de novo, procura no computador todas as faixas que ainda faltam, nas pastas do botão **Biblioteca**. Antes só fazia isso quando entrava faixa nova. Se a playlist não puder ser lida (privada, sem internet), a procura no disco é feita mesmo assim.
- O aviso diz quantas faixas foram procuradas, entre quantos arquivos, e quantas foram achadas.
- **HD externo**: com o HD desconectado, ou se a varredura for cortada pelo limite de tempo, as faixas já achadas continuam marcadas em vez de voltar para a busca. A tela Biblioteca mostra a pasta que não está acessível. O limite de tempo subiu de 2 para 5 minutos.

## 1.8.0

- **Histórico recuperado**: o log de eventos é completado com o que o slskd já tinha gravado de cada download antigo: hora exata do pedido, do começo e do fim, velocidade, usuário e motivo da falha. A Analytics passa a mostrar espera, velocidade e falhas do passado. Só entram os downloads que dá para ligar com certeza a uma faixa.
- **Correção da hora das baixadas**: a Analytics usava a hora da última conferência, que o app regrava a cada rodada, e por isso exagerava o tempo até baixar e errava os dias e horários. Agora usa o fim do download (slskd ou, sem ele, o horário do arquivo).
- Depois de cada rodada, o log ganha também o fim e a velocidade exatos dos downloads dela.

## 1.7.0

- **Página Analytics** (botão no topo do painel, ou `http://127.0.0.1:5031/analytics`), para todas as playlists ou uma só, em 7, 30, 90 dias ou tudo: total e baixadas, tempo médio e mediano, ranking dos usuários do Soulseek que mais enviam (músicas, entregas, espera, velocidade), baixadas por dia e por hora, motivos das falhas, em que tentativa a música chegou e um resumo por playlist, com quem a criou.
- O topo do painel quebra em duas linhas em janelas menores, em vez de cortar o botão **+ Nova playlist**.
- O log de eventos passa a dizer de qual usuário foi cada download que falhou, e registra quando o app abriu.

## 1.6.0

- **Log de eventos**: cada playlist passa a guardar, com data e hora, tudo o que acontece com ela em `eventos.jsonl`: entrada, buscas (texto, duração, respostas), faixa achada, download pedido, começado, concluído ou que falhou, troca de usuário, novas tentativas e rodadas. As quedas e voltas do Soulseek ficam em `eventos-soulseek.jsonl`, na pasta do app.
- Botão **Baixar histórico**: planilha CSV da playlist, para analisar o desempenho.
- Vale também para as playlists que já existem, sem atualizar nada nelas; o passado é montado com as datas que o app já guardava e marcado como `reconstruido`.
- Quem grava é o painel, não o código que baixa: um erro no log não atrapalha os downloads.

## 1.5.0

- **Funil da playlist**: no lugar dos oito blocos e da barra colorida, o painel mostra "Você já tem X de Y" e as etapas Na playlist → A baixar → Procuradas → Achadas → Baixadas. Cada etapa é a anterior menos as saídas escritas embaixo dela, então a conta sempre fecha. Clicar em uma saída filtra a lista.
- "Já no computador" passa a contar no total que você tem, no funil e na barra da esquerda.
- Correções na contagem: "Voltaram à fila" contava faixas que já estavam em outros blocos, e "Ainda não buscadas" incluía faixas já buscadas que voltaram para a busca. Agora cada faixa conta uma vez só.
- Só o painel mudou: busca, downloads e playlists existentes ficam como estão.

## 1.4.1

- Correção: no macOS, as pastas atrás de um atalho (como `/var`, que aponta para `/private/var`) passavam a aparecer pelo caminho "resolvido". Agora o painel e o **Mostrar no Finder** usam o caminho como você o conhece. Isso fazia 5 testes falharem durante a instalação da 1.4.0 no Mac; o app funcionava, mas o instalador mostrava as falhas.

## 1.4.0

- **Já tenho no computador**: ao importar uma playlist (e ao atualizar a lista), o app confere cada faixa com as músicas do Mac antes de qualquer download. Olha a pasta **Música**, as pastas que você acrescentar no novo botão **Biblioteca** (por exemplo, um HD externo) e as pastas de entrega das suas playlists. As faixas achadas aparecem como **Já tenho no computador**, com o formato e o caminho do arquivo, e não são baixadas.
- As regras são as mesmas do Soulseek: mesmo título e versão no nome do arquivo (também "03 Título" dentro de Artista/Álbum, como no Apple Music), artista no nome ou na pasta, duração medida no áudio e qualidade conferida no arquivo (sem perda ou MP3 320 em todos os quadros). Cópia em qualidade menor (MP3 abaixo de 320, AAC) não conta: a faixa é baixada e o painel avisa "no computador só em MP3 192 kbps".
- Em cada faixa: **Mostrar no Finder**, **Copiar caminho** e **Baixar mesmo assim** (a faixa volta para a busca e não é marcada de novo). Em cada playlist: **Conferir no computador**, para quando você acrescentar músicas depois. Novo filtro e nova cor "Já no computador" na barra de progresso.
- O app só lê essas pastas: nunca move, renomeia nem apaga arquivos seus. Faixas prontas, em andamento ou excluídas não são tocadas.

## 1.3.0

- **Disjuntor da conexão**: se a conta Soulseek fica 10 minutos seguidos sem conectar (servidor que fecha a conexão, bloqueio de IP, rede ruim), o app desliga o slskd, que sozinho ficaria tentando sem parar, e só tenta de novo depois de 30 min, 1 h, 2 h e 4 h (uma tentativa por vez). O topo mostra "tentativas em pausa até HH:MM" e o botão **Tentar agora**. Isso evita agravar um bloqueio temporário do servidor.

## 1.2.2

- **Senha do Soulseek guardada**: ao salvar a conta, o app confere o login no Soulseek. Se a senha for recusada, volta sozinho para a conta anterior em vez de sobrescrever uma senha que funcionava; se for aceita, guarda também uma cópia no Keychain do Mac.
- O formulário "Conta Soulseek" avisa que a senha já está salva e aceita a senha em branco com o mesmo usuário ("manter a senha atual").
- Se o Soulseek recusar a senha salva (`INVALIDPASS`), o app tenta uma vez a cópia do Keychain e, não havendo, **para de reconectar** (antes repetia a tentativa a cada ~15 minutos) e mostra "O Soulseek recusou a senha" com o botão **Corrigir senha**.

## 1.2.1

- Corrige o compartilhamento da 1.2.0: o slskd recusava subir quando várias playlists tinham a pasta de entrega com o mesmo nome ("Prontas para Rekordbox") por colisão de apelido. Agora cada pasta compartilhada recebe um apelido único (o nome da playlist) e as entradas da 1.2.0 são migradas sozinhas.
- Se, mesmo assim, o slskd não subir 90 segundos depois de o app mudar as pastas compartilhadas, o app desliga o compartilhamento e restaura a lista anterior em vez de deixar o slskd fora do ar.

## 1.2.0

- **Compartilhamento automático**: o app agora compartilha no Soulseek a pasta de faixas prontas de cada playlist (existentes e novas), gravando em `shares.directories` do slskd.yml e reiniciando o slskd uma vez quando a lista muda. Só as pastas de entrega são compartilhadas — nunca a pasta do app, Downloads ou Incompletos; pastas que você já compartilhava ficam como estão. Quem não compartilha nada costuma ser ignorado na rede, o que piora buscas e downloads. Botão **Compartilhamento** no topo liga/desliga (desligar remove só o que o app adicionou).

- **Nova playlist**: o campo "Salvar as faixas prontas em" agora já vem preenchido (a mesma pasta-mãe das playlists existentes, ou `~/Music/Garimpo Digital`), então a importação nunca fica travada em "Informe o link e a pasta".
- O botão **Escolher…** mostra que está abrindo o seletor de pastas e o diálogo do macOS abre na frente do navegador (antes podia ficar escondido atrás, parecendo que o botão não fazia nada).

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
