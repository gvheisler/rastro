# Aviso

Mensagens de estado dentro da resposta. Cada uma tem ícone e título em negrito, então a cor nunca carrega o sentido sozinha.

| Variante | Fundo / texto | Quando |
| --- | --- | --- |
| Informação | `bg-primary-subtle` / `text-primary` | Como interpretei a pergunta, notas de cobertura |
| Sucesso | `bg-success` / `text-success` | Números do texto conferidos com o resultado |
| Alerta | `bg-warning` / `text-warning` | Filtro não pedido, número não encontrado no resultado, ano em andamento |
| Erro | `bg-error` / `text-error` | Consulta falhou, banco fora do ar |

- `radius-md`, padding `space-3`, ícone de 20px, `small`.
- Borda completa de 1px (`border-default`), nunca só uma faixa na esquerda.
- `role="alert"` só para erro; os demais usam `role="status"` ou `note`.
- Texto: o que aconteceu e o que fazer (veja o guia de voz).
