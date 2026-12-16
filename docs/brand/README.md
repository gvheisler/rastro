# Rastro

O Rastro responde, em português, para onde foi o dinheiro das emendas parlamentares. Ele consulta dados públicos e mostra a resposta junto com a tabela, a fonte e a consulta usada, para que qualquer pessoa confira cada número. A marca precisa transmitir isso: um guia confiável, técnico quando precisa e fácil de seguir.

**Ideia da marca: seguir o rastro.** O dinheiro sai do orçamento, passa por empenho, liquidação e pagamento e chega a um destino. A identidade desenha esse caminho: uma trilha de pontos que cresce até um anel de chegada.

> Este sistema foi criado a partir do repositório `gvheisler/rastro` (README, prompt do sistema, chat em Streamlit e `style.css`). O projeto ainda muda; trate os textos de exemplo e os números das prévias como ilustrativos.

## Princípios

1. **Mostrar o caminho.** Todo número vem acompanhado de fonte, tabela e consulta. Na interface, nada que pareça conclusivo fica sem a origem à vista.
2. **Números, não juízos.** A marca é neutra: sem cores de partido, sem adjetivos sobre pessoas, sem tom de denúncia.
3. **Técnico e acessível.** Termos como "empenhado" aparecem, mas explicados. Tipografia legível, contraste AA em tudo.
4. **Dizer o que decidiu.** Quando a pergunta deixa dúvida, o Rastro escolhe um padrão e mostra qual escolheu.

## Logo

Conceito escolhido: **Pegadas**. São quatro pontos que crescem ao longo de uma diagonal até um anel com ponto central, o destino, em ferrugem. O logotipo "rastro" é Public Sans semibold, em caixa baixa.

- `logos/horizontal-light.svg` e `horizontal-dark.svg`: símbolo e logotipo, para cabeçalhos (a partir de 120px de largura).
- `vertical-light.svg` e `vertical-dark.svg`: para telas de abertura e perfis.
- `simbolo-light.svg` e `simbolo-dark.svg`: só o símbolo, a partir de 24px.
- `avatar-light.svg` e `avatar-dark.svg`: símbolo em bloco, avatar do chat (32–64px).
- `favicon-light.svg` e `favicon-dark.svg`: versão simplificada para 16–24px (dois pontos e um disco).

Regras completas, área de proteção e usos proibidos estão em `logo.md`. Os outros três conceitos avaliados ficam registrados no design system publicado.

## Cor

A paleta parte do petróleo que o app já usava (`#0F4C5C`) e acrescenta a ferrugem como cor do destino. Evitamos de propósito verde com amarelo, vermelho, azul saturado e laranja vivo, porque são as cores mais associadas a partidos e à bandeira. Petróleo, ferrugem e neutros de papel e tinta não remetem a nenhum lado.

| Papel | Claro | Escuro | Uso |
| --- | --- | --- | --- |
| Primária | `petroleo-800` #0F4C5C | `petroleo-300` #97C3CE | Botão principal, símbolo, links (`text-link`) |
| Secundária | `ferrugem-600` #A94618 | `ferrugem-400` #D78768 | Só o **destino**: o ponto final da trilha, o valor que responde à pergunta |
| Fundo | `papel-50` #F7F6F1 | `papel-950` #0B141A | `bg-canvas` |
| Superfície | `papel-0` #FFFFFF | `papel-900` #141E24 | `bg-surface` |
| Texto | `papel-900` #141E24 | `papel-100` #EDEDE8 | `text-primary` |

**Regras**

- Use sempre os tokens semânticos (`bg-*`, `text-*`, `fill-*`, `border-*`). As escalas (`petroleo-50` a `-950` e as demais) são a matéria-prima.
- A ferrugem aparece pouco: no máximo um destaque por resposta. Nunca indica erro ou alerta.
- Verde, âmbar e vermelho existem só como estados (sucesso, alerta, erro), sempre com ícone e texto. Nunca entram em logo, gráficos ou decoração.
- Os neutros vão de papel quente, no claro, a tinta fria, no escuro: a página lembra um mapa impresso, e o escuro, uma prancheta.

## Tipografia

Três famílias gratuitas do Google Fonts, as mesmas que o app já carrega.

