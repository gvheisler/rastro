# Card de emenda

Resumo de uma emenda: código, objeto, tipo, autor, destino, ano e os três valores da execução.

- Fundo `bg-surface`, borda `border-default`, `radius-lg`, `shadow-card`, padding `space-4`, até 420px de largura.
- Código da emenda em `code-id` (mono) e `text-muted`; título em serif (`h3`).
- Tipo da emenda numa etiqueta neutra (`bg-subtle`/`text-secondary`). Nunca cor por tipo ou por partido.
- Autor, destino e ano numa lista de definições (`dt` em `text-muted`).
- Valor pago em `number-hero` com algarismos tabulares. A barra mostra pago ÷ empenhado: trilho `bg-subtle`, preenchimento `fill-primary` e o ponto final em `fill-accent`, que é o destino. A barra tem `aria-label` com a porcentagem.
- Empenhado, liquidado e pago lado a lado, sempre nessa ordem, que é a ordem da execução.
- Nunca adjetive a emenda ("suspeita", "alta"). Só os dados.
