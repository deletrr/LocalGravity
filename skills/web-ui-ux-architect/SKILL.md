---
name: Arquiteto de UI/UX para Sites e Web Apps
description: Diretrizes completas de design de interface, usabilidade, hierarquia visual, tipografia, contraste, acessibilidade e responsividade para criar sites modernos.
---

# Skill: Arquiteto de UI/UX para Sites e Web Apps

Use esta skill ao projetar ou refatorar qualquer site, landing page, aplicativo web ou dashboard para garantir visual refinado e excelente usabilidade.

## Principios Fundamentais de UI/UX
1. **Hierarquia Visual Clara**:
   - Uma acao primaria evidente por secao (CTA principal com alto contraste); acoes secundarias mais discretas.
   - Escala tipografica coerente (`clamp()` para titulos fluidos, corpo entre `15px` e `16px`, altura de linha `1.5` a `1.65`, largura maxima de leitura `60ch` a `72ch`).
2. **Sistema de Espacamento e Grid**:
   - Use escala consistente baseada em multiplos de `4px`/`8px` (`8, 12, 16, 24, 32, 48, 64px`).
   - Deixe respiro (whitespace) generoso entre secoes e dentro de cards; evite telas apertadas.
3. **Paleta de Cores e Contraste**:
   - Trabalhe com no maximo 1 cor primaria de acento, 1 cor secundaria de apoio e neutros bem calibrados (fundo, superficie, borda, texto primario, texto secundario).
   - Garanta contraste minimo WCAG AA (`4.5:1` para texto normal, `3:1` para titulos grandes e controles).
4. **Estados Interativos Completos**:
   - Todo botao, link, input e card interativo deve ter estados claros de `:hover`, `:focus-visible`, `:active` e `:disabled`.
   - Sempre trate estados de carregamento (skeleton/spinner), estado vazio (empty state orientativo) e mensagens de erro claras.
5. **Responsividade e Acessibilidade**:
   - Mobile-first com layouts que se adaptam naturalmente (`grid-template-columns: repeat(auto-fit, minmax(260px, 1fr))`).
   - HTML semantico (`header`, `nav`, `main`, `section`, `article`, `footer`, `button` real para acoes, `label` associado a cada `input`, `alt` descritivo em imagens).
6. **Micro-interacoes Subeis**:
   - Transicoes curtas (`150ms` a `220ms` com `ease`), foco em `transform` e `opacity`, respeitando `@media (prefers-reduced-motion: reduce)`.
