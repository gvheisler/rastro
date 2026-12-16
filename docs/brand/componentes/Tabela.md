# Tabela

O resultado da consulta, sempre mostrado junto com a resposta. É a prova do que o texto diz.

- Moldura `border-default` com `radius-md`, fundo `bg-surface`. Cabeçalho em `bg-subtle`, `caption` 600 em `text-secondary`.
- Linhas separadas por linha fina `border-default`, sem zebra. Hover em `bg-primary-subtle`.
- Números alinhados à direita com `font-variant-numeric: tabular-nums` (`number-table`). Moeda: "R$" vai no cabeçalho ("Valor pago (R$)"), não em cada célula. Formato brasileiro: 1.450.000,00.
- Texto à esquerda. Nomes de município como aparecem nos dados, em caixa normal ("Joinville", não "JOINVILLE").
- Use `caption` descrevendo o que a tabela mede, `th scope="col"` e linha de total em `tfoot` quando fizer sentido.
- Abaixo, a fonte e o aviso de limite ("Resultado limitado às primeiras 200 linhas").
- Em telas estreitas, a tabela rola na horizontal dentro da moldura; a primeira coluna fica fixa.
