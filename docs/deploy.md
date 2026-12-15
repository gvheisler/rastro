# Deploy em um servidor

Passo a passo para colocar o Rastro em um link público, em uma VPS (servidor virtual) com Docker Compose. Tempo e custo dependem do provedor; não há nada aqui específico de um deles.

O que fica no servidor:

```
navegador -> caddy (portas 80 e 443, HTTPS) -> app (Streamlit) -> db (Postgres)
                                                  |
                                                  +-> API do provedor do modelo
```

Só o Caddy tem portas abertas. O banco não publica porta e fica em uma rede sem saída para a internet. O app não recebe a senha do dono do banco: ele usa dois usuários restritos, um que só lê os dados (`rastro_ro`) e um que só grava acessos e métricas (`rastro_app`). A senha do dono vai apenas para o serviço `admin`, que roda comandos avulsos e termina.

Os comandos marcados com **(sua máquina)** rodam no computador onde o projeto já funciona. Os demais rodam no servidor.

## 1. Criar a VPS

- Ubuntu 24.04, 2 vCPU, 4 GB de memória, 40 GB de disco. Não precisa de GPU: os modelos rodam nas APIs dos provedores.
- Cadastre sua chave SSH na criação. Se não tiver uma, crie com `ssh-keygen -t ed25519` **(sua máquina)**.
- Anote o IPv4 do servidor. Nos exemplos ele é `203.0.113.10`.

Entre como root, crie um usuário e copie a chave para ele:

```
ssh root@203.0.113.10
adduser deploy
usermod -aG sudo deploy
rsync --archive --chown=deploy:deploy ~/.ssh /home/deploy
```

Abra outro terminal e confirme que `ssh deploy@203.0.113.10` funciona antes de continuar. Depois, já como `deploy`, desligue o login por senha e o login de root:

```
printf 'PasswordAuthentication no\nPermitRootLogin no\n' | sudo tee /etc/ssh/sshd_config.d/00-rastro.conf
sudo systemctl restart ssh
sudo apt update && sudo apt upgrade -y && sudo apt install -y git make
```

## 2. Instalar o Docker

Use o repositório oficial. O Docker do snap não serve: ele não inicia containers com a opção `no-new-privileges`, usada aqui.

```
sudo apt install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources <<SOURCES
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
SOURCES
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker deploy
```

Saia e entre de novo no SSH para o grupo valer. Confira com `docker run --rm hello-world`. Quem está no grupo `docker` tem, na prática, acesso de root ao servidor.

