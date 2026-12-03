---
name: Performance & Hardware Local (Multi-GPU / Ollama)
description: Diagnóstico em tempo real de CPU, RAM, discos e GPUs NVIDIA, além de otimização de modelos locais no Ollama.
---

# Skill: Performance & Hardware Local

Use esta skill para diagnosticar lentidão, monitorar uso de VRAM/RAM/CPU ou recomendar modelos locais ideais para o PC.

## Diagnóstico
1. Execute `get_system_info` para obter CPU, RAM, discos, GPUs NVIDIA (VRAM usada/livre, temperatura, utilização) e modelos carregados no Ollama.
2. Use `list_processes` para identificar gargalos de memória ou CPU.
3. Para este PC (2x NVIDIA GTX 1070 = 16 GB VRAM total + 32 GB RAM + Ryzen 7 1800X 16 threads):
   - Modelos de 7B a 14B (Q4/Q8) rodam 100% em VRAM com alta velocidade usando `OLLAMA_FLASH_ATTENTION=1` e `OLLAMA_KV_CACHE_TYPE=q8_0`.
   - Modelos até 24B-32B (Q4_K_M) podem rodar com divisão entre as duas GPUs e/ou offload parcial em RAM.
