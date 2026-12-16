# Rastro

Pergunte em português para onde foi o dinheiro das emendas parlamentares destinadas a Santa Catarina.

[![CI](https://github.com/gvheisler/rastro/actions/workflows/ci.yml/badge.svg)](https://github.com/gvheisler/rastro/actions/workflows/ci.yml)
[![Licença: MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](pyproject.toml)

![O chat do Rastro respondendo quais municípios tiveram mais valor pago em emendas em 2023](docs/assets/demo.gif)

O Rastro carrega dados públicos de emendas parlamentares em um banco Postgres e usa um agente de IA para transformar perguntas em português em consultas SQL somente leitura. Cada resposta mostra o texto, a tabela com o resultado, a fonte e o SQL executado, para que qualquer número possa ser conferido.

> [!NOTE]
> Projeto ainda em andamento. Os resultados não foram validados: as respostas podem estar erradas e os dados, incompletos. Não use os números sem conferir nas fontes oficiais. Detalhes em [Limitações](#limitações).

## Índice

- [Por que existe](#por-que-existe)
- [Início rápido](#início-rápido)
- [Configuração](#configuração)
- [Modelos de linguagem](#modelos-de-linguagem)
- [Acesso e métricas](#acesso-e-métricas)
- [Colocar no ar](#colocar-no-ar)
- [Como o agente responde](#como-o-agente-responde)
- [Dados](#dados)
- [Limitações](#limitações)
- [Desenvolvimento](#desenvolvimento)
- [Aviso](#aviso)
- [Licença](#licença)

## Por que existe

Os dados de emendas parlamentares são públicos, mas chegam em arquivos grandes, com várias tabelas ligadas por código, formatos antigos e campos sem padrão. Responder uma pergunta simples, como "quanto foi pago em emendas para Santa Catarina em 2025?", exige conhecer a estrutura dos dados e escrever consultas. O Rastro faz essa parte e deixa a consulta à vista.

## Início rápido

Requisitos: Docker, [uv](https://docs.astral.sh/uv/), Python 3.12 e um modelo de linguagem. O padrão é o [Ollama](https://ollama.com) local com o `qwen3:8b` (`ollama pull qwen3:8b`); para usar OpenAI, Claude ou OpenRouter, veja [Modelos de linguagem](#modelos-de-linguagem).

```
make setup    # cria o .env, sobe o Postgres (porta 5433) e instala as dependências
make ingest   # baixa os dados federais, consulta o Transferegov e monta raw, staging e mart
make check    # checks de qualidade sobre o mart
make model    # cria o modelo rastro-sql no Ollama (só para o modelo local)
make app      # abre o chat em http://localhost:8501, só nesta máquina e sem login
```

Para perguntar pelo terminal:

```
uv run rastro ask "Quanto foi pago em emendas em 2024?"
uv run rastro ask --model claude-haiku "Quanto foi pago em emendas em 2024?"
```

`make ingest` pode ser repetido: cada execução recarrega as tabelas sem duplicar linhas. A consulta ao Transferegov leva alguns minutos; `uv run rastro ingest --skip-transferegov` reconstrói sem ela, com o que já está no banco. `make psql` abre um console no banco.

## Configuração

Tudo é lido de variáveis de ambiente ou do arquivo `.env`, criado a partir de [`.env.example`](.env.example) por `make setup`. O exemplo traz todas as opções comentadas; as principais:

| Variável | Para que serve |
| --- | --- |
| `POSTGRES_*` | Dono do banco, usado só na carga dos dados. |
| `READONLY_USER`, `READONLY_PASSWORD` | Usuário com que o SQL do modelo roda: só lê o `mart`. |
| `APP_DB_USER`, `APP_DB_PASSWORD` | Usuário que grava acessos e métricas: só o esquema `app`. |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY` | Chave de cada provedor. Os modelos dele aparecem quando ela está preenchida. |
| `OLLAMA_BASE_URL` | Endereço do Ollama. Vazio desliga os modelos locais. |
| `RASTRO_DEFAULT_MODEL`, `RASTRO_CLI_MODEL` | Modelo inicial do chat e do terminal. |
| `RASTRO_USER_MODELS` | Modelos que o convidado pode escolher. |
| `RASTRO_ADMIN_PASSWORD_HASH`, `RASTRO_GUEST_PASSWORD_HASH` | Senhas das duas contas, geradas com `uv run rastro hash-password`. |
| `RASTRO_USER_DAILY_QUESTIONS`, `RASTRO_DAILY_BUDGET_USD` | Perguntas por dia do convidado e teto de gasto diário com modelos pagos. |

## Modelos de linguagem

Os modelos ficam em [`models.toml`](models.toml): id, provedor, preço por milhão de tokens, parâmetros e se o convidado pode usar. O arquivo não guarda chaves, só o nome da variável em que cada uma está. Para acrescentar um modelo, basta um bloco novo:

```toml
[[models]]
id = "meu-modelo"
provider = "openrouter"
model = "fornecedor/nome-do-modelo"
price_in = 0.10
price_out = 0.40
public = true
```

| Provedor | Como é acessado |
| --- | --- |
| Ollama (padrão, local) | API compatível com a da OpenAI |
| OpenAI | `/v1/chat/completions` |
| OpenRouter | API compatível com a da OpenAI; uma chave para modelos de vários fornecedores |
| Anthropic (Claude) | SDK oficial, com cache do prompt |

Qualquer outro servidor compatível com a API da OpenAI (vLLM, Groq) entra como um bloco `[providers.nome]` com `base_url` e `api_key_env`. Um protocolo diferente pede uma classe com `model` e `complete(messages, tools)`, como as de [`src/rastro/llm/`](src/rastro/llm/).

```
uv run rastro models           # lista os modelos e o que falta para usar cada um
uv run rastro models --ping    # faz uma chamada mínima a cada modelo disponível
```

No chat, o modelo é escolhido na barra lateral e vale para a próxima pergunta. Para comparar modelos em lote, escreva as perguntas num arquivo, uma por linha:

```
uv run rastro bench --questions perguntas.txt --models qwen3-local,claude-haiku --runs 3 --tag teste1 --csv teste1.csv
```

O `bench` mede tempo, tokens, custo, erros de SQL e quantas perguntas tiveram resposta. Ele não diz se a resposta está certa.

`make model` cria o modelo local `rastro-sql` a partir do [`Modelfile`](Modelfile): o `qwen3:8b` com contexto de 8192 tokens, porque o prompt com o esquema não cabe no contexto padrão do Ollama. Ele roda numa GPU de 8 GB com parte na CPU. O prompt e as verificações foram ajustados para ele; nos outros modelos a qualidade ainda não foi medida.

## Acesso e métricas

O app tem duas contas. O **convidado** usa o chat com os modelos liberados. O **administrador** usa todos os modelos e vê duas páginas a mais:

- **Métricas:** perguntas, custo, tempo (p50 e p95), tokens, falhas e avaliações por modelo e por dia, com as últimas perguntas e exportação em CSV.
- **Acessos:** quem entrou, quando, de qual endereço, tentativas de login e bloqueios.

Antes da primeira pergunta, um aviso explica o que é registrado. Data, endereço IP, navegador e números de uso são sempre gravados. O texto das perguntas, das respostas e do SQL só é gravado se a pessoa concordar; uma restrição no próprio banco impede gravar texto sem esse consentimento.

Como o acesso é protegido:

- Senhas guardadas como hash `scrypt`. Dez erros seguidos no mesmo usuário e endereço bloqueiam novas tentativas por dez minutos.
- Chaves de API ficam só no servidor. Mensagens de erro passam por um filtro que remove credenciais, e o convidado recebe um texto genérico.
- Três usuários de banco separados. O SQL escrito pelo modelo não alcança os registros de uso.
- Cota diária por endereço e teto de gasto diário. Se o limite não puder ser verificado, a pergunta não é feita.

## Colocar no ar

`compose.prod.yml` sobe o app, o Postgres e o Caddy (HTTPS automático) em um servidor. Só as portas do Caddy ficam abertas. O passo a passo, da criação do servidor ao backup, está em [`docs/deploy.md`](docs/deploy.md).

## Como o agente responde

1. Uma triagem simples recusa, antes do modelo, pedidos para alterar dados, pedir CPF ou acusar pessoas.
2. O modelo recebe o esquema do `mart` e escolhe entre quatro ferramentas: `run_sql`, `find_values` (como um nome está escrito nos dados), `ask_clarification` e `refuse`.
3. Todo SQL passa pelo `sql_guard`: uma única instrução `SELECT`, só tabelas do `mart`, sem funções de sistema (como `pg_sleep` ou `current_setting`), `AND` e `OR` com parênteses e `LIMIT` de no máximo 200 linhas. A consulta roda com um usuário Postgres somente leitura e limite de 10 s.
4. Uma verificação sem modelo compara a consulta com a pergunta. Se a consulta filtra ano, tipo de localidade, tipo de emenda ou planos impedidos e a pergunta não cita isso, ou se combina valores diferentes (pago, empenhado, liquidado) sem a pergunta pedir, ela volta ao modelo uma vez com a explicação. O mesmo vale para valor pago por município somado em `emendas`, que quase não traz município: a consulta é mandada para `valores_por_municipio`. Se o modelo insistir, a resposta sai com um aviso sobre o filtro ou, no caso dos valores, com o quadro dizendo quais usou.
5. Quando a pergunta deixa dúvida, o agente decide em vez de perguntar. Se o modelo pede esclarecimento, a primeira tentativa volta a ele para que escolha o padrão (valor pago, ano da emenda); só chega ao usuário a pergunta de um pedido sem nada para medir ou listar. A resposta traz o quadro "Como interpretei a pergunta", por exemplo "Você não disse qual valor queria; usei o valor pago" e "Considerei o ano da emenda no orçamento, não a data do pagamento". Essas frases são montadas pelo código a partir do SQL que rodou, e não escritas pelo modelo, para que não contradigam a consulta.
6. Enquanto o agente trabalha, o chat lista cada etapa (entender a pergunta, consultar o banco, escrever a resposta, conferir os números) com o tempo de cada uma, e a lista fica na resposta.
7. A resposta mostra o texto, a tabela com o resultado, a fonte e o SQL. Quando o resultado é uma série ou um ranking, o código escolhe e desenha um gráfico a partir do SQL que rodou; o modelo não participa. Valores por município dizem quanto do total pago tem município identificado. Resultado vazio vira "não encontrei" e valores do texto que não aparecem no resultado são sinalizados.
8. "Me dê um panorama de Joinville" (ou de Santa Catarina) não passa pelo modelo: são consultas fixas, com gráficos, tabelas e o SQL de cada quadro. "Mostre isso em gráfico" reaproveita o último resultado.
9. Tempo, tokens, custo, modelo e resultado de cada pergunta ficam no esquema `app` do banco. Em uso local, também em `logs/agent.jsonl`.

## Dados

- [Portal da Transparência (CGU): emendas parlamentares](https://portaldatransparencia.gov.br/download-de-dados/emendas-parlamentares)
- [Transferegov: API de dados abertos das transferências especiais](https://api-publica.transferegov.gestao.gov.br/especiais/docs)
- Painel do TCE/SC (Farol TCE): usado apenas para reconciliação dos valores.

Os dados passam por três camadas: `raw` guarda os CSVs do Portal da Transparência e as respostas da API do Transferegov (só Santa Catarina) como texto, exatamente como vieram; `staging` aplica tipos, trata valores ausentes e padroniza categorias; `mart` tem só Santa Catarina, com nomes em português e pessoas físicas sem nome.

As colunas de cada tabela estão em [`docs/data-dictionary.md`](docs/data-dictionary.md). Os arquivos de origem, a data do download e os checksums estão em [`data/README.md`](data/README.md).

## Limitações

- O agente pode errar. A consulta e a tabela acompanham cada resposta para que o erro apareça; confira o SQL antes de usar um número.
- Ainda não há avaliação com perguntas e gabarito, então não existe uma taxa de acerto medida para publicar.
- A reconciliação dos valores com o painel do TCE/SC ainda não foi feita.
- Só o modelo local foi usado de verdade até agora. Os clientes da OpenAI, do OpenRouter e do Claude têm testes com respostas simuladas, mas ainda não rodaram contra as APIs reais, e a comparação entre modelos está por fazer.
- O custo exibido é aproximado: usa o valor informado pelo provedor ou o preço do `models.toml`.
- O escopo é Santa Catarina: emendas federais do Portal da Transparência e transferências especiais do Transferegov.

## Desenvolvimento

```
make test    # testes (precisam do Postgres no ar: make up)
make lint    # ruff check e ruff format --check
make fmt     # corrige o que o ruff consegue
```

Estrutura do código:

| Caminho | Conteúdo |
| --- | --- |
| `models.toml` | Catálogo de modelos e preços. |
| `sql/` | Camadas `raw`, `staging` e `mart`, e o esquema `app` de acessos e métricas. |
| `src/rastro/ingest/` | Carga dos CSVs federais e da API do Transferegov. |
| `src/rastro/quality/` | Checks de qualidade sobre o `mart`. |
| `src/rastro/llm/` | Catálogo e clientes de modelos, com medição de tempo, tokens e custo. |
| `src/rastro/agent/` | Agente: prompt, ferramentas, `sql_guard` e verificações. |
| `src/rastro/store/`, `src/rastro/auth.py` | Sessões, métricas, limites e login. |
| `src/rastro/app/` | Chat e páginas do administrador, em Streamlit. |
| `src/rastro/cli.py` | Comandos do terminal (`uv run rastro --help`). |
| `tests/` | Testes, com amostras dos dados em `tests/fixtures/`. |

Contribuições são bem-vindas. Abra uma issue descrevendo o problema ou a ideia antes de mudanças grandes; em um pull request, inclua testes para o que mudou e rode `make lint` e `make test`. `uv run pre-commit install` ativa o ruff a cada commit.

## Aviso

Projeto independente, sem vínculo com o TCE/SC, a ALESC, a CGU ou qualquer outro órgão público. Os números exibidos vêm das fontes acima e não implicam juízo sobre pessoas, empresas ou parlamentares.

Desenvolvido com assistência de IA (Claude Code).

## Licença

[MIT](LICENSE)
