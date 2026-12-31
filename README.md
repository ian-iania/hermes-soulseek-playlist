<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/marca/horizontal-escuro.svg">
  <img src="docs/marca/horizontal-claro.svg" alt="Garimpo Digital" width="360">
</picture>

# Garimpo Digital

*Antes chamado Soulseek Playlist. Se você já tem o app instalado, ao atualizar o ícone em `~/Applications` passa a se chamar Garimpo Digital; as pastas e as playlists continuam onde estavam.*

Cole o link de uma playlist do Spotify ou do YouTube e escolha uma pasta: o app procura cada música na rede Soulseek, confere a qualidade e salva MP3 320 prontos para usar no Rekordbox (quando acha a versão sem perda, guarda uma cópia dela também). Um painel no navegador mostra o que já baixou, o que está na fila e o que será procurado de novo.

> O Soulseek é uma rede de compartilhamento entre pessoas. Baixar apenas o que você tem direito de usar é responsabilidade de quem usa o app.

![Painel do Garimpo Digital com dados de exemplo](docs/painel.png)

## Instalar em 3 passos

Você precisa de um Mac com chip Apple (M1 ou mais novo) e da conta de quem vai usar o app, normalmente o dono do Mac. Não precisa saber programar.

1. **Abra o Terminal:** aperte **Command + espaço**, digite `Terminal` e aperte **Enter**.
2. **Copie a linha abaixo, cole no Terminal e aperte Enter:**

   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/ian-iania/hermes-soulseek-playlist/main/instalar-web.sh)"
   ```

3. **Quando o Terminal perguntar, informe a conta Soulseek.** Se ainda não tem uma, invente um nome e uma senha: a conta é criada no primeiro acesso. A senha não aparece enquanto você digita; é normal.

No fim, o painel abre no navegador. Para atualizar para uma versão nova, cole a mesma linha de novo: suas playlists e músicas ficam como estão ([como atualizar](#atualizar-para-uma-versão-nova)). Passo a passo detalhado: [Guia para iniciantes](docs/GUIA-INICIANTE.md). Algo deu errado? [Problemas e soluções](docs/PROBLEMAS.md).

## O que o app faz

```mermaid
flowchart LR
    S["Sua playlist<br/>no Spotify ou YouTube"] -->|"1. lê a lista"| A["Garimpo Digital<br/>no seu Mac"]
    A -->|"2. procura cada música"| R["Rede Soulseek<br/>computadores de outras pessoas"]
    R -->|"3. envia o arquivo"| A
    A -->|"4. confere e salva"| P["Sua pasta de músicas<br/>MP3 320"]
    P -->|"5. você usa"| D["Rekordbox"]
```

Pense no Soulseek como uma biblioteca enorme em que cada pessoa empresta músicas direto do próprio computador. O app faz o trabalho chato: procura música por música, escolhe quem tem a versão certa, espera na fila, baixa, confere e guarda na pasta que você escolheu.

## A vida de uma música

Cada música da playlist passa por estas etapas. Os nomes nas caixas são os mesmos que aparecem no painel.

```mermaid
flowchart TD
    L["Ainda não buscada"] --> B["Procurando na rede"]
    B -->|"alguém tem a versão certa"| F["Na fila<br/>de quem tem a música"]
    B -->|"ninguém tem agora"| E["Aguardando nova busca"]
    F --> X["Baixando"]
    X --> C{"O arquivo confere?"}
    C -->|"sim"| P["Pronta<br/>já na sua pasta"]
    C -->|"não"| O["Tenta outra pessoa"]
    O --> F
    F -->|"ninguém responde por 6 h"| E
    E -->|"tenta de novo sozinho"| B
    E -->|"7 dias sem sucesso"| N["Não encontrada<br/>botão Rebuscar tenta de novo"]
