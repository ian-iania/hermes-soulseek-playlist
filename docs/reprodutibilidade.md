# Reprodutibilidade

O que é preciso para levar o projeto a outro Mac e o que ainda impede uma migração sem atrito.

## Como instalar

Leigos: uma linha no Terminal (`instalar-web.sh`), que baixa o código do GitHub para `~/.local/share/soulseek-playlist/codigo` e chama o `instalar.sh`; colar de novo atualiza. A linha evita o Gatekeeper, porque o `curl` não marca o download como "baixado da internet" (um `.zip` aberto pelo Finder precisaria de "Abrir Mesmo Assim" no macOS 15+). Técnicos: `git clone` e `bash instalar.sh`.

## O que o `instalar.sh` automatiza

| Etapa | Automática? | O que faz |
| --- | --- | --- |
| Sistema | Sim | Confere macOS, Apple Silicon e espaço livre |
| Modo | Sim | Homebrew, se existir e for deste usuário; senão, modo sem administrador (`--sem-homebrew` / `--com-homebrew` forçam) |
| Command Line Tools | Não | Só no modo Homebrew: se faltar, para e pede `xcode-select --install` |
| Homebrew | Não | Só no modo Homebrew: se faltar, para e aponta o instalador oficial, que pede senha de administrador |
| Python 3.12 e ffmpeg | Sim | Modo Homebrew: `brew install`. Sem administrador: Python 3.12.16 (python-build-standalone) e ffmpeg 9.1 (assinado, ffmpeg.martin-riedl.de) em `~/.local/opt/soulseek-playlist`, com SHA-256 conferido |
| Conta Soulseek | Em parte | Perguntada no Terminal (senha oculta) na primeira instalação; depois, botão "Conta Soulseek" no painel (ou `--trocar-conta`), que reinicia o slskd |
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
| Instalação depende de colar uma linha no Terminal | Leigos podem estranhar o Terminal | Instalador `.pkg` assinado e notarizado pela Apple (exige conta Apple Developer) |
| `progresso.json` grava caminhos absolutos | Uma playlist em andamento não muda de usuário ou de máquina | Gravar caminhos relativos à pasta da playlist |
| Importação depende da página pública do Spotify | Uma mudança no HTML do Spotify interrompe a importação; o limite é de 100 faixas | Ajustar `spotify_import.py`; ou aceitar CSV como entrada alternativa |
| Uma conta Soulseek por vez | Duas máquinas com a mesma conta se derrubam | Uma conta por máquina |

## Verificação na máquina nova

- [ ] `bash instalar.sh` termina sem erro e os testes offline passam
- [ ] `http://127.0.0.1:5030` abre e mostra a conta Soulseek conectada
- [ ] `runner.py --root "<Playlist>"` sem `--download` valida o catálogo (não busca nada)
- [ ] Uma faixa piloto com `--download --positions 1` chega a `completed_verified`
- [ ] Com Hermes: `hermes chat -q "Responda apenas: OK HERMES"` responde, e o prompt de aprovação aparece num `rm`
