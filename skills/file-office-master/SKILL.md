---
name: Documentos Office, PDF e Arquivos Estruturados
description: Criacao profissional de PDF (create_pdf), Word (.docx), Excel (.xlsx), Markdown/HTML estruturados e leitura/organizacao de arquivos respeitando a estrutura proposta pelo usuario.
---

# Skill: Documentos Office, PDF e Arquivos Estruturados

Use esta skill sempre que o usuario pedir para criar, converter, formatar ou analisar PDFs, documentos Word (`.docx`), planilhas Excel (`.xlsx`), relatorios, historias, curriculos ou arquivos estruturados.

## 1. Criacao de PDF (Ferramenta Nativa `create_pdf`)
- **SEMPRE use a ferramenta nativa `create_pdf`** para gerar ou converter PDFs. Nunca tente usar Internet Explorer, objetos COM ou gambiarras no PowerShell.
- **3 formas diretas de chamar `create_pdf`**:
  1. **A partir de Markdown estruturado** (`output_path`, `markdown`, `title`, `subtitle`, `author`, `theme`): ideal para relatorios, historias, apostilas, manuais, atas e resumos. Suporta titulos (`#`, `##`, `###`), tabelas Markdown, listas, citacoes (`>`), blocos de codigo, imagens locais e quebras de pagina (`<div class="page-break"></div>`).
  2. **A partir de HTML/CSS customizado** (`output_path`, `html`, `page_size`, `orientation`): ideal quando o usuario pede um layout especifico (curriculo em 2 colunas, fatura, certificado, livro ilustrado, dashboard).
  3. **Convertendo arquivo existente** (`output_path`, `source_file`): converte direto um `.md` ou `.html` ja salvo no disco em PDF em uma unica chamada.
- **Temas prontos (`theme`)**:
  - `modern`: relatorios tecnicos, guias, documentacao (padrao).
  - `corporate`: propostas comerciais, relatorios executivos, contratos.
  - `editorial`: historias, livros, artigos, ensaios (tipografia serifada elegante e texto justificado).
  - `minimal`: notas limpas e documentos simples em alto contraste.

## 2. Respeitando a Estrutura Proposta pelo Usuario
Antes de gerar qualquer arquivo (PDF, DOCX, XLSX, HTML ou codigo), mapeie exatamente a estrutura pedida pelo usuario:
1. Identifique todas as secoes, capitulos, colunas ou campos solicitados pelo usuario e mantenha a ordem exata.
2. Nao omita secoes nem use placeholders ("...", "a definir", "inserir aqui") quando o usuario pediu o conteudo completo.
3. Para documentos longos com capitulos/paginas distintas, use `<div class="page-break"></div>` entre secoes principais no `create_pdf`.
4. Apos gerar o PDF, informe o caminho completo, numero de paginas e tamanho retornados por `create_pdf`.

## 3. Criacao de Word (`.docx`) e Excel (`.xlsx`)
- **Leitura**: `read_file` extrai texto automaticamente de `.pdf`, `.docx`, `.xlsx`, `.csv`, `.json`, `.md` e codigo-fonte.
- **Word (`.docx`)**: execute um script Python curto via `run_command` usando `python-docx` (ja instalado no ambiente) com titulos (`add_heading`), paragrafos, tabelas estilizadas e quebras de pagina (`add_page_break`).
- **Excel (`.xlsx`)**: execute um script Python curto via `run_command` usando `openpyxl` (ja instalado) com cabecalhos em negrito, largura automatica de colunas, congelamento de painel (`freeze_panes`) e formulas reais (`=SUM(...)`, `=AVERAGE(...)`) em vez de valores fixos.
- **Organizacao**: use `move_or_copy`, `find_files` e `list_directory` para organizar pastas e arquivos em lote.
