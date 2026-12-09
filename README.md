# Hermes + Soulseek-Playlist

Baixa as faixas de playlists do Spotify pela rede Soulseek, escolhe o arquivo certo por regras estritas, valida o áudio e entrega WAV ou MP3 320 prontos para o Rekordbox. O [Hermes Agent](https://hermes-agent.nousresearch.com/) é opcional: com ele, você cria playlists e roda os lotes conversando.

> O Soulseek é uma rede de compartilhamento entre pessoas. Baixar apenas o que você tem direito de usar é responsabilidade de quem opera a máquina.

## Como funciona

```mermaid
flowchart TD
    U[Você] -->|conversa, aprova comandos| H[Hermes Agent<br/>opcional]
    U -->|linha de comando| A
    H -->|cria playlists, roda lotes| A[App Python<br/>runner, matching, monitor]
    A -->|API REST 127.0.0.1:5030| S[slskd local]
    S -->|P2P| N[Rede Soulseek]
    A -->|valida com ffprobe/ffmpeg| R[Prontas para Rekordbox<br/>WAV 16/44,1 ou MP3 320]
```

Para cada faixa, o runner:

1. busca no slskd por artista + título;
2. aceita só candidatos com título e versão exatos, duração dentro de ±6 s e formato permitido pela playlist (MP3 só se for 320 kbps CBR);
3. enfileira o download, só com as travas de download ligadas (`--download` e as autorizações no `criterios_busca.json`);
4. valida o arquivo recebido (codec, todos os frames do MP3, hash) e entrega em `Prontas para Rekordbox/`.

Faixas sem candidato vão para rebusca; falhas de validação tentam outro par. Todo o estado fica em `progresso.json`. Detalhes em [docs/arquitetura.md](docs/arquitetura.md).

## Pré-requisitos

| Item | Obrigatório? | Observação |
| --- | --- | --- |
| Mac com Apple Silicon | Sim | O app usa o ffmpeg em `/opt/homebrew/bin` |
| Command Line Tools da Apple | Sim | `xcode-select --install` |
| Homebrew | Sim | https://brew.sh |
| Conta Soulseek | Sim | Gratuita: escolha um nome livre e uma senha no primeiro login. Uma conta só fica conectada em um cliente por vez. |
| Rede que permita P2P | Sim | O slskd escuta na porta 50300 |
| Assinatura ChatGPT Plus/Pro, ou chave de API | Só com Hermes | Usada pelo Hermes. Não use OAuth de Claude Pro/Max. |

## Instalação

```bash
git clone https://github.com/ian-iania/hermes-soulseek-playlist.git
cd hermes-soulseek-playlist
bash instalar.sh --dry-run        # mostra o que vai fazer, sem mudar nada
bash instalar.sh --com-hermes     # app + ffmpeg + slskd + Hermes
```

Sem `--com-hermes`, instala só o app. O script pode ser rodado de novo: nunca sobrescreve o que já existe. Ele:

- confere o Mac e instala Python 3.12 e ffmpeg pelo Homebrew;
- copia o app para `~/Music/Soulseek-Playlist`, cria uma venv e roda os testes offline;
- baixa o slskd 0.26.2 do GitHub e confere o SHA-256 oficial;
- gera `slskd.yml` com chave de API e senha aleatórias (a senha do painel vai para o Keychain);
- cria o lançador `~/Applications/slskd.app`;
- com `--com-hermes`, instala o Hermes pelo instalador oficial.

No final, ele lista o que só você pode fazer.

## Depois de instalar

1. Abra o slskd: `open ~/Applications/slskd.app`. Entre no painel com o usuário `admin`; a senha sai de `security find-generic-password -s slskd-painel-local -w`. Em Options, informe a conta Soulseek.
2. Com Hermes: siga [hermes/RUNBOOK.md](hermes/RUNBOOK.md), passos 4 a 6 (login do LLM, segurança, primeiro teste).
3. Crie a primeira playlist:
   - com o Hermes: `cd ~/Music/Soulseek-Playlist && hermes --tui` e peça "crie uma playlist a partir de <URL pública do Spotify>";
   - sem o Hermes: siga [hermes/HERMES.md](hermes/HERMES.md), seção "Criar uma playlist nova".
4. Faça um piloto de uma faixa antes de um lote inteiro.

## Estrutura

| Caminho | Conteúdo |
| --- | --- |
| `instalar.sh` | Instalador para macOS Apple Silicon |
| `app/` | Runner, matching, rebusca e cruzamento com a biblioteca, com testes |
| `tools/` | Monitor de lotes longos, com teste |
| `templates/` | Modelos de `criterios_busca.json` e `playlist.json` |
| `hermes/HERMES.md` | Contexto que o Hermes lê na pasta de trabalho: regras e procedimentos |
| `hermes/RUNBOOK.md` | Instalação e configuração segura do Hermes |
| `hermes/config/seguranca.yaml` | Aprovação manual e lista de comandos bloqueados |
| `docs/` | Arquitetura e notas de reprodutibilidade |

## Testes

```bash
(cd app && python3 -m unittest -q)                            # 71 testes
(cd tools && python3 -m unittest -q test_run_playlist_monitor)  # 5 testes
```

Quatro testes usam o ffmpeg real em `/opt/homebrew/bin`. Os demais rodam sem rede e sem ffmpeg.

## Limitações conhecidas

- Só macOS com Apple Silicon.
- Não há comando para criar playlist: o Hermes faz isso pelo `.hermes.md`, ou você segue o procedimento à mão.
- O `progresso.json` grava caminhos absolutos: uma playlist em andamento não muda de máquina sem ajuste.
- Compatibilidade com equipamentos de DJ específicos não é verificada; o perfil WAV 16-bit/44,1 kHz é conservador.

## Licença

[MIT](LICENSE)
