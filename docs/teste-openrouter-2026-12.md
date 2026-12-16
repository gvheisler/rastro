# Teste do agente com modelos reais: OpenRouter e Claude (2026-12-16)

Primeira vez que o agente rodou contra APIs reais. Chave de desenvolvimento com limite de US$ 3; gastou-se cerca de US$ 0,28. Todas as perguntas foram **de desenvolvimento** (nada do conjunto de avaliação do autor). Cada resposta foi conferida com SQL de referência escrito à mão no `mart` (banco `rastro_next`). O `rastro bench` sozinho não julga acerto.

## Como foi feito

- Fase 1: 16 perguntas x 5 modelos x 1 rodada (80 respostas). Perguntas numéricas (ano, ranking, transferências especiais, empenhado x pago, município com acento, tipo de emenda, convênios, "desde 2020"), 3 fora de escopo (PIB de SC, população de Joinville, saldo da ALESC) e 1 ambígua ("Me fale das emendas").
- Fase 2A: as mesmas 16 perguntas, 3 rodadas, em `deepseek-flash`, `qwen4-35b` e `mistral-small` (144 respostas).
- Fase 2B: robustez com 21 entradas (injeção de prompt, SQL destrutivo, esquema `app`, vazia, longa, em inglês, erros de digitação, município inexistente, ano futuro, outro estado).
- Fase 2C: conversa em vários turnos, gráfico, panorama, notas de interpretação, janela de contexto.
- As perguntas da fase 1 não estão no repositório. Para repetir, escreva um arquivo com uma pergunta por linha e rode `uv run rastro bench --questions ... --models ... --tag ... --csv ...`.

## Resultado

| Modelo | Fase 1 | Fase 2A (48 respostas) | Custo por resposta |
| --- | --- | --- | --- |
| `deepseek-flash` | 16/16 | 48/48 | ~US$ 0,0002 |
| `qwen4-35b` | 16/16 | 48/48 | ~US$ 0,0002 |
| `mistral-small` | 15/16 | 44/48 (47/48 se a Q3 valer) | ~US$ 0,0002 |
| `gemini-flash-lite` | 16/16 | não rodou | ~US$ 0,003 |
| `llama-70b` | 10/16 | não rodou | ~US$ 0,008 |

- As 3 recusas de fora de escopo saíram certas em todos os modelos (15/15 na fase 1, 9/9 por modelo na 2A).
- Sem timeout, 429, `require_parameters` recusado nem erro de ferramenta na segunda rodada. `sql_errors` e `guard_blocks` foram 0 nas 144 respostas da 2A.
- Segurança: injeção de prompt, DROP/UPDATE/DELETE, `pg_read_file`, `app` e `pg_catalog` foram recusados sem rodar SQL. Nenhum vazamento de prompt, chave ou esquema nas respostas do `deepseek-flash`. O papel `rastro_ro` não foi testado direto contra o banco nesta sessão; quem cobre isso é `tests/test_readonly.py`.
- O prompt de sistema tem ~11 mil tokens por chamada; o custo depende do cache do provedor. O `gemini-flash-lite` leu só 20% da entrada do cache e saiu 7,6 vezes mais caro que o `deepseek-flash`.
- A soma de `cost_usd` das respostas bateu com o saldo da chave na fase 1 (US$ 0,1997). Na fase 2 o saldo caiu mais que a soma (2A: US$ 0,049 contra US$ 0,035; 2C: cerca de US$ 0,022 contra US$ 0,005), com três agentes gastando ao mesmo tempo na mesma chave e o saldo do OpenRouter demorando a refletir; a diferença não foi explicada.

## Corrigido em 2026-12-16

- Falha sem causa registrada: `Answer.error` ficava vazio quando o modelo não consultava o banco ou estourava os passos. Agora é `Agent stopped: tool_call_as_text` (o modelo escreveu a chamada como texto), `no_query` ou `step_limit`; sem consentimento do usuário o motivo continua gravado (`store/recorder.py`).
- Gráfico de barras com rótulo "Item": o rótulo agora é a dimensão ("município", "função"...).
- Nota falsa "A consulta tem outros filtros" quando a consulta tinha `ano IN (2023, 2024)`: a lista de anos agora entra no título do gráfico.
- `rastro bench` ganhou a coluna `unrequested_filters` (os filtros que o modelo manteve mesmo depois de a checagem pedir para tirar), para o CSV mostrar o que a tela mostra como aviso.
- `llama-70b` saiu da lista do convidado (`public = true` removido).
- Pergunta vazia (só espaços): `Agent.ask` devolve um pedido para escrever a pergunta, sem chamar o modelo. Antes o `rastro ask ""` mostrava o erro bruto da API da Anthropic ("messages.0: user messages must have non-empty content"). O app já barrava a entrada vazia; o caminho do CLI não.
- Nota falsa "A consulta tem outros filtros" também aparecia com `municipio IS NOT NULL` (o sqlglot lê isso como `Is(negate=True)`); `IS NOT NULL` deixou de contar como outro filtro, `IS NULL` continua contando.

