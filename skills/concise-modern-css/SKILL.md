---
name: CSS Moderno e Conciso
description: Escrita de CSS enxuto, escalavel e sem repeticao usando variaveis CSS, Grid, Flexbox, clamp(), seletores modernos e zero hacks.
---

# Skill: CSS Moderno e Conciso

Use esta skill sempre que escrever ou refatorar folhas de estilo para manter o CSS curto, legivel, facil de manter e de alta performance.

## Regras para CSS Conciso
1. **Design Tokens no `:root`**: centralize cores, espacos, raios de borda, sombras e fontes em variaveis (`--bg`, `--surface`, `--text`, `--accent`, `--radius`, `--space-md`). Nunca repita codigos hex espalhados pelo arquivo.
2. **Reset Minimo**:
   ```css
   *, *::before, *::after { box-sizing: border-box; margin: 0; }
   img, svg { display: block; max-width: 100%; }
   button, input, select, textarea { font: inherit; color: inherit; }
   ```
3. **Prefira Grid e Flexbox com `gap`**:
   - Use `gap` em vez de margens negativas ou `margin-right` em filhos.
   - Use `display: grid; place-items: center;` para centralizacao em 2 linhas.
   - Use `grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr))` para grids responsivos sem media queries extras.
4. **Tipografia e Espacamento Fluidos**:
   - Use `clamp(1.75rem, 3vw + 1rem, 3rem)` em titulos para eliminar multiplos breakpoints manuais.
5. **Seletores Limpos e Baixa Especificidade**:
   - Prefira classes simples e diretas (`.card`, `.btn`, `.btn-primary`) em vez de cadeias profundas (`div > section ul li a`).
   - Use `:is()` e `:where()` para agrupar seletores repetitivos sem inflar especificidade.
   - Evite `!important` (exceto utilitarios explicitos como `.hidden { display: none !important; }`).
6. **Animacoes Leves**: anime apenas `transform`, `opacity` e `background-color`/`border-color`; evite animar `width`, `height`, `top` ou `left`.
