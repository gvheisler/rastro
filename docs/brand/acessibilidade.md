# Acessibilidade

Auditoria WCAG 2.1 AA das cores do sistema, feita na criação da marca (15/12/2026). Critérios: **1.4.3** texto ≥ 4,5:1 (todo o texto do chat tem menos de 24px, então vale 4,5:1 sempre) e **1.4.11** bordas de controle, anel de foco e elementos gráficos ≥ 3:1.

## Resumo

- 88 combinações verificadas (44 por tema). Na primeira proposta, 13 falhavam; depois dos ajustes abaixo, **todas passam**.
- Menor contraste de texto depois do ajuste: 4,82:1 (`text-success` sobre `bg-canvas`, claro).
- Logo: todos os elementos gráficos ≥ 4,8:1 nos dois temas.
- Gráficos: validados para daltonismo; o ocre no claro (2,2:1) é compensado com rótulos e tabela.

## Ajustes feitos

| Tema | Token | Antes | Depois | Por quê |
| --- | --- | --- | --- | --- |
| Claro | `text-muted` | #7E888D (3,1–3,6:1) | #5B656B | Falhava em todos os fundos |
| Claro | `text-link` | #187587 (4,55:1 em subtle) | #115C6B | Passava no limite; ganhou folga |
| Claro | `text-accent` | #B4532A (4,25:1 em subtle) | #A94618 | Falhava sobre bg-subtle |
| Claro | `text-warning` | #B7791F (3,4–3,6:1) | #905C01 | O âmbar do app atual falhava em todos os fundos |
| Claro | `border-control` | #C3C9C5 (1,6:1) | #7E888D | Bordas de campo e botão precisam de 3:1 |
| Escuro | `text-muted` | #7E888D (4,1:1 em subtle) | #9DA7A8 | Falhava sobre bg-subtle |
| Escuro | `border-control` | #4B565C (2,2–2,5:1) | #656F75 | Bordas de campo e botão precisam de 3:1 |

## Tema claro: todas as combinações