```

### Por que algumas músicas demoram

Quem tem a música pode estar com o computador desligado agora e ligado à noite. Por isso uma falha não é o fim: o app tenta de novo sozinho, com intervalos cada vez maiores, para não sobrecarregar a rede.

| Tentativa | Quando |
| --- | --- |
| 2ª | 30 min depois da primeira falha |
| 3ª | 1 h depois |
| 4ª | 2 h depois |
| 5ª | 4 h depois |
| Daí em diante | a cada 6 h, até completar 7 dias |

O botão **Rebuscar agora** do painel tenta na hora, para todas as músicas ou para uma só. Deixe o Mac ligado e acordado enquanto baixa.

### O que o app confere em cada arquivo

- **A versão certa:** "Extended Mix" não é "Radio Edit". Título e versão precisam bater, e a duração pode variar no máximo 6 segundos.
- **A qualidade real:** MP3 só se for 320 kbps de verdade em todo o arquivo; o app lê o arquivo inteiro, não confia no nome. Menos que MP3 320 não é aceito. Arquivos sem perda (WAV, FLAC, AIFF, ALAC) são aceitos e convertidos para MP3 320; o original fica na subpasta **Sem perda**.
- **O arquivo inteiro:** um arquivo que não abre até o fim é recusado e o app tenta outra pessoa.

Por isso algumas músicas ficam como "não encontradas": o app prefere não baixar a versão errada.

## A instalação, item a item

A linha que você cola no Terminal faz o seguinte:

```mermaid
flowchart TD
    T["Você cola a linha no Terminal"] --> C1["Baixa o código do app do GitHub"]
    C1 --> C2["Confere o Mac: chip Apple e espaço livre"]
    C2 --> C3["Baixa Python e ffmpeg prontos<br/>e confere a assinatura de cada arquivo"]
    C3 --> C4["Baixa o slskd<br/>e confere a assinatura"]
    C4 --> C5["Pergunta sua conta Soulseek"]
    C5 --> C6["Roda os testes do app"]
    C6 --> C7["Cria o app Garimpo Digital"]
    C7 --> C8["Abre o painel no navegador"]
```

| Item | Para que serve | Onde fica | Espaço |
| --- | --- | --- | --- |
| Código do app e painel | Procura, baixa, confere e mostra o progresso | `~/Music/Soulseek-Playlist/tools` | < 1 MB |
| Python 3.12 | Linguagem em que o app foi escrito | `~/.local/opt/soulseek-playlist/python` | ~65 MB |
| ffmpeg e ffprobe | Leem e convertem o áudio na conferência | `~/.local/opt/soulseek-playlist/ffmpeg` | ~130 MB |
| slskd | Programa que conversa com a rede Soulseek | `~/.local/opt/slskd` | ~140 MB |
| Configuração do slskd | Guarda sua conta Soulseek | `~/Library/Application Support/slskd` | < 1 MB |
| App **Garimpo Digital** | Liga tudo e abre o painel com um clique | `~/Applications` | < 1 MB |

No total são uns 350 MB, mais as músicas: MP3 320 ocupa ~10 MB por faixa; a cópia sem perda (WAV ou FLAC), quando existe, ocupa ~30 a 50 MB.

O que **não** acontece:
- não pede a senha do Mac;
- não instala Homebrew, git nem Xcode (se o Homebrew já estiver instalado, o app usa o Python e o ffmpeg dele);
- não mexe nos outros usuários do Mac;
- nada inicia sozinho quando o Mac liga.

Cada arquivo baixado é conferido pela sua "impressão digital" (SHA-256); se não bater, a instalação para.

## No dia a dia

O botão **? Como usar**, no topo do painel, abre um guia ilustrado dentro do próprio app: o fluxo completo, como preparar playlists do Spotify e do YouTube, o que são os catálogos, os formatos aceitos e o significado de cada estado. Ele fecha com **Voltar ao painel**, com a tecla Esc ou com o botão Voltar do navegador, e também fica disponível em `http://127.0.0.1:5031/ajuda`.

