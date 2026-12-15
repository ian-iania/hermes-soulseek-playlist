# Guia para iniciantes

Para quem nunca usou o Terminal, git ou Homebrew. Faça com a conta de quem vai usar o app, normalmente o dono do Mac. Leva uns 15 minutos.

> O Soulseek é uma rede de compartilhamento entre pessoas. Baixe apenas o que você tem direito de usar.

## Do que você precisa

| Item | Como conferir |
| --- | --- |
| Mac com chip Apple (M1, M2, M3, M4 ou mais novo) | Menu  → **Sobre Este Mac**. A linha "Chip" deve dizer "Apple M…". Se disser "Intel", este app não funciona nesse Mac. |
| macOS atualizado | Menu  → **Ajustes do Sistema** → **Geral** → **Atualização de Software** |
| Internet | Redes de empresa ou faculdade costumam bloquear o Soulseek; prefira a de casa |
| Espaço livre | Uns 350 MB para o app, mais as músicas: MP3 320 ocupa ~10 MB por faixa; a cópia sem perda (WAV ou FLAC), quando existe, ~30 a 50 MB |
| Uma playlist **pública** do Spotify | No Spotify, abra a playlist, clique em **⋯** e escolha **Tornar pública** (o nome da opção pode variar com a versão do Spotify) |

Você **não** precisa de git, Homebrew, Xcode, Spotify Premium nem saber programar. O instalador não pede a senha do Mac.

## Passo 1 — Abrir o Terminal

O Terminal é um app que já vem no Mac, para digitar comandos.

1. Aperte **Command + espaço** (abre a busca do Spotlight).
2. Digite `Terminal` e aperte **Enter**.
3. Abre uma janela com texto. Ela fica esperando você digitar.

## Passo 2 — Colar a linha de instalação

