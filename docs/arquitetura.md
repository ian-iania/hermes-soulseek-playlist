# Arquitetura

O sistema tem quatro camadas. Só as três primeiras são necessárias para baixar.

| Camada | Onde fica | Papel |
| --- | --- | --- |
| App Python | `~/Music/Soulseek-Playlist/tools/canonical-app` e uma cópia em cada `<Playlist>/app` | Busca, escolhe, baixa e valida |
| Painel | `~/Music/Soulseek-Playlist/tools/painel.py`, aberto pelo app `~/Applications/Soulseek Playlist.app` | Página em `127.0.0.1:5031`; importa playlists, mostra o progresso e mantém o worker que roda downloads e re-buscas |
| slskd | `~/.local/opt/slskd/<versão>`, config em `~/Library/Application Support/slskd/slskd.yml` | Cliente Soulseek com API REST, ouvindo só em `127.0.0.1:5030` |
| Hermes Agent (opcional) | `~/.hermes` | Agente que cria playlists e opera o app por conversa, com aprovação manual de comandos |

## Componentes do app

| Arquivo | Função |
| --- | --- |
| `runner.py` | Máquina de estados por faixa; lock de instância única; JSON gravado de forma atômica; cliente da API do slskd (`searches`, `transfers/downloads/batches`); `AudioValidator` (ffprobe, verificação de todos os frames de MP3 CBR 320, hash PCM, conversão para WAV com dither) |
| `matching.py` | Escolha conservadora: título e versão exatos, artista principal no nome do arquivo, duração ±6 s, MP3 só 320 CBR, ordem de formatos definida por playlist |
| `external_library.py` | Compara faixas com a planilha de uma biblioteca existente |
| `fresh_sources.py` | Escolhe fontes novas quando um par trava, sem baixar a qualidade |
| `refazer_buscas.py` | Rebusca as pendências sem mexer em filas nem em downloads (uso manual, por linha de comando) |
| `spotify_import.py` | Lê a página pública de embed do Spotify (até 100 faixas) e a página da playlist (total real), cria a pasta da playlist com as travas de download desligadas |
| `retry_policy.py` | Agenda a re-busca (30 min, 1 h, 2 h, 4 h, depois 6 h, por 7 dias), cancela filas remotas paradas há 6 h e atende pedidos de "rebuscar agora"; mexe no estado só com o lock da playlist |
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

`pending → ready_pending → queued → downloading → completed_verified`, com desvios para `notfound`, `needs_review`, `transfer_failed`, `validation_failed`, `exists_in_other_library` e `skipped_by_user`. A tabela completa está em [hermes/HERMES.md](../hermes/HERMES.md).

## Segurança do painel

- Escuta só em `127.0.0.1` e recusa qualquer `Host` que não seja o próprio endereço (protege contra DNS rebinding).
- Toda ação é um POST com JSON e o cabeçalho `X-Painel: 1`. Outro site aberto no navegador não consegue enviar isso sem um preflight CORS, que o servidor nunca autoriza.
- Nomes de playlist recebidos são validados contra as pastas existentes (sem `..`, sem `/`).
- Títulos e artistas vindos do Spotify entram na página só como texto (`textContent`), nunca como HTML; a página tem Content-Security-Policy restrita.

## Escolhas de projeto

- **Downloads desligados por padrão.** Sem `--download` o runner não busca nem baixa. Com a flag, ainda exige `automatic_download_enabled: true`; o monitor exige também `user_authorized_downloads: true`.
- **Estado seguro.** Escrita atômica (arquivo temporário + `fsync` + `os.replace`) e `flock` impedem JSON corrompido e dois runners na mesma playlist. A intenção de enfileirar é gravada antes do pedido à API, para a retomada não duplicar downloads.
- **Recusa o desconhecido.** Extensão e bitrate anunciados não provam qualidade: o codec real é conferido depois do download, e todo frame do MP3 é verificado.
- **Testável sem rede.** O transporte da API é injetável; os testes não falam com o slskd.

## Layout que o runner exige

O slskd grava em `<base>/Downloads/<Playlist>/<NNN>/`, e o runner procura o arquivo recebido exatamente aí. Por isso cada pasta de playlist fica direto na base (`~/Music/Soulseek-Playlist/<Playlist>`), e o nome da pasta é o nome usado no slskd.
