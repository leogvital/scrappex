# X Video Scraper

*[Read in English](README.md)*

Aplicação web local para buscar e baixar vídeos do **X (Twitter)**, **XHamster**, **XVideos**, **xFree**, **Pornhub**, **XNXX**, **TNAFlix**, **RedTube**, **YouPorn**, **Tube8**, **Thumbzilla**, **Eporner**, **YouJizz**, **Nuvid**, **HellPorno**, **AnyPorn**, **AnySex** e **HClips**.

> Veja o [ROADMAP.pt-BR.md](ROADMAP.pt-BR.md) para o que já foi feito e os próximos passos planejados.

## Visão Geral da Arquitetura

```
scrapperx/
├── app.py               # Backend Flask (API REST)
├── index.html           # Frontend React (SPA, sem build)
├── setup.sh             # Linux/Mac — instala dependências
├── start.sh             # Linux/Mac — inicia o servidor (foreground, Gunicorn)
├── restart.sh           # Linux/Mac — reinicia em background, com log
├── pwa/                 # manifest, service worker e ícones (app instalável + alvo de compartilhamento do Android)
├── setup_windows.bat    # Windows — instala dependências
├── start_windows.bat    # Windows — inicia o servidor (foreground, Waitress)
├── restart_windows.bat  # Windows — reinicia em background, com log
└── venv/                # Ambiente virtual Python
```

O backend serve tanto a API (`/api/*`) quanto o frontend (`/`), no mesmo processo — sem servidor separado.

---

## Stack

