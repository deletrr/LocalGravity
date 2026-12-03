---
name: JavaScript Moderno e Conciso
description: Padroes de JavaScript ES2023+ limpo, enxuto, modular, seguro contra XSS e sem boilerplate desnecessario.
---

# Skill: JavaScript Moderno e Conciso

Use esta skill ao escrever ou refatorar codigo JavaScript para sites e aplicacoes web, mantendo o codigo curto, claro, rapido e livre de bugs comuns.

## Padroes de Codigo Conciso
1. **Helpers Curtos e Expressivos**:
   ```js
   const $ = (sel, root = document) => root.querySelector(sel);
   const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
   ```
2. **Estado Centralizado + Renderizacao Previsivel**:
   - Guarde o estado da pagina em um objeto unico (`const state = { ... }`) e crie funcoes curtas (`renderList()`, `renderStats()`) em vez de espalhar mutacoes soltas no DOM.
3. **Delegacao de Eventos**:
   - Em listas dinamicas, adicione um unico listener no elemento pai usando `e.target.closest("[data-action]")` em vez de registrar dezenas de listeners individuais.
4. **Assincronismo Seguro**:
   - Use `async/await` com `try/catch/finally`, `AbortController` para timeouts/cancelamento e validacao de `res.ok` em todo `fetch()`.
5. **Seguranca no DOM**:
   - Use `textContent` para texto vindo do usuario ou APIs; quando precisar gerar HTML, sempre passe valores dinamicos por uma funcao `escapeHtml()`.
6. **Zero Boilerplate**:
   - Use destructuring, optional chaining (`?.`), nullish coalescing (`??`), `Array.prototype.map/filter/reduce`, `Object.entries()` e template literals.
   - Quebre funcoes longas em funcoes pequenas com responsabilidade unica (idealmente menos de 30 linhas cada).
   - Evite variaveis globais desnecessarias (use `<script type="module">` ou escopo de modulo).
