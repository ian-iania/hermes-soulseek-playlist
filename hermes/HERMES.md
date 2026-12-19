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
| `tools/canonical-app/spotify_import.py`, `youtube_import.py` | Criam uma playlist a partir do link público do Spotify ou do YouTube (`playlist_import.py` escolhe pela forma do link) |
| `tools/canonical-app/edicoes.py` | Editar artista/título e excluir faixas (pedidos em `EDICOES.json`, aplicados com o lock da playlist) |
| `tools/canonical-app/atualizar_lista.py` | Atualizar a lista de uma playlist já importada (faixas novas entram, as removidas ficam marcadas "saiu da playlist"); pedido pelo painel, nunca altere `playlist.json` à mão para isso |
| `tools/canonical-app/excluir_playlist.py` | Excluir playlist + arquivos entregues/baixados; pedido pelo painel com confirmação; nunca apague pastas de playlist à mão por scripts |
| `tools/canonical-app/retry_policy.py` | Re-busca automática e pedidos de "rebuscar agora" |
| `tools/painel.py` | Painel em http://127.0.0.1:5031 com o worker que roda os downloads |
| `tools/run_playlist_monitor.py` | Roda um lote longo pela linha de comando e mostra um resumo a cada 15 min |
| `tools/templates/` | `criterios_busca.json` e `playlist.exemplo.json` |
| `Downloads/<Playlist>/<NNN>/` | Onde o slskd grava cada faixa (NNN = posição com 3 dígitos) |
| `Incompletos/` | Transferências em andamento do slskd |
| `<Playlist>/` | Uma pasta por playlist, direto nesta base (o runner depende disso) |

Dentro de `<Playlist>/`: `playlist.json` (catálogo; só muda por edição ou exclusão de faixa, sempre pelo painel ou por `edicoes.py`), `criterios_busca.json` (inclui `output_dir`, a pasta escolhida pelo usuário para as faixas prontas), `app/` (cópia do `canonical-app`), `originais/` (o que veio do Spotify ou do YouTube), e o que o runner cria: `progresso.json`, `relatorio.csv`, `buscas/`, `metadados/`, `operations/`.

O slskd precisa estar aberto e conectado: `open ~/Applications/slskd.app` (painel em http://127.0.0.1:5030, só local).

## Criar uma playlist nova

O usuário normalmente faz isso pelo painel ("+ Nova playlist"). Pela linha de comando:

```bash
$PY tools/canonical-app/spotify_import.py --link "<link público do Spotify>" --destino "<pasta das faixas prontas>"
$PY tools/canonical-app/youtube_import.py --link "<link da playlist do YouTube>" --destino "<pasta das faixas prontas>"
```

No YouTube só a lista é lida; as músicas vêm do Soulseek. Faixas com `version_requires_review: true` (título sem "Artista - Título", vídeo > 20 min, sem duração) não são buscadas até o usuário editar ou excluir. Nunca edite `playlist.json` à mão: use o painel ou `edicoes.request` + `edicoes.apply`.

O importador lê a página pública do Spotify (sem login), cria `<Playlist>/` com catálogo, critérios (travas desligadas) e `app/`, e cria a subpasta `<destino>/<Playlist>`. Limites que você deve explicar ao usuário: só playlists públicas, e o Spotify entrega no máximo as 100 primeiras faixas (o resultado traz `cortada: true` e o total real quando isso acontece).

Ajuste `format_preference` no `criterios_busca.json` só se o usuário pedir (valores: `MP3_CBR_320`, `WAV`, `FLAC`, `AIFF`, `ALAC`). Se houver planilha de uma biblioteca existente, use `external_library.match_library_row` e marque `skip_download` só nas correspondências confirmadas. Para conferir os arquivos do próprio Mac, use `biblioteca_local.check(<playlist>)` (o painel já faz isso ao importar): ele marca `exists_in_other_library` com `local_path` só quando o título, a versão, o artista, a duração e a qualidade batem no arquivo real.

Validar sem rede: `$PY "<Playlist>/app/runner.py" --root "<Playlist>"`. Esse modo não busca nada; só confere o catálogo.

## Baixar

1. Com o "pode baixar" do operador, mude as duas travas para `true` (é o que o botão "Iniciar downloads" do painel faz). Com o painel aberto, o worker dele assume daqui: não rode o runner em paralelo.
2. Piloto de uma faixa: `$PY "<Playlist>/app/runner.py" --root "<Playlist>" --download --positions 1`. Confirme `completed_verified` e o arquivo em `Prontas para Rekordbox/` antes de seguir.
3. Lote: `$PY tools/run_playlist_monitor.py --root "<Playlist>"`. Para parar com segurança, crie um arquivo `PARAR` na pasta da playlist.
4. Rebusca: o worker do painel já devolve as falhas para a busca em 30 min, 1 h, 2 h, 4 h e depois a cada 6 h, por 7 dias. Para pedir agora: `$PY -c "import sys; sys.path.insert(0, 'tools/canonical-app'); import retry_policy; retry_policy.request('<Playlist>', 'todas')"` (ou uma lista de posições).

## Status no `progresso.json`

| Status | Significado |
| --- | --- |
| `pending`, `ready_pending` | Ainda não buscada / candidatos achados, aguardando vaga na fila |
| `queued`, `downloading`, `queued_pending` | Na fila do slskd / transferindo / parada há mais de 3 min |
| `completed_verified` | Arquivo baixado, validado e entregue |
| `notfound` | Nenhum candidato passou nas regras |
| `needs_review` | Versão ambígua: o operador decide |
| `transfer_failed`, `validation_failed` | Falhou com todos os candidatos tentados |
| `exists_in_other_library` | Já está no computador (`local_path`) ou na planilha da biblioteca: não é baixada |
| `skipped_by_user` | Pulada de propósito |

Campos de re-busca no registro: `retry_count` (vezes que voltou para a busca), `next_retry_at`, `first_failed_at`, `retry_exhausted` (desistiu após 7 dias) e `retry_history`. Troca de usuário por fila parada (regras novas): `trocas_de_usuario` e `usuarios_parados`.

Palpites dos catálogos para vídeos do YouTube em "Revisar" ficam em `<Playlist>/palpites.json`. Não aplique palpites por conta própria: mostre ao operador e, se ele aceitar, use a edição normal (`edicoes.request`).

## Como reportar ao operador

Dê contagens separadas: validadas, reaproveitadas, já na biblioteca, na fila, não encontradas e em revisão. Nunca afirme compatibilidade com um equipamento de DJ específico sem o modelo exato.
