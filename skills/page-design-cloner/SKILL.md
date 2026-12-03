---
name: Copia e Recriacao de Design de Paginas
description: Inspeciona qualquer pagina web com o navegador integrado para extrair estrutura, paleta, tipografia, grid e componentes, recriando o design fielmente em HTML, CSS e JS.
---

# Skill: Copia e Recriacao de Design de Paginas

Use esta skill quando o usuario fornecer uma URL de referencia ou pedir para copiar, inspirar-se ou recriar o design/layout de um site ou aplicacao web.

## Fluxo Obrigatorio
1. **Inspecione a pagina real com o navegador integrado**:
   - Chame `browser_open(url=..., mode="smart")` para ler toda a estrutura de secoes, titulos, menus, tabelas e textos renderizados.
   - Chame `browser_open(url=..., mode="html")` (ou combine com `actions` de scroll) se precisar inspecionar classes, estrutura de header/hero/cards/tabelas e links de assets.
2. **Extraia o sistema visual antes de codificar**:
   - Paleta principal (cor de fundo, superficie dos cards, bordas, cor primaria de destaque, texto principal e secundario).
   - Tipografia (hierarquia de titulos, peso, espacamento e alinhamento).
   - Estrutura de layout (cabecalho fixo ou simples, barra lateral, grid de colunas, largura maxima do container, bordas arredondadas e sombras).
3. **Baixe assets quando necessario**:
   - Se o usuario pedir imagens, icones ou bibliotecas da referencia ou equivalentes livres, baixe com `download_file` para `./assets/` e referencie com caminhos relativos.
4. **Implemente de forma fiel, limpa e responsiva**:
   - Crie/edite diretamente no disco `index.html`, `styles.css` (com design tokens em `:root`, Grid e Flexbox concisos) e `app.js` (interacoes reais: abas, filtros, busca, ordenacao, animacoes leves).
   - Adapte os textos/dados para o objetivo do usuario mantendo a identidade visual, proporcoes e usabilidade da referencia.
   - Nunca cole o codigo inteiro no chat: salve todos os arquivos com `write_file`/`edit_file` e entregue apenas um resumo curto dos arquivos criados.