1. Abra o app **Garimpo Digital**: **Command + espaço**, digite `Garimpo Digital` e aperte **Enter**.
2. Clique em **+ Nova playlist**, cole o link da playlist do Spotify (no Spotify: **⋯** → **Compartilhar** → **Copiar link**) ou do YouTube (na playlist: **Compartilhar** → **Copiar**) e clique em **Escolher…** para escolher ou criar a pasta das músicas. O painel mostra de qual serviço é o link.
3. Clique em **Importar**. Aparece um aviso dizendo que **nada foi baixado ainda**: clique em **Iniciar downloads** ali mesmo para começar, ou escolha "Conferir a lista primeiro". Nesse caso a playlist fica na barra da esquerda como "falta iniciar os downloads", com o botão **Iniciar downloads** em destaque no alto da página dela.
4. Antes de qualquer download, o app confere se você **já tem** cada música no computador (na pasta Música e nas pastas que você indicar no botão **Biblioteca**). As que já estão lá aparecem como **Já tenho no computador**, com o caminho do arquivo e o botão **Mostrar no Finder**, e não são baixadas de novo.
5. Quando a playlist ganhar músicas novas, abra-a no painel e clique em **Atualizar lista**: o app lê a playlist de novo e acrescenta só as faixas novas ao fim da fila, sem mexer nas que já estão prontas. Ele também procura no computador, nas pastas do botão **Biblioteca**, as faixas que ainda faltam.
6. Em qualquer faixa ainda não pronta, **Editar** corrige artista e título (a faixa volta para a fila e é buscada com o novo nome) e **Excluir** tira a faixa da lista. Para excluir, digite a palavra `excluir` e aperte **Enter**; arquivos já prontos no disco não são apagados.

No alto de cada playlist, o **balanço** divide as faixas em três partes que sempre somam o total: já no computador + baixadas + faltam. Clique em um motivo para ver só aquelas faixas.

| No balanço | Significa |
| --- | --- |
| Na playlist | Todas as faixas da lista, menos as que você excluiu. |
| Já no computador | O app achou o arquivo nas suas pastas; não baixa de novo. |
| Baixadas | Baixadas pelo app, conferidas e na sua pasta. |
| Faltam | O resto, dividido em: **em andamento** (baixando ou na fila de alguém), **esperando busca** (o app tenta sozinho: 30 min, 1 h, 2 h, 4 h e depois a cada 6 h, por 7 dias) e **paradas** (só voltam se você agir: revisar, clicar em Rebuscar agora...). |

| No painel | Significa |
| --- | --- |
| Baixadas | Conferidas e já na sua pasta |
| Já tenho no computador | A música já estava no seu Mac (mesma faixa, mesma versão, qualidade boa); não é baixada. O painel mostra onde está o arquivo |
| Baixando agora / Na fila | Em andamento; "sem resposta" é quem tem a música e ainda não liberou o envio |
| Ainda não procuradas | Esperando a vez de procurar |
| Aguardando nova busca | Não deu certo agora; o app tenta de novo sozinho |
| Voltaram para a busca | Falharam antes e estão sendo procuradas de novo |
| Não encontradas | Ninguém tinha a música nos 7 dias de tentativas |
| Saiu da playlist | A faixa foi tirada da playlist original depois da importação; deixa de ser buscada (o arquivo já pronto continua na pasta) |
| Revisar | O app não buscou a faixa: título ambíguo ("Mixed") ou, no YouTube, sem artista, vídeo longo demais (provável set) ou vídeo que não é música. Edite ou exclua |

**Analytics.** O botão **Analytics**, no topo, abre uma página com os números de todas as playlists ou de uma só, por período: total e baixadas, tempo médio, usuários do Soulseek que mais enviam (e quanto cada um demora e falha), dias e horários em que as músicas chegam, motivos das falhas e se as novas tentativas compensam. Os downloads antigos também entram, recuperados do histórico do slskd.

**Histórico com data e hora.** O app grava cada evento da playlist: quando entrou, cada busca (texto, duração e respostas), cada download pedido, começado, concluído ou que falhou, cada nova tentativa e cada rodada. O botão **Baixar histórico** entrega uma planilha CSV. O que aconteceu antes de o log existir é recuperado: os horários de cada download vêm do histórico do slskd (`recuperado`) e o resto das datas que o app já guardava (`reconstruido`). O arquivo fica só no seu Mac e inclui os nomes dos usuários do Soulseek de quem você baixou; pense nisso antes de enviar a alguém.

