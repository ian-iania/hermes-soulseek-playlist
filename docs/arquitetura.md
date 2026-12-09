# Arquitetura

O sistema tem três camadas. Só as duas primeiras são necessárias para baixar.

| Camada | Onde fica | Papel |
| --- | --- | --- |
| App Python | `~/Music/Soulseek-Playlist/tools/canonical-app` e uma cópia em cada `<Playlist>/app` | Busca, escolhe, baixa e valida |
| slskd | `~/.local/opt/slskd/<versão>`, config em `~/Library/Application Support/slskd/slskd.yml` | Cliente Soulseek com API REST, ouvindo só em `127.0.0.1:5030` |
| Hermes Agent (opcional) | `~/.hermes` | Agente que cria playlists e opera o app por conversa, com aprovação manual de comandos |

## Componentes do app

| Arquivo | Função |
| --- | --- |
| `runner.py` | Máquina de estados por faixa; lock de instância única; JSON gravado de forma atômica; cliente da API do slskd (`searches`, `transfers/downloads/batches`); `AudioValidator` (ffprobe, verificação de todos os frames de MP3 CBR 320, hash PCM, conversão para WAV com dither) |
| `matching.py` | Escolha conservadora: título e versão exatos, artista principal no nome do arquivo, duração ±6 s, MP3 só 320 CBR, ordem de formatos definida por playlist |
| `external_library.py` | Compara faixas com a planilha de uma biblioteca existente |
| `fresh_sources.py` | Escolhe fontes novas quando um par trava, sem baixar a qualidade |
| `refazer_buscas.py` | Rebusca as pendências sem mexer em filas nem em downloads |
| `tools/run_playlist_monitor.py` | Reexecuta o runner até o lote terminar e mostra um resumo a cada 15 min; um arquivo `PARAR` interrompe |

## Caminho de uma faixa

```mermaid
flowchart LR
    C[Catálogo<br/>playlist.json] --> L[Cruza com a<br/>biblioteca]
    L --> B[Busca no slskd]
    B --> M[Matching e<br/>política de formato]
    M -->|sem candidato| NF[notfound<br/>→ rebusca]
    M --> Q[Enfileira<br/>só com as travas]
    Q --> V[Valida e entrega]
    V -->|falhou| F[tenta o próximo<br/>candidato]
    V --> P[Prontas para<br/>Rekordbox]
```

## Status por faixa

`pending → ready_pending → queued → downloading → completed_verified`, com desvios para `notfound`, `needs_review`, `transfer_failed`, `validation_failed`, `exists_in_other_library` e `skipped_by_user`. A tabela completa está em [hermes/HERMES.md](../hermes/HERMES.md).

## Escolhas de projeto

- **Downloads desligados por padrão.** Sem `--download` o runner não busca nem baixa. Com a flag, ainda exige `automatic_download_enabled: true`; o monitor exige também `user_authorized_downloads: true`.
- **Estado seguro.** Escrita atômica (arquivo temporário + `fsync` + `os.replace`) e `flock` impedem JSON corrompido e dois runners na mesma playlist. A intenção de enfileirar é gravada antes do pedido à API, para a retomada não duplicar downloads.
- **Recusa o desconhecido.** Extensão e bitrate anunciados não provam qualidade: o codec real é conferido depois do download, e todo frame do MP3 é verificado.
- **Testável sem rede.** O transporte da API é injetável; os testes não falam com o slskd.

## Layout que o runner exige

O slskd grava em `<base>/Downloads/<Playlist>/<NNN>/`, e o runner procura o arquivo recebido exatamente aí. Por isso cada pasta de playlist fica direto na base (`~/Music/Soulseek-Playlist/<Playlist>`), e o nome da pasta é o nome usado no slskd.
