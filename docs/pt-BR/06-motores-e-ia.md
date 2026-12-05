# 6. Motores e IA

## Motores de reconstrução (imagem → 3D)

| Id do motor | Nome | Entradas | Resoluções | Observações |
|---|---|---|---|---|
| `trellis2-gguf` | TRELLIS.2 GGUF | frontal | 512 / 1024 / 1536 | Build C++/CUDA quantizado (`pixal3d.cpp`, GGML). Bom padrão para prédios e objetos. |
| `pixal3d-sv` | Pixal3D single-view | frontal | 1024 | Silhuetas melhores para veículos e personagens na sugestão provisória. |
| `pixal3d-mv` | Pixal3D multi-view | frontal, direita, traseira, três-quartos (as quatro são obrigatórias) | 1024 / 1536 | Mais fiel quando há todas as vistas. |
| `pixal3d-python` | Pixal3D Python | quatro vistas | 1024 / 1536 | Implementação Python de referência; roda offline no próprio contêiner. |

Todos os motores exigem GPU NVIDIA. As medições (tempo, memória, qualidade) dos experimentos ficam no `docs/TRELLIS2_INTEGRATION.md` e no
`docs/HANDOFF.md` históricos. No modo *auto* a escolha segue uma tabela **provisória**, tirada de três pareceres sobre resultados de
amostra — é conselho, não ranking medido.

### Saída
Um job produz `model.glb`, `thumbnail.png`, `manifest.json` e `validation.json`, mais LODs e BLEND/FBX opcionais quando há Blender.
As opções incluem resolução, seed, tamanho de textura e `skip_decimation` (padrão `true`: mantém a malha bruta, que pode ter 8 M+ de
faces; desligue para reduzir a uma contagem de jogo). O manifesto registra motor, versão dos pesos, parâmetros e licença.

### Comportamentos conhecidos
* O trellis-cli dá falha de segmentação em malhas muito grandes quando o processo tem a pilha padrão de 8 MB; por isso o contêiner do
  worker roda com **pilha ilimitada** (`ulimits: stack: -1` no `docker-compose.engines.yml`).
* A resolução 1536 pode abortar por falta de memória em GPUs menores.
* Malhas leves e texturizadas têm a prévia por amostragem de superfície; as muito densas, por *splat* de vértices.

## Texto → imagem de referência
`reference.generate` usa o **Z-Image-Turbo** para criar uma referência de 1024 px a partir de um texto (até 1600 caracteres,
determinística pela seed). Essa imagem alimenta um motor. Só as máquinas com os pesos do Z-Image executam esta etapa.

## Visão (leitura de imagens)
Um modelo de visão-linguagem local (**Qwen2.5-VL**) roda como um pequeno serviço HTTP (`generators/vision`, `Dockerfile.vlm` para CPU e
`Dockerfile.vlm-gpu` para GPU). Ele responde a duas tarefas: a antiga *describe*, estruturada, e a **identify**, de vocabulário aberto
(assunto, descrição, faixa). A API tenta as URLs de `ASSETFORGE_VLM_URL` em ordem (GPU primeiro, CPU como reserva), autenticadas por
`ASSETFORGE_VLM_TOKEN`. O serviço em CPU é lento; use-o apenas como rede de segurança.

## Outros providers
* Os geradores **procedurais** não usam IA.
* **Intel AI (ComfyUI)** — texto/imagem para 3D por workflows Intel Arc. **Desabilitado por padrão** e nunca validado em hardware real.
* **TripoSR / Stable Fast 3D** — imagem para 3D em CPU/GPU de fases anteriores; permanecem no repositório, fora do setup NVIDIA atual.

## Licenças
Os modelos são de terceiros: TRELLIS.2 (MIT), Pixal3D, Z-Image-Turbo, Qwen2.5-VL e outros têm licenças próprias. Leia
`docs/MODEL_LICENSES.md` e `docs/INTEL_AI.md` §4 e confira o texto vigente antes de uso comercial. Isto não é parecer jurídico.
Os pesos só são baixados por ação explícita do operador, com SHA-256 verificado, e depois o sistema funciona offline.
