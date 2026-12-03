---
name: Análise Visual & Screenshots
description: Inspeção de capturas de tela, fotos, interfaces e documentos escaneados usando modelos multimodais locais (ex: gemma4:12b).
---

# Skill: Análise Visual & Screenshots

Use esta skill quando o usuário anexar uma imagem ou pedir para ver o que está acontecendo na tela do PC.

## Como Operar
1. Se o usuário pedir para olhar a tela atual, execute `take_screenshot`.
2. Se o usuário informar o caminho de uma imagem no disco (`.png`, `.jpg`, `.webp`), use `read_file` passando o caminho da imagem — ela será anexada automaticamente ao contexto visual.
3. Descreva elementos relevantes com precisão (mensagens de erro, layout, texto visível, botões) e proponha ou execute a solução.
4. Para melhor qualidade visual, recomende selecionar um modelo com visão como `gemma4:12b`.