O nome e a senha ficam salvos no Mac depois da primeira conexão. Se a conexão cair (por exemplo, quando o Mac dorme), o painel reconecta sozinho assim que houver música para buscar. O app também **compartilha na rede Soulseek a pasta de faixas prontas de cada playlist** (quem não compartilha nada costuma ser ignorado por outros usuários); o botão **Compartilhamento**, no topo, mostra as pastas e permite desligar. Compartilhe apenas o que você tem direito de distribuir. O botão **Conta Soulseek**, no topo do painel, troca a conta. **Use a conta só neste app:** o Soulseek aceita uma conexão por conta, e abrir a mesma conta no SoulseekQt, no Nicotine+ ou em outro computador derruba este app. Para usar a mesma conta em outro programa de propósito, clique em **Liberar** ao lado de "Soulseek conectado" (desliga o slskd do app e o app não reconecta sozinho); quando terminar, feche o outro programa e clique em **Reconectar o app**. Se aparecer "desconectada" depois de já ter funcionado, feche o outro programa e clique em **Reconectar**; se nunca conectou, o nome escolhido provavelmente já era de outra pessoa.

## Perguntas rápidas

**É seguro colar uma linha no Terminal?** A linha baixa o código público deste repositório e roda o instalador; é o mesmo jeito que o próprio Homebrew usa. O código está aberto para quem quiser ler, e os programas baixados são conferidos pela assinatura.

**Por que não um arquivo .zip?** No macOS 15 ou mais novo, um arquivo baixado pelo navegador precisa ser liberado em Ajustes do Sistema → Privacidade e Segurança antes de abrir. A linha no Terminal evita esses passos e serve também para atualizar.

**Como funciona com o YouTube?** Do YouTube o app só lê a lista: o título de cada vídeo vira artista e título ("Artista - Título [CAT001]" vira "Artista" e "Título"), e a música é procurada no Soulseek, como as do Spotify. Canais oficiais ("Artista - Topic") entram direto; títulos que não seguem o padrão "Artista - Título" vão para **Revisar**. A playlist pode ser pública ou não listada. Vídeos indisponíveis no Brasil (removidos ou bloqueados) ficam de fora, e o painel avisa quantos. Como a duração de um vídeo comum pode diferir alguns segundos da faixa (vinil, introdução), o app aceita até 15 s de diferença nesses vídeos (6 s no Spotify e nos canais oficiais). Se o arquivo achado estiver como "Título - Artista", o app também reconhece.

**E quando uma música não é achada?** Nas playlists novas, o app tenta mais: busca de novo sem a pontuação que atrapalha ("Hello?Repeat", "L'il"), com o título curto e com o segundo artista; depois procura o nome oficial da faixa no Deezer e no MusicBrainz (sem conta) e, se você colar um token em **Catálogos**, no Discogs. Um nome só é usado se a faixa for achada no Soulseek com ele, e o arquivo sai com o nome oficial; o painel mostra "achada como …". Nas playlists do YouTube, o nome do catálogo é testado logo depois do nome original (o título de um vídeo é escrito à mão); no Spotify, o nome já vem da gravadora e o catálogo fica por último.

**E as faixas do YouTube em "Revisar"?** Para vídeos sem artista no título ou sem duração, o painel consulta os catálogos logo depois da importação e mostra um **palpite** ("Palpite: Artista – Título · Deezer, Discogs"). O palpite só aparece se o artista e o título do catálogo estiverem no título do vídeo, com a mesma versão e duração parecida. **Usar palpite** aplica com um clique (a faixa volta para a busca com esse nome e, se o vídeo não informa a duração, com a do catálogo); se não concordar, use **Editar** ou ignore. Nada muda sozinho.

**E quando a fila de outro usuário não anda?** Nas playlists novas, se ninguém começar a enviar o arquivo em 30 minutos e outra pessoa tiver o mesmo arquivo, o app cancela o pedido e passa para essa pessoa (até 4 tentativas por busca). Quem deixou a fila parada vai para o fim da lista daquela faixa por 24 horas. Se só uma pessoa tem o arquivo, o app espera, como antes. Vale para Spotify e YouTube.

