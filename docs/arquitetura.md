# Arquitetura

O sistema tem quatro camadas. Só as três primeiras são necessárias para baixar.

| Camada | Onde fica | Papel |
| --- | --- | --- |
| App Python | `~/Music/Soulseek-Playlist/tools/canonical-app` e uma cópia em cada `<Playlist>/app` | Busca, escolhe, baixa e valida |
| Painel | `~/Music/Soulseek-Playlist/tools/painel.py`, aberto pelo app `~/Applications/Garimpo Digital.app` | Página em `127.0.0.1:5031`; importa playlists, mostra o progresso e mantém o worker que roda downloads e re-buscas |
| slskd | `~/.local/opt/slskd/<versão>`, config em `~/Library/Application Support/slskd/slskd.yml` | Cliente Soulseek com API REST, ouvindo só em `127.0.0.1:5030` |
| Hermes Agent (opcional) | `~/.hermes` | Agente que cria playlists e opera o app por conversa, com aprovação manual de comandos |

## Componentes do app

| Arquivo | Função |
| --- | --- |
| `runner.py` | Máquina de estados por faixa; lock de instância única; JSON gravado de forma atômica; cliente da API do slskd (`searches`, `transfers/downloads/batches`); `AudioValidator` (ffprobe, verificação de todos os frames de MP3 CBR 320, hash PCM, conversão para WAV com dither) |
| `matching.py` | Escolha conservadora: título e versão exatos, artista principal no nome do arquivo, duração ±6 s (ou a tolerância da faixa: 15 s em vídeos do YouTube que não são de canal oficial), MP3 só 320 CBR, ordem de formatos definida por playlist; para títulos de vídeo, testa também a leitura com artista e título invertidos |
| `external_library.py` | Compara faixas com a planilha de uma biblioteca existente |
| `biblioteca_local.py` | "Já tenho no computador": varre `~/Music`, as pastas do botão Biblioteca (`~/Library/Application Support/soulseek-playlist/biblioteca.json`) e as pastas de entrega das playlists, nunca `Downloads/` nem `Incompletos/` da base, sem seguir links nem entrar em pacotes (`.musiclibrary`, `.app`…); teto de 300 000 arquivos e 120 s. Indexa só nomes; casa com as regras do `matching.py` (título e versão exatos, artista principal no caminho relativo, aceita "03 Título" do iTunes) e confere o áudio com `AudioValidator.validate` (duração na tolerância da faixa, codec real, MP3 320 CBR em todos os quadros, só formatos da playlist). Achou: `exists_in_other_library` + `skip_download` + `local_path`/`local_format`/`local_copies` e `external_library_source: "computador"`, que o runner já pula. Cópia inferior: só `local_lower_quality` (a faixa é baixada). Só toca faixas ainda por buscar ou não encontradas, sem transferência ativa; marca da planilha não é refeita; arquivo que sumiu devolve a faixa para a busca; "Baixar mesmo assim" grava `local_ignored`. Varre antes do lock e grava com o lock. Rotas: `/api/conferir-biblioteca`, `/api/mostrar-arquivo` (`open -R` só no caminho gravado pelo app), `/api/baixar-mesmo-assim`, `/api/biblioteca`; roda também dentro de `/api/importar` e de `/api/atualizar-lista` |
| `fresh_sources.py` | Escolhe fontes novas quando um par trava, sem baixar a qualidade |
| `refazer_buscas.py` | Rebusca as pendências sem mexer em filas nem em downloads (uso manual, por linha de comando) |
| `playlist_import.py` | Parte comum da importação: escolhe a fonte pelo link e cria a pasta da playlist com as travas de download desligadas |
| `spotify_import.py` | Lê a página pública de embed do Spotify (até 100 faixas) e a página da playlist (total real) |
| `youtube_import.py` | Lê a página pública da playlist do YouTube (até 100 vídeos). RegEx só para achar o JSON `ytInitialData`; os vídeos são achados por varredura tolerante (id de 11 caracteres + título), qualquer que seja o nome do bloco; confere a quantidade com o "N videos" do cabeçalho e para se não bater. Separa "Artista - Título" com regras conservadoras; o resto vai para revisão |
| `nomes_alternativos.py` | Para faixas não achadas (só com os critérios novos): buscas de reserva (sem pontuação, título curto, 2º artista) e nomes oficiais de catálogo (Deezer, MusicBrainz e, com token, Discogs) filtrados por artista, título e duração; cada nome só é usado se for achado no Soulseek e aceito pelo matching. Token do Discogs em `~/Library/Application Support/soulseek-playlist/catalogos.json` (chmod 600), nunca devolvido pelo painel |
| `palpites.py` | Palpite dos catálogos para vídeos do YouTube em "Revisar" (sem artista ou sem duração): o worker consulta poucas faixas por ciclo e grava `<playlist>/palpites.json`; sem artista, o artista e o título do catálogo precisam estar no título do vídeo, com a mesma versão e duração ±20 s; sem duração, as regras dos nomes alternativos e uma duração de 30 s a 20 min. O painel só mostra; aplicar é uma edição normal pedida pelo usuário |
| `atualizar_regras.py` | Leva uma playlist antiga para as regras novas, a pedido do usuário: backup em `<playlist>/backups/regras-<data>/`, troca a cópia do código, junta as regras do modelo aos critérios (sem mexer em destino e autorização) e pede rebusca das não encontradas; recusa durante uma rodada |
| `atualizar_lista.py` | Atualizar a lista de uma playlist já importada: lê a fonte de novo (`fetch_catalog` do Spotify ou do YouTube, antes do lock) e compara por `spotify_id`/`source_id`, nunca pelo nome. Novas entram no fim com posições novas; prontas e em andamento não são tocadas; saídas ficam com `removed_from_source` e viram `skipped_by_user` (transferência ativa é cancelada; arquivo pronto continua); voltas retornam para `pending`; excluídas continuam excluídas. Lista incompleta (limite de 100 ou total desconhecido) nunca remove ninguém, e playlists com o runner antigo (sem `removed_from_source`) só recebem as novas. Backup em `<playlist>/backups/lista-<data>/`, originais em `originais/`, histórico em `list_updates`. Recusa durante uma rodada. `playlist_import.find_existing` impede o import duplicado da mesma playlist |
| `reconexao.py` (disjuntor) | Conta fora por 10 min seguidos (e sem ser o caso "outro programa"): o painel desliga o slskd e espera 30 min, 1 h, 2 h, 4 h (teto) antes de religar, uma tentativa por vez; `Reconectar` desfaz a espera; login bem-sucedido zera o nível |
| `slskd_conta.stop` / `Worker.liberar` | "Liberar Soulseek": desliga o slskd (`pkill`, sem subir de novo) e marca `liberado`, que impede a reconexão automática; recusa durante uma rodada; some sozinho se o slskd voltar ao ar (por exemplo, ao abrir o app) ou ao clicar em Reconectar. Rota `/api/liberar-soulseek` |
| `analytics.py` | Métricas da página `/analytics`, calculadas a cada pedido e só lendo. O que foi baixado, de quem e quando vem do `progresso.json` (todo o passado); espera, transferência e falhas vêm do log de eventos |
| `recuperar.py` | Completa o log com o histórico do slskd (`transfers.db`, só leitura): horários exatos, velocidade e falhas de cada download, ligados à faixa pelo lote, pela busca ou por usuário + arquivo. Roda quando o painel abre e depois de cada rodada; repetir não duplica |
| `eventos.py` | Log de eventos (`<playlist>/eventos.jsonl` e, para a conexão, `<base>/eventos-soulseek.jsonl`). O painel compara o `progresso.json` com a última foto (`eventos-estado.json`) a cada ciclo e, durante uma rodada, a cada 2 s; o horário das buscas vem dos arquivos de `buscas/`. O runner não participa: cada playlist tem a própria cópia dele, e assim o log vale para todas. O campo `origem` diz se o horário é `exato`, `observado` ou `reconstruido` |
| `excluir_playlist.py` | Excluir uma playlist e, se pedido, os arquivos dela no disco. Só atua em pasta filha direta da base com `playlist.json` (link simbólico recusado); roda com o lock da playlist (recusa durante uma rodada); cancela no slskd as transferências registradas; apaga apenas os arquivos que o app registrou em `progresso.json` (`final_path`, `lossless_copy`), cada um conferido como arquivo comum dentro de `output_dir`, e `Downloads/<playlist>`; pasta de destino só sai se ficar vazia. Exclusão permanente (sem Lixeira), confirmada no painel com a palavra `excluir` |
| `tools/painel/ajuda.html` | Guia "Como usar": uma única página (fluxo, Spotify, YouTube, catálogos, formatos, estados) servida em `/ajuda`; o painel a abre como folha por cima da tela (`<dialog>` em tela cheia, fechada por botão, Esc ou `popstate`), sem trocar de aba. O nome do produto vem de `NOME_APP` em `painel.py` (`{{NOME}}`). Um teste confere que os números do texto (limites, tolerâncias, prazos) batem com o código |
| `edicoes.py` | Editar (novo artista/título, faixa volta para a busca, buscas antigas arquivadas) e excluir (faixa marcada como excluída, posições mantidas) a partir de pedidos em `EDICOES.json`, aplicados com o lock da playlist |
| `retry_policy.py` | Agenda a re-busca (30 min, 1 h, 2 h, 4 h, depois 6 h, por 7 dias), cancela filas remotas paradas há 6 h e atende pedidos de "rebuscar agora"; mexe no estado só com o lock da playlist. A troca de usuário em 30 min (regras novas) fica no runner |
| `painel_estado.py` | Traduz os status técnicos nos grupos e indicadores do painel |
| `tools/painel.py` | Servidor HTTP local + worker. Uma playlist por vez; só roda o runner com a conta Soulseek conectada |
| `tools/run_playlist_monitor.py` | Reexecuta o runner até o lote terminar e mostra um resumo a cada 15 min; um arquivo `PARAR` interrompe |

