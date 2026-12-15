> **DOCUMENTO HISTÓRICO / HISTORICAL DOCUMENT.** Diário técnico de uma fase anterior; pode estar desatualizado. A documentação vigente está em [docs/pt-BR](pt-BR/README.md) e [docs/en](en/README.md). / Engineering log of an earlier phase; may be outdated. Current docs: [docs/en](en/README.md), [docs/pt-BR](pt-BR/README.md).

# Caixa só-GPU (a 203, RTX 4090) + nó principal (a 206)

**Regra do usuário (atualizada em 2026-12-04):** a 203 é uma máquina **dedicada à produção** e pode ser usada em 100% para o que o AssetForge precisar (inferência na GPU e também estágios de CPU/RAM, como bake de textura, Blender e LODs). A única restrição é **não sobrecarregá-la**: a admissão por telemetria (RAM, VRAM, temperatura) deve preservar folga. A regra anterior ("só GPU, poucos núcleos e pouca RAM") foi revogada. Os 128 GB de RAM estão funcionando.
A 252 (NVIDIA Spark) ainda NÃO é usada: sem acesso e sem mudanças até o usuário liberar.

## O que roda na 203 (Docker, sem compose: `scripts/vlm/gpu_box.sh`)
| Serviço | Porta | O que faz | Auth |
|---|---|---|---|
| `triposr-gpu` | 8082 | TripoSR (image-to-3D) em CUDA | o mesmo token |
Com `--cap-drop ALL`, limites de CPU/RAM e `/health` aberto (o resto exige `Authorization: Bearer`). A 206 usa **GPU primeiro e CPU como reserva**
(`ASSETFORGE_CPU3D_PROVIDERS=triposr=gpu|cpu`). A leitura de imagens não usa mais um serviço próprio nesta caixa: passa pelo gateway LiteLLM
(`assetforge-vision`); o `gpu_box.sh benchmark` continua para medir o Qwen2.5-VL offline.

## Medido (mesmas imagens)
| | CPU da 206 | GPU da 203 |
|---|---|---|
| Qwen2.5-VL 7B, análise de uma casa | ~250 s | **~3,7 s** (65x) |
| Qwen, RAM no host | 32 GB | ~4 GB |
| TripoSR, job completo (cadeira, perfil padrão) | 104 s | 60 s |
| TripoSR, job completo (perfil detalhado) | ~126 s | 67 s |
Onde vai o tempo do TripoSR na GPU (cadeira, malha 320, textura 1024): carregar o modelo 5,8 s, rodar o modelo 0,35 s, extrair a malha 2,1 s, **assar a textura 38,8 s (CPU, OpenGL por software)**,
exportar 0,7 s. A GPU já não é o gargalo; o próximo ganho vem de tirar o assamento da textura da CPU ou mantê-lo fora do caminho (ex.: cor por vértice e assar no Blender), e de manter o modelo
carregado entre jobs em vez de reiniciar o processo a cada job.

## Limites conhecidos
* A 4090 tem 24 GB e é dividida entre os dois serviços: o Qwen usa ~17,8 GB enquanto carregado, por isso se descarrega 20 s após cada análise e devolve a VRAM (`empty_cache`).
  Se um job do TripoSR cair exatamente durante uma análise, falta VRAM, a tentativa falha e a nova tentativa (10 s depois) passa (medido: 108 s em vez de 67 s).
* A 203 tinha 22 GB de RAM (configuração ANTERIOR: em 2026-11-28 o sistema da 203 passou a reportar ≈ 123 GiB de RAM, `MemTotal` 129.358.240 kB; a RAM física instalada não foi confirmada e a máquina está em manutenção; ver docs/HANDOFF.md) (o container do Qwen usa ~4 GB, o do TripoSR ~4,4 GB).
* O TripoSR continua sendo ruim para casas e prédios; serve para objetos isolados em fundo liso. Para casas o caminho é Imagem → casa (Qwen + kit).
* Bug do TripoSR corrigido na imagem GPU: o assamento de textura criava as posições na CPU com o modelo na GPU (`cuda:0 and cpu`).
