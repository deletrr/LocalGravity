# LocalGravity - Local Agentic Studio

LocalGravity e um estudio desktop agencial 100% local para Windows, inspirado na interface do Antigravity e projetado para usar toda a capacidade de hardware do seu PC com modelos de linguagem (LLMs) locais ou remotos via Ollama.

---

## 1. Requisitos Necessarios

### Sistema Operacional e Software
- **Sistema Operacional**: Windows 10 ou Windows 11 (64 bits).
- **Microsoft Edge e WebView2 Runtime**: ja vem pre-instalados no Windows 10/11 (usados pela janela desktop nativa e pelo navegador integrado headless do agente).
- **Ollama**: instalado localmente (https://ollama.com) para rodar LLMs na propria maquina, ou acesso de rede a um servidor Ollama externo.
- **Python 3.11+**: necessario apenas se voce for rodar a partir do codigo-fonte ou recompilar o executavel.

### Hardware Recomendado
- **Minimo**: CPU 4 nucleos, 8 GB de RAM (modelos 3B a 7B).
- **Recomendado**: CPU 8+ nucleos, 16 a 32 GB de RAM e GPU dedicada com 8 GB ou mais de VRAM (modelos 9B a 14B).
- **Multi-GPU**: suporta sistemas com multiplas GPUs (por exemplo, 2x NVIDIA GTX 1070 = 16 GB VRAM total), aproveitando `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_MAX_LOADED_MODELS=2` e `OLLAMA_NUM_PARALLEL=2`.

---

## 2. Instalacao e Como Executar

### Opcao A - Usando o Release Compilado (Mais Rapido)
1. Baixe o arquivo `LocalGravity-v1.0.3-win64.zip` (versao mais recente) na pagina de **Releases** deste repositorio.
2. Extraia o conteudo em uma pasta de sua preferencia (ex: `C:\Users\SeuUsuario\Desktop\LocalGravity`).
3. Certifique-se de ter o **Ollama** instalado e ao menos um modelo baixado, por exemplo:
   ```powershell
   ollama pull qwen3.5:9b
   ollama pull qwen2.5-coder:14b
   ollama pull gemma4:12b
   ```
4. Execute **`LocalGravity.exe`** (ou o atalho `LocalGravity.lnk`).
   - *Nota sobre Windows 11 Smart App Control*: se o Windows bloquear executaveis locais sem assinatura digital, utilize a Opcao B (executando via `pythonw.exe` assinado).

### Opcao B - Instalacao a partir do Codigo-Fonte
1. Clone o repositorio:
   ```powershell
   git clone https://github.com/<seu-usuario>/LocalGravity.git
   cd LocalGravity
   ```
2. Crie o ambiente virtual com Python 3.11+ e instale as dependencias:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r requirements.txt
   ```
3. Inicie a aplicacao:
   ```powershell
   .\.venv\Scripts\pythonw.exe src\main.py
   ```
4. (Opcional) Para gerar o executavel `LocalGravity.exe`:
   ```powershell
   .\.venv\Scripts\pyinstaller.exe --noconfirm --clean --windowed --onedir --name LocalGravity --icon src\icon.ico --contents-directory _runtime --add-data "src\frontend;frontend" --collect-all webview --collect-all clr_loader --collect-all pythonnet --collect-all ddgs --collect-all primp --collect-all playwright src\main.py
   ```

---

## 3. O que a Aplicacao Faz

### Interface Desktop Estilo Antigravity (Arquitetura de 2 Processos)
- **Processo UI isolado** (`pywebview` + Edge WebView2) separado do **processo Backend** (FastAPI + Uvicorn), garantindo interface fluida sem travamentos mesmo durante inferencia pesada ou execucao de ferramentas.
- **Barra Superior**: seletor de pasta de trabalho (Workspace), seletor de modelo Ollama, botoes **Conectar** e **Desligar Modelo** (libera VRAM/RAM instantaneamente com `keep_alive: 0`), seletor de modo de execucao (**Agente Completo**, **Confirmar Criticos** ou **Apenas Chat**) e telemetria ao vivo de GPU VRAM, CPU e RAM.
- **Barra Lateral Esquerda**:
  - **Conversas**: historico completo salvo em SQLite (`data/localgravity.db`).
  - **Arquivos**: explorador de pastas do workspace com abertura direta no editor.
  - **Skills**: lista de skills em `skills/` com ativacao/desativacao individual, edicao e criacao de novas skills.
- **Area Central (Chat Agencial)**:
  - Streaming em tempo real, blocos de codigo com botao **Copiar**, cards colapsaveis de ferramentas executadas com argumentos/saidas/diffs, anexo de imagens para modelos visuais e captura rapida de tela.
  - **Acoes por Mensagem**: botao **Copiar** (nas mensagens do usuario e do modelo), **Resetar Prompt / Repetir** (para refazer em caso de erro) e **Curtir / Nao Curtir** (com nota opcional de ajuste).
  - **Raciocinio Silencioso**: o modelo mantem o raciocinio interno completo para planejar e editar arquivos, mas oculta o monologo longo durante a digitacao e entrega apenas a resposta direta e objetiva.
- **Painel Direito (4 Abas)**:
  - **Editor**: visualizacao e edicao direta de arquivos de codigo, texto ou skills.
  - **Terminal**: console PowerShell integrado rodando no workspace ativo.
  - **Ollama Log**: console ao vivo mostrando modelos carregados na VRAM, atividade em tempo real do LocalGravity/Multi-Modelo (incluindo tokens/s) e o `server.log` oficial do Ollama, com botoes **Pausar**, **Atualizar**, **Limpar** e **Fechar Ollama**.
  - **Hardware**: telemetria em tempo real de cada GPU, CPU e RAM; configuracao de **IP local ou externo** do servidor Ollama (padrao `http://127.0.0.1:11434`); parametros de performance com baloes de ajuda `(?)`; configuracao do **Modo Multi-Modelo**; download de novos modelos (com link direto para o catalogo oficial `ollama.com/library`) e botao **Atualizar Todos os Modelos Instalados**.

---

## 4. Acoes "/" (Slash Commands)

Digite `/` no campo de mensagem (ou clique em **`/ Acoes`**) para abrir o menu interativo. Voce pode combinar comandos (ex: `/limpo /editar ...`):

- `/editar`: forca leitura e edicao real dos arquivos existentes no disco (roteia automaticamente para o especialista `coder` quando Multi-Modelo esta ativo).
- `/criar`: forca criacao real de arquivos e projetos completos no workspace.
- `/limpo`: executa todas as ferramentas silenciosamente sem texto intermediario e deixa no chat apenas um resumo breve ao concluir.
- `/equipe`: aciona o pipeline cooperativo Multi-Modelo (Pesquisa + Codigo trabalhando juntos).
- `/pesquisar`: forca pesquisa web real usando o navegador integrado headless.
- `/clonar-design`: inspeciona uma pagina de referencia e recria o design fielmente em HTML, CSS e JS.
- `/tela`: captura screenshot da tela atual e aciona o especialista visual.

---

## 5. Modo Multi-Modelo (Especialistas Cooperativos)

Na aba **Hardware**, voce pode ativar a colaboracao entre modelos locais:
- **Especialista Codigo (`coder`)**: recomendado `qwen2.5-coder:14b` — focado em ler, criar, refatorar e editar arquivos no disco.
- **Especialista Visao (`vision`)**: recomendado `gemma4:12b` — acionado automaticamente quando voce anexa imagens ou pede analise de tela.
- **Especialista Pesquisa (`research`)**: recomendado `qwen3.5:9b` — pesquisa na web e navega em paginas dinamicas com o navegador integrado.

Quando voce pede tarefas que combinam pesquisa/clonagem web com criacao/edicao de codigo (ou usa `/equipe` e `/clonar-design`), o especialista `research` coleta os dados reais primeiro e repassa automaticamente para o especialista `coder` aplicar as alteracoes nos arquivos.

---

## 6. Banco SQLite de Aprendizado (`data/learning.db`)

Todas as avaliacoes feitas nos botoes **Curtir** e **Nao Curtir** (junto com notas opcionais de ajuste) e licoes registradas ficam gravadas em `data/learning.db`. O agente consulta esse banco automaticamente a cada turno para manter padroes aprovados e evitar erros ja corrigidos por voce.

---

## 7. Ferramentas Integradas (28 Ferramentas)

- **Arquivos e Documentos**: `list_directory`, `read_file` (texto, codigo, PDF, Word `.docx`, Excel `.xlsx`, imagens), `write_file`, `edit_file` (com diff unificado), `search_files` (texto/regex), `find_files` (glob), `move_or_copy`, `delete_path`.
- **Controle do Sistema Operacional (Windows)**: `run_command` (PowerShell), `get_system_info`, `list_processes`, `kill_process`, `open_app_or_url`, `clipboard_get`, `clipboard_set`, `take_screenshot`, `gui_action` (mouse e teclado via PyAutoGUI).
- **Internet e Navegador Integrado Headless**: `web_search` (cascata multi-motor: DuckDuckGo HTML, Bing HTML, DDGS-Bing e Google News RSS), `browser_open` (Playwright + Microsoft Edge headless invisivel que executa JavaScript, interage com a pagina e extrai tabelas em Markdown + DOM), `browser_search_and_read`, `fetch_webpage` (com fallback automatico para headless), `download_file`.
- **Multi-Modelo, Skills e Aprendizado**: `delegate_to_specialist`, `list_skills`, `read_skill`, `create_skill`, `save_memory`, `search_memory`, `query_learning`, `record_lesson`.

---

## 8. Skills Pre-instaladas (`skills/`)

1. `os-control`: automacao do Windows via PowerShell, processos, clipboard, screenshots e GUI.
2. `web-research`: pesquisa profunda na web com navegador integrado headless e citacao de fontes.
3. `research-assets-downloader`: pesquisa e download de bibliotecas, fontes, icones SVG, imagens livres, datasets e repositorios para projetos.
4. `docs-api-investigator`: consulta de documentacoes oficiais, APIs, pacotes PyPI/npm e solucao de erros antes de codificar.
5. `competitive-market-research`: pesquisa comparativa multi-fonte com tabelas, benchmarks e exportacao.
6. `code-architect`: navegacao de projetos, busca regex, edicoes com diff e validacao.
7. `web-ui-ux-architect`: arquitetura de interfaces web com hierarquia visual, contraste WCAG AA, acessibilidade e responsividade.
8. `landing-dashboard-builder`: padroes praticos para landing pages, SaaS e dashboards com tema claro/escuro.
9. `page-design-cloner`: inspecao de paginas de referencia com o navegador integrado e recriacao fiel do design em HTML, CSS e JS.
10. `concise-modern-css`: CSS moderno enxuto com variaveis, Grid, Flexbox, `clamp()` e baixa especificidade.
11. `concise-modern-js`: JavaScript ES2023+ modular, delegacao de eventos, `async/await` seguro e protecao contra XSS.
12. `file-office-master`: leitura e processamento de PDF, Word, Excel, CSV e organizacao de arquivos.
13. `vision-analysis`: analise visual de capturas de tela e imagens usando modelos multimodais.
14. `pc-performance`: diagnostico de CPU, RAM, GPUs e otimizacao do Ollama.
15. `gpu-cpu-scheduler-optimizer`: distribuicao avancada multi-GPU (`LLAMA_ARG_FIT_TARGET` assimetrico, `OLLAMA_SCHED_SPREAD`), controle de threads em CPUs Ryzen SMT e prioridade `BelowNormal` no Windows.

---

## 9. Parametros de Configuracao (Aba Hardware)

Todos os campos possuem balao de ajuda `(?)` interativo na interface:
- **Endereco / IP do Servidor Ollama**: padrao `http://127.0.0.1:11434` (sempre inicia na maquina local; aceita IP externo ou LAN clicando em **Conectar / Testar**).
- **Contexto (`num_ctx`)**: limite de tokens na memoria da conversa atual.
- **Camadas GPU (`num_gpu`)**: camadas enviadas para a VRAM (`999` = 100% em GPU; `0` = somente CPU).
- **Threads CPU (`num_thread`)**: quantidade de threads do processador usadas.
- **Temperatura**: nivel de criatividade (`0.1` a `0.3` mais tecnico/preciso; `0.7+` mais criativo).
- **Passos Agente (`max_steps`)**: maximo de acoes consecutivas automaticas por turno.
- **KV Cache (VRAM)**: compressao do contexto na VRAM (`q8_0`, `q4_0` ou `f16`).
- **Fechar Ollama**: encerra todos os processos locais do Ollama (`ollama.exe`, `ollama app.exe`) para liberar completamente memoria ou resolver conflitos de porta.

---

## 10. Estrutura de Pastas

```text
LocalGravity/
|-- LocalGravity.exe       Executavel desktop compilado (Windows 64-bit)
|-- LocalGravity.lnk       Atalho desktop (executa via pythonw.exe sem console)
|-- README.md              Documentacao completa
|-- requirements.txt       Dependencias Python
|-- skills/                14 skills locais em formato SKILL.md
|-- src/
|   |-- main.py            Entrada de 2 processos (UI pywebview + Backend isolado)
|   |-- backend/           FastAPI, agente ReAct, 28 ferramentas, Playwright, Multi-Modelo, SQLite
|   `-- frontend/          Interface dark-mode (HTML5, CSS3, JavaScript puro)
|-- data/                  Banco SQLite de conversas, learning.db, config.json e logs (gerado localmente)
`-- _runtime/              Bibliotecas internas do executavel compilado
```