**Em que formato as músicas ficam prontas?** Nas playlists novas, sempre em **MP3 320**. O app aceita arquivos sem perda (WAV, FLAC, AIFF, ALAC) e MP3 320; nunca MP3 abaixo de 320. Quando o arquivo achado é sem perda, ele vira MP3 320 (conferido quadro a quadro) e o original fica também na subpasta **Sem perda**, e o painel avisa ("também em FLAC"). Playlists criadas antes continuam como estavam (WAV) até você clicar em **Atualizar para as regras novas** no painel: o app guarda um backup dentro da pasta da playlist, passa a usar as regras novas nas faixas que faltam e manda as não encontradas para a busca de novo. Faixas já prontas ficam como estão.

**Como apago uma playlist de teste e tudo o que ela baixou?** Abra a playlist e clique em **Excluir playlist** (botão vermelho, no alto). O painel mostra quantos arquivos e quantos MB serão apagados (prontas, cópias "Sem perda" e downloads do Soulseek) e pede que você digite `excluir` e aperte Enter. Com a opção "Apagar também do disco" marcada, saem os arquivos que o próprio app entregou (só os que ele registrou, conferidos um a um dentro da pasta de destino) e a pasta `Downloads/<playlist>`; arquivos seus na mesma pasta ficam, e a pasta só é removida se sobrar vazia. Desmarcando a opção, só a playlist some do app e os arquivos ficam. Transferências em andamento são canceladas no slskd. **Não vai para a Lixeira e não tem como desfazer.** Se uma rodada estiver em andamento, clique em **Pausar** antes.

**E se eu importar de novo uma playlist que já tenho?** O app percebe que é a mesma playlist (pelo link, não pelo nome) e não cria uma cópia nem busca tudo de novo: avisa e oferece **Atualizar a lista desta playlist**. O mesmo vale para o botão **Atualizar lista** em cada playlist. O app lê a playlist de novo e compara faixa a faixa: as **novas** entram no fim da lista e são buscadas; as que **já existiam** (prontas, em andamento ou não encontradas) ficam exatamente como estão; as que **saíram** da playlist ficam marcadas "Saiu da playlist" e deixam de ser buscadas, sem apagar arquivo nenhum; se voltarem, voltam para a busca. Faixas que você excluiu continuam excluídas. Se a fonte entregar só parte da lista (o limite de 100 faixas, ou um total que ela não informa), nenhuma faixa é considerada removida: só as novas entram. Antes de mudar, um backup fica em `backups/` dentro da pasta da playlist. Se uma rodada de downloads estiver em andamento, clique em **Pausar** antes. Playlists criadas antes desta versão aceitam as faixas novas, mas só passam a pular as que saíram depois de **Atualizar para as regras novas**.

**Como o app sabe que eu já tenho a música?** Ao importar uma playlist (e ao clicar em **Atualizar lista** ou **Conferir no computador**), o app olha os arquivos de música da pasta **Música** do Mac, das pastas que você acrescentar no botão **Biblioteca** (um HD externo, por exemplo) e das pastas de entrega das suas playlists. Usa as mesmas regras do Soulseek: o nome do arquivo precisa ter o mesmo título e a mesma versão (com ou sem o artista e o número da faixa na frente, como "03 Título.m4a" dentro de Artista/Álbum), o artista precisa aparecer no nome do arquivo ou de uma pasta, a duração é medida no próprio áudio e a qualidade é conferida no arquivo: sem perda (WAV, FLAC, AIFF, ALAC) ou MP3 320 em todos os quadros. Uma cópia em qualidade menor (MP3 192, AAC) **não conta**: a faixa é baixada e o painel avisa "no computador só em MP3 192 kbps". O app só lê essas pastas; nunca move, renomeia nem apaga nada nelas. Se discordar, **Baixar mesmo assim** devolve a faixa para a busca, e o app não a marca de novo. Se a música está num HD que foi desconectado, ela continua marcada; nada é baixado de novo por causa disso.