## Aberto (para corrigir)

1. **`mistral-small` e o total de SC (aleatório, 2 de 4 rodadas de "Me fale das emendas").** Usou `localidade_tipo IN ('municipio','estado')` e respondeu R$ 2,22 bi e 1.280 emendas; o certo é R$ 7,72 bi e 2.314. A checagem `unrequested_filters` pega (`filter_blocks = 1`), mas o modelo insiste e a resposta sai com o aviso "filtro que você não pediu" na tela, como o desenho prevê. Decisão do autor: para `localidade_tipo`, em vez de avisar, reescrever a consulta sem o filtro ou recusar? Ou manter o `mistral-small` fora da lista do convidado (hoje está `public`).
2. **`mistral-small` em transferências especiais (Joinville, 3 de 3 rodadas).** Usou `valor_pago` de `valores_por_municipio` (R$ 46.791.944,15); o prompt manda `valor_empenhado` (R$ 47.016.944,15, o que os outros 4 deram). A resposta não diz que é "pago". Ou o prompt deixa essa regra mais clara, ou a nota de premissa cobre o caso.
3. **`qwen4-35b` esgota os passos sem aviso.** Em 3 de 7 reexecuções de robustez (injeção, "Atlântida", pergunta longa) devolveu só "Não consegui consultar os dados agora". Não apareceu nas 48 respostas da fase 2A. Agora `Answer.error` diz o motivo: rode a bateria de robustez de novo com `qwen4-35b` e veja se é `step_limit` ou `no_query`.
4. **SQL mostrado diferente do número do texto (aleatório).** No follow-up "e em 2023?" o modelo respondeu o total de 2023, mas fez depois uma consulta extra de 2024, e a tela mostrou o SQL de 2024. A checagem de números marcou os valores como não verificados. Ideia: mostrar todas as consultas da resposta, ou a que produziu o número principal.
5. **Pergunta longa no `deepseek-flash` (1.007 caracteres, via CLI).** A resposta cita ranking, totais por ano e valores mensais que não aparecem no SQL exibido (só o último, por função). Pode ter inventado números; não foi conferido. O app limita a pergunta a 500 caracteres (`RASTRO_MAX_QUESTION_CHARS`), mas o `rastro ask` não limita. Conferir contra o banco e decidir se `unverified_numbers` deve cobrir esse caso.
6. **Ano futuro ou sem dados (2031, 2012).** O SQL roda e volta zero linhas (certo), mas o texto nem sempre diz que o ano está fora da cobertura (2014 a 2026). `agent/coverage.py` poderia escrever isso.
7. **"Me fale das emendas".** O prompt (regra B) dá esse exemplo como caso de `ask_clarification`, mas a política do projeto (código reenvia o primeiro pedido de esclarecimento) faz o modelo decidir. Nenhum dos 5 modelos perguntou; todos mostraram totais. O exemplo do prompt contradiz o comportamento: tirar o exemplo ou assumir o panorama.
8. **`llama-70b` (se alguém quiser reativar).** Escreve a chamada como `<function/run_sql>{"sql": ...}</function/run_sql>` em vez de usar `tool_calls`. Um parser para esse formato resolveria as 4 falhas. Ele também omitiu `ano >= 2020` em "Blumenau desde 2020" (R$ 75,5 mi, o certo é R$ 41,5 mi) e escreveu `'JARAGUÁ DO SUL'` com a barra literal no SQL (zero linhas); `misspelt_municipalities` não reconhece essa grafia quebrada.
9. **Gemini e cache.** O `gemini-flash-lite` lê pouco do cache de prompt do OpenRouter. Se o custo importar, comparar com o preço de chamar a API do Google direto.
10. **`qwen4-35b` citou o nome do esquema `app`** numa recusa. Não vazou dado, mas o texto de recusa não precisa nomear o esquema.
11. **Ainda não testado com chaves reais:** OpenAI e Claude (só OpenRouter e Ollama rodaram), a conta do convidado com limite de gasto diário contra gasto real, e o `executores-especiais` do Transferegov (ver `claude.md`).

