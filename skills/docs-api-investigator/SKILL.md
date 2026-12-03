---
name: Investigador de Documentacao e APIs
description: Pesquisa tecnica aprofundada em documentacoes oficiais, APIs, pacotes PyPI/npm, changelogs e solucoes de erros antes de codificar.
---

# Skill: Investigador de Documentacao e APIs

Use esta skill antes de integrar uma biblioteca, API externa, framework ou corrigir erros complexos de dependencias.

## Metodologia
1. **Consulte fontes primarias**: use `web_search` combinando o nome da tecnologia + versao + termo exato (ex: `fastapi streaming response docs`, `chart.js v4 responsive options`).
2. **Leia a documentacao real**: abra os 2 ou 3 links oficiais mais relevantes com `fetch_webpage` em vez de depender de memoria antiga ou snippets incompletos.
3. **Cheque compatibilidade e versoes**: ao baixar ou instalar dependencias (via `pip`, `npm` ou CDN), confirme a versao atual e os parametros suportados.
4. **Baixe exemplos ou specs**: quando houver OpenAPI/Swagger JSON, schemas ou exemplos oficiais, salve localmente com `download_file` na pasta `docs/` do projeto para consulta rapida.
5. **Sintese acionavel**: resuma os endpoints, parametros obrigatorios, limites e exemplos minimos antes de escrever o codigo.