**E as faixas "Remaster"?** O Spotify costuma escrever "Música - 2009 Remaster"; no Soulseek o arquivo quase sempre está só como "Música". Remasterização conta como a mesma versão; remix, edit e extended continuam sendo versões diferentes.

**Precisa de Spotify Premium?** Não. A playlist só precisa ser **pública**, ao menos durante a importação: o app lê a lista sem login e não enxerga playlists privadas. Depois de importada, ela pode voltar a privada. O Spotify entrega no máximo as 100 primeiras músicas; o painel avisa quando a lista é maior.

**Funciona em Mac com processador Intel?** Não, só com chip Apple (M1 ou mais novo).

**E o Hermes?** É um assistente de IA opcional, para operar o app conversando. Não é necessário. Veja [hermes/RUNBOOK.md](hermes/RUNBOOK.md).

## Glossário

| Palavra | O que é |
| --- | --- |
| Soulseek | Rede gratuita em que pessoas compartilham músicas direto do computador |
| slskd | Programa que conecta o seu Mac à rede Soulseek |
| ffmpeg | Ferramenta que lê e converte arquivos de áudio |
| Python | Linguagem de programação em que o app foi escrito |
| Terminal | App do Mac para digitar comandos (em Aplicativos → Utilitários) |
| SHA-256 | "Impressão digital" de um arquivo; se um byte mudar, ela muda |
| Sem perda / MP3 320 | Sem perda (WAV, FLAC, AIFF, ALAC): cópia exata do estúdio, arquivo grande. MP3 320 kbps: comprimido com alta qualidade, é o formato final do app |
| Rekordbox | Software de DJ da Pioneer onde as músicas são usadas |

---

## Para quem é técnico

### Como funciona por dentro

```mermaid
flowchart TD
    U[Usuário] -->|link do Spotify ou YouTube, pasta, botões| P[Painel<br/>127.0.0.1:5031]
    U -.->|opcional, por conversa| H[Hermes Agent]
    P --> I[playlist_import<br/>spotify_import / youtube_import<br/>páginas públicas]
    P --> E[edicoes<br/>editar / excluir faixa]
    P --> AL[atualizar_lista<br/>faixas novas e removidas]
    AL --> I
    W --> PA[palpites + nomes_alternativos<br/>Deezer, MusicBrainz, Discogs]
    P --> W[Worker<br/>runner + retry_policy]
    H -.-> W
    W -->|API REST 127.0.0.1:5030| S[slskd]
    S -->|P2P| N[Rede Soulseek]
    W -->|ffprobe/ffmpeg| R[Pasta escolhida]
```

Detalhes, segurança do painel e escolhas de projeto em [docs/arquitetura.md](docs/arquitetura.md); reprodutibilidade em [docs/reprodutibilidade.md](docs/reprodutibilidade.md).

### Instalar a partir do git

```bash
git clone https://github.com/ian-iania/hermes-soulseek-playlist.git
cd hermes-soulseek-playlist
bash instalar.sh --dry-run    # mostra o que vai fazer
bash instalar.sh --abrir
```

| Opção | Efeito |
| --- | --- |
| `--abrir` | Abre o painel no fim |
| `--atualizar` | Troca o código de uma instalação anterior; o antigo vai para `tools/.backup-<data>` |
| `--com-hermes` | Instala também o Hermes Agent |
| `--sem-homebrew` / `--com-homebrew` | Força como obter Python e ffmpeg (padrão: Homebrew se existir e for gravável pelo usuário; senão downloads conferidos) |
| `--trocar-conta` | Troca a conta Soulseek pelo Terminal (o painel tem o mesmo botão) |
| `--dry-run` | Só mostra o que faria |

Pela linha única, opções vão depois de `_`: `/bin/bash -c "$(curl -fsSL …/instalar-web.sh)" _ --com-hermes`. A variável `SOULSEEK_REF` escolhe outro branch ou tag.