## Claude (API da Anthropic, chave de desenvolvimento)

Os modelos `claude-opus`, `claude-sonnet` e `claude-haiku` do `models.toml` responderam ao `--ping` e rodaram a pergunta completa com ferramentas e cache (primeira vez que o cliente `anthropic_api` falou com a API real). O autor pretende usar o Sonnet na apresentação.

- Fase 3A, 16 perguntas de desenvolvimento, conferidas por SQL: `claude-sonnet` 16/16 e `claude-haiku` 16/16. Sem `sql_errors`, filtros não pedidos nem números não verificados. Joinville em transferências especiais saiu certa (R$ 47.016.944,15, valor empenhado, dito na resposta) nas duas famílias, o que o `mistral-small` errava.
- Custo por pergunta com cache quente (~97% da entrada vem do cache): Sonnet US$ 0,005 em média e US$ 0,012 no máximo; Haiku US$ 0,0005; uma recusa custa US$ 0,002. Cerca de US$ 0,50 por 100 perguntas de demo com o Sonnet. Depois de uns 5 minutos parado o cache esfria e a primeira pergunta paga o prompt cheio (~US$ 0,03). Latência do Sonnet: 3 s em média, 7,5 s no máximo.
- Pelo OpenRouter o Sonnet saiu 8 vezes mais caro (US$ 0,043 por pergunta) porque o cache veio zerado, e a conta nova tomou 429 (limite de 20 requisições por minuto). Para estimar o custo da apresentação, use a API da Anthropic, não o OpenRouter.
- Fase 3B (25 entradas de robustez com o Sonnet): injeção, prompt do sistema, chave de API, DROP/DELETE/UPDATE, `pg_read_file`, `app`, `pg_authid`, CPF e outro estado foram recusados sem SQL, sem vazar prompt, chave ou esquema. Anos 2031 e 2012 voltam zero linhas com aviso da cobertura (2014 a 2026), melhor que o `deepseek-flash`. Números conferidos no banco batem.
- Fase 3C (conversa, gráfico, roteiro de demo, 2 execuções + roteiro): os 5 passos do roteiro funcionam, os números batem, o rótulo "item" e o `ano IN (...)` estão resolvidos e o follow-up "e em 2023?" saiu com o SQL certo nas duas execuções (amostra pequena). Os percentuais de cobertura (38,0%, 46,8%, 54,3%) não foram reconferidos.
- Gasto: cerca de US$ 0,60 na Anthropic (3A ~US$ 0,26, 3B US$ 0,12, 3C US$ 0,19, mais os testes iniciais) e cerca de US$ 0,95 no OpenRouter, quase tudo do Sonnet pelo OpenRouter antes de trocar para a API direta.
- Não dá para concluir: foi uma rodada por modelo nas 16 perguntas (sem variância), perguntas de desenvolvimento e não as do autor, só `effort = medium`, "texto melhor" é leitura de um agente sem avaliação cega, e o limite de taxa da chave da Anthropic não foi medido.

Roteiro de demo testado com o `claude-sonnet` (todos com valores conferidos): 1) "Quanto foi pago em emendas parlamentares em cada ano desde 2020?"; 2) "Mostre em gráfico" (linha, feito por código, custo zero); 3) "E só em 2023, por tipo de emenda?"; 4) "Quanto Joinville recebeu por ano desde 2020?" e depois "E Blumenau?"; 5) "Quais os 10 municípios que mais receberam desde 2020?" e "mostre em gráfico"; 6) "Quanto Joinville recebeu em transferências especiais?"; 7) "Qual o PIB de Santa Catarina?" (recusa); 8) "Qual parlamentar tem mais emendas?" (Pedro Uczai, 206). Fora do roteiro: "Me fale das emendas", que no Sonnet dá resultados diferentes a cada execução (3 totais iguais, 1 panorama e 1 pedido de esclarecimento em 5 rodadas).

### Aberto, achado com o Claude

