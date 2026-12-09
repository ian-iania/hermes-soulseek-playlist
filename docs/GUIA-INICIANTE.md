# Guia para iniciantes

Para quem nunca usou Terminal, git ou Homebrew e usa o Mac com uma conta comum. Leva uns 15 minutos.

> O Soulseek é uma rede de compartilhamento entre pessoas. Baixe apenas o que você tem direito de usar.

## Do que você precisa

| Item | Como conferir |
| --- | --- |
| Mac com chip Apple (M1, M2, M3, M4 ou mais novo) | Menu  → **Sobre Este Mac**. A linha "Chip" deve dizer "Apple M…". Se disser "Intel", este app não funciona nesse Mac. |
| macOS atualizado | Menu  → **Ajustes do Sistema** → **Geral** → **Atualização de Software** |
| Internet | Redes de empresa ou faculdade costumam bloquear o Soulseek; prefira a de casa |
| Espaço livre | Cerca de 1 GB para o app, mais as músicas: WAV ocupa ~50 MB por faixa e MP3 ~10 MB |
| Uma playlist **pública** do Spotify | No Spotify, abra a playlist, clique em **⋯** e escolha **Tornar pública** (ou "Adicionar ao perfil") |

## Do que você **não** precisa

- Conta de administrador do Mac.
- git, Homebrew, Xcode ou "Command Line Tools".
- Spotify Premium.
- Saber programar.

O instalador baixa sozinho o que falta (Python, ffmpeg e slskd), confere cada arquivo pela assinatura digital (SHA-256) e guarda tudo dentro da sua pasta de usuário. Nada é instalado para os outros usuários do Mac.

## Passo 1 — Baixar

1. Abra https://github.com/ian-iania/hermes-soulseek-playlist no navegador.
2. Clique no botão verde **Code** e depois em **Download ZIP**.
3. Abra a pasta **Downloads** e dê dois cliques no arquivo `hermes-soulseek-playlist-main.zip`. Aparece a pasta `hermes-soulseek-playlist-main`.

## Passo 2 — Instalar

1. Abra a pasta `hermes-soulseek-playlist-main` e dê dois cliques em **Instalar.command**. Uma janela preta (o Terminal) abre e mostra o progresso.
2. Se o Mac bloquear dizendo que não pôde verificar o arquivo:
   - **macOS 15 (Sequoia) ou mais novo:** clique em **Concluído**. Abra **Ajustes do Sistema** → **Privacidade e Segurança**, role até o fim e clique em **Abrir Mesmo Assim** ao lado de "Instalar.command". Se o Mac pedir uma senha de administrador que você não tem, use o Plano B abaixo.
   - **macOS 14 ou anterior:** clique com o botão direito em **Instalar.command**, escolha **Abrir** e confirme em **Abrir**.
3. No meio da instalação, o Terminal pergunta a **conta Soulseek**:
   - Já tem conta: digite o nome e a senha.
   - Não tem: invente um nome (de preferência com números, para não coincidir com o de outra pessoa) e uma senha. A conta é criada sozinha no primeiro acesso. Anote a senha.
   - A senha não aparece enquanto você digita; isso é normal. Aperte Enter no fim.
4. Se o Mac perguntar se o **slskd** pode aceitar conexões de rede, clique em **Permitir**.
5. No fim, o navegador abre o painel do **Soulseek Playlist**. Pode fechar a janela do Terminal.

### Plano B: instalar pelo Terminal (sempre funciona, sem senha de administrador)

1. Abra o Terminal: aperte **Command + espaço**, digite `Terminal` e aperte Enter.
2. Digite `bash ` (a palavra bash e um espaço) e **não** aperte Enter ainda.
3. Arraste o arquivo **Instalar.command** da pasta para dentro da janela do Terminal. O caminho do arquivo aparece depois de `bash `.
4. Aperte Enter e siga a partir do item 3 do Passo 2.

## Passo 3 — Baixar a primeira playlist