| Camada | Tecnologia |
|---|---|
| Servidor | Flask 3 + Gunicorn (1 worker, `gthread`, 4 threads, timeout 600 s) — **Linux/Mac**. No **Windows**, Gunicorn não roda (usa `fork()`, que não existe lá); usa-se Waitress no lugar, com `--threads 4` pelo mesmo motivo |
| Scraping X e xFree | Selenium + Chrome headless (WebDriver Manager) |
| Scraping XHamster/XVideos/Pornhub/XNXX | `requests` (HTTP direto) |
| Download de vídeos | yt-dlp |
| Frontend | React 18 + Babel standalone (zero build step) |
| Armazenamento de cookies | Arquivo Netscape em `/tmp/x_cookies.txt` |
| Vídeos baixados | `~/Downloads/X-Videos/` por padrão — configurável, veja [Pasta de Downloads](#pasta-de-downloads) |

**Por quê `gthread` + `--threads 4`**: o worker `sync` padrão do Gunicorn processa **uma requisição por vez** — enquanto uma busca lenta (Selenium fazendo scroll no X/xFree, por exemplo) está em andamento, nenhuma outra requisição é sequer aceita, incluindo `/api/download/start`. Era exatamente isso que travava o download quando clicado durante o carregamento automático de mais vídeos. `gthread` mantém um único processo (preservando o estado global em memória — `_SS`, `_XF_SS`, `_SITE_SS`, `download_progress` — que não é compartilhável entre processos sem um store externo tipo Redis) mas processa até 4 requisições em paralelo dentro dele, já que a maior parte do trabalho aqui é I/O (esperar o Selenium, esperar respostas HTTP) e libera o GIL nesses momentos.

---

## Instalação e Execução

Escolha a seção do seu sistema operacional. Os dois usam os mesmos `app.py`/`index.html` — só os scripts de setup/start mudam.

### 🐧 Linux (Ubuntu/Debian) — passo a passo

**1. Pré-requisitos:**
```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git

# Google Chrome (necessário para o scraping via Selenium — X e xFree)
wget -q -O - https://dl.google.com/linux/linux_signing_key.pub | sudo gpg --dearmor -o /usr/share/keyrings/google-chrome.gpg
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google-chrome.gpg] http://dl.google.com/linux/chrome/deb/ stable main" | sudo tee /etc/apt/sources.list.d/google-chrome.list
sudo apt update
sudo apt install -y google-chrome-stable
```

**2. Baixar o projeto** (se ainda não tiver a pasta `scrapperx/`):
```bash
git clone https://github.com/leogvital/scrappex.git scrapperx
cd scrapperx
```

**3. Instalar dependências** (cria o `venv/` e instala tudo dentro dele — não mexe no Python do sistema):
```bash
bash setup.sh
```

**4. Configurar o login do app** (veja a seção [Login do App](#login-do-app) abaixo):
```bash
cp .env.local.example .env.local
# edite .env.local e defina SCRAPPERX_APP_USER / SCRAPPERX_APP_PASS
```

**5. Iniciar:**
```bash
# Em primeiro plano (fica preso no terminal, Ctrl+C para parar) — bom para ver logs/depurar
bash start.sh

# OU em segundo plano (continua rodando mesmo fechando o terminal) — bom para uso do dia a dia
bash restart.sh
# Logs: tail -f /tmp/scrapperx.log
```

**6. Acessar**: [http://localhost:5000](http://localhost:5000)

**Requisitos:**
- Python 3.10+
- Google Chrome instalado (para scraping do X e xFree via Selenium)
- `python3-venv` (incluso no passo 1 acima)

**Se estiver rodando sob systemd** (uma unit tipo `/etc/systemd/system/scrapperx.service` com `ExecStart=.../start.sh` e `Restart=always`): não rode o `restart.sh` manualmente com essa unit existindo e habilitada. O `restart.sh` só sabe sobre o que estiver ocupando a porta 5000 no momento em que roda — ele não tem como saber que uma unit do systemd também está tentando gerenciar esse mesmo processo, então os dois brigam pela porta (o `Restart=always` do systemd ressuscita o `start.sh` na hora que o `restart.sh` mata o antigo, o gunicorn novo do próprio `restart.sh` então falha ao ligar porque o do systemd chegou primeiro na porta, e o `curl` de verificação de saúde do `restart.sh` continua passando contra *esse* processo e reportando sucesso mesmo sem nada ter mudado de verdade). Reinicie com `sudo systemctl restart scrapperx.service` em vez disso — `restart.sh`/`start.sh` continuam sendo o que essa unit realmente roda por baixo dos panos no `ExecStart`, então ainda são o lugar certo pra entender *como* o servidor sobe, só não o comando certo pra rodar direto quando o systemd é dono do processo.

---

### 🪟 Windows — passo a passo

**1. Instalar o Python:**
- Baixe em [python.org/downloads](https://www.python.org/downloads/) (3.10 ou mais recente)
- Na tela de instalação, marque **"Add python.exe to PATH"** antes de clicar em Instalar — esse passo é fácil de esquecer e sem ele os scripts `.bat` não encontram o Python
- Confirme abrindo o **Prompt de Comando** (`cmd`) e rodando `python --version`

**2. Instalar o Google Chrome:**
- Baixe e instale em [google.com/chrome](https://www.google.com/chrome/) (necessário para o scraping do X e xFree via Selenium — o `webdriver-manager` baixa o `chromedriver` compatível automaticamente, só precisa do Chrome instalado)

**3. Baixar o projeto** (se ainda não tiver a pasta `scrapperx/`):
- Via Git: `git clone https://github.com/leogvital/scrappex.git scrapperx`
- Ou baixe o `.zip` do repositório e extraia numa pasta

**4. Instalar dependências** — abra o **Prompt de Comando** dentro da pasta `scrapperx` (clique na barra de endereço do Explorer, digite `cmd` e Enter) e rode:
```bat
setup_windows.bat
```
Isso cria o `venv\` e instala tudo dentro dele (não mexe no Python do sistema).

**5. Configurar o login do app** (veja a seção [Login do App](#login-do-app) abaixo) — copie `.env.local.example` para `.env.local` e edite os valores de `SCRAPPERX_APP_USER`/`SCRAPPERX_APP_PASS` num editor de texto.

**6. Iniciar:**
```bat
REM Em primeiro plano (fica preso na janela, feche-a para parar) — bom para ver logs/depurar
start_windows.bat

REM OU em segundo plano (continua rodando mesmo fechando este terminal) — bom para uso do dia a dia
restart_windows.bat
REM Logs: %TEMP%\scrapperx.log
```

**7. Acessar**: [http://localhost:5000](http://localhost:5000)

**Requisitos:**
- Python 3.10+ com "Add to PATH" marcado na instalação
- Google Chrome instalado
- Windows 10/11 (os `.bat` usam `netstat`/`taskkill`/PowerShell embutidos, sem instalar nada extra)

**Diferenças do Linux**: no Windows o servidor roda via **Waitress** em vez de **Gunicorn** (Gunicorn depende de `fork()`, que não existe no Windows) — mesma ideia, resultado equivalente. A extração automática de cookies do Chrome/Edge também funciona diferente por baixo dos panos (Windows usa DPAPI para descriptografar; Linux usa uma chave fixa ou o keyring via `secretstorage`), mas isso já é tratado automaticamente pelo `yt-dlp` como fallback — não precisa fazer nada extra.

> **Alternativa**: se preferir rodar exatamente os mesmos comandos do Linux num Windows, instale o **WSL2** (`wsl --install` no PowerShell como administrador) com Ubuntu, e siga a seção 🐧 Linux acima de dentro do WSL.

**Nota sobre `--no-control-socket`**: `start.sh`/`restart.sh` passam essa flag ao Gunicorn 26+ para desativar o *control socket* (feature administrativa usada só pelo `gunicornc`, que este projeto não usa). Sem ela, o Gunicorn tenta criar `$XDG_RUNTIME_DIR/gunicorn.ctl` — se essa variável tiver vazado de uma sessão root anterior (comum ao trocar de usuário com `su usuario -c '...'` sem o `-`, ou `sudo -u usuario` sem resetar o ambiente), ele tenta escrever em `/run/user/0/` e falha com `PermissionError`. O servidor HTTP em si sobe normalmente mesmo com esse erro (é só o socket de controle que falha), mas `--no-control-socket` elimina a classe inteira do problema.

---

## Login do App

Todo o app fica atrás de uma tela de login própria (independente dos cookies do X abaixo), com usuário e senha configurados via variável de ambiente — **não** ficam no código-fonte (o repositório é público):

```bash
# 1. Copie o template
cp .env.local.example .env.local

# 2. Edite .env.local e defina:
SCRAPPERX_APP_USER=admin
SCRAPPERX_APP_PASS=sua-senha-aqui
```

`.env.local` está no `.gitignore` — fica só na sua máquina/servidor, `start.sh`/`restart.sh` (e os `.bat` no Windows) carregam essas variáveis automaticamente antes de subir o servidor. Sem `.env.local` (ou sem `SCRAPPERX_APP_PASS` definida), o login fica bloqueado para todo mundo — o backend avisa isso no log ao iniciar.

- Backend (`app.py`): `before_request` bloqueia qualquer rota `/api/*` (exceto `/api/auth/app-login`, `/api/auth/app-status` e `/api/health`) enquanto `session["app_logged_in"]` não estiver setado.
- **Sessão persistente**: `app.secret_key` é gerado uma vez e salvo em `.flask_secret_key` (permissão `600`) — carregado desse arquivo em todo start subsequente, então reiniciar o servidor **não** derruba quem já estava logado. No login, `session.permanent = True` + `PERMANENT_SESSION_LIFETIME = 30 dias` fazem o cookie sobreviver a fechar o navegador (sem isso seria um cookie de sessão, apagado ao fechar). Se `.flask_secret_key` for recriado por outro usuário do sistema (dono diferente do processo do servidor), o load falha com `PermissionError` no boot — apague o arquivo para o processo atual recriá-lo com o dono certo.
- **Login do X também sobrevive a restart**: no boot, se `x_cookies.txt` já existir, o backend roda `validate_cookies()` automaticamente e repõe `session_state["logged_in"]` — sem isso, mesmo com os cookies do X intactos em disco, o restart forçava a tela de auth do X de novo a cada reinício.
- Endpoints: `POST /api/auth/app-login`, `POST /api/auth/app-logout`, `GET /api/auth/app-status`.
- Frontend (`index.html`): `Root` faz o gate antes de renderizar `App` — mostra `AppLoginScreen` se não autenticado, senão renderiza `App` com um botão flutuante "🔒 Sair" no canto inferior esquerdo.
- **Rate limit**: `/api/auth/app-login` permite `_LOGIN_RATE_LIMIT` (5) tentativas erradas por IP dentro de `_LOGIN_RATE_WINDOW` (300s), depois retorna `429` — inclusive pra senha *certa*, até a janela liberar — com uma mensagem "aguarde Xs" que o frontend já mostra através do estado `err` existente (nenhuma mudança no frontend foi necessária; `fetch` não levanta exceção num 429, então `d.error` do corpo JSON renderiza exatamente como uma mensagem de senha errada). Rastreado só em memória (`_LOGIN_ATTEMPTS`, um dict simples — sem Redis), já que `--workers 1` significa que não há estado entre processos pra sincronizar de qualquer jeito, e perder o contador num restart é inofensivo aqui, não um buraco de segurança. Um login certo limpa o histórico de falhas daquele IP na hora. `_login_rate_limited()` remove tentativas mais antigas que a janela como efeito colateral de cada checagem, então tanto a lista por IP quanto o dict em si (uma vez que a lista de uma chave esvazia) ficam naturalmente limitados — sem job de limpeza separado. Validado com 7 casos: a 5ª tentativa ainda passa e a 6ª é bloqueada (o off-by-one é proposital — a janela enche nas tentativas 1-5, então a checagem na tentativa 6 é a primeira a ver `len >= 5`), um IP bloqueado não consegue passar nem com a senha certa, um IP diferente não é afetado, um login certo limpa o histórico, uma nova sequência de 5 falhas é exigida pra disparar de novo depois de um reset, e tentativas fora da janela de tempo são removidas e param de contar.

---

## Autenticação

O acesso ao X requer cookies de sessão válidos. Três métodos disponíveis:

### 1. Auto-detecção (recomendado para Linux)
Detecta e importa cookies diretamente do banco SQLite do Chrome, Firefox ou Edge.
- Chrome no Linux não criptografa cookies por padrão
- Fallback automático via yt-dlp se a leitura direta falhar

### 2. Via yt-dlp
Usa o extrator nativo do yt-dlp, que lida com criptografia do keyring do sistema.
Suporta: Chrome, Firefox, Edge, Opera, Brave.
> Feche o navegador antes de usar este método.

### 3. Colar cookies manualmente
Cole o JSON exportado pela extensão [Cookie-Editor](https://chrome.google.com/webstore/detail/cookie-editor/hlkenndednhfkekhgcdicdfddnkalmdm) ou texto no formato Netscape.

Após importar, os cookies são validados via `POST` de uma `media/upload.json` INIT (`total_bytes=1`) — o mesmo endpoint que a publicação de tweet usa de verdade.

> **Nota histórica**: até 2026-08, a validação usava `GET /i/api/1.1/account/verify_credentials.json`. Esse endpoint passou a devolver sempre `404 {"message":"Sorry, that page does not exist","code":34}` — inclusive para cookies genuinamente válidos (confirmado: as mesmas cookies funcionavam normalmente em `media/upload.json` INIT). Ou seja, não é mais um sinal confiável de sessão expirada, é o endpoint em si que a X descontinuou para esse tipo de autenticação. Isso causava logout falso: `session_state["logged_in"]` ficava preso em `False` (ou, pior, preso em `True` de antes — `/api/auth/validate` só *ligava* a flag em sucesso, nunca *desligava* em falha) mesmo com cookies funcionais, e o usuário via erros crus da API do X (`"Failed to authenticate. API Error: 401 OAuth access token has expired."`) em vez da tela de reautenticação. Trocar o endpoint de prova resolveu ambos.

---

## Funcionalidades de Busca

### X (Twitter) — via Selenium
| Modo | Descrição |
|---|---|
| Para Você | Feed principal (`/home`) — inicia automaticamente ao clicar na aba |
| Seguindo | Feed "Seguindo" (clica na aba via Selenium) — inicia automaticamente |
| Palavra-chave | Busca com `filter:videos` |
| Hashtag | Busca por `#tag filter:videos` |
| Usuário | Aba `/media` do perfil |

As buscas por palavra-chave e hashtag usam a aba Em alta (`f=top`) com `filter:videos`. A aba Vídeos (`f=video`) renderiza uma grade sem os elementos `<article>` que o Selenium usa para ler os posts.

O Selenium mantém **uma sessão Chrome persistente** entre paginações — o driver não é reiniciado a cada "Carregar mais", evitando re-scroll e duplicatas. A sessão expira após 600 s de inatividade ou 60 scrolls.

**Auto-scroll infinito:** ao chegar a 700 px do final da página, novos resultados são carregados automaticamente (sem clicar em botão), simulando a navegação nativa do X.

**Nome de usuário/hashtags clicáveis em cada card**: `_parse_tweet_object` agora também extrai `hashtags` de `entities.hashtags` do próprio tweet (uma lista estruturada que o X já anexa ao tweet, não um regex em cima do texto — evita falso positivo de um `#` dentro de uma URL/menção), junto com os campos já existentes `uploader_id`/`duration`/etc. O `VideoCard` usa `hashtags !== undefined` (presente, mesmo que vazio) como sinal de "isso é um resultado do X" — a plataforma não é passada até esse componente de outra forma, e essa checagem funciona igual tanto pra uma busca de plataforma única no X quanto pra um resultado agregado do "buscar em tudo". Quando é um card do X, `@uploader_id` vira um link pra `x.com/<usuario>/media` e cada `#hashtag` vira um link pra `x.com/hashtag/<tag>?...&f=video`, cada um abrindo numa aba nova (`target="_blank"`, com `e.stopPropagation()` pra clicar num deles não disparar também o preview de play do card). Cards de outras plataformas não são afetados — sem campo `hashtags`, o nome de usuário continua texto simples, não-clicável, exatamente como antes.

**Extração de thumbnail reforçada contra o DOM do X, em duas rodadas**. Um print enviado pelo usuário mostrou vários cards do "Para Você" em branco (nenhuma imagem de thumbnail, nem ícone de imagem quebrada) — a primeira rodada achou que o nível mais confiável do `_extract_video_thumbnail` (ler `<video poster>`) só olhava dentro de `[data-testid="videoPlayer"]`/`[data-testid="videoComponent"]`, faltando `[data-testid="animatedMediaPlayer"]` (o container que o X usa pra GIFs, que também são `<video poster>` de verdade por baixo) — corrigido, mas não resolveu o problema por completo. A segunda rodada tornou a extração bem mais defensiva em vez de ficar enumerando nomes de container mais específicos um por um:
- O **nível 0** agora é um seletor `video` simples, varrendo o artigo inteiro atrás de *qualquer* `<video poster>`, independente de qual `data-testid` específico o X esteja usando no momento pra embrulhar ele — exatamente o tipo de suposição sobre nome de container que já quebrou uma vez (o próprio frontend do X muda o DOM com alguma frequência, e esse tipo de bug é fácil de reintroduzir só corrigindo o nome do container que um relato específico revelou).
- Todo nível baseado em `img` agora resolve através de `_img_url()`, que checa `data-src`/`data-image-url`/o primeiro candidato do `srcset` antes de cair pro `src` — a imagem de preview de um tweet pode estar genuinamente em lazy-load, com `src` apontando pra um placeholder em branco (uma URI `data:`, confirmado via um fixture local) até acontecer uma troca de atributo, então ler `src` direto nesses casos perde a URL de verdade por completo.

Verificado mecanicamente contra fixtures HTML locais (não tinha uma sessão real do X disponível no ambiente desse trabalho, então não deu pra confirmar direto contra o site): o nível 0 acha corretamente um `<video poster>` dentro de um nome de container que ele não tem conhecimento específico nenhum, e `_img_url()` prefere corretamente `data-src` em vez de um `src` de placeholder em branco.

**Terceira rodada — a causa raiz real não tinha nada a ver com extração.** O usuário confirmou que os cards em branco continuavam exatamente iguais depois das rodadas 1 e 2 em produção. Um overlay de debug temporário na tela (`DEBUG thumb=... err=...`, já removido) confirmou que `video.thumbnail` nunca estava vazio de verdade — todo card em branco tinha uma URL `pbs.twimg.com` válida, mas o `<img>` disparava `onError` mesmo assim. Uma requisição direta do servidor pra uma dessas URLs que falhavam, sem autenticação nem header `Referer`, retornou `200` com `Access-Control-Allow-Origin: *` — ou seja, diferente do caso do `pix-cdn77` no RedTube, o próprio CDN não está bloqueando por hotlink aqui. Isso aponta pra algo na *própria conexão do cliente* bloqueando `twimg.com` (filtro de conteúdo de operadora/DNS/ad-blocker — comum pra domínios conhecidos por hospedar mídia adulta) em vez de algo errado no scraping. Correção: o mesmo padrão de proxy já usado no RedTube. `_tw_thumb_url()` roteia toda thumbnail do X (tanto o caminho Selenium do `_ss_parse` quanto o caminho via API do `_parse_tweet_object`) através de `GET /api/thumb-proxy?url=...`, cuja allowlist de SSRF agora aceita `twimg.com`/`*.twimg.com` além do `*.rdtcdn.com` já existente — o navegador do cliente nunca fala direto com `twimg.com`, contornando qualquer camada que estivesse de fato bloqueando.

**Badge de duração faltando nos vídeos do X — o mesmo erro de restringir demais da rodada 1 do bug de thumbnail.** `_extract_video_duration` só varria elementos `<span>` dentro dos três containers `videoPlayer`/`videoComponent`/`animatedMediaPlayer` atrás do badge pequeno "M:SS" que o X sobrepõe na miniatura — exatamente a mesma suposição de nome-de-container específico que quebrou a extração de thumbnail antes de ser ampliada pra "qualquer `<video poster>` no artigo". Ampliado do mesmo jeito aqui: varre todo `<span>` do artigo do tweet inteiro em vez de só dentro desses containers. Seguro fazer isso de forma ampla porque `_DURATION_TEXT_RE` é ancorado contra o texto *inteiro* do span (`^(\d{1,2}):(\d{2})(?::(\d{2}))?$`), então não dá falso positivo com contagem de visualizações/curtidas/retweets ou datas — nenhum desses renderiza como uma string "M:SS" pura. Verificado contra um fixture local com exatamente esses iscas presentes mais um span de duração colocado fora dos três testids.

**O X parou de enviar atributos `data-testid` — todos os fluxos do X voltavam "nenhum vídeo encontrado".** Para Você, Seguindo, palavra-chave, hashtag e usuário passaram a falhar todos ao mesmo tempo com "Nenhum resultado encontrado para esta busca.", mesmo com a conta logada e a timeline renderizando normalmente no navegador headless. Um readout de debug temporário na tela (já removido) mostrou que a sessão estava válida (`auth_token`/`ct0` presentes, título "(1) Home / X", captura da timeline real), mas a página tinha **zero atributos `data-testid`**: 10 elementos `<article>` simples (`class="flex flex-col gap-1" role="none"`) e 8 tags `<video>`. O scraper esperava 30 s por `article[data-testid="tweet"]` — que agora nunca casa — e desistia. O mesmo seletor também era usado pra enumerar tweets no `_ss_parse`. Correção: uma única constante `_TWEET_SEL = "article"` substitui todo `article[data-testid="tweet"]` (continua casando com o markup antigo também), e o texto do tweet cai de `[data-testid="tweetText"]` para o primeiro `div[lang]`. Todo o resto de que o parser precisa nunca dependeu de testid: o link do tweet (`a[href*="/status/"]` envolvendo um `<time>`), a checagem de vídeo (`<video>` simples) e a thumbnail (`video[poster]`, nível 0). É a terceira vez que um `data-testid` fixo quebra o scraping do X, então novos seletores do X devem preferir ganchos estruturais/semânticos (`article`, `time`, `video`, `[lang]`, padrões de `href`) em vez de testids. Confirmado ao vivo pelo usuário depois do deploy; não deu pra reproduzir localmente porque não há sessão do X no ambiente de desenvolvimento.

### XHamster e XVideos — via HTTP
Scraping direto da página HTML, sem navegador headless. Duas abas — Home e Busca — mais categoria de orientação (❤️ Heterossexual / 🏳️‍🌈 Gay / 🏳️‍⚧️ Trans), no mesmo esquema simples de prefixo de URL nos dois sites:

| Categoria | Prefixo (XHamster e XVideos) |
|---|---|
| ❤️ Heterossexual | *(nenhum)* |
| 🏳️‍🌈 Gay | `/gay` |
| 🏳️‍⚧️ Trans | `/shemale` |

- **XHamster**: tanto a Home (`{prefixo}?page=N`) quanto a Busca (`{prefixo}/search/{query}?page=N`) usam o mesmo blob JSON embutido (`window.initials`) — a Busca guarda os itens em `searchResult.videoThumbProps`, a Home em `layoutPage.videoListProps.videoThumbProps`. `_scrape_xhamster` tenta os dois caminhos.
- **XVideos**: a Busca (`{prefixo}/?k=...&p=N`) pagina normalmente, mas a **Home não pagina** — `{prefixo}/` devolve sempre o mesmo destaque independente de `page`/`p` (confirmado testando direto via HTTP, fora do app). Por isso a Home do XVideos sempre tem `has_more=false` — sem "carregar mais" — e a UI mostra um aviso disso.
- Ordenação (só na Busca): relevância, mais novos, visualizações, melhor avaliado, mais longos
- Filtro de duração (lado cliente): curto (<10 min), médio (10–30 min), longo (>30 min)

### XHamster — Inscrições e páginas de criador

Uma terceira aba, **👤 Inscrições**, fica ao lado de Home/Busca na plataforma XHamster. Ela faz duas coisas: **abrir qualquer criador ou canal** colando a URL ou o nome (`https://br.xhamster.com/creators/alice-lima`, `channels/brazzers`, ou só `alice-lima`), e **listar os criadores/canais em que a conta do XHamster logada está inscrita**, a um clique da lista de vídeos daquele criador. A lista de um criador usa a grade de resultados normal, seleção, botões de download, "carregar mais" e histórico de buscas ("xHamster · Criador: alice-lima"); uma barra "← Inscrições" volta pra lista.

**Como a página de um criador é raspada**: ela pega carona no encanamento de busca existente em vez de um caminho de código paralelo — `/api/search` com `platform=xhamster`, `type="creator"` reescreve a query pra `creator:<slug>`, que o `_scrape_xhamster` repassa pro `_scrape_xhamster_creator()`; como o sentinela mora na string da query, `/api/search/more`, dedup, a proteção de empty-streak e o histórico funcionam sem mudança. Esquema de URL (igual pra criadores e canais): `/<creators|channels>/<slug>[/newest][/<página>]`. A lista de vídeos não fica na mesma chave em todo lugar — criadores guardam a lista paginada em `window.initials.trendingVideoSectionComponent.videoListProps.videoThumbProps`, canais em `layoutPage.videoListProps` (como o feed da home); as outras listas da página (moments, um teaser de 4 "mais recentes", populares) são extras e ignoradas. **Mais recentes primeiro é o padrão de propósito**: a ordenação padrão "rated" do site expõe só ~11 páginas de um criador que tem ~19 páginas por mais recentes (confirmado ao vivo na alice-lima), e a página 1 da ordenação padrão tem 42 itens em vez de 46 porque o teaser dos recentes vem separado. Depois da última página o site responde `404` com um corpo de "vídeos populares" — tratado como fim dos resultados (e não como resultados, o que entraria em loop), enquanto um 404 na página 1 significa que o criador não existe.

**As inscrições precisam dos cookies da conta**: a lista fica em `/my/subscriptions`, que é por conta. A aba mostra uma caixa pra colar (JSON do Cookie-Editor, `cookies.txt` Netscape, ou um header `Cookie:` cru; só os cookies de `xhamster.com` são mantidos); `POST /api/xhamster/cookies` verifica eles contra a flag `isUserAuthorized` da própria página *antes* de salvar, depois guarda em `.xh_cookies.json` ao lado do `app.py` (modo `660`, ignorado pelo git; não em `/tmp` — diferente dos cookies do X, ele deve sobreviver a um reboot) e só os envia pra `xhamster.com`. "Remover sessão" apaga o arquivo. Cookies errados/expirados mostram "Sessão do XHamster inválida ou expirada".

**Ressalva honesta — o parser das inscrições não foi verificado contra uma página logada de verdade.** Foi escrito sem uma conta do XHamster pra inspecionar: deslogada, `/my/subscriptions` só expõe um esqueleto `subscriptionsPageComponent` mais uma seção de "canais sugeridos" cujas entradas têm o formato `{channelName, channelURL, siteLogoURL, subscriptionModel: {subscribed: false}}`. O `_xh_extract_entities()` então percorre o payload todo atrás de qualquer dict com uma URL `/creators/<slug>` ou `/channels/<slug>` mais um nome e fica com os marcados `subscribed: true`, caindo pra tudo dentro de `subscriptionsPageComponent` (entradas ali são inscritas por definição), e também segue os links das sub-abas da própria página. Se ainda assim não achar nada numa página autorizada, a UI mostra as chaves de topo da página embaixo do erro, pra dar pra ler o formato real num print e corrigir o parser (a abordagem de "debug visível" do AGENTS.md). As páginas de criador em si (tudo menos a lista de inscrições) foram verificadas ao vivo.

Validado com o test client do Flask contra o site de verdade (página 1/2 de um criador → 46 vídeos cada, zero sobreposição; página 99 → vazio sem erro; criador inexistente → "não encontrado"; páginas de canal parseiam; `/api/search` + `/api/search/more` paginam um criador; parsing de cookies nos três formatos; cookies falsos rejeitados e *não* salvos; extrator testado em dados sintéticos no formato de página logada) e Playwright contra uma cópia isolada (a aba e a caixa de colar renderizam, os controles de query/categoria/ordenação somem nesse modo, uma lista de inscrições simulada renderiza os cartões, clicar num carrega os 46 vídeos com a barra "← Inscrições", voltar limpa a grade, "Abrir" por URL funciona, sem erros de JS). Não testável aqui: a lista de inscrições real, já que não havia conta do XHamster disponível.

### XHamster — Página do vídeo

Clicar no **título** de um resultado do XHamster (Home, Busca, listas de criador e a parte do XHamster do "🌐 Tudo" — o título vira link; nada muda nas outras plataformas) abre a página própria daquele vídeo em tela cheia: o vídeo **centralizado e pausado**, título/duração/views, um botão manual **Baixar** (o seletor de qualidade `FormatModal` de sempre) e embaixo **Vídeos indicados** — os vídeos relacionados do site em **duas colunas**, cada um com a caixa de seleção, o botão de download manual e um título clicável que entra um nível mais fundo. Os cards dos indicados **não têm player no card nem botão de play** (`noPlay` do `VideoCard`) de propósito — só se assiste na página do vídeo. Selecionar vários indicados mostra a barra de download em lote de sempre dentro da página.

**A navegação é uma pilha**: cada página aberta entra no `xhStack` *e* no histórico do navegador (`history.pushState`), então o botão **← Voltar**, o botão voltar do navegador e o gesto de voltar do Android fazem a mesma coisa — desempilham um nível, até a grade de resultados, que continua montada por baixo com a posição de rolagem. Voltar pra uma página já vista é instantâneo (cache por página de detalhes/indicados/URL do player, descartado quando a tela fecha). Sem a entrada no histórico, o gesto de voltar do Android sairia do app instalado em vez de voltar uma página.

**Backend**: `POST /api/xhamster/video` só aceita URLs `xhamster.com`/`*.xhamster.com` cujo caminho começa com `/videos/` (mais a checagem de SSRF de endereço público de sempre — um domínio parecido como `evilxhamster.com` é rejeitado), lê o `window.initials` da página — `videoModel` pro vídeo em si, `relatedVideosComponent.videoTabInitialData.videoListProps.videoThumbProps` pra lista de indicados — e marca os já baixados. A URL do player não faz parte dessa resposta: a página pergunta pro `/api/preview` existente (yt-dlp) em paralelo, então a tela aparece na hora com o pôster e um spinner enquanto o player resolve; se o player não resolver, o download manual continua oferecido. O `<video>` tem `controls preload="metadata"` e **nenhum autoplay**.

**Mais vídeos indicados — a API de paginação do próprio site, reproduzida.** A página embute só 11 itens relacionados e carrega o resto enquanto você rola, por `GET /api/front/video/related?videoId=<id>&page=<n>&params=<json>` (achada rolando uma página de vídeo de verdade no Chrome headless e capturando a requisição). Observado ao vivo: ela **não exige cookies, Referer nem cabeçalho CSRF** — só `videoId`, `page` e um JSON `params` montado a partir do `relatedVideosComponent.pagingRequestData` da própria página (+ `tabType:"video"`, `isDesktop:true`); a página 1 é só o lote embutido reordenado (9 de 11 repetem), as páginas 2…`maxPages` (8 no vídeo de teste) devolvem ~26–30 itens *novos* cada (~190–200 distintos no total), e qualquer coisa depois do `maxPages` vem vazia. O `/api/xhamster/video` por isso também devolve um objeto `related_paging` (`video_id`, `params`, `max_pages`, `next_page`) e o `POST /api/xhamster/related` recebe ele de volta mais um `page` — **sem estado no servidor** (nada pra guardar ou evictar por vídeo), validado (`video_id` inteiro, `page` 2–50, `params` um dict com menos de 4 KB) e só falando com `xhamster.com`. A página do vídeo carrega o próximo lote por **rolagem infinita** (um `IntersectionObserver` num sentinela dentro do próprio container de rolagem da página) com um botão "Carregar mais" visível de reserva, um **intervalo mínimo de 1,2s** entre cargas (um observer reanexado logo depois de uma carga encadearia páginas uma atrás da outra — a mesma armadilha do loop do RedTube no roadmap), dedup por id contra o que já está listado, e parada depois de dois lotes seguidos sem nada novo. A lista carregada e o cursor de paginação ficam no cache por página, então "← Voltar" restaura sem buscar de novo; sair da página no meio de uma carga descarta a resposta atrasada. O cabeçalho mostra a contagem corrente, e o fim da lista é marcado com "— fim dos vídeos indicados —".

Validado com o test client do Flask contra o site de verdade (vídeo + 11 indicados lidos; URLs que não são do XHamster, loopback, página de criador e domínio parecido rejeitadas com 400) e Playwright contra uma cópia isolada usando o site real: os títulos são links na grade, a página abre com o player presente e **pausado** (sem `autoplay`), os cards dos indicados renderizam numa grade de 2 colunas sem botão de play, selecionar um mostra a barra de lote, clicar num título de indicado vai pra "Página 2", **Baixar** abre o seletor de qualidade por cima da página, "← Voltar" volta pra página 1, o botão voltar do navegador fecha a tela com a grade de resultados ainda lá, sem erros de JS.

Ao sair de uma aba do XHamster ou da tela de um criador, o app descarta as respostas pendentes de busca e paginação daquela tela. Os botões Voltar e Avançar do navegador restauram a pilha de páginas de vídeo da entrada selecionada no histórico. A tarja fixa de Voltar fica acima das caixas de seleção dos vídeos indicados durante a rolagem. Os cookies importados só substituem a sessão salva após o XHamster confirmar a autorização, inclusive para contas sem inscrições. Se a remoção da sessão falhar, o painel de inscrições continua aberto e mostra o erro.

### XVideos, Pornhub e XNXX — Página do vídeo

Clique no título de um resultado na Home, na Busca ou no “🌐 Tudo” para abrir a mesma página de vídeo usada pelo XHamster. O player abre pausado, e a grade de indicados permite baixar vídeos individualmente ou em lote. Abrir outro título adiciona um nível ao histórico do navegador. Voltar e Avançar restauram a página correspondente, e a tarja fixa de Voltar fica acima das caixas de seleção dos cards.

XVideos e XNXX incluem as recomendações em `video_related`. A do Pornhub inclui a lista em `relatedVideosListing`. O servidor lê a lista da página pública, e o navegador exibe os vídeos em lotes de 24 ao rolar ou usar “Carregar mais”. A Home e a Busca do XVideos podem incluir segmentos extras nos links. A consulta de indicados acompanha os redirecionamentos entre páginas de vídeo do próprio XVideos.

### Tags e perfis de criador

No XHamster, no XVideos e no XNXX, a página do vídeo mostra as tags disponíveis e o criador ou canal que publicou o vídeo. Clicar numa tag inicia uma busca normal na mesma plataforma. Clicar no nome abre os vídeos do próprio perfil na grade de resultados, com a paginação e os controles de download habituais.

O XHamster lê as tags e o autor de `window.initials` e reutiliza as listas de criadores e canais ou os vídeos públicos do usuário. XVideos e XNXX leem as tags e o autor na página do vídeo e carregam a grade do perfil pela lista paginada da plataforma.

### Páginas de vídeo nas plataformas

Clique no título em qualquer aba para abrir a página do vídeo. Quando o site publica tags e um link público de criador, eles abrem uma busca na mesma plataforma e os vídeos do perfil, respectivamente. Os cards semelhantes exibem a duração quando o site a fornece. Um traço indica duração indisponível.

O X usa as hashtags e a conta da publicação. Os vídeos semelhantes vêm dos resultados atuais, agrupados pelo autor ou por palavras em comum no título. As outras abas priorizam a lista de indicados do site e podem recorrer aos resultados atuais quando essa lista está indisponível. Cada site pode restringir o acesso a perfis ou metadados públicos.

O XHamster também converte links de autor no formato `/users/profiles/<nome>` para a lista pública em `/users/<nome>/videos`.

### xFree — Selenium (home e busca)
Scraping do xfree.com (Vue.js/Nuxt SSR) via Chrome headless, para Home e Busca.

- **Por quê Selenium para tudo**: nem a Home nem a Busca do xfree.com paginam de forma confiável via HTTP simples — o conteúdo é carregado via infinite scroll client-side, chamando um endpoint JSON interno (`/api/2/search?...&offset=N`) protegido por Cloudflare que bloqueia requisições HTTP diretas (404). As categorias Gay/Trans (`/gay`, `/trans`) além disso são bloqueadas por um challenge do Cloudflare específico para bots que só um navegador real consegue passar. Por isso tudo — Home e Busca, nas 4 categorias — abre uma sessão Chrome headless (`_XF_SS`, análoga à `_SS` do X) e simula scroll (`_xf_scroll_down`) até acumular `page_size` itens novos, com dedup por ID (`seen_ids`).
- **Categoria (Hétero / Gay / Trans / Tudo)**: a categoria é estado do Vuex do site (não um query param), definido por navegação real para sua rota dedicada — `/`, `/gay`, `/trans`, `/all`. Por isso a sessão sempre começa com `driver.get()` na rota da categoria escolhida; para busca, a query é digitada no campo de busca da própria página (`input[name=q]`) e enviada com Enter, preservando o estado de categoria já carregado (navegar direto para uma URL `/search?q=...` reseta esse estado para "Hétero").
- Os links de vídeo carregam um sufixo por categoria — `/video?id=` (hétero/tudo), `/video-gay?id=`, `/video-trans?id=` — preservado pelo parser (`_parse_xfree_blocks`) para manter a URL de reprodução correta.
- Sem suporte a ordenação server-side (ordenação é client-side no Vue.js)
- **Sem duração exibida** (diferente de todas as outras plataformas): confirmado que o xfree.com não mostra o tempo do vídeo em lugar nenhum das páginas de listagem, nem no HTML renderizado no servidor nem depois do Vue hidratar — os dois foram checados. A duração real de cada vídeo existe, mas só dentro do bloco de estado do Nuxt/Vue embutido na página, referenciada por um UUID interno sem nenhuma ligação rastreável com o ID numérico público mostrado no card — correlacionar os dois exigiria engenharia reversa desse formato de estado minificado sem nenhuma chave estável pra confiar, frágil contra qualquer rebuild do frontend deles. Decidido não fazer (confirmado com o usuário) em vez de arriscar um parser que casa durações erradas silenciosamente.

### Pornhub (pt.pornhub.com) — via HTTP
Scraping direto da página HTML, sem navegador headless (`_scrape_pornhub`). Duas abas — Home e Busca — mais categoria de orientação:

| Categoria | Vertical do site (Home) | Busca por palavra-chave |
|---|---|---|
| ❤️ Heterossexual | `/` | `/video/search?search=...` |
| 🏳️‍🌈 Gay | `/gayporn` | `/gay/video/search?search=...` |
| 🏳️‍🌈 Sáfica | `/lesbian` | `/lesbian/video/search?search=...` |
| 🏳️‍⚧️ Trans | `/transgender` | **sem endpoint dedicado** |

- **Home** não requer query — carrega os vídeos em destaque da vertical da categoria selecionada (mesma URL usada como fallback de busca do Trans).
- Gay e Sáfica são "verticais" próprias do site (mesmo domínio, HTML SSR já filtrado pela orientação) com endpoint de busca dedicado — funcionam via HTTP simples, sem bloqueio.
- Trans não tem endpoint de busca por palavra-chave no site — a categoria browsa o feed de destaque de `/transgender` tanto na Home quanto na Busca, e **ignora o texto digitado** na Busca, avisando o usuário na UI (mensagem informativa quando "Trans" é selecionado).
- Paginação via `?page=N`, igual para todas as categorias e para Home/Busca.
- **Dedup entre páginas**: a paginação por categoria do Pornhub repete alguns itens promovidos entre páginas consecutivas (confirmado direto via HTTP, fora do app). Por isso `_SITE_SS` (usado também por XHamster/XVideos) ganhou um `seen_ids` que filtra IDs já vistos antes de devolver cada página.
- **Thumbnail**: os cards da Home/trending usam um atributo diferente (`data-mediumthumb`) dos cards de busca (`data-image`) — `_scrape_pornhub` tenta os dois antes de cair para o `src` puro da `<img>`, senão vários previews ficavam em branco na Home.
- **Duração aparecendo como 0 em alguns cards**: os cards premium/sugeridos misturados nos resultados de busca usam `<var class="bgShadeEffect duration tooltipTrig">` em vez do `<var class="duration">` dos cards de busca normais — a regex exigia a classe exata, então esses cards específicos recebiam `duration=0` em silêncio (escondendo o badge de duração inteiro, já que ele só aparece quando `duration > 0`). Corrigido casando `\bduration\b` em qualquer lugar dentro do valor da classe, em vez de exigir correspondência exata, então os dois templates resolvem corretamente.

### XNXX (www.xnxx.com) — via HTTP
Scraping direto da página HTML, sem navegador headless (`_scrape_xnxx`). Duas abas — Home e Busca — mais categoria, tudo passando pelo mesmo caminho `/search/...` (diferente do Pornhub, que usa subdomínios/caminhos por orientação):

| Categoria | Browse (Home) | Busca por palavra-chave |
|---|---|---|
| ❤️ Heterossexual | `/search/straight` | `/search/<query>` |
| 🏳️‍🌈 Gay | `/search/gay` | `/search/gay/<query>` |
| 🏳️‍🌈 Sáfica | `/search/lesbian` | **sem endpoint dedicado** |
| 🏳️‍⚧️ Trans | `/search/shemale` | `/search/shemale/<query>` |

- **Categoria como segmento de caminho, não subdomínio**: Gay e Trans são segmentos de "filtro de orientação" que o endpoint de busca reconhece — prefixar `gay` ou `shemale` antes da query restringe os resultados a essa orientação. "Sáfica" mapeia pra tag `lesbian`, que o site só reconhece como segmento único — combiná-la com um segundo segmento de query é silenciosamente descartado (o site cai pra uma busca simples, sem filtro, só com a query), confirmado testando direto contra o site fora do app.
- **Sáfica ignora a query digitada** pelo mesmo motivo do Trans no Pornhub: não existe endpoint de busca por palavra-chave combinável, então a Busca navega pelo feed da tag `lesbian` e avisa o usuário na UI em vez de perder a categoria silenciosamente.
- Paginação é 1-based via um segmento extra no final (`/search/<query>/2`, `/search/gay/2`, etc.), igual para todas as categorias e para Home/Busca.
- **Seletor de card importa**: a página mistura cards de vídeo de verdade (`class="thumb-block  with-uploader"`) com blocos decorativos/de sugestão sem dado de vídeo (`class="thumb-block thumb-cat"`) — `_scrape_xnxx` casa especificamente com a classe mais específica `with-uploader` pra pular esses; casar com a classe genérica `thumb-block` extrairia zero resultados reais na Home/páginas de categoria, onde os placeholders podem superar (ou em algumas páginas, substituir completamente) os cards de verdade.
- **Visualizações usam formatação numérica pt-BR** (vírgula como separador decimal, ex. `12,7M`) diferente da formatação em inglês do Pornhub (`1.1M`) — `_parse_xnxx_views` trata isso separado de `_parse_pornhub_views`.
- **Ordenação e duração são mais segmentos combináveis** — confirmado direto contra o site: `/search/gay/hits/10min+/<query>` encadeia orientação + ordenação + duração + query numa única chamada, nessa ordem, tanto na Home quanto na Busca. `sort` mapeia pra `hits` (mais vistos) / `month` / `year` / `random`; `duration` mapeia pra `0-10min` / `10-20min` / `20min+`. Sáfica é a exceção — por ser uma tag isolada (ver acima), ela descarta *qualquer* segundo segmento, ordenação e duração inclusos, não só a query, então os dois seletores ficam desativados na UI quando ela é escolhida.
- **Sem filtragem duplicada**: como o XNXX já filtra duração no próprio servidor com faixas próprias (`medium` aqui é 10-20min, contra as 10-30min do filtro compartilhado do lado do cliente usado por xHamster/XVideos pro mesmo rótulo), o `search_site_page` pula completamente o filtro genérico de duração pós-busca pra `xnxx`/`tnaflix` — rodar os dois junto descartaria silenciosamente resultados que o site já tinha devolvido certinho (ex: um vídeo de 29 minutos corretamente colocado na faixa "Longo" do XNXX seria cortado pelo limiar de `>30min` do filtro genérico pra "long").
- **Corrigido: seletores "Ordenar por"/"Duração" duplicados na tela pro XNXX e TNAFlix**. Um bloco separado e genérico (`siteSort`/`siteDuration`, pensado pra "só xHamster e XVideos" segundo o próprio comentário) estava condicionado a `platform!=="x"&&platform!=="xfree"` — amplo o bastante pra também renderizar pro Pornhub, XNXX e TNAFlix, nenhum dos quais esse comentário pretendia incluir. No caso específico do XNXX/TNAFlix, isso fazia os seletores dedicados de ordenação/duração deles (acima) renderizarem *junto* com esse segundo par redundante — dois seletores "Ordenar por"/"Duração" visualmente idênticos empilhados na tela. Apertei a condição pra `platform==="xhamster"||platform==="xvideos"`, batendo com a intenção real do comentário.

### TNAFlix (www.tnaflix.com) — via HTTP
Scraping direto da página HTML, sem navegador headless (`_scrape_tnaflix`). Duas abas — Home e Busca — mais categoria:

| Categoria | Browse (Home) | Busca por palavra-chave |
|---|---|---|
| ❤️ Heterossexual | página inicial (`/`) | `/search?what=<query>` |
| 🏳️‍🌈 Gay | `/gay-porn` | **sem endpoint dedicado** |
| 🏳️‍🌈 Sáfica | `/lesbian-porn` | **sem endpoint dedicado** |
| 🏳️‍⚧️ Trans | `/shemale-porn` | **sem endpoint dedicado** |

- **Nenhuma combinação de categoria+palavra-chave existe**, diferente do XNXX (onde 2 das 3 categorias não-padrão combinam com query) ou do Pornhub (onde só o Trans não tem isso) — confirmado direto contra o site: `/<tag>/search?what=...` dá 404, e a caixa de busca renderizada em toda página de categoria continua postando pro mesmo `/search` genérico do site. Aqui, **qualquer** categoria não-heterossexual sempre navega pela página da tag e ignora o que foi digitado, não só um caso isolado.
- **Páginas de Home/categoria não paginam de jeito nenhum** — confirmado direto contra o site: a página inicial e cada página `/<tag>-porn` devolvem os mesmos 60 cards, byte a byte, tanto em `?page=2` quanto em `?page=1`. Só a busca por palavra-chave na categoria heterossexual (`/search?what=...`) realmente pagina com resultados novos por página. A rota `search_task_start` força `has_more=False` sempre que `not q or category != "straight"`, espelhando a mesma correção já existente pra página de categoria do XVideos, que também não pagina.
- **Seletor de card**: cada resultado é um `<div data-vid="...">` — o split é feito direto nesse atributo em vez de uma classe genérica de conteúdo, já que o id já está ali mesmo no marcador usado pro corte.
- **Visualizações usam formatação decimal em inglês** (ex. `33.2K`) — igual ao Pornhub, então `_scrape_tnaflix` reaproveita `_parse_pornhub_views` em vez de um terceiro parser quase idêntico.
- **Ordenação e duração existem, mas só valem pra Home/categoria** — confirmado direto contra o site: a página de busca renderiza os mesmos dropdowns "Duration"/"Uploaded" de uma página de categoria, mas `?d=`/`?u=` não têm nenhum efeito ali (IDs de resultado idênticos com ou sem eles na mesma query `what=`); só uma chamada de Home/categoria realmente respeita `?d=` (a ordenação lá é um segmento de caminho — `featured`/`new`/`toprated` na página inicial contra `featured`/`most-recent`/`top-rated` numa página `/<tag>-porn`, dois conjuntos de slug diferentes pras mesmas três opções). Por isso o frontend só mostra os seletores de ordenação/duração com a aba Home ativa, e `search()` nem envia esses campos numa busca por palavra-chave.

### RedTube (www.redtube.com) — via HTTP
Scraping direto da página HTML, sem navegador headless (`_scrape_redtube`). Duas abas — Home e Busca — mais categoria:

| Categoria | Browse (Home) | Busca por palavra-chave |
|---|---|---|
| ❤️ Heterossexual | página inicial (`/`) | `/?search=<query>` |
| 🏳️‍🌈 Gay | `/gay` | `/gay?search=<query>` |
| 🏳️‍🌈 Sáfica | `/redtube/lesbian` | **sem endpoint dedicado** |
| 🏳️‍⚧️ Trans | `/redtube/transgender` | **sem endpoint dedicado** |

- **Heterossexual e Gay combinam de verdade com uma query** — confirmado direto contra o site: 0-1 IDs de vídeo compartilhados entre dois termos de busca diferentes na mesma categoria, pras duas. Sáfica e Trans são páginas só de tag — uma query digitada é silenciosamente descartada (resultados 100% idênticos independente do termo), mesma limitação do Trans do Pornhub/Sáfica do XNXX.
- **Ordenação (`relevance`/`new`/`top`/`mostviewed`/`longest`) e o filtro de faixa `min_duration`/`max_duration` (em minutos) só combinam de forma confiável com Heterossexual** — confirmado direto contra o site que a maioria dos valores de ordenação cai silenciosamente de volta pro `/gay` puro quando combinados com Gay (só `/top/gay` sobrevive como URL distinta) e que `min_duration`/`max_duration` mal filtra os resultados do Gay (55 dos 65 ids continuam compartilhados com a página sem filtro). Em vez de oferecer seletores que silenciosamente não fazem nada ou quase nada pro Gay/Sáfica/Trans, os dois só aparecem na UI enquanto a categoria é Heterossexual.
- **Seletor de card**: o prefixo do `id` do próprio `<li>` muda conforme o template da página (`tags_videos_<id>` nos resultados de busca, `browse_<id>` nas listagens de Home/categoria, confirmado contra os dois ao vivo) — o split em só um dos dois perde o outro template inteiro. `class="js-pop thumbnail-card` é idêntico nos dois e aparece exatamente uma vez por card de verdade, então `_scrape_redtube` corta nisso em vez disso; o próprio `data-video-id` não é um marcador de corte seguro já que aparece duas vezes por card (uma no `<li>`, outra no `<a>` aninhado).
- **Visualizações usam formatação decimal em inglês** (ex. `123K`) — igual ao Pornhub/TNAFlix, então `_scrape_redtube` reaproveita `_parse_pornhub_views`.
- **Algumas miniaturas precisam de um proxy do lado do servidor**: certos vídeos só têm uma miniatura dinâmica, gerada a partir de um frame do vídeo, servida por `pix-cdn77.rdtcdn.com`, em vez do jpg estático mais antigo de `ei-ph.rdtcdn.com`. Confirmado direto contra o site: a mesma URL `pix-cdn77` devolve `200` com um header `Referer: https://www.redtube.com/` e `403` sem ele — o próprio pedido `<img>` do navegador, carregando a miniatura direto da nossa página, nunca manda esse header, então esses vídeos específicos apareciam com a imagem de preview quebrada. `GET /api/thumb-proxy?url=<thumb_url>` busca a imagem do lado do servidor com o header certo e devolve ela; `_rt_thumb_url()` só passa URLs `pix-cdn77` por esse proxy (também desfazendo o escape HTML `&amp;` que o `data-o_thumb` carrega em volta do parâmetro `validto`, que quebra a query string se passado cru) — miniaturas `ei-ph.rdtcdn.com` já carregam normalmente sem header nenhum e continuam como URL simples, pulando o salto extra. O proxy em si permite por *sufixo* de hostname (`.rdtcdn.com`), não substring, pra evitar virar um relay SSRF aberto pra qualquer URL.

### YouPorn, Tube8 e Thumbzilla — via HTTP
Os três são a mesma propriedade da rede Aylo, compartilhando um template de card idêntico (`<article class="video-box" data-video-id="...">`) — raspados por um único parser compartilhado, `_scrape_youporn_family()`, com uma config pequena por site (domínio, nome do parâmetro de busca, caminho de busca). Duas abas — Home e Busca — mais categoria:

- **Tube8 e Thumbzilla estão escondidos das abas de plataforma e do "buscar em tudo"** (no momento em que isso foi escrito) — a busca/navegação deles funciona exatamente igual à do YouPorn, mas o yt-dlp não consegue baixar vídeo nenhum deles agora: o extrator dedicado do Tube8 não reconhece as URLs sem slug que o site usa atualmente, e mesmo contornando essa incompatibilidade de padrão de URL (um segmento de slug sintético, tipo `/porn-video/video/<id>/`, ainda resolve pra página real e casa com a regex do `Tube8IE`) o próprio extrator reporta "No video formats found" — quebrado contra o site atual, não só um problema de casamento de URL. O Thumbzilla não tem extrator nenhum no yt-dlp (`Unsupported URL`). Nenhum dos dois é um bug no scraping deste app — confirmado reproduzindo as duas falhas direto contra o yt-dlp, independente do nosso código. O backend de scraping/dispatch dos dois está intacto e continua totalmente funcional (`_scrape_tube8`/`_scrape_thumbzilla`, `_SITE_SS`, `search_site_page`) — só os dois pontos de entrada na interface foram removidos, então reativar depois (quando o yt-dlp atualizar os extratores) é só devolver as duas entradas de aba no `index.html`.
- **O seletor de qualidade do YouPorn costumava oferecer formatos que davam 404/410 em silêncio — e "Melhor qualidade (auto)" também podia cair nisso**: o extrator dedicado dele reporta formatos MP4 diretos (ex: `1080p-4000k`, `protocol: https`, `vcodec`/`acodec` ambos vazios) junto com os HLS — as URLs diretas confirmadas com `410 Gone` não importa a qualidade (bug do extrator do yt-dlp). A primeira correção só filtrou a saída do `get_video_formats()` (o modal do seletor); depois um usuário relatou um download em lote de 14 vídeos do YouPorn falhando 100% — o download em lote e o padrão do `/api/download/start` passam por `format_id="best"`, e a própria classificação "best" do yt-dlp não evita os formatos quebrados de forma confiável (ela preferiu HLS pro único vídeo usado pra construir a primeira correção, o que não era representativo). A lógica de detecção (`_is_broken_youporn_direct`) agora é um único helper compartilhado aplicado nos três lugares que escolhem ou listam um formato pra um vídeo: o seletor de qualidade, o preview "assistir" no navegador (`preview_video()` tinha exatamente o mesmo ponto cego — ordena por altura/bitrate sem checagem de disponibilidade), e o próprio download, onde `_pick_safe_youporn_format()` resolve um `"best"` literal pra um `format_id` específico que funciona via uma extração leve *antes* do download de verdade, em vez de confiar que o seletor do yt-dlp vai cair em algo seguro.

| Categoria | Navegar (Home) | Busca por palavra-chave |
|---|---|---|
| ❤️ Heterossexual | homepage (`/`) | YouPorn/Thumbzilla: `/search/?query=<q>`, Tube8: `/searches.html?q=<q>` |
| 🏳️‍🌈 Gay | `/gay/` | mesmo caminho prefixado com `/gay` |

- **Sáfica/Trans não são oferecidas**: diferente do RedTube/XNXX/TNAFlix, essas duas categorias não foram verificadas contra os sites ao vivo nessa família (restrição de tempo quando a integração foi feita) — em vez de prometer suporte que pode não funcionar em silêncio, só Heterossexual/Gay aparecem na interface.
- **Três diferenças pequenas entre os três sites, apesar do markup de card idêntico**: o atributo `name` da caixa de busca é `query` no YouPorn/Thumbzilla mas `q` no Tube8 (confirmado lendo o formulário de busca de cada site); o caminho de busca é `/search/` no YouPorn/Thumbzilla mas `/searches.html` no Tube8; e o segmento de URL da página do vídeo é `/watch/<id>/` no YouPorn/Thumbzilla mas `/porn-video/<id>/` no Tube8. `_YPF_SITES` guarda os dois primeiros por site; a diferença de segmento de URL é tratada por uma única regex que casa com os dois formatos.
- **O backend de busca às vezes serve um nó obsoleto de "Down for Maintenance"** em vez de resultados de verdade — confirmado que não tem relação com nenhuma busca, página ou site específico da família (um pedido idêntico logo depois funciona normalmente); é um `200` de aparência normal, então `_scrape_youporn_family` detecta pelo conteúdo (`<title>YouPorn - Down for Maintenance`). Originalmente só reportado como erro, mas o trecho de sites externos do `/api/search/more` não tem como diferenciar "a página voltou genuinamente vazia" de "o próprio scraping falhou" — os dois aparecem como `raw_count == 0` — então um soluço azarado era tratado como "essa sessão não tem mais resultados" e marcava ela como finalizada permanentemente em silêncio, com o erro nunca chegando no frontend (relato de usuário: "carregar mais" roda e volta pro mesmo estado algumas vezes, depois pula direto pra "fim dos resultados" apesar do site ter muito mais páginas pra aquela busca). Em vez de ensinar esse chamador sobre a peculiaridade desse site específico, a instabilidade é escondida na origem: `_scrape_youporn_family` tenta de novo até 3 vezes (1.5s de intervalo) ao detectar a página de manutenção, só reportando o erro depois das três falharem.
- **Miniaturas dinâmicas precisam do mesmo proxy do lado do servidor do RedTube**: alguns vídeos só têm uma miniatura dinâmica, gerada a partir de um frame do vídeo, servida por `pix-cdn77.<marca>cdn.com` (`ypncdn.com` pro YouPorn/Thumbzilla, `t8cdn.com` pro Tube8) em vez de uma estática — confirmado `200` com um `Referer` de qualquer lugar da família Aylo (o domínio de qualquer um dos três sites funciona pros três) e `403` sem ele. `_ypf_thumb_url()` roteia essas através de `/api/thumb-proxy`, cuja allowlist agora também aceita esse subdomínio `pix-cdn77.` específico nesses dois domínios de CDN (não um match de sufixo simples, pra um `pix-cdn77.evil.com` forjado não conseguir passar). O atributo HTML cru também carrega um `&amp;` literal entre os parâmetros `hash`/`validto` da URL assinada — mesma pegadinha do `data-o_thumb` do RedTube — deixado sem desescapar, a query string malformada derruba a checagem de assinatura com `403` não importa o Referer.
- **Alguns cards vinham com `url` vazia, inutilizáveis**: a regex do href exigia que as aspas de fechamento viessem logo depois do id numérico (casando com vídeos mais novos tipo `/watch/190206671/`), mas vídeos com id legado/antigo carregam um slug de título depois do id também (`/watch/17155999/my-stepsister-tests.../`) — perdidos em silêncio por completo, deixando `url` vazia exatamente pra esses cards. Achado investigando um relato de "a paginação continua sem mostrar nada útil" — a paginação em si se mostrou funcionando normal, mas vários dos cards recém-carregados não tinham URL nenhuma e ficavam efetivamente mortos. Corrigido capturando tudo até as próximas aspas em vez de assumir que o id é o último segmento de caminho do href.

### Eporner (www.eporner.com) — via HTTP
Scraping direto da página HTML, sem navegador headless (`_scrape_eporner`). Duas abas — Home e Busca — mais categoria, as quatro confirmadas contra o site ao vivo:

| Categoria | Navegar (Home) |
|---|---|
| ❤️ Heterossexual | homepage (`/`) |
| 🏳️‍🌈 Gay | `/cat/gay/` |
| 🏳️‍🌈 Sáfica | `/cat/lesbian/` |
| 🏳️‍⚧️ Trans | `/cat/trans/` |

- **Categoria só se aplica à Home, não à Busca**: a busca por palavra-chave do Eporner sempre cai na mesma página geral `/tag/<query>/<page>/` não importa a categoria — confirmado contra o site, não existe uma URL combinada tipo `/cat/<x>/tag/<query>/`. Em vez de derrubar o filtro em silêncio, a interface mostra um aviso quando uma categoria diferente de Heterossexual é combinada com Busca.
- **Seletor de card**: `<div class="mb" data-id="...">` — limpo e completo por card (título/url/miniatura/duração/visualizações/uploader todos presentes direto nos atributos, não espalhados num atributo de lazy-load como na maioria dos outros sites aqui).
- **A regex da miniatura era restrita demais, não era um problema de lazy-load**: a URL real está sempre num `src` puro em todo card, mas o próprio template do site adiciona `loading="lazy"` antes do `src` em alguns cards (não tem relação com posição — as duas formas aparecem misturadas na mesma página) — uma regex que exigia `src` logo depois de `<img ` perdia exatamente esses, deixando o campo de miniatura vazio pra eles. Corrigido casando `src` em qualquer lugar dentro da tag `<img ...>` em vez disso.
- **Paginação tem sobreposição real, perceptível**: páginas consecutivas de `/tag/<query>/<page>/` compartilharam uns bons ~50% dos IDs nos testes — mesmo tipo de problema da paginação por categoria do Pornhub, tratado do mesmo jeito (o `seen_ids` de dedup já existente no `/api/search/more`).

### YouJizz (www.youjizz.com) — via HTTP
Scraping direto da página HTML, sem navegador headless (`_scrape_youjizz`). Duas abas — Home e Busca.

- **Sem suporte a categoria**: os filtros Gay/Trans do YouJizz são definidos via um endpoint baseado em cookie (`/setFilter?filter=gay`), não uma URL navegável com query param ou segmento de caminho — não tem o que combinar com um `requests.get()` simples. Documentado como limitação (nenhum seletor de categoria aparece) em vez de ignorado em silêncio.
- **Seletor de card**: `<div class="video-thumb" data-videoId="...">`.
- **Miniatura é protocol-relative** (`//cdne-pics.youjizz.com/...`, sem `https:` explícito) — `_scrape_youjizz` adiciona o prefixo, senão o navegador resolveria contra qualquer esquema que a própria página tivesse carregado.
- **URL de busca é baseada em caminho com o número da página embutido**: `/search/<query>-<page>.html` (base 1) — confirmado pelos próprios links de paginação do site em vez de chutado.
- **"Carregar mais" podia travar num loop silencioso sem fim**: um relato do usuário ("primeira busca funciona, carregar mais não") foi investigado em várias rodadas de instrumentação de debug (cliente e servidor, já que testes isolados do backend com a mesma busca/categoria/duração continuavam paginando normalmente e não reproduziam o problema) até chegar na causa: `has_more` era calculado só pelo tamanho bruto da página raspada (`raw_count >= 10`), sem checar o que de fato sobrava depois da deduplicação por `seen_ids`. Dados de debug do lado do servidor, direto da sessão real do usuário, mostraram uma busca chegando na página 7 com conteúdo idêntico, byte a byte, ao da página 1, com `has_more` continuando `true` do mesmo jeito. Combinado com o efeito de scroll infinito, que dispara de novo assim que é reanexado sempre que a grade ainda está "perto do fim" (verdade trivial quando uma página adiciona 0 cards novos, já que a página nunca cresce), isso virava um loop rápido e invisível consumindo números de página antes do usuário conseguir ver qualquer coisa acontecer — um rastro de debug flagrou 6 chamadas automáticas completando mais rápido do que o usuário conseguia reagir à primeira. A primeira correção tratava qualquer página toda duplicada como "o site esgotou os resultados reais" e parava de oferecer mais pra sempre — mas uma raspagem direta de 25 páginas (e o próprio usuário confirmando que, no site do RedTube, mudar de página na busca "solo" mostra vídeos diferentes) achou conteúdo genuinamente novo bem além desse ponto, então o duplicado na página 7 foi um soluço passageiro, não um fim de resultados de verdade. A solução juntou duas mudanças: o `_SITE_SS` agora rastreia `empty_streak` (páginas seguidas 100% duplicadas depois da deduplicação) e só desiste depois de 3 seguidas, tolerando um soluço isolado mas ainda se protegendo contra um site genuinamente travado; e o efeito de scroll infinito passou a exigir um intervalo mínimo de 1.2s entre carregamentos automáticos, o que também é a explicação mais plausível pro soluço original (a camada de cache/anti-bot do RedTube reagindo a uma rajada de pedidos sem limite de velocidade). O `empty_streak` vale pra todo site que passa por esse mesmo trecho do `/api/search/more` (XHamster/XVideos/Pornhub/XNXX/TNAFlix), não só RedTube.

### Nuvid (www.nuvid.com) — via HTTP
Scraping direto da página HTML, sem navegador headless (`_scrape_nuvid`). Duas abas — Home e Busca.

- **Sem suporte a categoria**: não foi achado nenhum caminho navegável de gay/trans a partir da própria navegação do site — documentado como limitação em vez de chutado.
- **Divergência de domínio com o yt-dlp**: o site redireciona (301) `www.nuvid.com` pra `www.nuvid.club`, e é de lá que o scraping de fato acontece — mas o `NuvidIE` do yt-dlp só casa com o domínio literal `nuvid.com`. A `url` armazenada é reescrita pra `nuvid.com` antes de ser devolvida (confirmado que o yt-dlp extrai normalmente acessando esse host direto, apesar do redirecionamento — ele só não consegue seguir um redirecionamento estilo navegador pra reconhecer o `.club` sozinho).
- **Seletor de card**: `<div class="box-tumb related_vid">`.
- **Home não pagina**: `?page=N` devolve o mesmo conjunto não importa o N (confirmado contra o site ao vivo) — mesmo tipo de limitação da Home do XVideos. A Busca pagina normalmente.

### HellPorno (hellporno.com) — via HTTP
Scraping direto da página HTML, sem navegador headless (`_scrape_hellporno`). Duas abas — Home e Busca.

- **Sem suporte a categoria**: também não foi achado nenhum caminho navegável de gay/trans.
- **Seletor de card**: `<div class="video-thumb">`.
- **Busca não pagina de jeito nenhum**: `/search/N/?q=...` devolve conteúdo idêntico pra qualquer N — confirmado que isso não é um artefato de cache (sem headers de cache de CDN na resposta; um parâmetro de cache-busting também não fez diferença). A navegação pela Home, por outro lado, pagina normalmente (confirmado só 7 de 60 ids compartilhados entre a página 1 e a 2) — então só a Busca fica restrita à primeira página.
- **Cards da Home carregam atributos de rastreamento extras que quebraram uma regex restrita demais**: o `<a class="title" data-rt="..." onClick="...">` da Home tem atributos extras entre `class="title"` e o `>` de fechamento que os cards de resultado de busca, com um `<a class="title">` puro, não têm — uma regex que exigia o `>` logo depois de `class="title"` casava bem na Busca mas achava 0 cards em silêncio na Home. Mesmo erro, mesma correção, dos problemas de `loading="lazy"`/ordem de classe do Eporner/Pornhub mais cedo neste documento: casar até o próximo `>` em vez de exigir adjacência estrita.
- **Escondido das abas de plataforma e do "buscar em tudo"** (no momento em que isso foi escrito): o domínio inteiro passou a devolver `403` atrás de um desafio Cloudflare Turnstile — confirmado com `curl` contra Home, busca e paginação igualmente, e até uma requisição crua sem nenhum header customizado continua recebendo `403` com um header de resposta `cf-mitigated: challenge`, descartando qualquer coisa corrigível ajustando nossos headers de requisição. Funcionou normalmente no dia da implementação; apareceu como um erro reportado pelo usuário no dia seguinte. Mesma classe de falha já diagnosticada e descartada pro SpankBang (desafio JS completo, sem resolvedor de captcha no conjunto de ferramentas deste app). Pode ser a Cloudflare reagindo ao IP deste servidor pelo volume de tráfego de teste gerado construindo esse scraper, ou uma mudança de proteção independente do lado do site — não dá pra distinguir sem testar de outra rede. O backend de scraping/dispatch (`_scrape_hellporno`, `_SITE_SS`, `search_site_page`) está intacto e continua totalmente funcional se chamado direto; só a entrada da aba e da lista de busca agregada foram removidas, então reativar depois (se o bloqueio cessar) é só devolver essas duas linhas.

### AnyPorn (anyporn.com) — via HTTP
Scraping direto da página HTML, sem navegador headless (`_scrape_anyporn`). Duas abas — Home e Busca. Diferente da maioria dos outros sites HTTP adicionados recentemente, o AnyPorn tem suporte real a categoria nas duas — Hétero/Gay/Sáfica/Trans, confirmado contra o site ao vivo.

- **Sem extrator dedicado no yt-dlp** — cai pro genérico, que resolve o `contentUrl` do JSON-LD da página pro host de CDN de verdade (`ahcdn.com`). Esse redirecionamento perde o Referer usado no primeiro salto, e o CDN devolve `403` sem ele (confirmado com `curl`: mesma URL de CDN, `200` com `Referer: https://anyporn.com/...`, `403` sem Referer nenhum não importa o User-Agent). Corrigido do mesmo jeito que o caso de impersonation de TLS do Pornhub acima — o `build_ydl_opts` agora define `http_headers: {"Referer": "https://anyporn.com/"}` sempre que a url é do anyporn.com.
- **Só uma qualidade é oferecida de verdade (confirmado 360p, não a melhor do site)** — a página do vídeo embute dois links assinados de CDN num objeto JS inline (`360: '...', 720: '...'`), mas só o de 360p também é espelhado no bloco JSON-LD que o extrator genérico lê; o de 720p só existe numa variável JS que o extrator nunca interpreta. Não é um bug pra corrigir aqui — o extrator genérico do yt-dlp não tem como enxergar uma variável JS específica do site — é um teto real de qualidade que esta plataforma consegue oferecer através deste app, documentado nas Limitações Conhecidas abaixo.
- **Seletor de card**: posições divididas em `<div class='item  '>` (atenção ao espaço duplo literal antes das aspas de fechamento — presente no próprio markup do site).
- **Navegação de Home/categoria** são caminhos numerados simples que paginam normalmente (`/newest/`, `/newest/2/`, `/categories/gay/`, `/categories/gay/2/`, `/categories/lesbian/`, `/categories/shemale/`, ...) — confirmado só um punhado de ids compartilhados entre páginas consecutivas.
- **A paginação da Busca não tem URL simples além da página 1** — `/search/<q>/2/` redireciona (301) pra algo sem sentido (concatena a busca e o número da página num único segmento de caminho). Os próprios links de "carregar mais"/ordenação do site são só AJAX (`data-action="ajax"`), reverse-engenheirados do `main.min.js` do próprio site: `?mode=async&function=get_block&block_id=<id>&from_videos=<página>&from_albums=<página>&q=<busca>&category_ids=<id>&sort_by=`. O `block_id` (`list_videos_v2_v530_videos_list_search_result_v530`) parecia ser um token por sessão à primeira vista, mas confirmado que é um id de template estático — estável entre requisições repetidas e entre buscas diferentes — então foi fixado no código (`_AP_SEARCH_BLOCK_ID`) em vez de precisar buscar a página 1 só pra raspar ele de volta primeiro.
- **Uma chave unida por `+` em `data-parameters` são dois parâmetros separados, não uma chave literal**: o atributo `data-parameters` dos links de paginação tem entradas tipo `from_videos+from_albums:02`; o próprio JS do site (`h()` no `main.min.js`) divide a chave no `+` e atribui o *mesmo* valor tanto pra `from_videos` quanto pra `from_albums` como parâmetros de query independentes. A primeira tentativa de reverse-engineering disso mandou `from_videos%2Bfrom_albums=02` como uma única chave url-encoded e devolveu a página 1 de novo, em silêncio, toda vez — parecia que "a página 2 está quebrada" até ler a função de parsing de verdade.
- **O filtro de categoria na Busca é real, mas fácil de confundir com quebrado**: confirmado genuíno (um filtro `category_ids=92` "Shemale" revela um resultado com "...Teen Shemale..." no título que a busca sem filtro não mostra, e vice-versa), mas numa página de 40 resultados por "mais relevante", filtrar por categoria normalmente só troca 1-3 resultados — o próprio algoritmo de relevância do site pesa muito mais a palavra-chave digitada do que a categoria marcada. Documentado como limitação conhecida (discreto, não ausente) em vez de bug, tanto na caixa de informação da interface quanto nas Limitações Conhecidas abaixo.

### AnySex (pt.anysex.com) — via HTTP
Scraping direto da página HTML, sem navegador headless (`_scrape_anysex`). Duas abas — Home e Busca. Caminhos numerados simples o tempo todo — sem reverse-engineering de AJAX aqui, diferente do AnyPorn.

- **Sem extrator dedicado no yt-dlp, mas o genérico funciona perfeitamente sem ajuste nenhum** — a página do vídeo embute as 3 qualidades (240p/480p/720p) como tags `<video><source>` simples no mesmo domínio (`pt.anysex.com/get_file/...`), exatamente o formato que o parsing padrão de tags `<video>` do extrator genérico já trata nativamente. Nenhum fix de Referer necessário (diferente do caso de redirect de CDN do AnyPorn) — confirmado que as 3 qualidades extraem e o stream funciona.
- **Suporte a categoria assimétrico — nenhuma opção Gay**: confirmado contra a lista completa de `/videos/categories/` do site (mais de 70 tags) que não existe caminho gay nenhum (tem "bisexual", que não é a mesma coisa), então simplesmente não é oferecido como opção, diferente de todo outro site com categoria neste app, onde toda orientação confirmada ganha uma entrada no dropdown. Sáfica ("lesbian") tem sua própria página de categoria na Home mas **não combina com busca** — o formulário de busca do site é o mesmo `/search/` genérico não importa de qual página de categoria foi aberto, então uma busca por palavra-chave sáfica cai em silêncio pro catálogo sem filtro (mesmo tipo de limitação do Eporner com categoria ignorada na busca, confirmado: conjuntos de resultado idênticos entre uma busca "hétero" e uma "sáfica" pra mesma palavra-chave). Trans ("shemale") é a exceção — é uma subseção quase-gêmea (`/shemale/...`) com sua própria busca combinável de verdade em `/shemale/search/`.
- **Seletor de card**: posições divididas em `data-video-id="(\d+)"`.
- **A seção shemale prefixa as próprias URLs de página de vídeo** — `/shemale/video/<id>/<slug>/`, não o `/video/<id>/...` puro (um `/video/<id>/` sem prefixo dá `404` pra esses ids, confirmado contra o site ao vivo). A regex do href permite um segmento opcional `shemale/` pra lidar com os dois formatos em vez de assumir um caminho fixo só, mesma lição de "alargar em vez de restringir" de várias correções de regex anteriores neste documento.
- **Paginação de Home/categoria**: `/videos/new/`, `/videos/new/2/`, `/videos/categories/lesbian/`, `/videos/categories/lesbian/2/`, `/shemale/videos/new/`, `/shemale/videos/new/2/`, ... — tudo caminho numerado simples, confirmado ids distintos entre páginas consecutivas.
- **Paginação da Busca**: `/search/?q=<busca>` (página 1) e `/search/2/?q=<busca>` (página 2+, número inserido como segmento de caminho próprio antes da query string) — igualmente simples e direto; a variante combinável com trans é o mesmo formato sob `/shemale/search/`.

### HClips (hclips.com) — via HTTP (API JSON)
Tratado por `_scrape_hclips`. Duas abas — Home e Busca — mais um seletor Hétero/Gay/Trans, 60 vídeos por página.

- **O site é uma SPA renderizada no cliente — o HTML não traz resultados.** Em vez de navegador headless, o scraper chama a mesma API JSON que o JavaScript do próprio site usa (achada lendo `assets/app.js`): `/api/videos2.php?params=<ttl>/<gênero>/relevance/60/search..<página>.all..&s=<busca>` pra busca e `/api/json/videos2/<ttl>/<gênero>/latest-updates/60/..<página>.all...json` pra Home. Um `GET` simples com `Referer` funciona; sem cookies nem autenticação. (A entrada do Txxx no ROADMAP travou na API da mesma rede — o que faltava lá era o formato dos parâmetros.)
- **Códigos de gênero**: `str`, `gay`, `she`. Trans é `she` — `shemale`/`trans` voltam como `invalid_gender`.
- **Download e preview funcionam pelo caminho genérico do yt-dlp** — a página do vídeo expõe um MP4 simples (`hq.mp4`). Sem seletor de qualidade além desse arquivo único; o player de preview foi confirmado tocando num navegador de verdade, e um download foi iniciado e correu com progresso normal.
- **Resultado vazio**: uma busca sem correspondência devolve `videos_not_found`, que vira "Nenhum resultado encontrado." em vez de aparecer como erro. A API às vezes derruba a conexão sem responder, então a requisição é repetida uma vez.
- **`<meta name="referrer" content="no-referrer">` no `index.html`**: o CDN do HClips responde `403` a miniaturas *e* vídeo quando o `Referer` da requisição é este app. Sem isso toda miniatura ficava em branco. Vale para todas as plataformas; as miniaturas das outras foram conferidas de novo depois da mudança e continuam carregando.
- **Sem página do vídeo / relacionados** pro HClips por enquanto: o título não é link, já que `/api/video-page/<site>` não tem suporte ao HClips.

### Uma condição de corrida entre buscas no estado de sessão compartilhado (achada testando o "carregar mais" do Nuvid pela interface de verdade, não só chamadas isoladas de backend)
Clicar na aba de uma plataforma dispara uma busca de Home automática em segundo plano (o efeito já existente de auto-busca ao clicar na aba Home), e `_SITE_SS[platform]` é um único dicionário compartilhado entre todas as requisições daquela plataforma, sem nenhuma proteção de geração. Se o usuário troca pra Busca e envia uma busca de verdade antes dessa busca de Home disparada automaticamente terminar em segundo plano, as escritas mais tardias dessa busca de Home mais lenta (`page`/`seen_ids`/`finished`) podem chegar *depois* que a busca de verdade já tinha terminado e devolvido resultados — corrompendo o estado da sessão em silêncio, sem erro nenhum em lugar nenhum. Causa raiz encontrada capturando toda requisição e resposta de `/api/search*` durante uma interação roteirizada na interface, e achando duas chamadas de `/api/search/start` se sobrepondo, onde a mais lenta mutava o estado compartilhado depois que a resposta da mais rápida já tinha saído. Corrigido de forma genérica (não só pro Nuvid) no trecho de sites externos do `search()`: depois que a chamada de scraping volta, se `ss["id"]` não bate mais com o `sid` da própria requisição, uma busca mais nova já resetou a sessão — os resultados já buscados ainda são devolvidos pra esse chamador específico (inofensivo), mas nenhuma das mutações seguintes roda, já que elas só iriam atropelar o estado de uma busca mais nova com dado obsoleto.

---

## Busca em Background

Uma busca nova — principalmente X/xFree via Selenium, ou "buscar em tudo" rodando as 8 plataformas uma atrás da outra — pode levar de alguns segundos a mais de um minuto. Isso costumava significar que a espera inteira vivia dentro de um único `fetch()` bloqueado no cliente; se a aba fosse pra segundo plano (tela do celular trava, usuário troca de app), navegadores mobile limitam ou suspendem completamente JS e rede, e a requisição em andamento ou trava indefinidamente ou é derrubada de vez, perdendo a busca. Mesma correção dos [downloads em background](#download-de-vídeos): o trabalho de verdade se move pra uma thread do lado do servidor que continua rodando independente do que a aba do cliente faz.

`/api/search/start` e `/api/search/start_all` disparam o trabalho de verdade numa thread em background e devolvem um `task_id` na hora; o cliente faz polling em `GET /api/search/task/<tid>` a cada 1,5s até reportar `"complete"` ou `"error"`. O `task_id` fica salvo em `localStorage` (`scrapperx_search_task` / `scrapperx_search_all_task`) enquanto a busca está rodando, e um efeito no mount do `App` checa se existe um pendente e retoma o polling se achar — fechar a aba, ou o sistema matar uma aba em segundo plano de vez, e reabrir depois reconecta numa busca que continuou rodando no servidor o tempo todo, com o resultado pronto assim que ela termina. O `/api/search` em si continua intocado e funcionando exatamente como antes pra quem quiser uma chamada síncrona — nada foi removido, só adicionado.

**Reaproveitando a view existente em vez de duplicá-la**: `_call_search_view(body)` invoca a view `search()` do Flask já existente via `app.test_request_context(...)`, que sintetiza um request/app context de verdade pra que `request.json` etc. funcionem normalmente por dentro — depois `app.make_response()` normaliza o que quer que a view tenha retornado (um `Response` puro, ou uma tupla `(body, status)`, exatamente como o próprio dispatcher do Flask faria pra uma requisição HTTP real) num par `(status_code, dict)` consistente. Isso reaproveita cada ramo da lógica de busca existente (xfree/xhamster/xvideos/pornhub/X, retry, controle de sessão) tal e qual a partir de uma thread em background, em vez de reimplementar qualquer coisa pra execução assíncrona.

**O caso agregado se moveu inteiramente pro servidor**, não só foi envolvido: `_run_aggregate_search_task()` percorre as 8 plataformas sequencialmente *dentro da thread em background*, chamando `_call_search_view()` pra cada uma e acumulando resultados marcados, `search_id` por plataforma e `has_more` por plataforma no estado da task conforme avança — espelhando exatamente o que o `for` do lado do cliente fazia antes, só que tirado da aba. Isso importava especificamente porque um loop baseado em `await` do lado do cliente é JS rodando na aba, que é exatamente o que fica suspenso quando um navegador mobile coloca a aba em segundo plano; manter o loop do lado do cliente enquanto só as chamadas individuais de `/api/search` viravam assíncronas teria anulado o propósito inteiro pro modo de busca mais lento e mais provável de ficar rodando enquanto o usuário sai. Uma plataforma que dá erro não aborta a execução — o loop simplesmente segue pra próxima, a mesma tolerância que a versão antiga do lado do cliente tinha.

**Propositalmente fora do escopo**: `/api/search/more` (paginação / "carregar mais") continua síncrono. Costuma ser rápido (uma página, não uma nova varredura com múltiplos scrolls) e é disparado com o usuário já engajado, olhando os resultados na tela — uma situação diferente de "comecei uma busca e quero sair", que é o que essa funcionalidade resolve.

Tasks finalizadas são varridas pelo watchdog já existente (`_watchdog_sweep`, a cada 120s) uma vez mais velhas que `_SEARCH_TASK_MAX_AGE` (1 hora), o mesmo padrão já usado pra sessões Selenium ociosas e processos chromedriver órfãos, então `_search_tasks` não cresce sem limite ao longo de um servidor de longa duração.

Validado em três níveis: um teste Python usando o test client do Flask confirmando que uma task em background completa com os resultados certos, um `task_id` desconhecido devolve `not_found` em vez de travar, a task agregada acumula resultados tolerando falhas de plataformas individuais, `search_id`/`has_more` por plataforma acabam registrados corretamente pro "carregar mais" depois, e o watchdog limpa tasks antigas já finalizadas; um teste de render headless confirmando que o cliente inicia uma task (não uma chamada de busca direta), persiste e limpa a entrada do `localStorage` nos momentos certos, e popula a UI assim que o polling detecta a conclusão, tanto pra busca de plataforma única quanto agregada; e um cenário dedicado de retomada — `localStorage` pré-populado com uma task pendente *antes* do app sequer montar, confirmando que ele mostra "buscando" imediatamente ao reconectar, permanece nesse estado durante os polls enquanto a task (simulada) ainda está rodando, e renderiza os resultados assim que ela completa, exatamente como se a busca tivesse rodado em primeiro plano o tempo todo.

---

## Download por Link e Compartilhar do Android

Qualquer coisa que o yt-dlp suporte pode ser baixada sem precisar de scraper aqui: cole a URL da página do vídeo em **🔗 Link** (botão do cabeçalho) e ela vai direto pro `FormatModal` normal (seletor de qualidade, progresso, pausar/cancelar/retomar, histórico de downloads duplicados — nada foi reimplementado). O botão também fica acessível na tela de "conectar sua conta do X" (uma pílula flutuante "Baixar por link"), porque só buscar/publicar no X precisa da sessão do X — baixar por link não precisa, e antes o app inteiro ficava atrás dessa tela até pra um download que nunca toca no X.

**Alvo de compartilhamento do Android**: `pwa/manifest.webmanifest` declara um `share_target` (`GET /?title=&text=&url=`), então com o app instalado como PWA, compartilhar uma página no navegador do celular oferece o *scrapperx*. `extractUrl()` tira o primeiro link `http(s)://` de `url`, depois `text`, depois `title` (o Chrome costuma pôr o link em `text`), o `App` abre o `FormatModal` pra ele ao montar, e limpa a query string da barra de endereço pra um reload não disparar de novo. GET (e não POST) é de propósito: o cookie de sessão é `SameSite=Lax`, que vai em navegações GET de nível superior mas não em POSTs entre sites. Downloads são **só no servidor** (vale pra todo download iniciado pelo seletor de qualidade, não só os de link): o seletor costumava abrir o arquivo pronto no navegador automaticamente (`window.open(/api/download/file/…)`), inofensivo num desktop que *é* o servidor mas que no celular salvava uma segunda cópia no aparelho além da pasta do servidor. Agora ele só informa "Salvo na pasta do servidor" e mantém um link manual "Baixar no aparelho" pra quando se quer uma cópia no celular. `pwa/sw.js` é um service worker que de propósito não faz nada (sem cache — o app é dinâmico e carrega o React de um CDN); só existe porque os navegadores exigem um pra tratar o site como instalável.

**Exigência de contexto seguro** (o único obstáculo real): o Chrome só instala um PWA — e o Android só lista ele no menu de compartilhar — em origem segura (https, `localhost`, ou uma origem marcada explicitamente). O app roda em `http://<IP-da-LAN>:5000` puro, então no celular: abra `chrome://flags/#unsafe-treat-insecure-origin-as-secure`, ative, adicione `http://<IP-da-LAN>:5000`, reinicie o Chrome e use "Instalar app". Como a flag vale pra aquela origem exata, deixe o PC com IP fixo (reserva de DHCP no roteador). É uma flag experimental — se uma versão futura do Chrome tirar, os planos B são um certificado local (`mkcert`) ou o HTTPS do Tailscale (`tailscale serve`). O Chrome desktop já trata `localhost` como seguro, então lá não precisa de flag. O Chrome no Android **não suporta extensões**, e é por isso que se escolheu um alvo de compartilhamento em vez de uma extensão de navegador; uma extensão pro desktop continua possível como evolução (ela também poderia mandar os cookies do X pra `/api/auth/paste-cookies`).

Os arquivos do PWA são servidos por uma allowlist explícita (`_PWA_FILES` em `app.py`: manifest, service worker, dois ícones de `pwa/`) — nunca uma rota estática genérica, que exporia `app.py`, `.env.local` e os bancos de dados.

**Endurecimento de segurança entregue junto** (achados SEG-01/SEG-02 da auditoria em `docs/auditoria/`):
- **CORS removido.** `CORS(app, supports_credentials=True)` deixava *qualquer* site aberto no navegador do usuário chamar a API autenticada. Nada legítimo é cross-origin (o frontend é servido pelo mesmo app, `API="/api"`), então foi removido por completo em vez de restringido; o cookie de sessão também passou a ser `SameSite=Lax` + `HttpOnly`. `flask-cors` saiu dos scripts de setup.
- **Proteção contra SSRF.** `_check_public_url()` (só http(s); todo endereço que o host resolve precisa ser roteável globalmente, IPv6 mapeado de IPv4 é desembrulhado) roda nas três rotas que repassam uma URL fornecida pelo usuário ao yt-dlp: `/api/preview`, `/api/formats`, `/api/download/start`. Sem isso dava pra apontar o servidor pra `localhost`, a LAN (página de admin do roteador, a própria API do app) ou metadados de nuvem. Limite conhecido: redirecionamentos que o yt-dlp segue depois não são rechecados.
- O `FormatModal.startDl` costumava ficar consultando `/api/download/progress/undefined` pra sempre quando o `/api/download/start` respondia com erro (sem `task_id`); agora mostra a mensagem de erro do servidor.

Validado com o test client do Flask (toda URL privada/loopback/link-local/IPv6 mapeado/`file://`/`ftp://` rejeitada com 400 nas três rotas; uma URL pública passa pela proteção; as rotas do PWA servem os MIME types certos enquanto `/app.py` e `/.env.local` dão 404; nenhum header `Access-Control-Allow-Origin` numa requisição cross-origin) e Playwright contra uma cópia isolada (o botão do cabeçalho e o da tela de login abrem o modal, um link no meio de um texto é extraído, uma entrada inválida mostra erro inline, um compartilhamento simulado `/?title=…&text=…` abre o seletor de qualidade com a URL e limpa a barra de endereço, uma URL interna mostra o erro da proteção, o service worker registra, sem erros de JS). Não testável daqui: o fluxo real de instalar/compartilhar no Android de verdade.

---

## API REST

| Método | Rota | Descrição |
|---|---|---|
| GET | `/api/health` | Health check |
| POST | `/api/auth/app-login` | Login do app (usuário/senha fixos) |
| POST | `/api/auth/app-logout` | Logout do app |
| GET | `/api/auth/app-status` | Estado da sessão de login do app |
| GET | `/api/session` | Estado da sessão atual (requer login do app) |
| POST | `/api/auth/auto-import` | Importar cookies do navegador |
| POST | `/api/auth/yt-dlp-browser` | Importar cookies via yt-dlp |
| POST | `/api/auth/paste-cookies` | Importar cookies colados |
| POST | `/api/auth/validate` | Validar cookies ativos |
| POST | `/api/upload/init` | Inicia upload chunked (Twitter INIT) |
| POST | `/api/upload/chunk` | Envia segmento de 5 MB (Twitter APPEND) |
| POST | `/api/upload/finalize` | Finaliza upload e aguarda processamento |
| POST | `/api/tweet/create` | Publica tweet com texto e/ou vídeo |
| POST | `/api/auth/logout` | Encerrar sessão e apagar cookies |
| POST | `/api/search` | Buscar vídeos (primeira página), síncrono |
| POST | `/api/search/more` | Carregar próxima página, síncrono |
| POST | `/api/search/start` | Iniciar busca de plataforma única como task em background |
| POST | `/api/search/start_all` | Iniciar busca "buscar em tudo" (8 plataformas) como task em background |
| GET | `/api/search/task/<tid>` | Consultar status/resultados de uma task de busca em background |
| GET | `/api/xhamster/subscriptions` | Listar os criadores/canais em que a conta do XHamster está inscrita (precisa dos cookies salvos) |
| POST | `/api/xhamster/video` | Detalhes de um vídeo do XHamster mais os vídeos indicados dele (+ cursor `related_paging`) |
| POST | `/api/xhamster/related` | Próximo lote da lista de indicados de um vídeo do XHamster (a API de paginação do próprio site; corpo = `related_paging` + `page`) |
| POST | `/api/xhamster/cookies` | Verificar e salvar os cookies de sessão do XHamster (`.xh_cookies.json`) |
| POST | `/api/xhamster/logout` | Apagar os cookies de sessão salvos do XHamster |
| GET | `/api/history` | Listar histórico de busca/favoritos (persistido no servidor, SQLite) |
| POST | `/api/history` | Registrar uma busca no histórico (dedup por platform+type+query+category) |
| POST | `/api/history/<id>/favorite` | Alternar a marcação de favorito de uma entrada |
| DELETE | `/api/history/<id>` | Remover uma entrada do histórico |
| POST | `/api/history/clear` | Limpar entradas não-favoritas do histórico |
| POST | `/api/preview` | URL direta para preview no navegador (só URLs http(s) públicas) |
| POST | `/api/formats` | Listar formatos disponíveis (yt-dlp) (só URLs http(s) públicas) |
| POST | `/api/download/start` | Iniciar download assíncrono (só URLs http(s) públicas) |
| GET | `/api/download/progress/<tid>` | Progresso do download |
| POST | `/api/download/pause/<tid>` | Pausar um download em andamento |
| POST | `/api/download/cancel/<tid>` | Cancelar um download em andamento ou pausado |
| GET | `/api/download/file/<tid>` | Servir arquivo baixado |
| GET | `/api/settings/download-dir` | Pasta de download atual, mais a padrão |
| POST | `/api/settings/download-dir` | Trocar a pasta de download (valida se existe/tem permissão de escrita) |
| GET | `/api/library` | Listar vídeos na pasta de downloads, mais espaço livre em disco |
| GET | `/api/library/video/<name>` | Servir vídeo da biblioteca (streaming) |
| POST | `/api/library/delete` | Excluir vídeo da biblioteca |

---

## Frontend (React SPA)

Toda a interface está em `index.html` como JSX inline compilado pelo Babel no navegador — sem `npm build`. Componentes principais:

| Componente | Função |
|---|---|
| `Root` | Gate de login do app — decide entre `AppLoginScreen` e `App` |
| `AppLoginScreen` | Tela de login do app (usuário/senha fixos) |
| `AuthScreen` | Tela de login com as 3 abas de importação de cookies do X |
| `VideoCard` | Card de resultado com preview embutido e checkbox de seleção |
| `FormatModal` | Modal de seleção de qualidade e progresso de download |
| `BulkActionBar` | Barra fixa de download em lote (seleção múltipla) |
| `BulkProgressModal` | Modal com progresso simultâneo de vários downloads |
| `BgTray` | Pill flutuante de downloads em background |
| `PostModal` | Modal para compor e publicar tweet com vídeo (upload chunked com progresso real) |
| `LibraryGrid` | Grid de vídeos baixados, com a barra de uso de disco |
| `LibraryCard` | Um item da grade da biblioteca — preview ao passar o mouse via streaming local |
| `LibraryModal` | "Meus Vídeos" como modal sobre a página de busca (envolve o `LibraryGrid`) |
| `DiskUsageBar` | Barra de espaço livre/usado da pasta que serve de `DOWNLOAD_DIR` |
| `HistoryModal` | Histórico e favoritos de busca como modal — filtro por site/termo pesquisado, paginado |
| `DownloadDirModal` | Modal pra trocar a pasta de download (caminho em texto livre, sem seletor nativo) |
| `PlayerModal` | Player fullscreen com seek, play/pause, próximo/anterior, exclusão |

### Histórico e favoritos de busca

Toda busca bem-sucedida (qualquer plataforma, incluindo carregamentos da Home) é registrada em `searchHistory`, persistida **no servidor** em `search_history.db` (SQLite, do lado do `app.py` — mesmo padrão/motivo do `download_history.db`: fora de `tempfile.gettempdir()`, pra sobreviver a reboots e limpezas de `/tmp` do SO) via os endpoints `/api/history*`. Antes isso vivia só no `localStorage` do navegador (`scrapperx_search_history`); mover pro servidor faz com que o histórico/favoritos do usuário admin fiquem compartilhados entre navegadores/dispositivos e sobrevivam a uma limpeza de dados do navegador, em vez de ficarem presos a um único perfil de navegador. Uma entrada do histórico é identificada por `platform+type+query+category`; repetir a mesma busca move ela pro topo (atualização do `ts` no servidor) em vez de duplicar, e preserva uma marcação de favorito existente em vez de substituí-la por uma entrada nova sem estrela. Entradas não-favoritas são limitadas a `HISTORY_MAX` (30, as mais antigas caem primeiro, aplicado no servidor em `_prune_search_history`); favoritas ficam isentas do limite e de "Limpar histórico" (que só apaga entradas não-favoritas). O frontend não calcula mais a lógica de dedup/limite sozinho — toda chamada a `/api/history*` devolve a lista completa e atualizada, e o cliente só renderiza o que ela manda.

Clicar numa entrada do histórico (`runHistoryEntry`) precisa tanto atualizar os seletores visíveis de plataforma/tipo/query/categoria quanto disparar a busca na hora — mas setters de estado do React são assíncronos, então `search()` lendo `platform`/`query`/etc. do seu próprio closure ainda veria os valores *anteriores* nessa mesma chamada. Por isso `search()` aceita um objeto `overrides` opcional que tem prioridade sobre o estado atual só nessa invocação, enquanto todo chamador existente (o botão de busca, o `Enter` no campo de query, o efeito de auto-busca na troca de aba) continua chamando `search()` sem argumentos e se comporta exatamente como antes. Uma consequência que vale saber se for mexer nesse código: `search` é chamado diretamente como `onClick={()=>search()}`, nunca cru como `onClick={search}` — o React passaria o `SyntheticEvent` do clique como `overrides` nesse caso, e como eventos carregam uma propriedade `.type` de verdade (`"click"`), `eType` silenciosamente viraria a string `"click"` em vez de cair pro estado.

Validado com um teste Python usando o test client do Flask: adicionar uma entrada, readicionar a mesma combinação de platform+type+query+category (dedup — a contagem continua 1, o `ts` avança), favoritar, "Limpar histórico" preservando a favorita, e apagar uma entrada.

**Histórico como modal, com filtro e paginação**: o painel de histórico antes era renderizado inline acima do formulário de busca, só na aba "search" ("Meus Vídeos" era uma página/`view` inteira separada, então os dois nunca ficavam abertos juntos mesmo). Agora os dois são modais (`HistoryModal`/`LibraryModal`) sobrepostos à página de busca, do mesmo jeito que `FormatModal`/`PostModal` já eram — assim o estado da busca embaixo continua montado e o botão "Meus Vídeos" nem precisa mais de um toggle de `view`, só abre o modal. O `HistoryModal` acrescenta dois filtros do lado do cliente — um campo de texto que casa contra `historyLabel(h)` (o mesmo rótulo já mostrado por entrada, então filtrar pelo texto da busca digitada e pelo nome da plataforma funcionam pelo mesmo campo) e um `<select>` de plataforma montado a partir de `PLATFORM_LABEL` — mais paginação de `HISTORY_PAGE_SIZE` (10) entradas por página. Não precisou de endpoint novo pra isso: o `search_history.db` já é limitado a `HISTORY_MAX` (30) não-favoritas do lado do servidor, então a lista completa que `GET /api/history` devolve já é pequena o bastante pra filtrar/paginar inteiramente do lado do cliente; só as linhas da página atual existem no DOM de uma vez, o mesmo efeito prático que um endpoint paginado no servidor daria aqui.

Validado de ponta a ponta com uma rodada headless de Playwright contra uma instância real do Flask, semeada com 15 entradas de histórico em duas plataformas: o painel abre como um overlay (não inline) com a página de busca ainda visível/interativa atrás dele, a paginação mostra "Página 1 de 2" pra lista completa sem filtro, filtrar pra uma única plataforma (~7-8 entradas) volta pra uma única página sem controles de paginação, e clicar numa entrada fecha o modal. Também achado e corrigido durante essa mesma rodada: o `DownloadDirModal` estava sendo renderizado como descendente do cabeçalho fixo (que tem `backdropFilter`) em vez de no nível mais alto do `App` junto dos outros modais — um elemento com `backdrop-filter` cria um novo bloco de contenção pra descendentes `position:fixed`, então o overlay do modal ficava confinado à própria caixa do cabeçalho (~56px) em vez da viewport. Todos os modais (`HistoryModal`/`LibraryModal` inclusos) agora são renderizados no mesmo nível que `FormatModal`/`PostModal`/`PlayerModal`, nunca dentro do cabeçalho.

### "Buscar em tudo" — buscando em todas as plataformas de uma vez

Um 6º botão no seletor de plataforma, "🌐 Tudo", entra no `searchAllMode`: uma única caixa de busca pesquisa X, xHamster, XVideos, xFree, Pornhub e XNXX com `searchAllPlatforms()`. Cada chamada `/api/search` de cada plataforma roda **sequencialmente dentro de um `for`, não com `Promise.all`** — isso é proposital, não um esquecimento. Diferente do X e do xFree (cada um com seu próprio dicionário de sessão dedicado, `_SS`/`_XF_SS`), xHamster, XVideos, Pornhub e XNXX são scrapers HTTP puros que compartilham a mesma infraestrutura `_SITE_SS`; disparar duas dessas plataformas ao mesmo tempo faria a atualização de sessão da segunda resposta atropelar o estado de paginação em andamento da primeira no meio da escrita. Rodar tudo sequencialmente evita essa corrida inteira em vez de decidir caso a caso quais pares de plataforma seriam seguros de paralelizar.

**Seletor de categoria (Tudo | Heterossexual | Trans | Lésbica)**: `_body_for_all_platform` traduz a escolha por plataforma. *Tudo* mantém o comportamento antigo — cada plataforma usa a categoria já selecionada na própria aba, ou seja, a "busca principal". Nas outras três, `_ALL_CAT_NATIVE` lista onde trans/sáfica existem como **categoria de verdade que também combina com palavra-chave**: xHamster, XVideos, xFree, XNXX, AnySex e HClips (trans), Pornhub (lésbica), AnyPorn (as duas). Nelas vale a categoria do próprio site, exatamente como na aba da plataforma. Em todo o resto — sem essa categoria (X, YouJizz, Nuvid, YouPorn, HClips lésbica…) *ou* categoria cuja busca descarta a palavra em silêncio (Pornhub Trans, TNAFlix, RedTube, XNXX Sáfica, AnySex Sáfica, Eporner) — a categoria é forçada pra hétero e a palavra é somada à busca (`trans` / `lesbian`), porque navegar uma página de categoria que ignora o que foi digitado devolveria vídeos sem relação. Heterossexual força hétero em todas e não soma palavra. A escolha vai pro histórico (`🌐 Tudo · Sáfica · Busca: …`), então reexecutar restaura o seletor, e pra chave de `localStorage` da tarefa pendente, pra um reload no meio da busca não perdê-la. Conferido ao vivo com uma busca agregada de verdade em trans e lésbica: 13 plataformas devolveram resultados em cada (o X precisa de sessão; o YouPorn já não devolvia nada).

Os resultados vão aparecendo conforme cada plataforma termina (`setAllResults(prev => [...prev, ...tagged])` depois de cada plataforma, não tudo de uma vez no final) em vez de esperar as 5 antes de mostrar qualquer coisa. Cada resultado é marcado com `_platform` na entrada; o `VideoCard` renderiza uma badge pequena a partir de `PLATFORM_LABEL` quando esse campo está presente, e fora isso não muda em nada — o card, o `FormatModal` e todo o fluxo de download sempre dependeram só de `video.url`, nunca do estado `platform` externo, então misturar resultados de cinco plataformas diferentes numa mesma grade não precisou de mudança nenhuma ali.

**"Carregar mais" por plataforma**: `allSearchIds`/`allHasMore`/`allLoadingMore` rastreiam o `search_id` e o estado de paginação de cada plataforma de forma independente, e `loadMoreAllPlatform(platform)` chama `/api/search/more` com o `search_id` específico daquela plataforma. Isso só ficou confiável depois que o `_SITE_SS` no backend deixou de ser um dict único e virou um dict indexado por site (`_SITE_SS["xhamster"]`, `_SITE_SS["xvideos"]`, `_SITE_SS["pornhub"]`), cada um localizado pelo `search_id` correspondente em vez de assumido como "o site que buscou mais recentemente". Com o slot único antigo, duas das três plataformas de site *sempre* teriam uma sessão já substituída no momento em que a busca agregada terminasse (qualquer uma que rodasse antes da última no loop sequencial), deixando o "carregar mais" delas permanentemente quebrado em vez de só ocasionalmente instável — isso não era visível antes do "buscar em tudo" existir, já que só uma plataforma tinha resultados na tela por vez.

**Seleção em lote no modo agregado**: um Set `checkedAll` separado do `checked` de plataforma única, indexado por `` `${platform}-${id}` `` em vez do id puro do vídeo — ids não têm garantia de serem únicos entre cinco sites não relacionados, então uma chave composta evita que a seleção de uma plataforma acidentalmente marque/desmarque um item de id igual em outra. O `VideoCard` ganhou uma prop opcional `checkKey` (cai pro `video.id` se não informada) pra que o mesmo componente atenda os dois modos sem duplicação. `startBulkDownloadAll()` reaproveita exatamente o mesmo pipeline `bulkTasks`/`BulkProgressModal` do download em lote de plataforma única — ele só precisa de `url`/`title`/`uploader`/`fmt` por item, que os resultados agregados já carregam independente da plataforma de origem.

Uma execução é registrada no histórico de busca como uma única entrada `platform:"all"` (não cinco separadas) — tanto `historyLabel()` quanto `runHistoryEntry()` tratam esse caso à parte, sendo que o segundo ajusta `searchAllMode` e chama `searchAllPlatforms(qOverride)` do mesmo jeito que entradas de histórico de plataforma única usam `search(overrides)`.

Validado estendendo o mesmo teste de render headless: trocar pro modo agregado, submeter uma busca, confirmar que exatamente um POST `/api/search` dispara por plataforma (cinco no total, um pra cada x/xhamster/xvideos/xfree/pornhub), confirmar que os resultados das cinco plataformas renderizam juntos com a contagem certa no resumo, confirmar que a execução vira uma única entrada no histórico, confirmar que um botão "carregar mais" específico de uma plataforma busca e adiciona mais resultados e some quando aquela plataforma se esgota, e confirmar que selecionar todos os resultados agregados e baixar em lote dispara um `/api/download/start` por item.

### Easter egg: "Entrega Expressa"

Um mini-game escondido de corrida em canvas (`EasterEggGame`), temático em cima da diferença entre o que a miniatura de qualquer site de tube promete ("satisfação instantânea!") e o que você de fato recebe — buffering, verificação de idade, pop-up, um spinner que nunca termina — exatamente o tipo de fricção que esse app inteiro existe pra contornar. Pule os obstáculos (⏳🔞📵🙈🐌), pegue os brindes de chama/beijo pra pontos, e recebe uma linha aleatória de "promessa vs. entrega" quando finalmente bate em alguma coisa.

- **Gatilho**: clicar no logo do cabeçalho 7 vezes dentro de 2 segundos do último clique (`eggClicksRef`/`eggTimerRef`, contador reseta no timeout) — sem nenhuma dica visível em lugar nenhum, é pra ser achado, não anunciado.
- **Implementação**: uma única função `startGame()` monta o estado do jogo e roda o loop de `requestAnimationFrame`, chamada de forma idêntica na montagem inicial e no "Tentar de novo" — evita manter duas cópias da mesma lógica de loop sincronizadas (um rascunho anterior duplicava ela entre o effect de montagem e o handler de restart).
- **Nenhum backend envolvido**: puro desenho em canvas, a dificuldade (velocidade de scroll) aumenta com a pontuação. O recorde fica salvo só no `localStorage` (`scrapperx_egg_best`), igual a escolha de tema e o rastreio de tarefas em segundo plano em outras partes deste documento — restrito a um navegador, sem sincronizar em lugar nenhum.

### Tema claro

Toda cor no app era originalmente um literal hex fixo inline em objetos `style={{...}}` — sem classes CSS, sem sistema de tema, ~1700 linhas. Reescrever cada uma pra ler de um objeto de tema em JS significaria mexer (e arriscar) centenas de blocos de style individuais, e forçaria um re-render completo da árvore a cada troca. Em vez disso, só a **paleta neutra** (11 tokens: fundos de página/card/input/selecionado/hover/placeholder, 2 tons de borda, 3 tons de texto) virou variáveis CSS customizadas — definidas uma única vez num bloco `:root`/`html[data-theme="light"]` na tag `<style>` — e cada ocorrência desses valores hex específicos no resto do arquivo foi substituída mecanicamente pela string `var(--token)` correspondente. Trocar de tema é só inverter um atributo HTML (`document.documentElement.setAttribute("data-theme", ...)`); o próprio cascata CSS do navegador atualiza todo inline style que referencia um token na hora, com zero re-render do React.

Cores de acento/semânticas (o azul da marca, vermelho de erro, verde de sucesso, amarelo de aviso) e suas variantes translúcidas (`rgba(29,155,240,.15)` e afins) foram deixadas propositalmente intocadas nos dois temas — a mesma abordagem que os próprios temas claro e escuro oficiais do X/Twitter usam: azul é azul independente do tema, só os neutros trocam. O `PlayerModal` (o player de vídeo em tela cheia) foi excluído da substituição inteiramente e mantém suas cores escuras literais — uma superfície de "modo cinema" convencionalmente fica escura mesmo em apps com tema claro, e seus controles sobrepostos (barra de progresso, botão de excluir) são estilizados especificamente pra legibilidade contra um fundo preto.

A escolha de tema persiste em `localStorage` (`scrapperx_theme`); o estado vive no `Root` (acima do `App`) pra também se aplicar às telas de login/carregamento renderizadas antes do `App` sequer montar, não só na UI principal. Um `<script>` inline minúsculo roda antes do React carregar e aplica `data-theme="light"` cedo se essa for a escolha salva, evitando um flash de escuro no primeiro paint pra quem usa tema claro — o próprio `useEffect` do `Root` depois normaliza o atributo em todo mount, independente disso.

O contraste foi checado programaticamente (fórmula de luminância relativa do WCAG) em vez de julgado visualmente, já que esse ambiente não tem como renderizar um navegador de verdade: o texto primário tem 18.5:1 contra o fundo do card e 16.6:1 contra o fundo da página (WCAG AAA), o texto secundário tem 6.2:1/5.6:1 (AA), bem acima do mínimo de 4.5:1 pra texto de corpo. Validado de ponta a ponta com o mesmo harness de render headless: o toggle troca o `data-theme` e persiste a escolha em `localStorage`, e trocar de volta restaura o escuro.

---

## Download de Vídeos

- **Download único**: seleciona formato específico (qualidade, codec, tamanho estimado) via yt-dlp
- **Download em lote**: inicia todos em paralelo, exibe progresso individual
- **Background**: ao fechar o modal durante o download, o task continua e aparece no `BgTray`
- **Sobrevive a fechar o navegador**: o download roda numa `threading.Thread` no processo do servidor (`download_task` em `app.py`), completamente desacoplada da conexão HTTP — fechar a aba/navegador não interrompe o download. O que faltava era o *frontend* lembrar quais tasks estavam em andamento: `bgRef`/`bgTasks` agora são espelhados em `localStorage` (`scrapperx_bg_tasks`) a cada atualização de progresso, e um `useEffect` no mount do `App` relê essa lista e retoma o polling — reabrir o navegador reconecta ao progresso real. Se o *servidor* reiniciar no meio do download (não só o navegador), o progresso em memória (`download_progress`) se perde; a UI detecta isso (resposta `not_found`) e marca a task como erro em vez de travar tentando para sempre.
- Formatos suportados: `best`, até 1080p, até 720p, até 480p
- Saída: `<DOWNLOAD_DIR>/<título>_<id>.mp4` — `~/Downloads/X-Videos/` por padrão, mas configurável (veja abaixo)

### Codec: H.264 em vez de AV1

Os downloads são direcionados pra **H.264 (AVC1)**, porque arquivos AV1 não tocam direito em muitos players comuns, TVs e celulares mais antigos. O gatilho foi o XHamster: ele oferece **cada qualidade duas vezes** (ex.: `avc1.4d4015` e `av1` em 1080p, 720p, 480p…), e o seletor de qualidade listava a variante AV1 *antes* da gêmea AVC1 — o `FormatModal` pré-seleciona a primeira entrada, então o download padrão de um vídeo saía em AV1. Três mudanças (todas no `app.py`):

- **Seletor de qualidade** (`get_video_formats`): streams AV1 (`_is_av1`: vcodec começando com `av01`/`av1`) não são mais listados quando existe qualquer outra coisa, e a lista é ordenada por altura *e depois bitrate* (antes era só altura, o que mantinha a ordem original do site entre alturas iguais). A primeira entrada, pré-selecionada, agora é a melhor compatível — AVC1 1080p no vídeo de teste.
- **Download** (`download_task`): `format_sort: ["vcodec:h264"]`, pra que os seletores `"best"` / `"best[height<=N]/best"` usados pelo padrão do seletor e pela barra de download em lote preferam H.264 entre os candidatos. Um `format_id` explícito não é afetado, e um site que só tem streams que não são H.264 ainda baixa (nada é recusado nem transcodificado).
- **Player no navegador** (`/api/preview`): AV1 só é escolhido como último recurso — é a variante que engasga ou falha em celulares sem decodificador AV1.

Validado contra o site de verdade: no vídeo de teste do XHamster o seletor passou de 30 entradas com AV1 misturado pra 20 sem nenhuma, a entrada pré-selecionada é `avc1` 1080p, e um download real por `download_task` (`best[height<=240]/best`) foi examinado com `ffprobe` como `h264, High profile` num MP4. **Limites**: vídeos que já estão na biblioteca mantêm o codec com que foram salvos (nada é convertido retroativamente), e se um site algum dia oferecer *só* AV1 pra um vídeo ele ainda é baixado em AV1 — uma transcodificação com `ffmpeg` pra H.264 depois do download cobriria isso, mas custa CPU de verdade neste desktop, então ficou de fora a menos que apareça um caso assim.

### XHamster: as URLs de stream são cifradas, então o navegador as resolve

O XHamster parou de expor URLs reproduzíveis ao yt-dlp. Em `window.initials.xplayerSettings.sources` toda URL (HLS e standard) agora é um texto cifrado opaco — não mais o esquema hex + xorshift que o extrator do yt-dlp conhece — então o yt-dlp falha com `No video formats found!` em **todo** vídeo do XHamster, inclusive na versão mais nova (2026.12.6; atualizar o yt-dlp não resolve). A UI fazia parecer outro problema: o ramo genérico `extract_info() -> None` do `download_task` diz "Nenhum vídeo encontrado neste tweet", seja qual for o site.

Em vez de fazer engenharia reversa do JS ofuscado do player (que muda), o `_xh_prepare(url)` deixa o próprio player do site fazer a decifragem:

1. O Chrome headless (`_ss_driver`, o mesmo helper que X/xFree usam) abre a página do vídeo.
2. Ele consulta `performance.getEntriesByType('resource')` atrás do request `.m3u8` que o player faz para `xhcdn.com` (master playlist HLS, normalmente em ~2 s) e lê título / id / duração / thumbnail de `window.initials`.
3. A página carrega as versões AV1; o `.av1.mp4.m3u8` da URL é trocado por `.h264.mp4.m3u8` (checado com um GET → 200) para manter o padrão H.264 descrito acima.
4. `get_video_formats`, `download_task` e `/api/preview` passam esse m3u8 simples (com `Referer: https://xhamster.com/`) ao yt-dlp. Como o yt-dlp não vê mais a página, título/id são embutidos no template literal do nome do arquivo: `<título>_<id>.mp4`, mesmo formato de antes.

As URLs resolvidas ficam em cache por 10 minutos (o seletor de formato e o download seguinte compartilham uma só execução do navegador), no máximo 2 sessões de Chrome rodam ao mesmo tempo, e qualquer falha devolve `None` para que o caminho antigo de URL direta ainda seja tentado. Verificado ao vivo: lista de formatos (1080/480/240/144p), um download real (H.264 High + AAC, conferido com ffprobe) e o preview.

- **O H.264 se mantém nesse caminho**: toda qualidade oferecida vem da playlist `.h264`, então nenhum AV1 aparece. O yt-dlp enxerga uma playlist HLS simples e não informa `vcodec`, ou seja, o `_is_av1` não tem o que filtrar (e `format_sort: vcodec:h264` não faz nada) — a garantia vem da própria troca de URL. Se a checagem da troca não retornar 200, a URL AV1 é mantida e o download sai, silenciosamente, em AV1.
- **Status no upstream (verificado em 2026-12-09)**: a causa está na issue #18209 do yt-dlp (hex → base64 com tabela própria); a correção é o PR #18213, ainda aberto/sem merge, e não há release mais nova que a 2026.12.06. Testei o branch dele num venv isolado: a extração funciona e um download real saiu H.264 + AAC, mas a lista de formatos incha para ~36 entradas (duplicados `hls-X-0/1`, alguns sem altura, alguns AV1 — o filtro de AV1 já existente cobre estes). Não foi instalado no venv do serviço; quando um release oficial trouxer a correção, chamar o yt-dlp direto e deixar o navegador só como fallback.

### Pasta de Downloads

`DOWNLOAD_DIR` antes era uma constante calculada uma vez no import; agora é uma variável global do módulo que pode mudar em tempo de execução e persiste entre restarts — via `.download_dir`, um arquivo de texto simples do lado do `app.py`, lido no boot do mesmo jeito que o `.flask_secret_key` (caindo pro padrão `~/Downloads/X-Videos` — e criando ele — se nada nunca foi salvo, ou se o caminho salvo não estiver utilizável agora, ex: um pendrive desconectado no boot).

- `GET /api/settings/download-dir` devolve a pasta atual mais a padrão (assim a UI tem o que oferecer como opção "restaurar padrão" sem hardcodar isso de novo no frontend).
- `POST /api/settings/download-dir` com `{"path": "..."}` valida a nova pasta — `os.makedirs(path, exist_ok=True)` (cria se não existir, capturando um caminho montado-mas-somente-leitura ou genuinamente inválido como `OSError`), confirma que é realmente um diretório, e confirma `os.access(path, os.W_OK)` — antes de reatribuir a global `DOWNLOAD_DIR` e persistir a escolha. Qualquer uma dessas checagens falhando devolve uma mensagem de erro específica em vez de uma falha genérica.
- **Reatribuir a global já basta** — todo consumidor (`download_task` recebendo por argumento na thread, `/api/library`, o campo `disk` de uso de espaço, `_library_path`) lê `DOWNLOAD_DIR` como uma global comum no momento da chamada, não no import, então nada mais precisou mudar pra troca valer na hora pra qualquer coisa iniciada *depois* da mudança.
- **Não move nada**: trocar de pasta só muda onde os downloads novos caem e o que a Biblioteca/barra de uso de disco olham — os arquivos que já estavam na pasta antiga continuam exatamente onde estavam, só param de aparecer em "Meus Vídeos" até você trocar de volta.
- Frontend: o caminho da pasta de downloads no cabeçalho (antes só texto estático) agora é um botão — clicar nele abre o `DownloadDirModal`, um campo de texto livre pro caminho (não um seletor de pasta nativo, já que o servidor pode ser headless, sem desktop próprio pra navegar) com um atalho "usar padrão" e o mesmo aviso de que não move nada.

### Pausar, cancelar e retomar

O yt-dlp não tem "pausar" nativo. O truque: `FileDownloader._hook_progress()` do yt-dlp chama todo `progress_hook` registrado **sem nenhum `try/except` ao redor** — qualquer exceção que um hook levante propaga direto pra fora do `extract_info()`, sem ser capturada. O hook do `download_task()` checa um `threading.Event` por task (`_download_control[task_id]["stop"]`) em toda chamada; quando setado, ele levanta uma exceção, e os próprios blocos `except` do `download_task` distinguem *o motivo* via `_download_control[task_id]["action"]` (`"pause"` vs `"cancel"`, setado por `/api/download/pause/<tid>` / `/api/download/cancel/<tid>` logo antes de setar o evento):

- **Pausar** deixa o arquivo `.part` intocado no disco. **Retomar** não é nada além de chamar `/api/download/start` de novo com o mesmo `url`/`format_id` — como o `outtmpl` (`%(title)s_%(id)s.%(ext)s`) é determinístico, o yt-dlp cai exatamente no mesmo caminho de destino, encontra o `.part` existente, e continua via requisições HTTP Range usando o próprio comportamento padrão de resume (`continuedl=True`) — nenhum código de resume customizado foi necessário.
- **Cancelar** faz o mesmo sinal, mas o handler `except` remove o `.part` (e o `.ytdl`, no caso de downloads fragmentados) via `_remove_partial_files()`, usando o nome de arquivo exato que o hook reportou por último (`d["filename"]`) — não um glob no diretório inteiro, então o arquivo parcial de um download concorrente e não-relacionado nunca corre risco.
- Cancelar uma task **já pausada** (sem thread pra sinalizar — o `download_task` já retornou, `_download_control[tid]` foi removido no `finally`) é tratado como um branch separado em `/api/download/cancel/<tid>`: apaga o arquivo registrado em `download_progress[tid]["filename"]` direto, sem envolver sinalização nenhuma.

Controles de pausar/cancelar/retomar aparecem em todo lugar que mostra progresso de download — `FormatModal` (download único), `BulkProgressModal` (em lote) e `BgTray` (background) — cada um gerenciando seu próprio polling de forma independente, mas batendo nos mesmos três endpoints. `bgTasks`/`localStorage` (`scrapperx_bg_tasks`) agora também persistem `url`/`format_id`/`prog` por task (antes só `taskId`/`title`), que é o que torna um download pausado retomável mesmo depois de reabrir o navegador.

Validado com um teste em nível Python que simula o `yt_dlp.YoutubeDL` pra acionar o hook diretamente (sem rede real): pausar no meio do download preserva o `.part` e registra `url`/`format_id` pra retomar; cancelar no meio do download remove ele; cancelar uma task já pausada remove pelo caminho sem thread; e reinvocar `download_task` com o `url`/`format_id` de uma task pausada completa normalmente. Também validado de ponta a ponta pela UI real com o mesmo harness de render headless usado pro histórico de busca: iniciar um download, pausar (a barra de progresso e os botões mudam pro estado "Pausado"), retomar (dispara um `/api/download/start` novo e volta pra "Baixando"), e cancelar (mostra "Cancelado" na hora).

### Histórico de downloads duplicados (sobrevive a apagar o arquivo)

`download_history.db` (SQLite, ao lado do `app.py` — propositalmente *não* embaixo de `tempfile.gettempdir()`, já que o objetivo inteiro é lembrar que um vídeo já foi baixado muito depois do arquivo em si ter sido apagado, o que descarta qualquer lugar que se apague num reboot ou numa limpeza de `/tmp` do sistema operacional; veja a correção do vazamento de disco no `ROADMAP.pt-BR.md` pra entender por que isso não é hipotético aqui) registra toda download concluído por URL, junto com título, nome do arquivo e tamanho. É um histórico *append-only* (não uma linha por URL), então baixar a mesma URL de novo depois — inclusive uma segunda vez depois de apagar a primeira cópia — continua totalmente registrado em vez de sobrescrever silenciosamente a entrada anterior.

`/api/download/start` checa esse histórico por URL antes de fazer qualquer coisa; se tiver uma correspondência, devolve `{"already_downloaded": true, "info": {...}}` em vez de começar um download novo, a menos que a requisição inclua explicitamente `"force": true`. Nada fica bloqueado pra sempre automaticamente — o `FormatModal` mostra o título/tamanho/data registrados e um botão "Baixar mesmo assim" que repete a mesma chamada com `force:true`; o `BulkProgressModal` faz o mesmo por item (identificado pelo índice no array em vez do `taskId`, já que um item "já baixado" que nunca chegou a começar não tem task nenhuma ainda — vários poderiam colidir numa chave `null` do contrário). Resultados de busca também são marcados: `_mark_downloaded(results)` roda uma única query em lote `WHERE url IN (...)` (não uma consulta por resultado) em todo ponto em que `/api/search`/`/api/search/more` devolve resultados, adicionando `already_downloaded: bool` a cada item — o `VideoCard` mostra uma badge pequena "✓ Já baixado" quando setado. Como `/api/search/start_all` reaproveita a mesma view `search()` por dentro (veja [Busca em Background](#busca-em-background)), os resultados agregados ganham a mesma marcação automaticamente, sem código extra.

O `download_task()` registra o histórico na conclusão — depois de confirmar que o arquivo existe no disco, lê o tamanho real com `os.path.getsize()` e insere `(url, título, nome_do_arquivo, tamanho_em_bytes, baixado_em)`. Uma conexão `sqlite3.connect()` nova a cada chamada (não uma conexão compartilhada) é o padrão seguro aqui, já que o gunicorn roda 4 threads de requisição (`--worker-class gthread`) e conexões sqlite3 não são seguras pra compartilhar entre threads por padrão.

Validado com um teste Python cobrindo: uma download registrado é encontrado por busca de URL e persiste independente do arquivo ainda existir no disco; uma URL sem histórico devolve `None`/inicia normalmente; a busca em lote usada pra marcar resultados de busca devolve exatamente as URLs correspondentes; `/api/download/start` bloqueia uma duplicata conhecida por padrão e prossegue com `force:true`; e o caminho real de conclusão do `download_task` (com um `yt_dlp.YoutubeDL` simulado, sem rede real) registra o título e tamanho reais do arquivo. Também validado pela UI: um resultado de busca mostra a badge "já baixado", abrir o modal de download e iniciar um download mostra o aviso com o tamanho registrado em vez de baixar, e "Baixar mesmo assim" repete com `force:true` e prossegue normalmente.

### Preview na biblioteca

Cada card em "Meus Vídeos" antes mostrava só um ícone de play estático num fundo vazio — nenhuma indicação de qual vídeo era sem abrir ele. O `LibraryCard` agora renderiza um `<video preload="metadata">` apontando direto pro `/api/library/video/<name>` (o mesmo endpoint de streaming com suporte a range requests que o `PlayerModal` em tela cheia já usava) — só o `preload="metadata"` já faz o navegador exibir o primeiro frame como thumbnail estática sem baixar o arquivo inteiro, mesmo antes de qualquer interação, e passar o mouse por cima toca o vídeo (mudo, em loop) pra um preview de verdade. Diferente do fluxo de preview remoto do `VideoCard`, que precisa de um round-trip `POST /api/preview` pra resolver uma URL reproduzível de um vídeo hospedado no site de outra pessoa, o arquivo de um item da biblioteca já *é* a URL reproduzível direta, então não tem requisição extra nenhuma envolvida.

Validado com um teste de render headless (o jsdom não implementa decodificação real de mídia, então `HTMLMediaElement.prototype.play`/`pause` são espionados em vez de exercitados de verdade): cada card da biblioteca renderiza um `<video>` apontando pra URL de streaming correta, passar o mouse por cima chama `.play()`, e tirar o mouse chama `.pause()`.

### Espaço livre em disco na Biblioteca

`GET /api/library` agora também devolve um campo `disk` — `shutil.disk_usage(DOWNLOAD_DIR)` convertido pra GB (total/usado/livre) mais um `free_pct` — calculado pro sistema de arquivos que de fato guarda `DOWNLOAD_DIR`, não o sistema de arquivos raiz do servidor, então continua correto mesmo se os downloads ficarem num mount separado (um HD externo, um volume bind-mounted, etc). O `DiskUsageBar` renderiza isso como uma barrinha de uso acima da grade de vídeos em "Meus Vídeos" — aparece também nos estados de carregando/vazio, não só depois que já tem vídeo, já que espaço livre baixo é exatamente o tipo de coisa que vale a pena ver antes mesmo de ter baixado alguma coisa. A barra fica âmbar abaixo de 20% livre e vermelha abaixo de 10%, como aviso antecipado de pouco espaço.

### Pornhub precisa de impersonation de TLS
O extrator nativo do yt-dlp para Pornhub leva `403 Forbidden` ao baixar a página do vídeo — é um bloqueio por *fingerprint* de TLS (JA3/JA4), não por headers HTTP (confirmado: os mesmos headers via `requests` puro funcionam normalmente, só a stack de rede do yt-dlp é bloqueada). A correção é fazer o yt-dlp imitar o handshake TLS de um Chrome real via `curl_cffi`:
- `setup.sh` instala `curl_cffi` (fixado em `>=0.10,<0.15` — a v0.15 quebra a API que o yt-dlp `2026.03.17` espera)
- `build_ydl_opts(extra, url)` detecta URLs de `pornhub.com` e injeta `impersonate=ImpersonateTarget.from_str("chrome")` (a API Python do yt-dlp exige o objeto `ImpersonateTarget`, diferente do `--impersonate chrome` da CLI que aceita string)
- Aplica-se a `/api/formats`, `/api/download/start` e `/api/preview`

---

## Fluxo de Sessão Selenium

```
POST /api/search
  └─ _ss_close()           # encerra sessão anterior
  └─ _ss_driver()          # cria Chrome headless
  └─ _ss_inject_cookies()  # injeta cookies via CDP
  └─ navega para a URL
  └─ _ss_fetch_page()      # parseia artigos visíveis, scrolla se necessário
  └─ armazena driver em _SS{}

POST /api/search/more
  └─ verifica _SS["id"] e timeout
  └─ _ss_fetch_page()      # continua de onde parou
```

A Home e a Busca do xFree usam o mesmo padrão de sessão (sem cookies, sem X):

```
POST /api/search  (platform=xfree, category=straight|gay|trans|all)
  └─ _xf_close()           # encerra sessão anterior
  └─ _ss_driver()          # cria Chrome headless (reaproveitado do X)
  └─ navega para /, /gay, /trans ou /all      # define a categoria (estado Vuex)
  └─ se houver query: digita no input[name=q] da própria página e envia Enter
  └─ _xf_fetch_page()      # parseia wall__item visíveis, scrolla se necessário
  └─ armazena driver em _XF_SS{}

POST /api/search/more
  └─ verifica _XF_SS["id"] e timeout
  └─ _xf_fetch_page()      # continua de onde parou
```

A sessão é encerrada automaticamente pelo `atexit` quando o servidor para.

### Limpeza robusta de processos travados (`_hard_kill_driver`)

Quando o Chrome/chromedriver de uma sessão crasha sozinho (`tab crashed`, `Connection refused` no `_ss_fetch_page`/`_xf_fetch_page`), `driver.quit()` não adianta — ele precisa de uma conexão WebDriver funcionando pra pedir ao Chrome que feche, e é exatamente essa conexão que está quebrada. Sem tratamento, a árvore inteira de processos (chromedriver + Chrome + zygote/gpu/renderer) fica órfã rodando pra sempre — **~1-1.5 GB de RAM por sessão travada** (foi encontrada uma sessão órfã de ~15h consumindo a memória do servidor até quase estourar o swap).

`_ss_close()`/`_xf_close()` agora chamam `_hard_kill_driver()`, que:
1. Tenta `driver.quit()` normalmente (melhor esforço)
2. Mata o processo do chromedriver direto por PID (`drv.service.process.pid`)
3. Varre **todos** os processos do sistema procurando o `--user-data-dir` único daquela sessão (tag salva em `drv._user_data_dir` na criação, em `_ss_driver()`) e mata qualquer processo cujo cmdline contenha esse caminho

O passo 3 existe porque testar um walk pai→filho (`psutil.Process(pid).children()`) **não funciona** quando o chromedriver já está morto: os processos filhos são reparentados imediatamente (para fora da árvore do chromedriver morto), então perguntar "quais são os filhos desse PID" depois do crash não encontra nada — confirmado simulando o crash e testando (0 de 9 processos órfãos mortos com o walk; 9 de 9 mortos com a varredura por `--user-data-dir`). Não usa `killpg` — o chromedriver compartilha o grupo de processos do próprio Gunicorn, e matar o grupo derrubaria o servidor junto.

### Retry automático em crashes transientes do navegador

Os mesmos erros `tab crashed`/`Connection refused` acima não só vazam processos — sem retry, eles também aparecem como uma exceção Python crua direto pro usuário, no meio do que quer que ele estivesse fazendo quando o Chrome morreu. `_x_open_session()`/`_xf_open_session()` (X e xFree respectivamente) extraem o fluxo de "criar uma sessão do Chrome, logar / escolher categoria, esperar o conteúdo" pra fora dos route handlers, pra poder ser reaproveitado por:

- **Uma busca nova** (`/api/search`): envolvida num loop de até `_BROWSER_RETRY_ATTEMPTS` (2) tentativas — numa falha transiente, a sessão morta é limpa (`_ss_close()`/`_xf_close()`, que agora também roda `_hard_kill_driver()`) e o fluxo inteiro tenta de novo do zero com uma instância nova do Chrome.
- **"Carregar mais"** (`/api/search/more`): um crash no meio do scroll não dá pra simplesmente repetir a mesma chamada (o driver já era), então em vez disso a sessão é **reaberta** pra mesma busca (mesma URL/tipo pro X; mesma categoria/query pro xFree) e retomada — `seen_ids` e `scroll_count` são levados pra sessão nova antes, então a busca retomada naturalmente pula tudo que já foi mostrado em vez de devolver duplicatas.

`_is_transient_browser_error()` compara a mensagem da exceção com assinaturas de crash conhecidas (`connection refused`, `tab crashed`, `errno 5`, `invalid session id`, etc.) — só essas são retentadas; um `TimeoutException` do Selenium genuinamente não encontrando resultados (ou a X pedindo login de novo) levanta `_NoResultsError` em vez disso e nunca é retentado, já que tentar de novo não mudaria esse resultado. Validado simulando `_xf_open_session`/`_x_open_session`/`_ss_fetch_page`/`_xf_fetch_page` falhando uma vez com as strings de erro exatas vistas em produção, confirmando: o retry dispara exatamente uma vez, erros não-transientes falham na hora sem tentar de novo, e uma retomada de "carregar mais" preserva corretamente `seen_ids`/`category`/`query` (ou `url`/`type` pro X) na sessão reaberta.

O próprio `_x_open_session()`/`_xf_open_session()` vazava o driver que ele mesmo cria em qualquer falha que não fosse aquele único caminho de `TimeoutException` tratado explicitamente — um crash no meio da abertura (ex.: `invalid session id: session deleted as the browser has closed the connection`, visto ao vivo em produção) fazia com que a variável `driver` do chamador nunca fosse atribuída, então a limpeza usual do chamador (`if driver: driver.quit()`) virava um no-op, e o processo `chromedriver` órfão ficava pra trás (até o watchdog abaixo eventualmente pegá-lo, até 15 min depois). As duas funções agora envolvem o corpo inteiro num `try/except Exception: driver.quit(); raise`, então qualquer falha durante a abertura da sessão mata o driver na hora, antes da exceção chegar no chamador.

Essa máquina é o desktop pessoal do usuário, não um servidor dedicado — VSCode, uma janela do Chrome pessoal, MariaDB e o shell do desktop competem pela mesma RAM que as sessões headless do Chrome do scrapperx, e o swap foi visto completamente cheio. Sob esse tipo de pressão, um `tab crashed` pode acontecer tanto na primeira tentativa quanto na retentativa imediata, segundos depois — os logs reais de produção mostraram exatamente isso (X e xFree travando na tentativa 2/2 dentro do mesmo minuto). Duas mudanças resolvem isso: `_BROWSER_RETRY_ATTEMPTS` subiu de 2 pra 3, e toda retentativa (busca nova e retomada de "carregar mais") agora faz `time.sleep(2)` antes, dando uma chance de um pico momentâneo de memória/CPU passar antes de subir outra instância do Chrome.

Um backoff fixo de 2s ainda não bastava pra uma contenção mais longa: os logs de produção depois mostraram três buscas separadas (X, X de novo, xFree) esgotando as 3 tentativas dentro de uma janela de ~40s antes de se recuperar sozinhas, e uma aba do Chrome pessoal foi flagrada consumindo ~32% de CPU continuamente por 3,6h em segundo plano — contenção real e sustentada, não um pico isolado. O backoff agora é escalonado (3s → 6s → 9s entre tentativas) e `_BROWSER_RETRY_ATTEMPTS` subiu de 3 pra 4, dando até ~25-30s de janela total de retry pra sobreviver a uma contenção mais longa antes de desistir.

### Self-heal: reinício do worker depois que as tentativas se esgotam

Mesmo com 4 tentativas escalonadas, uma contenção sustentada ainda pode esgotar todas elas — nesse ponto, `_self_heal_restart()` faz mais uma coisa além de só mostrar o erro: manda `SIGTERM` pro próprio processo worker (`os.kill(os.getpid(), signal.SIGTERM)`). Esse é exatamente o mecanismo que a reciclagem de workers do `--max-requests` do próprio gunicorn usa internamente, então é um comportamento padrão e bem suportado, não um hack — o worker termina qualquer resposta em andamento, sai, e o arbiter do gunicorn (um processo separado, sempre vivo — confirmado via `ps`: arbiter e worker são pai/filho) sobe um novo na hora pra substituí-lo. O app roda sob uma unidade `systemd` (`Type=simple`, `Restart=always`) que rastreia o PID do *arbiter* via `exec gunicorn ...` no `start.sh`, não o do worker — então isso é totalmente transparente pro systemd, que nem percebe que um reinício em nível de worker aconteceu.

Pulado inteiramente se houver um download em andamento (`download_progress` tem alguma entrada com `status == "downloading"`) — `download_task()` roda como uma thread em background dentro desse mesmo processo worker e seria morta junto com ele. Antes de reiniciar, também roda `_ss_close()`, `_xf_close()` e `_watchdog_sweep()` pra uma limpeza best-effort de qualquer sessão rastreada ou chromedriver órfão.

**Ressalva importante**: isso não corrige a causa raiz de crashes por contenção (ex.: outro processo na máquina consumindo CPU) — reiniciar o worker do scrapperx não tem efeito nenhum numa aba do Chrome ou processo do VSCode não relacionados. Só garante que o estado interno do scrapperx fica limpo mais rápido do que o watchdog (até 120s depois) conseguiria, logo depois de um padrão de crash forte o bastante pra esgotar todas as tentativas. Validado simulando `os.kill` e alternando `download_progress`: confirmado que o reinício é pulado enquanto um download está ativo, e prossegue (chamando `os.kill` com `SIGTERM`) quando não há nenhum.

### Correção crítica: toda sessão do Chrome vazava seu diretório de perfil no disco

Investigando por que os crashes continuavam mesmo depois de tudo isso, o `/tmp` foi encontrado completamente cheio (7.3 GB, 100% de uso). Causa raiz: `_ss_driver()` cria um diretório único (`tempfile.mkdtemp()`) como `--user-data-dir` de cada sessão, mas **nenhum caminho de limpeza jamais o apagava** — nem `_ss_close()`, nem `_hard_kill_driver()`, nem o watchdog. O Chrome só limpa sozinho um diretório de perfil que ele mesmo cria; um fornecido via `--user-data-dir` nunca é tocado. Toda busca que esse app já rodou vazou um desses diretórios permanentemente — encontrados ~27 restantes (2 MB–870 MB cada) ao inspecionar o `/tmp` diretamente. Com o disco cheio, qualquer sessão *nova* do Chrome falha ao gravar seu perfil e trava na hora — muito provavelmente a causa real (ou pelo menos uma causa relevante) por trás do padrão de "tab crashed" perseguido nas seções acima, não só contenção externa de CPU.

Corrigido em todos os níveis: `_hard_kill_driver()` agora faz `shutil.rmtree()` no `--user-data-dir` marcado depois de matar a árvore de processos; a varredura de órfãos do watchdog extrai e remove o `--user-data-dir` do processo Chrome filho de cada chromedriver órfão encontrado antes de seguir adiante; todo `driver.quit()` avulso que restava nos caminhos de limpeza-em-falha do `/api/search` foi trocado por `_hard_kill_driver()`, pra também limpar o diretório em vez de só encerrar a sessão do WebDriver. Também removido `_selenium_search()`/`search_x_videos()` — um segundo caminho de busca do X, morto (não referenciado por nenhuma rota ativa), que montava seu próprio `--user-data-dir` inline e vazava completamente fora do alcance do `_hard_kill_driver`. Validado com três testes: `_hard_kill_driver` remove um diretório marcado, um crash simulado dentro de `_x_open_session` não deixa nada pra trás, e a varredura de órfãos do watchdog limpa um processo real gerado carregando um argumento `--user-data-dir`.

### Watchdog em background pros casos que a limpeza reativa não alcança

Retry e `_hard_kill_driver` só rodam quando um request handler de fato percebe que algo deu errado — nenhum dos dois ajuda se nenhuma requisição nova chegar pra sessão morta. Dois buracos reais:

- Um usuário inicia uma busca e depois só fecha a aba sem nunca mais chamar "carregar mais" — essa sessão do Chrome ficaria ociosa pra sempre; nada reconfere `_SS_TIMEOUT`/`_XF_SS_TIMEOUT` de forma reativa, a menos que uma requisição *nova* aconteça de referenciar aquele ID de sessão.
- O próprio processo do servidor é morto (`kill -9`, OOM) — o `_SS`/`_XF_SS` do processo seguinte começa vazio, sem ideia nenhuma de que a árvore antiga do chromedriver/Chrome ainda existe. É exatamente o vazamento de ~15h/~1.5GB que motivou o `_hard_kill_driver` em primeiro lugar, só que por um gatilho diferente (o próprio estado de rastreamento se perdeu, não um crash pro qual `_ss_close()` é chamado).

`_watchdog_sweep()` roda numa thread daemon (`_watchdog_loop`, a cada `_WATCHDOG_INTERVAL` = 120s, iniciada uma vez na importação do módulo) e faz duas coisas independentes: encerra `_SS`/`_XF_SS` se estiverem rastreadas mas ociosas além do timeout (mesmos `_ss_close()`/`_xf_close()` usados em todo o resto do código), e separadamente varre **todos** os processos `chromedriver` do sistema — matando (com seus filhos) qualquer um que não esteja sustentando uma sessão atualmente rastreada e que já esteja rodando há mais de `_WATCHDOG_ORPHAN_AGE` (900s, generosamente mais que qualquer navegação real leva, então nada legítimo fica "não-rastreado" por tanto tempo). Validado contra processos `chromedriver` reais de verdade: um rastreado sobreviveu a uma varredura com a checagem de idade forçada a disparar em tudo, um não-rastreado não sobreviveu — e na mesma execução também pegou e matou um `chromedriver` genuinamente órfão que tinha sobrado de um teste anterior, confirmando que a varredura funciona contra vazamentos reais, não só o caso sintético.

### Revalidação periódica dos cookies do X

Antes disso, `session_state["logged_in"]` só era (re)conferida no boot do servidor e quando o usuário clicava manualmente em "Validar" — se a sessão do X expirasse com o servidor rodando (o caso comum, já que restarts são raros), o app continuava achando que estava logado até uma busca ou upload de verdade bater num erro cru da API do X (foi isso que causou o incidente anterior do `"Failed to authenticate. API Error: 401 OAuth access token has expired."` chegando pro usuário em vez da tela de reautenticação).

`_cookie_revalidate_check()` roda de novo o mesmo `validate_cookies()` usado no boot/"Validar" e sincroniza `session_state["logged_in"]` com o resultado nos dois sentidos, chamada a cada `_COOKIE_REVALIDATE_INTERVAL` (1800s / 30 min — cookies não expiram rápido o bastante pra justificar bater na API da X com mais frequência) pela sua própria thread daemon (`_cookie_revalidate_loop`), independente do watchdog de processos acima, então uma checagem de cookie lenta nunca atrasa ele. Não faz nada se ainda não existe arquivo de cookies, e engole erros de rede sem mexer no estado existente (uma falha transiente ao *checar* não é evidência de que a sessão está de fato inválida). Validado com 4 casos: sem arquivo de cookies (não faz nada), sessão expirada (vira `True → False`), sessão válida de novo (vira `False → True`), e erro de rede durante a checagem (não trava, deixa o estado intocado).

### Alerta quando um scraper para de retornar resultados silenciosamente

Uma exceção (erro de rede, erro de parse do HTML, crash do Selenium) já aparece na hora como mensagem de erro pro usuário — isso não é um buraco. O caso perigoso é o *silencioso*: a requisição "funciona" (200 OK, sem exceção) mas o parser não extrai nada, porque o site alvo mudou o formato do HTML/JSON por baixo de um seletor ou caminho de chave frágil. Uma única busca com zero resultados é normal (uma query rara, uma página momentaneamente vazia); várias **seguidas num endpoint que deveria confiavelmente ter conteúdo** é o sinal real de que algo quebrou.

`_record_scraper_outcome(platform, got_results, context)` rastreia uma sequência de resultados-zero consecutivos por plataforma em `_SCRAPER_HEALTH`, chamada em todo caminho de busca nova no `/api/search` (não no `/api/search/more` — paginação já tem sua própria semântica de "finished"/"has_more" que só adicionaria ruído aqui). Qualquer chamada com `got_results=True` zera a sequência daquela plataforma. Propositalmente restrito a **chamadas de home/categoria, não buscas por palavra-chave** — uma palavra-chave rara pode legitimamente dar zero com um parser 100% funcional, mas uma página inicial de categoria ou o próprio feed de uma conta ativa deveria sempre ter conteúdo:

- **xHamster / XVideos / Pornhub**: só é registrado quando `query` está vazia (navegação em home/categoria).
- **X**: só é registrado pra `type in ("home", "following")`, e exclui explicitamente o caso "X solicitou login" do `_NoResultsError` — isso é um problema de autenticação, não evidência de que a lógica de parsing de tweets quebrou.
- **xFree**: todo `_NoResultsError` conta — o xFree não tem tela de login, então uma página de categoria renderizando com zero elementos `.wall__item` não tem explicação legítima além de algo estar quebrado.

Quando a sequência de uma plataforma chega em `_SCRAPER_ZERO_ALERT_THRESHOLD` (5), loga uma linha `[PARSER-ALERT]` bem marcada (fácil de `grep` nos logs) — depois fica quieta até a sequência crescer mais `_SCRAPER_ZERO_ALERT_REPEAT` (10) falhas antes de alertar de novo, então um scraper que fica quebrado por horas não inunda o log a cada chamada, mas também não é esquecido. A mensagem propositalmente não assume um diagnóstico único ("parser quebrou" vs "site fora do ar") — os dois produzem o mesmo sintoma daqui, e o trabalho do alerta é só sinalizar "vai olhar", não adivinhar qual dos dois é.

Validado com 6 casos: nenhum alerta abaixo do limite, exatamente um alerta dispara no instante em que a sequência chega em 5, nenhum alerta repetido entre 5 e 15, um alerta repetido dispara exatamente em 15, um sucesso zera a sequência de modo que uma falha posterior precisa de 5 novas pra alertar de novo, e as plataformas são rastreadas de forma totalmente independente umas das outras.
