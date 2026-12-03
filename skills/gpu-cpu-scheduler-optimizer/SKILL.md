---
name: Otimizador de Distribuicao Multi-GPU e CPU (Ollama / llama.cpp)
description: Melhores praticas avancadas para maximizar carga nas GPUs, configurar margens assimetricas por GPU, evitar contencao SMT em CPUs Ryzen e manter o Windows responsivo.
---

# Skill: Otimizador de Distribuicao Multi-GPU e CPU

Use esta skill quando o usuario pedir para otimizar desempenho de modelos locais, reduzir uso de CPU, maximizar alocacao nas GPUs ou diagnosticar gargalos de VRAM/RAM no Ollama.

## Regras Validadas para Multi-GPU + Ryzen SMT
1. **Margem Assimetrica por GPU (`LLAMA_ARG_FIT_TARGET`)**:
   - A GPU 0 (conectada ao monitor/Windows) precisa de margem segura (~`1280` MiB) para o compositor do Windows e buffers de projecao/compute.
   - GPUs secundarias sem monitor (GPU 1, GPU 2...) podem operar com margem minima (`256` MiB), liberando gigabytes extras de VRAM para carregar mais camadas na GPU em vez da CPU:
     `LLAMA_ARG_FIT_TARGET=1280,256`
2. **Maximizar VRAM por Modelo Ativo**:
   - Use `OLLAMA_NUM_PARALLEL=1` e `OLLAMA_MAX_LOADED_MODELS=1` para evitar dobrar a reserva de KV Cache na VRAM.
   - Use `OLLAMA_FLASH_ATTENTION=1` e `OLLAMA_KV_CACHE_TYPE=q8_0` (ou `q4_0` para modelos 24B+).
   - Em sistemas multi-GPU, use `OLLAMA_SCHED_SPREAD=1` para distribuir camadas entre todas as placas quando o modelo nao cabe em uma unica GPU.
3. **Prioridade de CPU sem Travar o Windows**:
   - Inicie o servidor Ollama com `BELOW_NORMAL_PRIORITY_CLASS` no Windows: o sistema operacional e os aplicativos de trabalho do usuario sempre mantem prioridade imediata sobre o Ollama, sem perder velocidade de inferencia.
   - Em CPUs AMD Ryzen com SMT (ex: 8 nucleos fisicos / 16 threads logicos), defina `num_thread` igual ao numero de **nucleos fisicos (8)** — usar todos os 16 threads logicos causa contencao de cache L1/L2 e satura 100% da CPU sem ganho real de tokens/s.
4. **Aceleracao de Prompt (`num_batch`)**:
   - Defina `num_batch=1024` para acelerar o tempo ate o primeiro token (TTFT) ao ler arquivos ou prompts grandes nas GPUs.
5. **Diagnostico Pratico**:
   - Use `get_system_info` e `run_command` com `nvidia-smi` e `GET http://127.0.0.1:11434/api/ps` para conferir o percentual exato `size_vram / size` do modelo ativo.
