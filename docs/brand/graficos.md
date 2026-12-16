# Gráficos

O Rastro mostra valores e comparações. Os gráficos seguem as mesmas regras de neutralidade da marca e são validados para daltonismo nos dois temas.

## Paleta categórica (ordem fixa)

| Ordem | Token | Claro | Escuro | Nome |
| --- | --- | --- | --- | --- |
| 1 | `chart-1` | #008A9E | #0091A3 | Petróleo |
| 2 | `chart-2` | #C14F18 | #CD5630 | Ferrugem |
| 3 | `chart-3` | #6B4EC7 | #7F62D5 | Violeta |
| 4 | `chart-4` | #DFA72A | #C3931B | Ocre |
| 5 | `chart-5` | #BA469F | #D569B0 | Ameixa |
| Outros | `chart-other` | #9DA7A8 | #656F75 | Cinza |

**Validação** (OKLab, simulação de protanopia e deuteranopia, vizinhos em barras, pilhas e linhas):

| | Claro (sobre #FFFFFF) | Escuro (sobre #141E24) |
| --- | --- | --- |
| Pior separação para daltonismo | ΔE 17,8 (meta ≥ 8) | ΔE 16,8 |
| Pior separação para visão comum | ΔE 26,0 (mínimo 15) | ΔE 22,9 |
| Contraste com o fundo | Todas ≥ 3:1, menos ocre (2,2:1) | Todas ≥ 3:1 |

O ocre no tema claro pede rótulos visíveis ou a tabela ao lado. O Rastro sempre mostra a tabela, então a regra já é cumprida.

**Limites**

- Até 5 categorias por gráfico; da 6ª em diante, agrupe em "Outros".
- Em dispersão, mapas e pequenos múltiplos (todas as cores visíveis ao mesmo tempo), use só as 3 primeiras (ΔE mínimo 13,3 no claro e 10,7 no escuro).
- A cor segue a entidade, não a posição: se um filtro remove uma série, as outras mantêm a cor.
- Nunca use cores de partido para parlamentares ou partidos, nem verde e amarelo juntos.

## Outras escalas

- **Sequencial** (magnitude, mapa de municípios): `petroleo-100` → `petroleo-900`, de claro (pouco) a escuro (muito).
- **Divergente** (variação, acima ou abaixo da média): `chart-diverging-neg` (ferrugem) ↔ `chart-diverging-mid` (cinza) ↔ `chart-diverging-pos` (petróleo).
- **Estados** (verde, âmbar, vermelho) nunca entram em gráficos como série.

## Forma

- Barras horizontais para rankings de municípios e autores (os nomes cabem).
- Linhas para valores ao longo dos anos; o ano em andamento com linha tracejada e nota "ano em andamento".
- Barras empilhadas para composição (tipos de emenda), com 2px de intervalo entre segmentos.
- Nada de pizza com mais de 3 fatias, 3D ou eixo y duplo.
- Marcas finas: linhas de 2px, pontos de 8px ou mais, cantos de 4px só na ponta da barra.
- Rótulos diretos em até 4 séries; legenda acima com 2 séries ou mais.
- Valores e rótulos em `text-primary`/`text-secondary`, nunca na cor da série.
- Hover em todas as marcas mostra o valor exato em R$, o ano e a fonte.
