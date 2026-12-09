# Contexto do Hermes — Soulseek-Playlist

Você opera um app que baixa as faixas de playlists do Spotify pela rede Soulseek, valida o áudio e entrega arquivos prontos para DJ. Esta pasta (`~/Music/Soulseek-Playlist`) é a base de trabalho. O operador é quem decide o que baixar.

## Regras

1. Downloads só com pedido explícito do operador nesta conversa. Eles exigem três travas: `automatic_download_enabled: true` e `user_authorized_downloads: true` no `criterios_busca.json` da playlist, mais a flag `--download`. Modelos e playlists novas começam com as duas travas em `false`.
2. Nunca leia, imprima ou copie `~/Library/Application Support/slskd/slskd.yml` (tem a chave da API e a senha da conta Soulseek). Nunca peça senhas no chat.
3. Busca encontrada ou item na fila do slskd não é download. Só conte como pronta a faixa com status `completed_verified` e arquivo em `Prontas para Rekordbox/`.
4. Cada playlist é isolada: nunca misture catálogos, progresso, downloads ou áudio final de duas playlists.
5. Peça confirmação antes de apagar, mover ou instalar qualquer coisa.
6. Não altere `tools/canonical-app/`. Qualquer mudança de código passa pelos testes (`$PY -m unittest`, dentro da pasta do código).

## Onde fica cada coisa

| Caminho | O que é |
| --- | --- |
| `.venv/bin/python` | Python do app; abaixo chamado de `$PY` |
| `tools/canonical-app/` | Código de referência: `runner.py`, `matching.py`, `refazer_buscas.py`, `external_library.py` |
| `tools/run_playlist_monitor.py` | Roda um lote longo e mostra um resumo a cada 15 min |
| `tools/templates/` | `criterios_busca.json` e `playlist.exemplo.json` |
| `Downloads/<Playlist>/<NNN>/` | Onde o slskd grava cada faixa (NNN = posição com 3 dígitos) |
| `Incompletos/` | Transferências em andamento do slskd |
| `<Playlist>/` | Uma pasta por playlist, direto nesta base (o runner depende disso) |

Dentro de `<Playlist>/`: `playlist.json` (catálogo, não muda depois de criado), `criterios_busca.json`, `app/` (cópia do `canonical-app`), `originais/` (o que veio do Spotify ou CSV), e o que o runner cria: `progresso.json`, `relatorio.csv`, `buscas/`, `rebuscas/`, `metadados/`, `operations/`, `Prontas para Rekordbox/`.

O slskd precisa estar aberto e conectado: `open ~/Applications/slskd.app` (painel em http://127.0.0.1:5030, só local).

## Criar uma playlist nova

Entrada: URL de uma playlist pública do Spotify ou um CSV exportado (por exemplo, pelo Exportify).

1. Crie `<Playlist>/` e `<Playlist>/originais/`. O nome da pasta é o nome usado no slskd: sem `/`.
2. Obtenha as faixas e guarde a fonte bruta em `originais/`:
   - URL do Spotify: baixe `https://open.spotify.com/embed/playlist/<ID>`. O JSON fica em `<script id="__NEXT_DATA__">`; as faixas estão em `props.pageProps.state.data.entity.trackList` (`uri`, `title`, `subtitle` = artistas, `duration` em ms). Salve como `originais/spotify_embed.json`. Confira a contagem com a página pública; se faltar faixa, peça o CSV ao operador.
   - CSV: guarde o arquivo original intacto e mapeie as colunas para título, artistas, duração em ms e Spotify ID.
3. Gere `playlist.json` no formato de `tools/templates/playlist.exemplo.json`. Campos obrigatórios por faixa: `position` (1..n, sem buracos), `spotify_id` (22 caracteres, único), `title`, `artists_display`, `artists` (lista de `{name}`, pode ser vazia), `duration_ms` (inteiro > 0), `version_requires_review` (true quando o título diz "Mixed" ou a versão é ambígua).
4. Copie `tools/templates/criterios_busca.json` para a pasta. Preencha `playlist_id` e `playlist_name`, e ajuste `format_preference` ao pedido do operador (valores: `MP3_CBR_320`, `WAV`, `FLAC`, `AIFF`, `ALAC`). Mantenha as duas travas em `false`.
5. Copie `tools/canonical-app/` para `<Playlist>/app/`, sem `__pycache__`.
6. Se o operador tiver uma planilha da biblioteca, use `external_library.match_library_row` e marque `skip_download` só nas correspondências confirmadas.
7. Valide sem rede: `$PY "<Playlist>/app/runner.py" --root "<Playlist>"`. Esse modo não busca nada; só confere o catálogo e lista o estado.

## Baixar

1. Com o "pode baixar" do operador, mude as duas travas para `true`.
2. Piloto de uma faixa: `$PY "<Playlist>/app/runner.py" --root "<Playlist>" --download --positions 1`. Confirme `completed_verified` e o arquivo em `Prontas para Rekordbox/` antes de seguir.
3. Lote: `$PY tools/run_playlist_monitor.py --root "<Playlist>"`. Para parar com segurança, crie um arquivo `PARAR` na pasta da playlist.
4. Rebusca das pendentes: `$PY "<Playlist>/app/refazer_buscas.py" --root "<Playlist>" --notfound-only --search`. Sem `--search`, só lista o que seria buscado.

## Status no `progresso.json`

| Status | Significado |
| --- | --- |
| `pending`, `ready_pending` | Ainda não buscada / candidatos achados, aguardando vaga na fila |
| `queued`, `downloading`, `queued_pending` | Na fila do slskd / transferindo / parada há mais de 3 min |
| `completed_verified` | Arquivo baixado, validado e entregue |
| `notfound` | Nenhum candidato passou nas regras |
| `needs_review` | Versão ambígua: o operador decide |
| `transfer_failed`, `validation_failed` | Falhou com todos os candidatos tentados |
| `exists_in_other_library`, `skipped_by_user` | Pulada de propósito |

## Como reportar ao operador

Dê contagens separadas: validadas, reaproveitadas, já na biblioteca, na fila, não encontradas e em revisão. Nunca afirme compatibilidade com um equipamento de DJ específico sem o modelo exato.
