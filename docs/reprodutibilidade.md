# Reprodutibilidade

O que é preciso para levar o projeto a outro Mac e o que ainda impede uma migração sem atrito.

## O que o `instalar.sh` automatiza

| Etapa | Automática? | O que faz |
| --- | --- | --- |
| Sistema | Sim | Confere macOS, Apple Silicon e espaço livre |
| Command Line Tools | Não | Se faltar, para e pede `xcode-select --install` |
| Homebrew | Não | Se faltar, para e aponta o instalador oficial, que pede a senha do Mac |
| Python 3.12 e ffmpeg | Sim | `brew install`, só se faltar |
| Código do app | Sim | Copia para `~/Music/Soulseek-Playlist/tools`, cria uma venv, instala o `openpyxl` e roda os testes offline |
| Contexto do Hermes | Sim | Copia `hermes/HERMES.md` para `~/Music/Soulseek-Playlist/.hermes.md` |
| slskd | Sim | Baixa o zip `osx-arm64` do GitHub e confere o SHA-256 oficial antes de descompactar |
| Configuração do slskd | Em parte | Gera `slskd.yml` (chmod 600) com chave de API e senha aleatórias; a senha do painel vai para o Keychain. A conta Soulseek entra por `SOULSEEK_USUARIO`/`SOULSEEK_SENHA` ou pelo painel. |
| Lançadores | Sim | Cria `~/Applications/slskd.app` e `~/Applications/Soulseek Playlist.app` (sobe slskd e painel, abre o navegador); nenhum inicia no login |
| Atualização | Com `--atualizar` | Troca o código de uma instalação anterior e guarda o antigo em `tools/.backup-<data>`; sem a opção, o script para e avisa |
| Hermes | Em parte, opcional | Baixa o instalador oficial, mostra o SHA-256 e instala. O login do LLM e a configuração de segurança ficam com você (`hermes/RUNBOOK.md`). |

## Versões de referência

| Componente | Versão |
| --- | --- |
| Python | 3.12 (os testes passam também em 3.10 e 3.13) |
| slskd | 0.26.2 (`SLSKD_VERSAO` e `SLSKD_SHA256` trocam a versão) |
| ffmpeg | atual do Homebrew |
| Hermes Agent | atual do instalador oficial |

## O que ainda dificulta a portabilidade

| Problema | Efeito | Correção possível |
| --- | --- | --- |
| ffmpeg com caminho fixo (`/opt/homebrew/bin`) | Não roda em Mac Intel nem com ffmpeg fora do Homebrew | Ler o caminho de uma variável de ambiente |
| `progresso.json` grava caminhos absolutos | Uma playlist em andamento não muda de usuário ou de máquina | Gravar caminhos relativos à pasta da playlist |
| Importação depende da página pública do Spotify | Uma mudança no HTML do Spotify interrompe a importação; o limite é de 100 faixas | Ajustar `spotify_import.py`; ou aceitar CSV como entrada alternativa |
| Uma conta Soulseek por vez | Duas máquinas com a mesma conta se derrubam | Uma conta por máquina |

## Verificação na máquina nova

- [ ] `bash instalar.sh` termina sem erro e os testes offline passam
- [ ] `http://127.0.0.1:5030` abre e mostra a conta Soulseek conectada
- [ ] `runner.py --root "<Playlist>"` sem `--download` valida o catálogo (não busca nada)
- [ ] Uma faixa piloto com `--download --positions 1` chega a `completed_verified`
- [ ] Com Hermes: `hermes chat -q "Responda apenas: OK HERMES"` responde, e o prompt de aprovação aparece num `rm`
