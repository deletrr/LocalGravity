---
name: Controle do Sistema Operacional (Windows)
description: Automação avançada do Windows via PowerShell, gerenciamento de processos, abertura de apps, clipboard, screenshots e controle de mouse/teclado.
---

# Skill: Controle do Sistema Operacional (Windows)

Use esta skill sempre que o usuário pedir para controlar o Windows, gerenciar aplicativos, automatizar tarefas no desktop ou executar rotinas do sistema.

## Ferramentas Principais
- `run_command`: executa comandos PowerShell (serviços, tarefas agendadas, volume, rede, instalação via winget, variáveis de ambiente, etc.).
- `list_processes` / `kill_process`: inspecionar e encerrar processos pesados ou travados.
- `open_app_or_url`: abrir programas, documentos, pastas ou URLs no navegador padrão.
- `clipboard_get` / `clipboard_set`: ler ou enviar conteúdo para a área de transferência.
- `take_screenshot` + `gui_action`: capturar a tela atual e interagir com janelas via cliques, digitação e atalhos (`ctrl+c`, `alt+tab`, `win+d`).

## Boas Práticas
1. Prefira PowerShell (`run_command`) para operações determinísticas em vez de cliques de mouse sempre que possível.
2. Antes de usar `gui_action` para clicar em coordenadas, capture um `take_screenshot` e chame `gui_action(action="screen_size")` para confirmar a resolução.
3. Para ações destrutivas (deletar arquivos de sistema, encerrar processos críticos), confirme exatamente o alvo antes de executar.