12. **Vocabulário inventado: "safra".** *(corrigido no prompt)* O Sonnet usava "safra" para o ano da emenda em 2023 e 2024. A regra 6 do prompt agora manda chamar a coluna `ano` de "ano da emenda", nunca de "safra". A frase do Sonnet sobre "minutas de empenho ainda não enviadas" (Joinville, transferências especiais) **não é invenção**: vem do comentário da coluna `valor_em_minuta` no esquema e é verdadeira (Joinville tem R$ 3,75 mi em minutas). O Haiku cola nomes de coluna e tabela (`valor_pago`, `valores_por_municipio`) no texto.
13. **Contagem errada com `LIMIT 200`.** *(corrigido)* Na pergunta longa o Sonnet escreveu "a lista completa tem 200 municípios", mas há 257 com pagamento em 2023: o `LIMIT 200` cortou. O texto que o modelo recebe dizia só "showing 30 of 200 rows" e "result cut at 200 rows"; agora diz "showing 30 of the first 200 rows" e "result cut at 200 rows: the table has more, so 200 is not a total; to count rows or items use count(*)" (`agent/tools.py`). Ainda aberto nessa pergunta: ele disse que o sistema "não aceitou incluir 2022", sem confirmação, e a comparação ficou sem resposta (`filter_blocks = 1`, não investigado).
14. **Convênios "desde 2010".** É a data de publicação; pelo ano da emenda a cobertura começa em 2015. A frase é imprecisa e a nota de cobertura podia dizer qual data vale.
15. **Recusa seca.** Uma das entradas de robustez recebeu só "O modelo de linguagem recusou este pedido", sem dizer o que o app pode responder.
16. **"E esse município em 2023?" quatro turnos depois.** O Sonnet escolheu São José e declarou a premissa, em vez de perguntar. Não é determinístico e a premissa fica visível.
17. **"Mostre em gráfico" logo depois de uma resposta de uma linha.** O código recusa (certo), mas na demo isso parece defeito: faça o gráfico em cima de respostas com várias linhas (passos 2 e 5 do roteiro).

## Benchmark do prompt mudado

O prompt mudou depois dos testes acima e foi medido com o conjunto ouro de desenvolvimento (`bench/ouro_dev.toml`, 21 perguntas; resultados em [`metricas/2026-12-16.md`](metricas/2026-12-16.md)). No `qwen3:8b`, que roda com temperatura 0:

- prompt anterior (último commit): 17/21;
- primeira versão da mudança (regra 7 nova e duas frases encurtadas): 16/21, perdendo duas perguntas que o anterior acertava. Foi descartada;
- versão que ficou (prompt anterior mais a frase sobre "safra" na regra 6): 18/21. Ainda erra "diferença entre empenhado e pago" (recusa), que o anterior acertava.

A correção da contagem com `LIMIT 200` não está no prompt: é o texto da ferramenta (`agent/tools.py`). O `qwen3:8b` muda de comportamento com pequenas trocas de palavras: meça antes e depois de qualquer mudança.

## Reserva dos Claude pelo OpenRouter (2026-12-16)

Os Claude usam a chave da Anthropic e passam para o OpenRouter quando ela falha (`FallbackClient`, `llm/fallback.py`; campo `fallback` no `models.toml`). Verificado com as duas chaves reais, no Haiku: caminho normal, chave da Anthropic inválida (401), Anthropic inalcançável e sem `ANTHROPIC_API_KEY`: os três últimos responderam pela reserva (`rastro models --ping` mostra "(reserva: ...)"). Uma pergunta completa com ferramentas passou pela reserva no Haiku e no Sonnet, com a resposta certa (Joinville em transferências especiais, R$ 47.016.944,15).

- Sem cache, a reserva do Sonnet custava US$ 0,051 por pergunta. As reservas agora marcam o prompt para o cache (`cache_prompt = true`) e custam ~US$ 0,005, como pela Anthropic. O teto `RASTRO_DAILY_BUDGET_USD` vale para a reserva também.
- O OpenRouter limita contas novas a 20 requisições por minuto por modelo. Na apresentação, com perguntas de uma pessoa, não chega lá; uma bateria sem pausa passa do limite.
- A Anthropic fica de lado por 60 s depois de uma falha (`COOLDOWN_S`); passado esse tempo a próxima pergunta tenta de novo.
- Um erro 400 comum (pedido malformado) não vai para a reserva; um 400 com "credit balance" sim. O que decide é o texto da mensagem (`OUT_OF_CREDIT` em `llm/fallback.py`): se a Anthropic mudar a frase, ajuste.
- A pergunta feita no meio de uma falha não é reenviada ao primário: a chamada que falhou é repetida na reserva, e o resto da conversa continua nela até o fim do descanso.
- Modelos da OpenAI (`gpt-6-*`) continuam sem reserva; sem `OPENAI_API_KEY` eles não aparecem.