## Caminho de uma faixa

```mermaid
flowchart LR
    C[Catálogo<br/>playlist.json] --> L[Cruza com a<br/>biblioteca]
    L --> B[Busca no slskd]
    B --> M[Matching e<br/>política de formato]
    M -->|sem candidato| NF[notfound<br/>→ nova busca agendada]
    M --> Q[Enfileira<br/>só com as travas]
    Q --> V[Valida e entrega]
    V -->|falhou| F[tenta o próximo<br/>candidato]
    V --> P[Pasta escolhida<br/>pelo usuário]
    NF -.->|30 min … 6 h, por 7 dias| B
```

## Status por faixa

`pending → ready_pending → queued → downloading → completed_verified`, ou direto `pending → exists_in_other_library` quando a faixa já está no computador, com desvios para `notfound`, `needs_review`, `transfer_failed`, `validation_failed`, `exists_in_other_library` e `skipped_by_user`. A tabela completa está em [hermes/HERMES.md](../hermes/HERMES.md).

## Segurança do painel

- Escuta só em `127.0.0.1` e recusa qualquer `Host` que não seja o próprio endereço (protege contra DNS rebinding).
- Toda ação é um POST com JSON e o cabeçalho `X-Painel: 1`. Outro site aberto no navegador não consegue enviar isso sem um preflight CORS, que o servidor nunca autoriza.
- Nomes de playlist recebidos são validados contra as pastas existentes (sem `..`, sem `/`).
- Títulos e artistas vindos do Spotify e do YouTube entram na página só como texto (`textContent`), nunca como HTML; a página tem Content-Security-Policy restrita.
- Excluir uma faixa exige a palavra `excluir`, conferida no servidor (não só na tela).
- Ícones das fontes são opcionais: o painel só serve `painel/fontes/spotify.svg|png` e `youtube.svg|png` se existirem; sem eles, mostra o nome do serviço.