1. No painel, clique em **+ Nova playlist**.
2. Cole o link da playlist do Spotify (no Spotify: **⋯** → **Compartilhar** → **Copiar link da playlist**).
3. Clique em **Escolher…** e escolha a pasta onde as músicas prontas vão ficar. Para criar uma pasta nova, use o botão **Nova Pasta** da janela.
4. Clique em **Importar**, confira a lista e clique em **Iniciar downloads**.

O que os números do painel querem dizer:

| No painel | Significa |
| --- | --- |
| Prontas | Baixadas, conferidas e já na sua pasta |
| Baixando agora / Na fila | Em andamento; "sem resposta" é quem compartilha a faixa e ainda não liberou o envio |
| Ainda não buscadas | Na vez de procurar |
| Aguardando nova busca | Não deu certo agora; o app tenta de novo sozinho (30 min, 1 h, 2 h, 4 h e depois a cada 6 h, por 7 dias) |
| Voltaram à fila | Faixas que falharam antes e estão sendo tentadas de novo |
| Não encontradas | Ninguém tinha a faixa nos 7 dias de tentativas; o botão **Rebuscar** tenta de novo |
| Revisar versão | O título é ambíguo (por exemplo, "Mixed"); decida se quer essa faixa |

## No dia a dia

- **Abrir o app:** aperte **Command + espaço**, digite `Soulseek Playlist` e aperte Enter. Ele também fica no Finder em **Ir** → **Início** → **Aplicativos**.
- **Deixe o Mac ligado e acordado** enquanto baixa. Fechar a tampa ou deixar o Mac dormir pausa os downloads; eles continuam quando o Mac acordar. Se você desligar o Mac, abra o app de novo depois.
- **Pausar e retomar:** botões **Pausar** e **Retomar** no painel.
- **Onde ficam as músicas:** na pasta que você escolheu, numa subpasta com o nome da playlist. O botão **Abrir pasta das prontas** abre essa pasta.

## Problemas comuns

| O que aparece | O que fazer |
| --- | --- |
| "Conta Soulseek desconectada" | O nome já é de outra pessoa ou a senha está errada. Dê dois cliques em **Trocar conta Soulseek.command** (na pasta baixada) e informe outro nome ou a senha certa. |
| "slskd fora do ar" | Feche a aba do painel e abra o app **Soulseek Playlist** de novo. |
| "Playlist não encontrada. Ela é pública?" | Torne a playlist pública no Spotify e tente de novo. |
| "Importadas 100 de N faixas" | O Spotify só entrega as 100 primeiras. Divida a playlist em partes de até 100. |
| Muitas faixas em "Aguardando nova busca" | É normal: depende de quem está online. Deixe o Mac ligado; o app tenta sozinho por 7 dias. |
| A instalação parou | Leia as linhas marcadas com **[VOCÊ]** no Terminal: elas dizem o que fazer. Depois, rode o **Instalar.command** de novo. |
| "O painel não iniciou" | Mande para quem está te ajudando o arquivo `painel.log`, que fica em **Música** → **Soulseek-Playlist** → **operations**. |

## Atualizar para uma versão nova

Baixe o ZIP de novo (Passo 1) e dê dois cliques em **Instalar.command**. Ele percebe a instalação anterior e atualiza; suas playlists e músicas ficam como estão.

## Desinstalar

Apague estes itens. No Finder, **Command + Shift + .** mostra as pastas ocultas, e **Ir** → **Ir para a Pasta…** abre os caminhos com `~`.

- `~/Applications/Soulseek Playlist.app` e `~/Applications/slskd.app`
- `~/Music/Soulseek-Playlist` (atenção: se a pasta das músicas prontas estiver dentro dela, copie as músicas antes)
- `~/.local/opt/soulseek-playlist` e `~/.local/opt/slskd`
- `~/Library/Application Support/slskd`
- No app **Acesso às Chaves**, o item `slskd-painel-local`

## Para quem já usa Homebrew ou Terminal

Veja o [README](../README.md): lá estão as opções do instalador (`--com-homebrew`, `--com-hermes`, `--atualizar`) e os detalhes técnicos.