| Uso | Família | Por quê |
| --- | --- | --- |
| Títulos | **Source Serif 4** 600 | Serif editorial, de jornal e relatório: transmite rigor sem ficar frio. Eixo óptico ajusta o desenho em tamanhos grandes. |
| Texto e interface | **Public Sans** 400/500/600 | Desenhada para serviços públicos: neutra, muito legível, com acentos bem resolvidos. |
| Números em tabela | **Public Sans** com `font-variant-numeric: tabular-nums` | Algarismos de largura fixa alinham as colunas de valores. |
| SQL e códigos | **IBM Plex Mono** 400/500 | Mono técnica e legível para a consulta executada e o código da emenda. |

Carregamento: `https://fonts.googleapis.com/css2?family=Public+Sans:wght@400;500;600&family=Source+Serif+4:opsz,wght@8..60,600&family=IBM+Plex+Mono:wght@400;500&display=swap`

Escala: `display` 40, `h1` 32, `h2` 24, `h3` 20 (serif) · `body-lg` 18, `body` 16, `small` 14, `caption` 13 (sans) · `number-hero` 32, `number-table` 15 · `code` 14, `code-id` 13 (mono). Nada abaixo de 13px.

Números: formato brasileiro (`R$ 1.450.000,00`). No texto corrido, arredonde ("R$ 12,4 milhões") e deixe o valor exato na tabela.

## Espaço e forma

- Espaçamento em múltiplos de 4: `space-1` 4px até `space-8` 64px.
- Cantos: `radius-md` 8px em controles e tabela, `radius-lg` 12px em cards, `radius-xl` 16px nos balões, `radius-full` em chips e pontos.
- Separação por linhas finas (`border-default`), não por sombras. Só o card de emenda usa `shadow-card`, e só no claro.
- Largura de leitura do chat: até 736px (46rem), como no app.

## Motivo gráfico: a trilha

A trilha de pontos crescentes com o destino em ferrugem é o elemento que se repete fora do logo:

- **Divisor sob o título** (o app já faz isso no `h1`).
- **Carregando:** os pontos acendem em sequência enquanto o agente trabalha; o último, em ferrugem, acende quando a resposta chega. Com movimento reduzido, nada pisca.
- **Barra do valor pago:** a barra de pago ÷ empenhado termina num ponto ferrugem.

Use com parcimônia: no máximo uma trilha por tela, além do logo.

## Ícones

Material Symbols Outlined (Google Fonts), peso 400, 20px no texto e 18px em botões, sempre na cor do texto ao lado. É a família que o Streamlit já usa. Ícones acompanham palavras e não as substituem, exceto em botões com `aria-label`.

## Componentes do chat

Balão do usuário, balão do agente, card de emenda, tabela, gráfico, botão, chip de filtro e aviso. Cada um tem prévia e regras em `componentes/` (veja `galeria.html`). Os estilos estão em `componentes/bundle.css`, com classes `rs-*` que usam só tokens.

## Dados e gráficos

Paleta categórica de 5 cores validada para daltonismo e para os dois temas: petróleo, ferrugem, violeta, ocre e ameixa, mais "Outros" em cinza. Detalhes em `graficos.md`.

## Voz

Confiável, técnico e acessível: o Rastro fala na primeira pessoa, trata quem pergunta por "você", explica termos e nunca julga. Guia completo, com textos prontos, em `voz.md`.

## Acessibilidade

Todas as combinações de texto e fundo passam WCAG 2.1 AA (4,5:1) nos temas claro e escuro. Bordas de controle e anel de foco passam 3:1. O relatório, com os ajustes feitos, está em `acessibilidade.md`.

## Como usar este sistema

- Cores: leia `tokens.json`; em CSS, use as variáveis `--<nome-do-token>` (por exemplo `var(--text-link)`). O tema escuro troca os valores sozinho.
- Fontes: carregue a URL do Google Fonts acima e use `var(--font-serif)`, `var(--font-sans)` e `var(--font-mono)`.
- Componentes: copie as classes de `componentes/bundle.css` ou reproduza as regras de cada README de componente.
- Logo: use os SVGs de `logos/` sem redesenhar.
