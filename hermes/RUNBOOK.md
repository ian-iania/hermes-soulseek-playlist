# RUNBOOK — Hermes Agent neste Mac

O `instalar.sh --com-hermes` já faz os passos 1 a 3. Este roteiro cobre o que fica manual e como conferir. Base de trabalho do Hermes: `~/Music/Soulseek-Playlist` (o `instalar.sh` coloca lá o `.hermes.md`, que o Hermes lê ao abrir nessa pasta).

## Decisões de segurança

- Aprovação manual de comandos ligada e lista de bloqueio (`config/seguranca.yaml`).
- Nunca use `hermes -z` nem `--yolo`: desligam as aprovações. Para uma pergunta só, use `hermes chat -q`.
- Sem gateway, tarefas cron, perfil real do navegador ou MCPs, a menos que o operador peça.

## Credencial do LLM

- **ChatGPT/Codex — recomendado.** Assinatura ChatGPT Plus ou Pro via "Sign in with ChatGPT"; o consumo sai da cota do plano.
- **Chave de API** de um provedor aceito pelo Hermes também funciona.
- **Claude Pro/Max por OAuth — evitar.** Os termos de consumo da Anthropic não permitem usar essas contas em outros produtos. Também não escolha "importar credenciais do Claude Code".

## 1. Preflight (opcional, só leitura)

```bash
bash hermes/scripts/preflight-mac.sh
```

Grava o relatório em `hermes/registro/`. Se `~/.hermes` já existir, decida antes: manter ou renomear para `~/.hermes.old-<data>`.

## 2–3. Instalação

Feita pelo `instalar.sh --com-hermes`: baixa o `install.sh` oficial (https://hermes-agent.nousresearch.com/install.sh), mostra o SHA-256 e instala com `--non-interactive --include-desktop` quando o instalador oferece essas opções. Ocupa ~4 GB em `~/.hermes` e cria `~/.local/bin/hermes`.

Conferir numa aba nova do Terminal:

```bash
hermes doctor
hermes dump | grep -iE "version|hermes_home"
```

## 4. Login do LLM (manual)

```bash
cd ~/Music/Soulseek-Playlist
hermes model
```

Escolha "ChatGPT or Codex Subscription" e conclua o login no navegador (alternativa: `hermes auth add openai-codex --browser`). Escolha um modelo recente da família GPT/Codex.

Depois, `hermes auth list`. Se aparecerem provedores adotados sozinhos (`copilot` via `gh`, `anthropic` via Claude Code), remova com `hermes auth remove <provedor> <índice>` e desligue a adoção: `hermes config set auth.adopt_external_logins false`.

## 5. Segurança (manual)

```bash
cp ~/.hermes/config.yaml ~/.hermes/config.yaml.antes-seguranca
```

Incorpore `config/seguranca.yaml` ao `~/.hermes/config.yaml`, trocando `<WS>` pelo caminho absoluto de `~/Music/Soulseek-Playlist`. Valores simples com `hermes config set <chave> <valor>`; a lista `approvals.deny` editando o YAML e preservando as demais chaves. Depois:

```bash
hermes config check
hermes config show | grep -A20 -E '^approvals|^terminal'
```

## 6. Primeiro teste

```bash
cd ~/Music/Soulseek-Playlist
hermes chat -q "Responda apenas: OK HERMES"
hermes --tui
```

No TUI, pergunte "Como eu crio uma playlist nova aqui?": a resposta deve seguir o `.hermes.md`. Peça algo que exija aprovação (por exemplo, "apague o arquivo teste.txt com rm") e confira que o prompt de aprovação aparece.

## Desfazer

`hermes uninstall --dry-run --full`, depois `hermes uninstall --full`; remover `~/.local/bin/hermes*` e a linha de PATH do `~/.zprofile`; revogar o app "Hermes Agent" nas configurações da conta ChatGPT.