1. Selecione e copie (**Command + C**) esta linha inteira:

   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/ian-iania/hermes-soulseek-playlist/main/instalar-web.sh)"
   ```

2. Clique na janela do Terminal, cole (**Command + V**) e aperte **Enter**.
3. O Terminal mostra o progresso, etapa por etapa (`== 1. Sistema`, `== 2. …`). Linhas com **[OK]** são etapas que deram certo.

## Passo 3 — Informar a conta Soulseek

No meio da instalação, o Terminal pergunta:

```
Nome de usuário Soulseek (Enter para pular):
```

- **Já tem conta:** digite o nome, aperte **Enter**, depois a senha duas vezes.
- **Não tem:** invente um nome (de preferência com números, para não coincidir com o de outra pessoa) e uma senha. A conta é criada no primeiro acesso. **Anote a senha.**
- A senha **não aparece** enquanto você digita: é normal. Digite e aperte **Enter**.
- Se preferir decidir depois, aperte só **Enter**; dá para informar a conta no painel.

## Passo 4 — Esperar o fim

- A instalação baixa uns 300 MB e roda os testes do app. Leva de 5 a 15 minutos.
- Se o Mac perguntar se o **slskd** pode aceitar conexões de rede, clique em **Permitir**.
- No fim, o navegador abre o painel do **Garimpo Digital**. Pode fechar o Terminal.

## Passo 5 — Baixar a primeira playlist

1. No painel, clique em **+ Nova playlist**.
2. Cole o link da playlist do Spotify (no Spotify: **⋯** → **Compartilhar** → **Copiar link**) ou do YouTube (na playlist: **Compartilhar** → **Copiar**). A playlist não pode ser **privada**: no Spotify, pública; no YouTube, pública ou não listada.
3. Clique em **Escolher…** e escolha a pasta onde as músicas prontas vão ficar. Para criar uma pasta nova, use o botão **Nova Pasta** da janela.
4. Clique em **Importar**. Aparece um aviso dizendo que **nada foi baixado ainda**: clique em **Iniciar downloads** ali mesmo para começar. Se preferir conferir a lista antes, escolha "Conferir a lista primeiro"; o botão azul **Iniciar downloads** fica no alto da página da playlist, que aparece na barra da esquerda como "falta iniciar os downloads". Faixas em **Revisar** (comum no YouTube, quando o título do vídeo não diz quem é o artista) não são buscadas: use **Editar** para corrigir artista e título, ou **Excluir** (digite `excluir` e aperte **Enter**) para tirar o que não é música.

O topo do painel deve dizer **"Soulseek conectado"**. Se disser "desconectada", veja a tabela de problemas abaixo.

## No dia a dia

- **Abrir o app:** **Command + espaço**, digite `Garimpo Digital` e aperte **Enter**. Ele também fica no Finder em **Ir** → **Início** → **Aplicativos**.
- **Deixe o Mac ligado e acordado** enquanto baixa. Fechar a tampa ou deixar o Mac dormir pausa os downloads; quando o Mac acorda, o app reconecta sozinho ao Soulseek (a conta fica salva) e os downloads continuam. Se você desligar o Mac, abra o app de novo depois.
- **Pausar e retomar:** botões **Pausar** e **Retomar** no painel.
- **Onde ficam as músicas:** na pasta que você escolheu, numa subpasta com o nome da playlist. O botão **Abrir pasta das prontas** abre essa pasta.
- **Dúvida sobre o app:** clique no botão roxo **? Como usar**, no topo do painel. É um guia com desenhos, dentro do próprio app; para sair, clique em **Voltar ao painel** ou aperte Esc.
- **Apagar uma playlist (e os arquivos dela):** abra a playlist, clique em **Excluir playlist**, confira o que será apagado e digite `excluir`. Não vai para a Lixeira.
- **Playlist com músicas novas:** abra a playlist no painel e clique em **Atualizar lista**. As faixas novas entram na fila; as que já estão prontas não são tocadas. Se você importar de novo uma playlist que já tem, o app avisa e oferece a mesma atualização.
- **Atualizar o app:** abra o Terminal e cole a mesma linha do Passo 2. Suas playlists e músicas ficam como estão.

O que cada número do painel quer dizer está no [README](../README.md#no-dia-a-dia).

## Problemas comuns

Os mais frequentes estão abaixo. Explicações completas, com causas e comandos de diagnóstico, em [Problemas e soluções](PROBLEMAS.md).

| O que aparece | O que fazer |
| --- | --- |
| "Conta Soulseek desconectada" depois de já ter funcionado | A mesma conta foi aberta em outro programa Soulseek (SoulseekQt, Nicotine+, outro computador). O Soulseek aceita uma conexão por conta. Feche o outro programa e clique em **Reconectar** no topo do painel. |
| "Conta Soulseek desconectada" desde o começo | O nome já é de outra pessoa ou a senha está errada. No painel, clique em **Conta Soulseek** (no topo) e informe outro nome ou a senha certa. |
| "Nenhuma conta Soulseek configurada" | Clique em **Conta Soulseek** e informe nome e senha. |
| "slskd fora do ar" | Feche a aba do painel e abra o app **Garimpo Digital** de novo. |
| "Playlist não encontrada" | O app só enxerga playlists **públicas**. No Spotify: **"…"** → **Tornar pública**, e importe de novo. Depois da importação ela pode voltar a privada. |
| Muitas faixas em "Erro na busca" | A conta caiu durante as buscas. Quando o topo mostrar "Soulseek conectado", clique em **Rebuscar agora**. |
| "Importadas 100 de N faixas" | O Spotify só entrega as 100 primeiras. Divida a playlist em partes de até 100. |
| Muitas faixas em "Aguardando nova busca" | É normal: depende de quem está online. Deixe o Mac ligado; o app tenta sozinho por 7 dias. |
| No Terminal: `command not found` ou nada acontece | A linha foi copiada pela metade. Copie de novo, do `/bin/bash` até o último `"`. |
| A instalação parou | Leia as linhas marcadas com **[VOCÊ]** no Terminal: elas dizem o que fazer. Depois, cole a linha de instalação de novo. |
| "O painel não iniciou" | Mande para quem está te ajudando o arquivo `painel.log`, que fica em **Música** → **Soulseek-Playlist** → **operations**. |

## Desinstalar

Apague estes itens. No Finder, **Command + Shift + .** mostra as pastas ocultas, e **Ir** → **Ir para a Pasta…** abre os caminhos com `~`.

- `~/Applications/Garimpo Digital.app` e `~/Applications/slskd.app`
- `~/Music/Soulseek-Playlist` (atenção: se a pasta das músicas prontas estiver dentro dela, copie as músicas antes)
- `~/.local/opt/soulseek-playlist`, `~/.local/opt/slskd` e `~/.local/share/soulseek-playlist`
- `~/Library/Application Support/slskd`
- No app **Acesso às Chaves**, o item `slskd-painel-local`
