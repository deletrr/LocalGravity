---
name: Pesquisa Profunda na Internet
description: Busca na web em tempo real, leitura e extração de múltiplas páginas, síntese com citações de fontes e download de arquivos.
---

# Skill: Pesquisa Profunda na Internet

Use esta skill quando precisar de informações atualizadas, documentação técnica, preços, notícias, tutoriais ou verificação de fatos na internet.

## Fluxo de Pesquisa
1. Para perguntas que exigem dados atualizados, tabelas, placares, cotacoes ou paginas dinamicas (JavaScript), use preferencialmente `browser_search_and_read` (pesquisa + abre automaticamente as melhores paginas no navegador integrado headless em segundo plano).
2. Quando ja tiver uma URL especifica ou precisar interagir com a pagina (clicar em abas, rolar, preencher busca, extrair tabelas HTML), use `browser_open` (navegador integrado invisivel que renderiza JavaScript sem tocar no monitor do usuario).
3. Use `web_search` para buscas rapidas de links e `fetch_webpage` para paginas estaticas simples.
4. Cruze informacoes entre fontes reais e entregue uma resposta objetiva, citando as URLs consultadas, seguida de um resumo curto (2 a 4 linhas) do que foi verificado.
5. Nunca invente dados ou tabelas caso uma pagina nao contenha a informacao solicitada.