Versões fixadas: Python 3.12.16 ([python-build-standalone](https://github.com/astral-sh/python-build-standalone) 20261208), ffmpeg 9.1 ([ffmpeg.martin-riedl.de](https://ffmpeg.martin-riedl.de), assinado), slskd 0.26.2. Para trocar, mude URL e SHA-256 no `instalar.sh`.

### Estrutura

| Caminho | Conteúdo |
| --- | --- |
| `instalar-web.sh` | Instalação em uma linha: baixa o código e chama o `instalar.sh` |
| `instalar.sh` | Instalador para macOS Apple Silicon |
| `app/` | Runner, matching, importadores do Spotify e do YouTube, atualização da lista, edição/exclusão de faixas, palpites e nomes de catálogo, re-busca, conta Soulseek e estado do painel, com testes |
| `tools/painel.py`, `tools/painel/` | Servidor local, worker e página do painel |
| `tools/run_playlist_monitor.py` | Lote longo pela linha de comando, sem painel |
| `templates/` | Modelos de `criterios_busca.json` e `playlist.json` |
| `hermes/` | Contexto do Hermes (`HERMES.md`), runbook e configuração de segurança |
| `docs/` | Guia para iniciantes, problemas e soluções, arquitetura e reprodutibilidade |

### Testes

```bash
(cd app && python3 -m unittest -q)                                          # 256 testes
(cd tools && python3 -m unittest -q test_run_playlist_monitor test_painel)  # 64 testes
```

Cinco testes usam o ffmpeg real (`SOULSEEK_FFMPEG`, a cópia em `~/.local/opt/soulseek-playlist`, o Homebrew ou o PATH). Os demais rodam sem rede e sem ffmpeg.

### Ouvir e classificar

Em **Playlists**, use **Ouvir e classificar** em uma faixa disponível no Mac. O player abre na base do painel. Clique na forma de onda para ir a um trecho ou use **M** para ir ao meio. A prévia aceita arquivos de até 96 MiB em formatos compatíveis com o navegador.

Escolha o gênero, marque ou crie tags e clique em **Salvar classificação**. **Avançar ao salvar** abre a próxima faixa disponível sem gênero. Os filtros **Para classificar** e **Classificadas** separam as duas listas.

As classificações ficam no armazenamento local desse navegador e endereço, vinculadas ao caminho do arquivo. Limpar os dados do site remove as classificações. Elas não são gravadas no áudio nem enviadas ao rekordbox.

### Atualizar para uma versão nova

Versão atual: **1.13.0** (veja o [CHANGELOG](CHANGELOG.md)).

Quem instalou pela linha única cola a **mesma linha** de novo no Terminal: ela baixa o código mais novo e troca o app (o antigo vai para `~/Music/Soulseek-Playlist/tools/.backup-<data>`); playlists, músicas, conta Soulseek e token do Discogs ficam como estão. Quem instalou pelo git roda `git pull` e `bash instalar.sh --atualizar --abrir`. Depois, o painel mostra **Atualizar para as regras novas** nas playlists antigas, que continuam com a cópia do código que receberam até o usuário pedir.

### Limitações conhecidas

- Só macOS com Apple Silicon.
- O YouTube também é lido pela página pública (os 100 primeiros vídeos). O título do vídeo é texto livre: a separação em artista e título é conservadora, e o que não se encaixa fica em "Revisar". Se o YouTube mudar a página, a importação para com um aviso em vez de importar pela metade.
- Playlists criadas antes de uma atualização continuam com a cópia do código que receberam (`<playlist>/app`); editar e excluir funcionam nelas, mas a leitura do YouTube e a tolerância de duração só valem para playlists novas.
- O Spotify entrega no máximo as 100 primeiras faixas de uma playlist pública. A lista vem da página pública, não da API oficial (que, desde 2026, só devolve faixas de playlists do próprio usuário); se o Spotify mudar a página, a importação pode parar até o código ser ajustado.
- Títulos com versão ("2009 Remaster", "Extended Mix") exigem arquivo com a mesma versão: evita a versão errada, mas aumenta as não encontradas.
- O `progresso.json` grava caminhos absolutos: uma playlist em andamento não muda de máquina sem ajuste.
- Compatibilidade com equipamentos de DJ específicos não é verificada; o perfil WAV 16-bit/44,1 kHz é conservador.

## Licença

[MIT](LICENSE)