| Primeiro plano | Fundo | Cores | Contraste | Mínimo | Resultado |
| --- | --- | --- | --- | --- | --- |
| `text-primary` | `bg-canvas` | #141E24 / #F7F6F1 | 15,64:1 | 4,5:1 | Passa |
| `text-primary` | `bg-surface` | #141E24 / #FFFFFF | 16,92:1 | 4,5:1 | Passa |
| `text-primary` | `bg-subtle` | #141E24 / #EDEDE8 | 14,41:1 | 4,5:1 | Passa |
| `text-primary` | `bg-user` | #141E24 / #E9FAFF | 15,78:1 | 4,5:1 | Passa |
| `text-secondary` | `bg-canvas` | #4B565C / #F7F6F1 | 6,97:1 | 4,5:1 | Passa |
| `text-secondary` | `bg-surface` | #4B565C / #FFFFFF | 7,54:1 | 4,5:1 | Passa |
| `text-secondary` | `bg-subtle` | #4B565C / #EDEDE8 | 6,42:1 | 4,5:1 | Passa |
| `text-secondary` | `bg-user` | #4B565C / #E9FAFF | 7,03:1 | 4,5:1 | Passa |
| `text-muted` | `bg-canvas` | #5B656B / #F7F6F1 | 5,52:1 | 4,5:1 | Passa |
| `text-muted` | `bg-surface` | #5B656B / #FFFFFF | 5,97:1 | 4,5:1 | Passa |
| `text-muted` | `bg-subtle` | #5B656B / #EDEDE8 | 5,08:1 | 4,5:1 | Passa |
| `text-muted` | `bg-user` | #5B656B / #E9FAFF | 5,57:1 | 4,5:1 | Passa |
| `text-link` | `bg-canvas` | #115C6B / #F7F6F1 | 7,01:1 | 4,5:1 | Passa |
| `text-link` | `bg-surface` | #115C6B / #FFFFFF | 7,59:1 | 4,5:1 | Passa |
| `text-link` | `bg-subtle` | #115C6B / #EDEDE8 | 6,46:1 | 4,5:1 | Passa |
| `text-link` | `bg-user` | #115C6B / #E9FAFF | 7,08:1 | 4,5:1 | Passa |
| `text-accent` | `bg-canvas` | #A94618 / #F7F6F1 | 5,43:1 | 4,5:1 | Passa |
| `text-accent` | `bg-surface` | #A94618 / #FFFFFF | 5,87:1 | 4,5:1 | Passa |
| `text-accent` | `bg-subtle` | #A94618 / #EDEDE8 | 5,0:1 | 4,5:1 | Passa |
| `text-accent` | `bg-user` | #A94618 / #E9FAFF | 5,48:1 | 4,5:1 | Passa |
| `text-primary` | `bg-code` | #141E24 / #EDEDE8 | 14,41:1 | 4,5:1 | Passa |
| `text-primary` | `bg-primary-subtle` | #141E24 / #E9FAFF | 15,78:1 | 4,5:1 | Passa |
| `text-link` | `bg-primary-subtle` | #115C6B / #E9FAFF | 7,08:1 | 4,5:1 | Passa |
| `text-accent` | `bg-accent-subtle` | #A94618 / #FEF4F1 | 5,43:1 | 4,5:1 | Passa |
| `text-primary` | `bg-accent-subtle` | #141E24 / #FEF4F1 | 15,65:1 | 4,5:1 | Passa |
| `text-on-primary` | `fill-primary` | #FFFFFF / #0F4C5C | 9,51:1 | 4,5:1 | Passa |
| `text-on-primary` | `fill-primary-hover` | #FFFFFF / #09343C | 13,39:1 | 4,5:1 | Passa |
| `text-success` | `bg-success` | #2A7B47 / #E9FDED | 4,91:1 | 4,5:1 | Passa |
| `text-success` | `bg-surface` | #2A7B47 / #FFFFFF | 5,22:1 | 4,5:1 | Passa |
| `text-success` | `bg-canvas` | #2A7B47 / #F7F6F1 | 4,82:1 | 4,5:1 | Passa |
| `text-primary` | `bg-success` | #141E24 / #E9FDED | 15,91:1 | 4,5:1 | Passa |
| `text-warning` | `bg-warning` | #905C01 / #FEF5EB | 5,24:1 | 4,5:1 | Passa |
| `text-warning` | `bg-surface` | #905C01 / #FFFFFF | 5,65:1 | 4,5:1 | Passa |
| `text-warning` | `bg-canvas` | #905C01 / #F7F6F1 | 5,22:1 | 4,5:1 | Passa |
| `text-primary` | `bg-warning` | #141E24 / #FEF5EB | 15,69:1 | 4,5:1 | Passa |
| `text-error` | `bg-error` | #AF3C3A / #FEF4F3 | 5,51:1 | 4,5:1 | Passa |
| `text-error` | `bg-surface` | #AF3C3A / #FFFFFF | 5,95:1 | 4,5:1 | Passa |
| `text-error` | `bg-canvas` | #AF3C3A / #F7F6F1 | 5,5:1 | 4,5:1 | Passa |
| `text-primary` | `bg-error` | #141E24 / #FEF4F3 | 15,67:1 | 4,5:1 | Passa |
| `border-control` | `bg-surface` | #7E888D / #FFFFFF | 3,62:1 | 3:1 | Passa |
| `border-control` | `bg-canvas` | #7E888D / #F7F6F1 | 3,35:1 | 3:1 | Passa |
| `border-focus` | `bg-surface` | #187587 / #FFFFFF | 5,34:1 | 3:1 | Passa |
| `border-focus` | `bg-canvas` | #187587 / #F7F6F1 | 4,93:1 | 3:1 | Passa |
| `fill-primary` | `bg-canvas` | #0F4C5C / #F7F6F1 | 8,79:1 | 3:1 | Passa |

## Tema escuro: todas as combinações

