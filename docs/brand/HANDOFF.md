# Handoff: identidade visual do Rastro

Este pasta é a fonte da verdade da marca do Rastro. Use-a para estilizar o chat em Streamlit e qualquer outra interface. Ela foi feita para ficar em `docs/brand/` no repositório.

## Leia nesta ordem

1. `README.md`: livro da marca, com princípios, cor, tipo, espaço, motivo gráfico e regras.
2. `tokens/tokens.json`: todos os tokens. `tokens/tokens.css` é o mesmo conteúdo em variáveis CSS, com tema claro e escuro.
3. `componentes/galeria.html`: referência visual de cada componente nos dois temas. Abra no navegador ou tire screenshot. `componentes/<Nome>.md` traz as regras de cada um, e `componentes/bundle.css`, o CSS de referência (classes `rs-*`).
4. `voz.md`: tom de voz e todos os textos prontos.
5. `logo.md`, `graficos.md`, `acessibilidade.md`: regras de detalhe.
6. `streamlit/config.toml`: tema pronto para o Streamlit 1.67.

## Regras que não mudam

- **Nenhuma cor fora dos tokens.** Não invente hex. Se faltar um token, pare e pergunte.
- **Use tokens semânticos** (`bg-*`, `text-*`, `fill-*`, `border-*`, `chart-*`, `logo-*`). As escalas (`petroleo-500` etc.) servem só para montar os semânticos.
- **Contraste:** toda combinação de texto e fundo listada em `acessibilidade.md` passa WCAG AA. Não troque o texto de fundo sem conferir ali.
- **Ferrugem** (`text-accent`, `fill-accent`) só marca o "destino": o ponto final da trilha e, no máximo, um número por resposta. Nunca indica erro.
- **Neutralidade:** nada de verde com amarelo, vermelho, azul saturado ou laranja vivo como cor de marca, e nunca cores de partido em autores ou partidos.
- **Logo:** use os arquivos de `logos/` sem redesenhar.
- **Textos:** use os de `voz.md` literalmente; adapte só os campos `{entre chaves}`.

## Plano de implementação (Streamlit)

### 1. Tema (`.streamlit/config.toml`)

Substitua `[theme]`, `[theme.light]` e `[theme.dark]` pelo conteúdo de `streamlit/config.toml`; mantenha `[client]` e `[browser]`. Ele define cores de base, estados (`red*`, `orange*`, `yellow*`, `green*`, `blue*`), links, dataframe, código, fontes e as paletas de gráfico (`chartCategoricalColors`, `chartSequentialColors`, `chartDivergingColors`).

Confira no app rodando:
- **Botão principal no escuro:** o fundo é `#97C3CE` e o texto tem de ser escuro (`text-on-primary` = `#0B141A`). Se o Streamlit desenhar texto branco, corrija com CSS no `style.css`.
- `st.info` deve sair em petróleo, `st.warning` em âmbar escuro (`#905C01` no claro), `st.error` em vermelho e `st.success` em verde.

### 2. Estilos (`src/rastro/app/style.css`)

Troque as variáveis próprias pelos tokens e cole o conteúdo de `tokens/tokens.css` no início do CSS injetado (ou leia o arquivo e concatene em `STYLE`).

