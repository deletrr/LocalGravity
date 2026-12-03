---
name: Construtor de Landing Pages e Dashboards
description: Padroes praticos de arquitetura de paginas, componentes reutilizaveis, temas claro/escuro e navegacao para sites institucionais, SaaS e paineis administrativos.
---

# Skill: Construtor de Landing Pages e Dashboards

Use esta skill para estruturar rapidamente sites completos e funcionais com layout profissional e alta conversao ou produtividade.

## Estrutura para Landing Pages e Sites
1. **Cabecalho (Header)**: logo, 3 a 5 links objetivos e 1 botao principal; menu mobile limpo sem dependencias pesadas.
2. **Hero Section**: proposta de valor clara em 1 frase forte, subtitulo explicativo curto, CTA primario + secundario e elemento visual de apoio (mockup, diagrama ou preview interativo).
3. **Secoes de Prova e Conteudo**: bento grid de recursos, fluxo "como funciona" em 3 passos, comparativo ou tabela de planos e FAQ com `<details>/<summary>` nativo.
4. **Rodape (Footer)**: links organizados em colunas, informacoes de contato e copyright.

## Estrutura para Dashboards e Web Apps
1. **Shell de Aplicacao**: barra lateral colapsavel + barra superior com busca/filtros + area principal com scroll independente.
2. **Cards de KPI**: numero principal em destaque, rotulo claro e variacao/tendencia legivel.
3. **Tabelas e Listas**: filtros instantaneos, ordenacao por coluna, badges de status e acoes rapidas sem poluir a linha.
4. **Tema Claro/Escuro**: implemente via variaveis CSS em `:root` e `[data-theme="light"]`, persistindo a escolha do usuario em `localStorage`.
5. **Organizacao de Arquivos**:
   - `index.html` (estrutura semantica limpa)
   - `css/tokens.css` e `css/styles.css` (ou `styles.css` unico bem dividido)
   - `js/app.js` (logica modular)
   - `assets/` (imagens, icones SVG e bibliotecas baixadas)
