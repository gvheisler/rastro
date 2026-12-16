# Gráfico

Barras e linhas para comparar valores. O gráfico ilustra; a tabela comprova e aparece sempre junto.

- Superfície `bg-surface`, borda `border-default`, `radius-md`, padding `space-4`.
- Cores categóricas em ordem fixa: `chart-1` petróleo, `chart-2` ferrugem, `chart-3` violeta, `chart-4` ocre, `chart-5` ameixa. Da sexta categoria em diante, agrupe em "Outros" (`chart-other`).
- A cor segue a entidade, não a posição no ranking: se um filtro tirar uma série, as outras mantêm a cor.
- **Nunca** pinte parlamentares ou partidos com cores de partido. Autores recebem as cores categóricas na ordem, ou uma cor só.
- Uma série só: use `chart-1`. Magnitude contínua (mapa de municípios): escala `petroleo-100` a `petroleo-900`. Variação (alta ou queda): `chart-diverging-neg`, `-mid` e `-pos`.
- Segmentos empilhados com 2px de intervalo; só a ponta de dados tem `radius-sm`.
- Legenda acima do gráfico em `caption`/`text-secondary`; rótulos e valores em tokens de texto, nunca na cor da série.
- Grade `chart-grid` e eixo `chart-axis`, finos. Nunca dois eixos y.
- Hover mostra o valor exato em R$ e a fonte.
