---
name: Pesquisa Comparativa e Multi-Fonte
description: Pesquisa ampla na internet cruzando multiplas fontes, benchmarks, tendencias e referencias, gerando relatorios estruturados em Markdown, JSON ou CSV.
---

# Skill: Pesquisa Comparativa e Multi-Fonte

Use esta skill quando o usuario pedir comparativos tecnicos, levantamento de opcoes, benchmarks, referencias de mercado ou relatorios completos baseados em dados atuais da web.

## Processo Estruturado
1. **Decomponha a pergunta**: crie 2 a 4 buscas complementares com `web_search` (em portugues e ingles quando o tema for tecnico) para ampliar a cobertura.
2. **Aprofunde nas melhores fontes**: leia as paginas principais com `fetch_webpage` para extrair dados concretos, numeros, datas, pros e contras.
3. **Cruze e valide**: destaque consensos e divergencias entre fontes; nunca invente metricas ou URLs.
4. **Entregue estruturado**:
   - Resumo executivo direto ao ponto
   - Tabela comparativa clara (criterios, vantagens, limitacoes, recomendacao)
   - Lista de fontes com URLs reais consultadas
5. **Exportacao opcional**: se o usuario quiser salvar a pesquisa no projeto, grave em `docs/pesquisa-<tema>.md` ou `.csv`/`.json` com `write_file`.
