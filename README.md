# Hermes + Soulseek-Playlist

Cole o link de uma playlist pública do Spotify e escolha uma pasta: o app busca cada faixa na rede Soulseek, escolhe o arquivo certo por regras estritas, valida o áudio e salva WAV ou MP3 320 prontos para o Rekordbox. Um painel no navegador mostra o que já baixou, o que está na fila e o que vai ser buscado de novo. O [Hermes Agent](https://hermes-agent.nousresearch.com/) é opcional, para operar tudo por conversa.

> O Soulseek é uma rede de compartilhamento entre pessoas. Baixar apenas o que você tem direito de usar é responsabilidade de quem opera a máquina.

**Nunca usou o Terminal, git ou Homebrew? Siga o [Guia para iniciantes](docs/GUIA-INICIANTE.md):** baixar o ZIP, dois cliques em `Instalar.command`, pronto. Funciona em conta comum do Mac, sem administrador.

![Painel do Soulseek Playlist com dados de exemplo](docs/painel.png)

## Como funciona

```mermaid
flowchart TD
    U[Você] -->|link do Spotify, pasta, botões| P[Painel<br/>127.0.0.1:5031]
    U -.->|opcional, por conversa| H[Hermes Agent]
    P --> I[Importador<br/>página pública do Spotify]
    P --> W[Worker<br/>runner + re-busca]
    H -.-> W
    W -->|API REST 127.0.0.1:5030| S[slskd local]
    S -->|P2P| N[Rede Soulseek]
    W -->|valida com ffprobe/ffmpeg| R[Pasta escolhida<br/>WAV 16/44,1 ou MP3 320]
```

Para cada faixa, o runner:

1. busca no slskd por artista + título;
2. aceita só candidatos com título e versão exatos, duração dentro de ±6 s e formato permitido pela playlist (MP3 só se for 320 kbps CBR);
3. enfileira o download, só depois de você clicar em "Iniciar downloads";
4. valida o arquivo recebido (codec, todos os frames do MP3, hash) e salva na pasta que você escolheu, numa subpasta com o nome da playlist.

Detalhes em [docs/arquitetura.md](docs/arquitetura.md).

## Re-busca

Quem compartilha uma faixa pode estar offline agora e online à noite. Por isso uma falha não é o fim:

- **Automática:** a faixa que não foi achada, falhou no download ou teve o arquivo reprovado volta para a busca depois de 30 min, 1 h, 2 h, 4 h e, daí em diante, a cada 6 h, por 7 dias desde a primeira falha. Uma fila remota parada há 6 h sem nenhum byte é cancelada e volta para a busca.
- **Manual:** o botão "Rebuscar agora" (geral ou por faixa) atende no próximo ciclo e reabre a janela de 7 dias.

O painel mostra quantas faixas voltaram à fila, quantas aguardam nova busca e quando será a próxima.

## Pré-requisitos

| Item | Obrigatório? | Observação |
| --- | --- | --- |
| Mac com Apple Silicon | Sim | O app usa o ffmpeg em `/opt/homebrew/bin` |
| Homebrew e Command Line Tools | Não | Usados se já estiverem instalados e forem deste usuário; senão o instalador baixa Python e ffmpeg prontos para a pasta do usuário |
| Conta Soulseek | Sim | Gratuita: escolha um nome livre e uma senha no primeiro login. Uma conta só fica conectada em um cliente por vez. |
| Rede que permita P2P | Sim | O slskd escuta na porta 50300 |
| Playlist pública no Spotify | Sim | Sem login nem chave de API. Privadas não funcionam. |
| Assinatura ChatGPT Plus/Pro, ou chave de API | Só com Hermes | Usada pelo Hermes. Não use OAuth de Claude Pro/Max. |

## Instalação

```bash
git clone https://github.com/ian-iania/hermes-soulseek-playlist.git
cd hermes-soulseek-playlist
bash instalar.sh --dry-run        # mostra o que vai fazer, sem mudar nada
bash instalar.sh --abrir          # instala e abre o painel
```

Sem git, baixe o ZIP pelo botão **Code** e dê dois cliques em `Instalar.command` (veja o [guia](docs/GUIA-INICIANTE.md)).

Opções: `--com-hermes` instala também o Hermes; `--atualizar` troca o código de uma instalação anterior (o antigo fica em `tools/.backup-<data>`; playlists, downloads e configuração não mudam); `--sem-homebrew` ou `--com-homebrew` escolhem como obter Python e ffmpeg; `--trocar-conta` troca só a conta Soulseek. O script pode ser rodado de novo sem risco. Ele:

- confere o Mac e obtém Python 3.12 e ffmpeg: pelo Homebrew, se ele existir e for deste usuário; senão, sem administrador, baixa o Python do [python-build-standalone](https://github.com/astral-sh/python-build-standalone) e o ffmpeg assinado de [ffmpeg.martin-riedl.de](https://ffmpeg.martin-riedl.de) para `~/.local/opt/soulseek-playlist`, conferindo o SHA-256 de cada um;
- copia o app e o painel para `~/Music/Soulseek-Playlist`, cria uma venv e roda os testes offline;
- baixa o slskd 0.26.2 do GitHub e confere o SHA-256 oficial;
- pergunta a conta Soulseek (a senha não aparece na tela) e gera `slskd.yml` com chave de API e senha aleatórias (a senha do painel do slskd vai para o Keychain);
- cria o app **Soulseek Playlist** em `~/Applications`, que sobe o slskd e o painel e abre o navegador.

No final, ele lista o que só você pode fazer.

Já instalou a versão anterior? Atualize com:

```bash
cd hermes-soulseek-playlist && git pull && bash instalar.sh --atualizar --abrir
```

## Uso

1. Abra **Soulseek Playlist** em `~/Applications` (ou pelo Spotlight).
2. Se o topo do painel disser "Conta Soulseek desconectada", rode `bash instalar.sh --trocar-conta` (ou dê dois cliques em `Trocar conta Soulseek.command`) e informe outra conta ou a senha certa.
3. Clique em **+ Nova playlist**, cole o link da playlist e clique em **Escolher…** para escolher ou criar a pasta onde as faixas prontas vão ficar.
4. Confira a lista e clique em **Iniciar downloads**. Dá para pausar e retomar a qualquer momento.

O painel e os downloads funcionam enquanto o app estiver aberto e o Mac acordado. Com o Hermes: `cd ~/Music/Soulseek-Playlist && hermes --tui` e peça, por exemplo, "importe esta playlist e comece um piloto de uma faixa".

## Estrutura

| Caminho | Conteúdo |
| --- | --- |
| `instalar.sh` | Instalador para macOS Apple Silicon |
| `Instalar.command`, `Trocar conta Soulseek.command` | Atalhos de clique duplo para quem não usa o Terminal |
| `app/` | Runner, matching, importador do Spotify, política de re-busca e estado do painel, com testes |
| `tools/painel.py`, `tools/painel/` | Servidor local, worker e a página do painel |
| `tools/run_playlist_monitor.py` | Lote longo pela linha de comando, sem painel |
| `templates/` | Modelos de `criterios_busca.json` e `playlist.json` |
| `hermes/` | Contexto do Hermes (`HERMES.md`), runbook e configuração de segurança |
| `docs/` | Guia para iniciantes, arquitetura e notas de reprodutibilidade |

## Testes

```bash
(cd app && python3 -m unittest -q)                                          # 100 testes
(cd tools && python3 -m unittest -q test_run_playlist_monitor test_painel)  # 15 testes
```

Quatro testes usam o ffmpeg real (variável `SOULSEEK_FFMPEG`, a cópia em `~/.local/opt/soulseek-playlist`, o Homebrew ou o PATH). Os demais rodam sem rede e sem ffmpeg.

## Limitações conhecidas

- Só macOS com Apple Silicon. O instalador sem administrador fixa Python 3.12.16 e ffmpeg 9.1; versões novas entram trocando URL e SHA-256 no `instalar.sh`.
- O Spotify entrega no máximo as 100 primeiras faixas de uma playlist; o app avisa quando a lista foi cortada.
- A lista é lida da página pública do Spotify, não da API oficial (que, desde 2026, só devolve faixas de playlists do próprio usuário). Se o Spotify mudar a página, a importação pode parar até o código ser ajustado.
- Títulos com versão ("2009 Remaster", "Extended Mix") exigem arquivo com a mesma versão; isso evita baixar a versão errada, mas aumenta as não encontradas.
- O seletor de pasta é a janela nativa do macOS; em outros sistemas, digite o caminho.
- Compatibilidade com equipamentos de DJ específicos não é verificada; o perfil WAV 16-bit/44,1 kHz é conservador.

## Licença

[MIT](LICENSE)
