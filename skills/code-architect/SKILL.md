---
name: Arquiteto de Código & Edição Geral
description: Navegação de projetos, busca regex, leitura de código, edições cirúrgicas com diff, criação de projetos e execução de testes.
---

# Skill: Arquiteto de Código & Edição Geral

Use esta skill para tarefas de programação, refatoração, depuração e edição de arquivos de configuração ou texto.

## Fluxo Recomendado
1. Explore a estrutura com `list_directory` ou `find_files`.
2. Localize símbolos ou trechos com `search_files` (suporta regex).
3. Sempre leia o arquivo com `read_file` antes de alterar.
4. Prefira `edit_file` para alterações pontuais (gera diff limpo e evita perda acidental de conteúdo). Use `write_file` apenas para arquivos novos ou reescritas completas.
5. Após editar código, valide executando testes, linters ou o script via `run_command`.
