# Chip de filtro

Filtros rápidos aplicados à pergunta: ano, tipo de emenda, função, município.

- Altura 32px (área de toque de 44px com margem), `radius-full`, `small`.
- Desligado: `bg-surface`, borda `border-control`, `text-secondary`.
- Ligado (`aria-pressed="true"`): `bg-primary-subtle`, borda `fill-primary`, `text-primary` 600 e ícone de confirmação. O estado muda em três sinais além da cor.
- Removível: "×" no fim, com `aria-label="Remover filtro Joinville"`.
- "Adicionar filtro": borda tracejada, `text-link`.
- Um filtro aplicado pelo agente sem a pergunta pedir aparece como aviso de alerta, não como chip ligado.