## Escolhas de projeto

- **Downloads desligados por padrão.** Sem `--download` o runner não busca nem baixa. Com a flag, ainda exige `automatic_download_enabled: true`; o monitor exige também `user_authorized_downloads: true`.
- **Estado seguro.** Escrita atômica (arquivo temporário + `fsync` + `os.replace`) e `flock` impedem JSON corrompido e dois runners na mesma playlist. A intenção de enfileirar é gravada antes do pedido à API, para a retomada não duplicar downloads.
- **Recusa o desconhecido.** Extensão e bitrate anunciados não provam qualidade: o codec real é conferido depois do download, e todo frame do MP3 é verificado.
- **Testável sem rede.** O transporte da API é injetável; os testes não falam com o slskd.

## Critérios das playlists novas

O modelo `templates/criterios_busca.json` passou a aceitar WAV, FLAC, AIFF, ALAC e MP3 320 (nessa ordem de preferência; MP3 abaixo de 320 continua recusado) e a entregar sempre MP3 320 (`delivery.output_format: "mp3_320"`): fonte sem perda é convertida com `libmp3lame` a 320 kbps CBR, conferida quadro a quadro, e o original vai para `Sem perda/`. `buscas_extras` e `nomes_alternativos` ligam as buscas a mais (no YouTube, o nome do catálogo vem antes das buscas de reserva; no Spotify, depois). `trocar_fila_parada_minutos: 30` liga a troca de usuário: fila remota sem nenhum byte nesse tempo e outro usuário com o arquivo → o runner cancela (só segue se o cancelamento der certo ou a transferência já não existir, para nunca baixar duas vezes) e enfileira o próximo candidato; o usuário parado fica no fim da lista da faixa por 24 h (`usuarios_parados`). Playlists com critérios antigos (sem essas chaves) seguem exatamente como antes.

Remasterização ("- 2009 Remaster", "(Remastered)") conta como a mesma versão no matching; remix, edit e extended continuam distintos.

O nome do arquivo achado também ficou mais tolerante: `[site ou selo]`, `(320kbps)`, endereço de site e o sufixo de grupo de nomes "de cena" (`01-artista-titulo-web-2026-grp`) são ignorados; colchetes ou parênteses com marcador de versão (Remix, Edit, Extended…) continuam valendo.

## Identidade das faixas

Faixas do Spotify continuam identificadas por `spotify_id` no `progresso.json` (playlists antigas intactas); as do YouTube usam `source_id` (id do vídeo). No slskd o `externalId` é `spotify:track:<id>` ou `youtube:video:<id>`. Excluir não remove a faixa do `playlist.json`: ela ganha `excluded: true` e, no progresso, `skip_download: true`, que as cópias antigas do runner também respeitam.

## Layout que o runner exige

O slskd grava em `<base>/Downloads/<Playlist>/<NNN>/`, e o runner procura o arquivo recebido exatamente aí. Por isso cada pasta de playlist fica direto na base (`~/Music/Soulseek-Playlist/<Playlist>`), e o nome da pasta é o nome usado no slskd.
