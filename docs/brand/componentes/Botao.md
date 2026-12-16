# Botão

Três variantes. Verbo primeiro, frase curta, sem ponto final.

- **Principal** (`fill-primary` + `text-on-primary`): uma vez por tela, para enviar a pergunta ("Perguntar"). Hover em `fill-primary-hover`.
- **Secundário** (`bg-surface`, borda `border-control`): ações que alteram a visualização ("Ver consulta SQL", "Baixar CSV").
- **Fantasma** (`text-link`, sem borda): ações leves dentro da resposta e na barra lateral ("Nova conversa", "Copiar tabela").
- Altura 40px, `radius-md`, `small` 600, ícone de 18px com `space-2`. No celular, garanta área de toque de 44 × 44px.
- Foco do teclado: contorno de 2px em `border-focus`, afastado 2px. Nunca remova sem substituir.
- Evite botão desabilitado. Se faltar algo para perguntar, deixe o botão ativo e explique ao clicar.