| Hoje | Passa a ser |
| --- | --- |
| `--rastro-accent` (#0f4c5c / #7cc0d0) | `var(--fill-primary)` para elementos gráficos, `var(--text-link)` para texto |
| `--rastro-muted` (#4d5a66 / #a3afb9) | `var(--text-secondary)` (ou `--text-muted` para metadados) |
| `--rastro-line` (color-mix) | `var(--border-default)` |
| `--rastro-tint` (color-mix) | `var(--bg-user)` no balão do usuário, `var(--bg-subtle)` nos hovers |
| `#b7791f` (alerta) | `var(--text-warning)`; **o valor atual falha AA** |
| `#c0392b` (erro) | `var(--text-error)` |
| Trilha de pontos sob o `h1` | Mantenha e use `--fill-primary` nos pontos e `--fill-accent` no último |

**Tema claro e escuro:** o `style.css` atual usa `prefers-color-scheme`, que segue o sistema operacional e não o seletor de tema do Streamlit. O `tokens.css` aceita `[data-theme="dark"]`. No Streamlit 1.67, `st.context.theme.type` devolve `"light"` ou `"dark"` e pode vir `None` na primeira execução. Use esse valor para marcar o tema com `data-theme` e para escolher as versões `-light` e `-dark` do logo e do avatar. Quando vier `None`, fica valendo o fallback por `prefers-color-scheme` que o `tokens.css` já traz.

Os componentes, com as classes de `componentes/bundle.css`, se aplicam assim aos seletores do Streamlit:

| Elemento no app | Componente / tokens |
| --- | --- |
| `.st-key-masthead` (título + legenda) | `h1` com `--font-serif`, trilha sob o título; legenda em `body-lg`/`text-secondary` |
| `.st-key-examples` (perguntas iniciais) | Lista com linhas finas `border-default`; hover em `bg-subtle` + `text-link`; foco em `border-focus` |
| Mensagem do usuário | **Balão do usuário** (`BalaoUsuario.md`) |
| Mensagem do assistente | **Balão do agente** (`BalaoAgente.md`): mostre o avatar do assistente, que hoje está escondido |
| `st.status` (etapas) | Linha de etapas com a trilha de pontos; `text-muted` |
| `st.info` "Como interpretei" | Quadro em `bg-primary-subtle`, com borda completa e cantos `radius-md`. **Não** use uma faixa só na esquerda |
| `st.warning` / `st.error` | **Aviso** (`Aviso.md`) |
| `st.dataframe` | **Tabela** (`Tabela.md`): números alinhados à direita com `tabular-nums` |
| `.st-key-meta*` (fonte, modelo) | `caption` em `text-muted` acima de uma linha `border-default` |
| Expander "SQL executado" | `bg-code`, `--font-mono` 14px |
| `st.button` | **Botão** (`Botao.md`): "Nova conversa" é fantasma |
| `st.chat_input` | Borda `border-control`, `radius-md`, foco em `border-focus`, placeholder de `voz.md` |

### 3. Logo, favicon e avatar (`streamlit_app.py`)

- `st.set_page_config(page_title="Rastro", page_icon="docs/brand/logos/png/favicon-light-64.png")`.
- Avatar do assistente: `st.chat_message("assistant", avatar="docs/brand/logos/png/avatar-light-128.png")` (ou o `-dark`, conforme o tema). Remova do CSS a regra que esconde `stChatMessageAvatarAssistant`; o avatar do usuário continua escondido.
- Cabeçalho: avalie `st.logo("docs/brand/logos/horizontal-light.svg", icon_image="docs/brand/logos/simbolo-light.svg")`, escolhendo a versão `-dark` pelo tema. O título "Rastro" em serif pode continuar no masthead.

### 4. Textos (de `voz.md`)

| Onde | O que muda |
| --- | --- |
| `EXAMPLES` em `streamlit_app.py` | As 4 perguntas da seção "Sugestões de perguntas iniciais"; o rótulo é "Perguntas para começar" |
| `render_masthead` (caption) | Mensagem de boas-vindas |
| `render_sidebar` ("Aviso") | Aviso fixo "De onde vêm os dados", com os campos preenchidos a partir de `mart.fontes` |
| `NO_RESULTS_TEXT` em `agent/run.py` | Mensagem de "nenhum resultado" (título e corpo; os botões são opcionais) |
| `FAILED_TEXT`, `LLM_DOWN_TEXT` e o `st.error` de conexão em `ask()` | Mensagens de erro de `voz.md`; a exceção crua vai para "Detalhes técnicos" (um expander), não para o texto principal |
| Placeholder de `st.chat_input` | "Pergunte sobre as emendas" (já está certo) |

Se mudar textos que os testes verificam (`tests/test_app.py` e outros), atualize os testes junto.

### 5. Gráficos (quando existirem)

Siga `graficos.md`: ordem fixa de cores, até 5 categorias mais "Outros" e a tabela sempre junto. As paletas já estão no `config.toml`, então Altair, Plotly e Vega-Lite herdam as cores.

## Como verificar

1. `make app` e screenshots do chat vazio e de uma conversa com resposta, aviso e tabela, nos temas claro e escuro (menu ⋮ → Settings).
2. Compare com `componentes/galeria.html`.
3. Navegue só pelo teclado: o foco tem de ser visível em exemplos, botões, campo e expander.
4. `make lint` e `make test`.

## Fora do escopo agora

- **Card de emenda** e **chip de filtro** são componentes prontos para quando o app tiver essas funções; não crie as funções só para usá-los.
- Não altere o comportamento do agente, as consultas nem os dados.