Instruções de origem: [docs.docker.com/engine/install/ubuntu](https://docs.docker.com/engine/install/ubuntu/).

## 3. Firewall

Libere só SSH, HTTP e HTTPS:

```
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status
```

Se o provedor tiver um firewall no painel, crie as mesmas três regras lá. Isso é importante porque **portas publicadas pelo Docker não passam pelo ufw**. Neste projeto só as portas 80 e 443 são publicadas; não acrescente `ports:` ao banco.

A porta 80 precisa ficar aberta: o Caddy a usa para emitir o certificado e para redirecionar ao HTTPS.

## 4. Endereço

Escolha uma opção:

- **Domínio próprio (preferível).** Crie um registro `A` apontando para o IPv4 do servidor, por exemplo `rastro.seudominio.com.br`. Não crie registro `AAAA`: com IPv6 o app veria todos os visitantes com o mesmo endereço, e o bloqueio por tentativas de login de um atingiria os outros.
- **Sem domínio.** Use o IP com hífens no lugar dos pontos, seguido de `.sslip.io`: `203-0-113-10.sslip.io`. Não exige cadastro. O limite de certificados é dividido com todos os usuários do serviço, então a emissão pode falhar; nesse caso, use um domínio.

Confirme que o nome responde com o IP do servidor antes de subir o Caddy:

```
getent ahostsv4 203-0-113-10.sslip.io
```

## 5. Baixar o código

```
git clone https://github.com/gvheisler/rastro.git
cd rastro
```

Se o repositório for privado, crie uma chave só de leitura para o servidor: rode `ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519 -N ''`, cadastre o conteúdo de `~/.ssh/id_ed25519.pub` no GitHub em Settings > Deploy keys (sem permissão de escrita) e clone com `git clone git@github.com:gvheisler/rastro.git`.

Todos os comandos daqui em diante rodam dentro da pasta `rastro`.

## 6. Construir a imagem

```
make image
docker run --rm rastro:latest rastro --help
```

## 7. Criar o .env de produção

Não copie o `.env` da sua máquina. Este bloco cria um novo, com senhas aleatórias e leitura permitida só para você. Troque o valor de `RASTRO_DOMAIN` antes de rodar:

```
(umask 077; cat > .env <<ENV
COMPOSE_FILE=compose.prod.yml
RASTRO_DOMAIN=203-0-113-10.sslip.io

POSTGRES_USER=rastro
POSTGRES_DB=rastro
POSTGRES_PASSWORD=$(openssl rand -hex 24)
READONLY_PASSWORD=$(openssl rand -hex 24)
APP_DB_PASSWORD=$(openssl rand -hex 24)

OPENAI_API_KEY=
ANTHROPIC_API_KEY=
OPENROUTER_API_KEY=
OLLAMA_BASE_URL=

RASTRO_DEFAULT_MODEL=
RASTRO_USER_MODELS=

RASTRO_ADMIN_USER=admin
RASTRO_ADMIN_PASSWORD_HASH=
RASTRO_GUEST_USER=convidado
RASTRO_GUEST_PASSWORD_HASH=

RASTRO_USER_DAILY_QUESTIONS=30
RASTRO_DAILY_BUDGET_USD=5
ENV
)
chmod 600 .env
```

`COMPOSE_FILE` faz com que `docker compose` use o arquivo de produção neste servidor sem precisar de `-f`.

Gere um hash para cada conta. O comando pede a senha e mostra o hash; a senha em si não é guardada:

```
docker run --rm -it rastro:latest rastro hash-password
```

Use senhas longas e diferentes para admin e convidado. `openssl rand -base64 18` gera uma boa.

Abra o arquivo com `nano .env` e preencha os hashes, as chaves dos provedores que vai usar e os modelos. **Coloque os hashes entre aspas simples**:

```
RASTRO_ADMIN_PASSWORD_HASH='cole-o-hash-aqui'
```

Sem as aspas, o Compose trata cada `$` do hash como início de uma variável, o valor chega cortado e o login falha. O sinal disso é o aviso `The "..." variable is not set` ao rodar qualquer comando do Compose.

As demais opções estão em [`.env.example`](../.env.example). O `compose.prod.yml` fixa as que não devem mudar em produção: login obrigatório, endereço real do visitante lido do Caddy e log em arquivo desligado.

## 8. Levar os dados

O jeito testado é copiar as tabelas prontas da sua máquina. Só o esquema `mart` é copiado (cerca de 1 MB compactado). O esquema `app`, com acessos e perguntas, fica de fora de propósito.

**(sua máquina)**

```
make dump
scp rastro.dump deploy@203.0.113.10:rastro/
```

No servidor:

```
make restore
```

O `restore` sobe o banco, troca o `mart` em uma única transação, cria o esquema `app` e os dois usuários restritos. Pode ser repetido quando os dados mudarem: ele não apaga os acessos e as métricas já gravados.

`rastro check` não funciona depois do `restore`, porque compara o `mart` com camadas que não são copiadas. Rode `make check` na sua máquina antes do `make dump`.

## 9. Subir

```
make prod-up
docker compose ps
```

`db` e `app` devem aparecer como `healthy`. O certificado sai em geral em menos de um minuto. Se o navegador reclamar, veja `docker compose logs caddy`.

## 10. Testar

Os modelos respondem com as chaves configuradas?

```
docker compose exec app rastro models --ping
```

O site está no ar? **(sua máquina)**

```
curl -I https://203-0-113-10.sslip.io
nc -vz -w 3 203.0.113.10 5432
```

O primeiro deve devolver `200` com o cabeçalho `strict-transport-security`. O segundo deve falhar, porque a porta do banco não está aberta.

No navegador, em uma janela anônima:

1. A página pede login. Uma senha errada é recusada.
2. Entre como convidado, responda ao aviso sobre salvar perguntas e faça uma pergunta.
3. O convidado vê só os modelos liberados e não vê a área de administração.
4. Entre como admin e confira que o acesso e a pergunta foram registrados, e com qual IP. Deve ser o seu IP público, não um `172.x.x.x`.
5. Repita o login pelo celular, na rede móvel.

Só então envie o link.

## Operação

### Ver o que está acontecendo

```
docker compose ps
docker compose logs -f app
docker stats --no-stream
```

Erros do app aparecem no log; o navegador mostra só uma mensagem genérica.

### Mudar uma configuração

Edite o `.env` e rode `docker compose up -d`. `docker compose restart` não lê o `.env` de novo. Depois de alterar o `Caddyfile`, rode `docker compose up -d --force-recreate caddy`.

### Atualizar para uma versão nova

```
make prod-backup
docker tag rastro:latest rastro:previous
git rev-parse --short HEAD          # anote, para poder voltar
git pull
make prod-up
docker compose run --rm admin init-app
```

A atualização derruba as sessões abertas por alguns segundos. Evite fazer durante a apresentação. O `init-app` pode ser repetido e cria o que a versão nova tiver acrescentado ao esquema `app`.

### Voltar para a versão anterior

```
RASTRO_TAG=previous docker compose up -d --no-build app
```

Isso volta o código do app em segundos. Para ficar nessa versão, volte também os arquivos com `git checkout` no commit anotado e rode `make prod-up`. Uma alteração no banco não é desfeita; se for preciso, restaure o backup.

### Backup

Os dados públicos podem ser gerados de novo. Os acessos, perguntas e métricas, não:

```
make prod-backup
```

O arquivo vai para `backups/`. Ele tem endereços IP e perguntas de pessoas: guarde em local privado, não envie por canais públicos e apague quando não precisar mais. Copie para fora do servidor com `scp deploy@203.0.113.10:rastro/backups/app-*.dump .` **(sua máquina)**. Para um backup diário às 4h, acrescente com `crontab -e`:

```
0 4 * * * cd $HOME/rastro && make prod-backup >> $HOME/rastro-backup.log 2>&1
```

Guarde também uma cópia do `.env` em um gerenciador de senhas.

Para restaurar um backup (substitui o que está no esquema `app`):

```
docker compose cp backups/app-AAAAMMDD-HHMMSS.dump db:/tmp/app.dump
docker compose exec db sh -c 'pg_restore --clean --if-exists --no-owner --no-acl --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB" /tmp/app.dump && rm /tmp/app.dump'
docker compose run --rm admin grants
```

### Trocar chaves e senhas

| O que | Como |
| --- | --- |
| Chave de um provedor | Crie a nova no console do provedor, troque no `.env`, rode `docker compose up -d`, teste com `rastro models --ping` e só então revogue a antiga. |
| Senha de admin ou convidado | Gere outro hash (passo 7), troque no `.env` e rode `docker compose up -d`. Isso reinicia o app e encerra as sessões. |
| `READONLY_PASSWORD`, `APP_DB_PASSWORD` | Troque no `.env`, rode `docker compose run --rm admin grants` e depois `docker compose up -d`. |
| `POSTGRES_PASSWORD` | Trocar só no `.env` não basta: o Postgres usa essa variável apenas ao criar o banco. Rode `docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\password"'`, digite a senha nova, coloque a mesma no `.env` e rode `docker compose up -d`. |

Se uma chave vazar, revogue primeiro no console do provedor e depois cuide do resto.

### Desligar

`make prod-down` para tudo e mantém os dados e os certificados. Não use `docker compose down -v`: o `-v` apaga o banco.

## Segurança: conferir antes de enviar o link

- [ ] `.env` com permissão `600` (`stat -c %a .env`) e fora do git (`git status` não o mostra).
- [ ] Senhas do banco geradas no servidor, diferentes das de desenvolvimento.
- [ ] Senhas de admin e convidado longas e diferentes. A de admin não foi enviada a ninguém.
- [ ] Chaves de API criadas só para este projeto, uma por provedor, para poder revogar sem afetar o resto.
- [ ] **Limite de gasto em cada provedor.** O teto do app (`RASTRO_DAILY_BUDGET_USD`) é a primeira barreira; o limite no provedor vale mesmo se o app falhar ou a chave vazar.
  - OpenAI: crie um projeto só para o Rastro. Em Project settings > Limits, defina o valor e ligue "Enforce a hard limit". Sem essa opção, o valor não bloqueia nada. O bloqueio não é instantâneo e o gasto pode passar um pouco do limite ([documentação](https://developers.openai.com/api/docs/guides/spend-limits)).
  - Claude: crie um workspace para o Rastro e gere a chave nele. Em [Spend limits](https://platform.claude.com/spending/spend-limits), escolha o workspace e defina o limite mensal ([documentação](https://platform.claude.com/docs/en/manage-claude/workspaces#setting-workspace-limits)).
  - OpenRouter: em Settings do workspace, seção Budgets, defina um limite diário e um mensal ([documentação](https://openrouter.ai/docs/guides/features/workspaces/workspace-budgets)).
  - Se o provedor usa créditos pré-pagos, deixe a recarga automática desligada.
- [ ] `docker compose ps` mostra portas publicadas só no `caddy`.
- [ ] Login SSH só por chave.
- [ ] Firewall do provedor com 22, 80 e 443 apenas.
- [ ] O aviso sobre salvar perguntas aparece no primeiro acesso.
- [ ] Alguém além de você testou o link.

## Alternativa: carregar os dados no servidor

Serve para atualizar os dados sem depender da sua máquina. **Não foi testada em uma VPS**, só em containers em uma máquina no Brasil. O Portal da Transparência pode recusar endereços de fora do país. Os CSVs somam cerca de 250 MB.

```
docker compose run --rm --entrypoint python admin scripts/download_federal.py
docker compose run --rm admin ingest
docker compose run --rm admin check
```

> [!WARNING]
> Em 15/12/2026 este caminho não funcionava, por mudanças nas fontes. O arquivo `EmendasParlamentares.csv` do Portal ganhou a coluna `possui_apoiador_solicitante`, e o `ingest` para com erro de cabeçalho. O endpoint `executores-especiais` do Transferegov devolvia zero linhas, e o `ingest` aceita isso: as transferências especiais ficam sem executor e, em boa parte, sem objeto, e o `check` não acusa. O mesmo vale para `make ingest` na sua máquina. Enquanto isso não for resolvido, use o `make dump` do banco que já está carregado.

Para usar CSVs que você já tem, copie os três arquivos para uma pasta do servidor (por exemplo `csv/`) e rode `docker compose run --rm -v "$PWD/csv:/csv:ro" admin ingest --raw-dir /csv`. O Transferegov ainda é consultado pela rede.

## Modelo local no servidor

Vem desligado. Uma VPS sem GPU responde devagar demais para o chat. Em uma máquina com GPU ou bastante memória, coloque `OLLAMA_BASE_URL=http://ollama:11434/v1` no `.env`, rode `docker compose --profile local-llm up -d` e baixe o modelo com `docker compose exec ollama ollama pull nome-do-modelo`. O acesso à GPU exige configuração extra do Docker, que não está no `compose.prod.yml`. Este perfil não foi testado.

## Plano B: compartilhar da sua máquina

Se a VPS não ficar pronta a tempo, o [Quick Tunnel da Cloudflare](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/) dá um link HTTPS temporário para o app que roda no seu computador. Não exige conta nem domínio. Este caminho não foi testado com o Rastro; teste antes da apresentação.

Instale o `cloudflared` **(sua máquina)**:

```
curl -fL -o cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
sudo apt install ./cloudflared.deb
```

Preencha no `.env` local os dois hashes de senha e as chaves, rode `make init-app` e suba o app com o login ligado:

```
RASTRO_AUTH_DISABLED=false RASTRO_TRUST_PROXY=true STREAMLIT_SERVER_ADDRESS=127.0.0.1 make app
```

Abra `http://localhost:8501` e confirme que a página pede login. **Sem isso, qualquer pessoa com o link entra como admin.** Só então, em outro terminal:

```
cloudflared tunnel --url http://localhost:8501
```

O comando mostra um endereço `https://....trycloudflare.com`. Limites, segundo a Cloudflare: é para teste e desenvolvimento, sem garantia de disponibilidade, e aceita até 200 requisições simultâneas. O endereço muda a cada execução. O computador precisa ficar ligado, sem suspender, e conectado. `Ctrl+C` derruba o link.

## Problemas comuns

| Sintoma | Causa provável |
| --- | --- |
| `required variable ... is missing` | Falta a variável no `.env`, ou o comando foi rodado fora da pasta `rastro`. |
| `The "..." variable is not set` | Um valor com `$` sem aspas simples no `.env`. |
| Login sempre recusado | Hash cortado pelo motivo acima, ou `.env` editado sem `docker compose up -d` depois. |
| Navegador acusa certificado inválido | O nome não aponta para o servidor, ou a porta 80 está fechada. Veja `docker compose logs caddy`. |
| Página em branco e 502 | O app ainda está subindo ou caiu. Veja `docker compose logs app`. |
| `permission denied for schema` nas perguntas | Faltou rodar `docker compose run --rm admin grants`. |
| `password authentication failed` logo na primeira subida | O banco foi criado antes com outra senha. Se ele ainda não tem nada importante, `docker compose down -v` e recomece no passo 8. |