| Primeiro plano | Fundo | Cores | Contraste | Mínimo | Resultado |
| --- | --- | --- | --- | --- | --- |
| `text-primary` | `bg-canvas` | #EDEDE8 / #0B141A | 15,83:1 | 4,5:1 | Passa |
| `text-primary` | `bg-surface` | #EDEDE8 / #141E24 | 14,41:1 | 4,5:1 | Passa |
| `text-primary` | `bg-subtle` | #EDEDE8 / #1E282E | 12,79:1 | 4,5:1 | Passa |
| `text-primary` | `bg-user` | #EDEDE8 / #072329 | 13,95:1 | 4,5:1 | Passa |
| `text-secondary` | `bg-canvas` | #C3C9C5 / #0B141A | 11,05:1 | 4,5:1 | Passa |
| `text-secondary` | `bg-surface` | #C3C9C5 / #141E24 | 10,06:1 | 4,5:1 | Passa |
| `text-secondary` | `bg-subtle` | #C3C9C5 / #1E282E | 8,93:1 | 4,5:1 | Passa |
| `text-secondary` | `bg-user` | #C3C9C5 / #072329 | 9,74:1 | 4,5:1 | Passa |
| `text-muted` | `bg-canvas` | #9DA7A8 / #0B141A | 7,55:1 | 4,5:1 | Passa |
| `text-muted` | `bg-surface` | #9DA7A8 / #141E24 | 6,87:1 | 4,5:1 | Passa |
| `text-muted` | `bg-subtle` | #9DA7A8 / #1E282E | 6,1:1 | 4,5:1 | Passa |
| `text-muted` | `bg-user` | #9DA7A8 / #072329 | 6,65:1 | 4,5:1 | Passa |
| `text-link` | `bg-canvas` | #97C3CE / #0B141A | 9,75:1 | 4,5:1 | Passa |
| `text-link` | `bg-surface` | #97C3CE / #141E24 | 8,87:1 | 4,5:1 | Passa |
| `text-link` | `bg-subtle` | #97C3CE / #1E282E | 7,88:1 | 4,5:1 | Passa |
| `text-link` | `bg-user` | #97C3CE / #072329 | 8,59:1 | 4,5:1 | Passa |
| `text-accent` | `bg-canvas` | #D78768 / #0B141A | 6,69:1 | 4,5:1 | Passa |
| `text-accent` | `bg-surface` | #D78768 / #141E24 | 6,09:1 | 4,5:1 | Passa |
| `text-accent` | `bg-subtle` | #D78768 / #1E282E | 5,4:1 | 4,5:1 | Passa |
| `text-accent` | `bg-user` | #D78768 / #072329 | 5,9:1 | 4,5:1 | Passa |
| `text-primary` | `bg-code` | #EDEDE8 / #1E282E | 12,79:1 | 4,5:1 | Passa |
| `text-primary` | `bg-primary-subtle` | #EDEDE8 / #072329 | 13,95:1 | 4,5:1 | Passa |
| `text-link` | `bg-primary-subtle` | #97C3CE / #072329 | 8,59:1 | 4,5:1 | Passa |
| `text-accent` | `bg-accent-subtle` | #D78768 / #361406 | 6,0:1 | 4,5:1 | Passa |
| `text-primary` | `bg-accent-subtle` | #EDEDE8 / #361406 | 14,2:1 | 4,5:1 | Passa |
| `text-on-primary` | `fill-primary` | #0B141A / #97C3CE | 9,75:1 | 4,5:1 | Passa |
| `text-on-primary` | `fill-primary-hover` | #0B141A / #BFDCE3 | 12,9:1 | 4,5:1 | Passa |
| `text-success` | `bg-success` | #74AE84 / #0B2614 | 6,25:1 | 4,5:1 | Passa |
| `text-success` | `bg-surface` | #74AE84 / #141E24 | 6,55:1 | 4,5:1 | Passa |
| `text-success` | `bg-canvas` | #74AE84 / #0B141A | 7,2:1 | 4,5:1 | Passa |
| `text-primary` | `bg-success` | #EDEDE8 / #0B2614 | 13,74:1 | 4,5:1 | Passa |
| `text-warning` | `bg-warning` | #C3955A / #2E1B00 | 6,1:1 | 4,5:1 | Passa |
| `text-warning` | `bg-surface` | #C3955A / #141E24 | 6,26:1 | 4,5:1 | Passa |
| `text-warning` | `bg-canvas` | #C3955A / #0B141A | 6,88:1 | 4,5:1 | Passa |
| `text-primary` | `bg-warning` | #EDEDE8 / #2E1B00 | 14,05:1 | 4,5:1 | Passa |
| `text-error` | `bg-error` | #DD817A / #38110F | 5,97:1 | 4,5:1 | Passa |
| `text-error` | `bg-surface` | #DD817A / #141E24 | 6,04:1 | 4,5:1 | Passa |
| `text-error` | `bg-canvas` | #DD817A / #0B141A | 6,64:1 | 4,5:1 | Passa |
| `text-primary` | `bg-error` | #EDEDE8 / #38110F | 14,24:1 | 4,5:1 | Passa |
| `border-control` | `bg-surface` | #656F75 / #141E24 | 3,29:1 | 3:1 | Passa |
| `border-control` | `bg-canvas` | #656F75 / #0B141A | 3,62:1 | 3:1 | Passa |
| `border-focus` | `bg-surface` | #97C3CE / #141E24 | 8,87:1 | 3:1 | Passa |
| `border-focus` | `bg-canvas` | #97C3CE / #0B141A | 9,75:1 | 3:1 | Passa |
| `fill-primary` | `bg-canvas` | #97C3CE / #0B141A | 9,75:1 | 3:1 | Passa |

## Além da cor

- **Foco visível (2.4.7):** contorno de 2px em `border-focus`, afastado 2px, em botões, chips, links e no campo de pergunta.
- **Área de toque (2.5.5):** botões de 40px e chips de 32px recebem margem para 44 × 44px no celular.
- **Cor não é o único sinal (1.4.1):** avisos têm ícone e título; chips ligados mudam fundo, borda, peso e ícone; séries de gráfico têm legenda e rótulo.
- **Leitores de tela:** conversa com `role="log"`; avisos de erro com `role="alert"`; barra de pago ÷ empenhado com `aria-label` da porcentagem; tabelas com `caption` e `th scope`; logo com `<title>`.
- **Movimento:** a trilha de carregamento respeita `prefers-reduced-motion`.
- **Texto:** mínimo de 13px, entrelinha de 1,5 ou mais no texto corrido; o layout aguenta zoom de 200% numa coluna só.
- **Teste manual pendente:** navegação por teclado e leitores de tela (NVDA, VoiceOver) no app real, quando os componentes forem implementados no Streamlit.
