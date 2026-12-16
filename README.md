<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/logos/horizontal-dark.svg">
    <img src="docs/brand/logos/horizontal-light.svg" alt="Rastro" width="240">
  </picture>
</h1>

**Siga o rastro das emendas.** Pergunte em português para onde foi o dinheiro das emendas parlamentares federais destinadas a Santa Catarina.

[![CI](https://github.com/gvheisler/rastro/actions/workflows/ci.yml/badge.svg)](https://github.com/gvheisler/rastro/actions/workflows/ci.yml)
[![Licença: MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](pyproject.toml)

![O chat do Rastro responde quais municípios tiveram mais valor pago em emendas em 2024, com gráfico, tabela, fonte e SQL, e depois monta um panorama de Joinville](docs/assets/demo.gif)

O Rastro carrega dados públicos de emendas parlamentares em um banco Postgres e usa um agente de IA para transformar perguntas em consultas SQL somente leitura. Cada resposta traz o texto, um gráfico quando o resultado permite, a tabela, a fonte e o SQL executado, para que qualquer número possa ser conferido.

> [!NOTE]
> Projeto ainda em andamento. Os resultados não foram validados: as respostas podem estar erradas e os dados, incompletos. Não use os números sem conferir nas fontes oficiais. Detalhes em [Limitações](#limitações).

## Índice

- [Por que existe](#por-que-existe)
- [O que dá para perguntar](#o-que-dá-para-perguntar)
- [Início rápido](#início-rápido)
- [Configuração](#configuração)
- [Modelos de linguagem](#modelos-de-linguagem)
- [Acesso e métricas](#acesso-e-métricas)
- [Colocar no ar](#colocar-no-ar)
- [Como o agente responde](#como-o-agente-responde)
- [Perguntas sobre as normas (RAG)](#perguntas-sobre-as-normas-rag)
- [Dados](#dados)
- [Limitações](#limitações)
- [Desenvolvimento](#desenvolvimento)
- [Aviso](#aviso)
- [Licença](#licença)

## Por que existe

Os dados de emendas parlamentares são públicos, mas chegam em arquivos grandes, com várias tabelas ligadas por código, formatos antigos e campos sem padrão. Responder uma pergunta simples, como "quanto foi pago em emendas para Santa Catarina em 2025?", exige conhecer a estrutura dos dados e escrever consultas. O Rastro faz essa parte e deixa a consulta à vista.

## O que dá para perguntar

| Tipo de pergunta | Exemplo |
| --- | --- |
| Total ao longo do tempo | Quanto foi pago em emendas para Santa Catarina em cada ano? |
| Ranking | Quais municípios tiveram mais valor pago em emendas em 2024? |
| Um município | Quanto Joinville recebeu em transferências especiais em 2025? |
| Comparação de valores | Qual a diferença entre o valor empenhado e o pago em 2023? |
| Continuação da conversa | E em 2022? |
| Outro formato | Mostre isso em gráfico |
| Panorama | Me dê um panorama de Joinville |
| Regra ou termo | O que é uma emenda pix, e quais são as regras dela? |
| Número e regra juntos | Quanto Joinville recebeu em transferências especiais em 2025, e o que a lei exige sobre esse dinheiro? |

O panorama de um município ou do estado reúne os totais e os gráficos principais em uma resposta:

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/panorama-dark.png">
    <img src="docs/assets/panorama-light.png" alt="Panorama de Joinville: valor pago por ano da emenda, maiores funções e transferências especiais empenhadas por ano, com as ressalvas e as fontes" width="640">
  </picture>
</p>

O Rastro recusa pedidos para alterar dados, informar CPF ou julgar pessoas.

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

`make ingest` pode ser repetido: cada execução recarrega as tabelas sem duplicar linhas. A consulta ao Transferegov leva alguns minutos. `make psql` abre um console no banco.

> [!IMPORTANT]
> Em dezembro de 2026, a API do Transferegov passou a devolver vazia a lista de executores, e por isso `make ingest` baixa os arquivos do Portal, mas para com erro no Transferegov. Nesse caso, rode `uv run rastro ingest --skip-transferegov`: ele carrega o Portal e mantém o que já houver do Transferegov no banco. Em uma instalação nova, as transferências especiais ficam vazias; o restante funciona.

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

Os modelos Claude usam a chave da Anthropic e, se ela falhar, o OpenRouter. Cada um tem um campo `fallback` que aponta para o mesmo modelo no OpenRouter (`claude-sonnet` → `claude-sonnet-or`, marcado `listed = false` para não aparecer na lista de escolha). Se a API da Anthropic estiver fora do ar ou sobrecarregada, recusar a chave ou estiver sem crédito, a pergunta é respondida pela reserva e a Anthropic fica um minuto de lado, para as perguntas seguintes não esperarem a falha. Pedidos malformados (que a reserva também recusaria) não passam para ela. Sem `ANTHROPIC_API_KEY`, os Claude saem direto pelo OpenRouter. A resposta mostra "(reserva)" no modelo, e o banco guarda o `model_id` pedido com o `provider` que respondeu. A reserva custa bem mais, porque o cliente do OpenRouter não marca o cache do prompt: medimos US$ 0,051 por pergunta no Sonnet, contra cerca de US$ 0,005 pela Anthropic. Os modelos que não são Claude já usam o OpenRouter.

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

Para saber se está certa, o `gold` faz as perguntas de [`bench/ouro_dev.toml`](bench/ouro_dev.toml) (15 de dados e 6 recusas, cada uma com um SQL de referência) e confere o resultado que o agente obteve contra o do SQL de referência, no banco de agora:

```
uv run rastro gold --models claude-sonnet,deepseek-flash --runs 3 --tag teste --csv teste.csv
uv run rastro gold-report teste.csv --md metricas.md
```

Ele mostra acerto, tempo (p50 e p95), tokens de entrada, de cache e de saída, custo e o provedor que respondeu. Esse conjunto é de desenvolvimento: as perguntas já foram vistas durante o ajuste do prompt, então o acerto serve para comparar modelos e não como medida de qualidade em perguntas novas. Os resultados de 2026-12-16 estão em [`docs/metricas/`](docs/metricas/).

`make model` cria o modelo local `rastro-sql` a partir do [`Modelfile`](Modelfile): o `qwen3:8b` com contexto de 8192 tokens, porque o prompt com o esquema não cabe no contexto padrão do Ollama. Ele roda numa GPU de 8 GB com parte na CPU. O prompt e as verificações foram ajustados para ele.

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

1. **Triagem.** Pedidos para alterar dados, informar CPF ou acusar pessoas são recusados antes de chegar ao modelo.
2. **Consulta.** O modelo recebe o esquema do `mart` e escolhe entre as ferramentas `run_sql`, `find_values` (como um nome está escrito nos dados), `search_law` (trechos das normas), `ask_clarification` e `refuse`.
3. **Proteção.** Todo SQL passa pelo `sql_guard`: uma única instrução `SELECT`, só tabelas do `mart`, sem funções de sistema (como `pg_sleep` ou `version`) nem funções que fabricam valores enormes (como `repeat`), `AND` e `OR` com parênteses e no máximo 200 linhas. A consulta roda com um usuário Postgres somente leitura e limite de 10 s.
4. **Conferência.** Um código sem modelo compara a consulta com a pergunta e devolve ao modelo, com a explicação, as que rodariam mas responderiam errado (veja abaixo).
5. **Resposta.** O modelo escreve o texto. Valores do texto que não aparecem no resultado são sinalizados, e resultado vazio vira "não encontrei".

Enquanto isso, o chat lista cada etapa com o tempo que levou, e a lista fica na resposta.

### O que a conferência devolve ao modelo

- Filtro de ano, tipo de localidade, tipo de emenda ou planos impedidos que a pergunta não citou.
- Valores diferentes (pago, empenhado, liquidado) combinados sem a pergunta pedir.
- Nome de município com grafia diferente da que está nos dados.
- Valor pago por município somado em `emendas`, que quase não traz município, em vez de `valores_por_municipio`.
- Totais empilhados sem rótulo, em que não dá para saber qual é qual.
- Contagem de linhas no lugar de contagem de emendas.

Cada aviso é dado uma vez. Se o modelo insistir em um filtro que ninguém pediu, a resposta sai com um alerta.

### O que é feito por código, sem o modelo

- **Como interpretei a pergunta.** Na dúvida, o agente escolhe um padrão e só pergunta quando não há nada para medir ou listar. Um quadro diz o que foi considerado: "Você não disse qual valor queria; usei o valor pago". As frases saem do SQL que rodou, para não contradizer a consulta.
- **Cobertura.** Respostas por município informam quanto do valor do estado tem município identificado.
- **Gráficos.** O tipo e os eixos são escolhidos a partir do SQL e do resultado. "Mostre isso em gráfico" reaproveita a última resposta.
- **Panoramas.** São consultas fixas, com o SQL de cada quadro à vista.

Tempo, tokens, custo, modelo e resultado de cada pergunta ficam no esquema `app` do banco. Em uso local, também em `logs/agent.jsonl`.

## Perguntas sobre as normas (RAG)

Perguntas sobre o que a lei diz ("o que são restos a pagar?", "quanto tem que ir para a saúde?") são respondidas com trechos de 14 documentos oficiais: Constituição, LC 210/2024, Lei 4.320/1964, LDO 2025 e 2026, instrução normativa do TCU, glossário do Congresso e páginas do Portal da Transparência. O próprio agente decide entre consultar o banco, buscar nas normas ou fazer os dois.

A resposta cita o artigo, os trechos usados ficam à vista com o link da fonte, e artigos ou números que não estão nos trechos são sinalizados. A busca foi medida em 24 perguntas de desenvolvimento, nas 6 primeiras posições:

| Busca | Acerto | Recall | MRR |
| --- | --- | --- | --- |
| Por palavras (BM25) | 67% | 49% | 0,38 |
| Por significado (embeddings `bge-m3`), o padrão | 88% | 73% | 0,70 |
| As duas, fundidas por posição | 83% | 62% | 0,50 |

Sem o Ollama no ar, a busca cai para a por palavras. Como funciona, o que ficou de fora e os limites da medição estão em [`docs/rag.md`](docs/rag.md).

```
ollama pull bge-m3                      # embeddings, rodam na CPU
uv run rastro rag search "o que é emenda pix?"
uv run rastro rag eval                  # compara os três métodos
```

## Dados

- [Portal da Transparência (CGU): emendas parlamentares](https://portaldatransparencia.gov.br/download-de-dados/emendas-parlamentares)
- [Transferegov: API de dados abertos das transferências especiais](https://api-publica.transferegov.gestao.gov.br/especiais/docs)
- Painel do TCE/SC (Farol TCE): reservado para a reconciliação dos valores, ainda não carregado no banco.

O banco atual soma R$ 7,72 bilhões pagos com destino a Santa Catarina, em emendas de 2014 a 2026. São 2.314 emendas com código, mais os registros que a fonte publica sem ele. Os arquivos do Portal são de dezembro de 2026 e os dados do Transferegov, de novembro.

Dois cuidados ao ler os números:

- **Valor pago** soma o que foi pago no ano da emenda e o que foi pago depois, como restos a pagar.
- **Valor por município** cobre 43,3% do total pago. O restante foi para o estado ou para entidades, ou a fonte não permite saber o município. A tabela usa o município informado pelo Portal ou o da prefeitura ou do órgão municipal que recebeu o dinheiro, o que não prova onde ele foi gasto.

Os dados passam por três camadas: `raw` guarda os CSVs do Portal da Transparência e as respostas da API do Transferegov (só Santa Catarina) como texto, exatamente como vieram; `staging` aplica tipos, trata valores ausentes e padroniza categorias; `mart` tem só Santa Catarina, com nomes em português e pessoas físicas sem nome.

As colunas de cada tabela estão em [`docs/data-dictionary.md`](docs/data-dictionary.md). Os arquivos de origem, a data do download e os checksums estão em [`data/README.md`](data/README.md).

## Limitações

- O agente pode errar. A consulta e a tabela acompanham cada resposta para que o erro apareça; confira o SQL antes de usar um número.
- Quando o modelo faz mais de uma consulta para responder, a tela mostra o SQL e a tabela só da última.
- Ainda não há uma avaliação formal, com perguntas e gabaritos separados do ajuste do prompt. A taxa de acerto que existe é a do [conjunto de desenvolvimento](docs/metricas/2026-12-16.md), que é otimista.
- As respostas sobre normas não são parecer jurídico. A base é uma cópia de 16/12/2026, não inclui decisões do STF nem normas do TCE/SC, e o modelo pode ler um trecho errado.
- A reconciliação dos valores com o painel do TCE/SC ainda não foi feita.
- O modelo local, os do OpenRouter e os Claude já rodaram de verdade, em testes de desenvolvimento. Os clientes da OpenAI só têm testes com respostas simuladas.
- O custo exibido é aproximado: usa o valor informado pelo provedor ou o preço do `models.toml`.
- O escopo é Santa Catarina: emendas federais do Portal da Transparência e transferências especiais do Transferegov. Emendas estaduais (ALESC) ficam de fora.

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
| `src/rastro/agent/` | Agente: prompt, ferramentas, `sql_guard`, verificações, gráficos e panoramas. |
| `src/rastro/rag/` | Normas (`corpus/`), busca por palavras e por significado, checagem das citações. |
| `eval/retrieval.yaml` | Perguntas para medir a busca nas normas. |
| `src/rastro/store/`, `src/rastro/auth.py` | Sessões, métricas, limites e login. |
| `src/rastro/app/` | Chat e páginas do administrador, em Streamlit. |
| `src/rastro/cli.py` | Comandos do terminal (`uv run rastro --help`). |
| `docs/brand/` | Identidade visual: logo, cores, componentes e voz. |
| `tests/` | Testes, com amostras dos dados em `tests/fixtures/`. |

Contribuições são bem-vindas. Abra uma issue descrevendo o problema ou a ideia antes de mudanças grandes; em um pull request, inclua testes para o que mudou e rode `make lint` e `make test`. `uv run pre-commit install` ativa o ruff a cada commit.

## Aviso

Projeto independente, sem vínculo com o TCE/SC, a ALESC, a CGU ou qualquer outro órgão público. Os números exibidos vêm das fontes acima e não implicam juízo sobre pessoas, empresas ou parlamentares.

Desenvolvido com assistência de IA (Claude Code).

## Licença

[MIT](LICENSE)
