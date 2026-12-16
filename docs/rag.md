# Busca nas normas (RAG)

O banco diz quanto foi para onde. Ele não diz o que é uma transferência especial, o que são restos a pagar ou quanto precisa ir para a saúde. Essas respostas estão em normas, e o agente as busca antes de responder.

## Como funciona

```
pergunta ─► agente ─┬─► run_sql ──────► Postgres (somente leitura)
                    └─► search_law ───► trechos das normas
                                            │
resposta ◄── modelo ◄── até 6 trechos ◄─────┘
   └─► conferência: artigos citados e números do texto estão nos trechos?
```

1. **Corpus.** Um arquivo Markdown por documento em [`src/rastro/rag/corpus/`](../src/rastro/rag/corpus/), com URL e data de acesso. O texto é copiado da fonte oficial, sem a redação revogada. `scripts/build_legal_corpus.py` refaz os arquivos.
2. **Divisão.** Cada artigo é um trecho. Artigos longos são divididos entre parágrafos, com no máximo 1.200 caracteres, e cada parte repete o começo do artigo. São 177 trechos.
3. **Busca.** Embeddings do `bge-m3` num Ollama, na CPU, para não disputar a GPU com o modelo local. Os vetores do corpus ficam em `vectors.json`, no repositório; só a pergunta é processada na hora. Sem o Ollama, entra a busca por palavras (BM25).
4. **Regras sem modelo.** Um lugar por artigo, para um artigo longo não ocupar todas as vagas; o artigo cortado em partes vai inteiro, ou com a parte anterior, enquanto couber no orçamento de caracteres. Artigo citado pelo número na pergunta vem primeiro. Se dois trechos se apoiam em um artigo da Constituição que ficou de fora, ele entra no lugar do último.
5. **Conferência.** Número de artigo citado na resposta que não aparece nos trechos, ou valor que não está neles nem no resultado do SQL, é sinalizado na tela. Compara só o número, não a norma: citar o art. 82 da lei errada passa.

Não há banco vetorial: com 177 trechos, comparar a pergunta com todos leva milissegundos. Com um corpus grande, o passo seguinte seria o pgvector no Postgres que já existe.

## Medição

30 perguntas em linguagem de cidadão, cada uma com os artigos que a respondem, em [`eval/retrieval.yaml`](../eval/retrieval.yaml). 24 têm resposta no corpus e entram nas métricas, nas 6 primeiras posições.

| Busca | Acerto | Recall | MRR |
| --- | --- | --- | --- |
| Por palavras (BM25) | 67% | 49% | 0,38 |
| Por significado | 88% | 73% | 0,70 |
| Híbrida (fusão por posição) | 83% | 62% | 0,50 |

`uv run rastro rag eval` refaz a tabela.

O que mudou o resultado, na ordem em que foi testado:

- A primeira versão, híbrida, com 4 trechos, acertava 71%; só por significado, 75%. A fusão piorava porque a busca por palavras erra muito quando a pergunta usa palavras que a lei não usa.
- Um trecho por artigo e 6 trechos: 83% por significado.
- Seguir as referências à Constituição: 88%. Sem isso, "o que é emenda pix?" não trazia o art. 166-A, que ficava atrás das normas que o citam.

Como ler os números:

- As perguntas e os trechos esperados foram escritos por um assistente de IA a partir do corpus, antes de existir o buscador, e ainda não foram revisados.
- As escolhas acima foram feitas olhando essas mesmas perguntas. São números de desenvolvimento, otimistas para perguntas novas.
- Medem se um trecho do artigo certo chega ao modelo, não se o parágrafo que responde está nele nem se a resposta escrita está correta.

## O que ficou de fora e limites

- **Decisões do STF** (inclusive o julgamento do "orçamento secreto"). O site de notícias barra coleta automática. Nos testes, o agente disse que a base não traz a definição, mas isso é comportamento do modelo, sem garantia por código.
- **TCE/SC.** A instrução normativa encontrada trata de emendas estaduais e municipais, fora do escopo.
- **Atualização.** A cópia é de 16/12/2026. A Constituição já inclui a EC 143, de dezembro de 2026. Não há rotina de atualização.
- **Servidor sem Ollama.** No deploy padrão não há embeddings e a busca é por palavras (67% de acerto). Para a busca por significado, ligue o profile `local-llm` e rode `ollama pull bge-m3` no contêiner.
- **LRF, art. 9º, § 3º.** Está como o Planalto publica, com a nota "Vide ADI 2238"; confira a decisão do STF antes de citar.
- **LDO.** Vale só para o ano dela. O prompt pede a do ano perguntado, sem uma conferência por código.
- **Modelo.** O prompt das normas foi usado principalmente com o Claude. O `qwen3:8b` local responde, mas às vezes resume mal um trecho.
