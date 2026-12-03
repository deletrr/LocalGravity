---
name: Pesquisa e Download de Assets para Projetos
description: Busca e baixa arquivos, bibliotecas, fontes, icones SVG, imagens livres, datasets e repositorios diretamente para a pasta do projeto.
---

# Skill: Pesquisa e Download de Assets para Projetos

Use esta skill sempre que um projeto precisar baixar recursos externos (bibliotecas, templates, icones, imagens livres, datasets, arquivos ZIP de repositorios ou documentos) diretamente para o workspace local.

## Fluxo de Trabalho
1. **Identifique o recurso exato**: use `web_search` para localizar a fonte oficial (GitHub Releases, jsDelivr/unpkg CDN, Google Fonts, Wikimedia Commons, repositórios abertos, datasets públicos).
2. **Verifique a URL direta antes de baixar**: use `fetch_webpage` se precisar inspecionar a pagina para obter o link direto de download (raw/zip/min.js/min.css/svg/csv/json).
3. **Organize no projeto**: baixe com `download_file` sempre para subpastas organizadas dentro do projeto:
   - `assets/img/` para imagens e fundos
   - `assets/icons/` para icones SVG
   - `assets/fonts/` para fontes locais
   - `vendor/` ou `libs/` para bibliotecas JS/CSS baixadas para uso offline
   - `data/` para datasets CSV/JSON
4. **Extracao e validacao**: se baixar arquivos `.zip`, extraia com `run_command` (`Expand-Archive -Path ... -DestinationPath ... -Force`) e valide que os arquivos foram extraidos corretamente com `list_directory`.
5. **Licenca e limpeza**: priorize recursos open-source (MIT, Apache 2.0, CC0, Unsplash/Pexels/Wikimedia) e remova arquivos temporarios `.zip` apos extrair se nao forem mais necessarios.
