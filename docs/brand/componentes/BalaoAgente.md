# Balão do agente

A resposta do Rastro: avatar, linha de etapas, texto, quadro "Como interpretei a pergunta", fonte e ações, nessa ordem.

- O avatar (32px) é o símbolo em bloco; use os tokens `logo-*` para que ele troque de tema sozinho.
- Corpo em `bg-surface`, borda `border-default`, cantos `radius-xl` com o superior esquerdo em `radius-sm`.
- **Etapas:** uma linha em `small`/`text-muted` com a trilha de pontos. Enquanto o agente trabalha, os pontos acendem em sequência (petróleo) e o último fica em `fill-accent`. Com `prefers-reduced-motion`, mostre só o texto da etapa.
- **Texto:** `body`. O número que responde à pergunta pode ir em `text-accent` (ferrugem), uma vez por resposta: é o "destino" do rastro.
- **Como interpretei a pergunta:** fundo `bg-primary-subtle`, cantos `radius-md`, título em `body-strong`. As frases vêm do código, nunca do modelo.
- **Fonte:** sempre presente quando houve consulta, em `caption`/`text-muted`, acima de uma linha `border-default`.
- **Ações:** botões fantasma ("Ver consulta SQL", "Copiar tabela").
- Tabela e gráfico entram entre o texto e a fonte.
