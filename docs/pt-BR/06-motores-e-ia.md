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
Um job produz `model.glb`, `thumbnail.png`, `manifest.json` e `validation.json`, mais (opcionalmente) `master.glb`. O `model.glb` é o
**modelo leve, pronto para jogo**, descrito abaixo; a contagem de triângulos, o desvio em relação ao master e os tempos ficam em
`manifest.json` → `generation_params.low_poly`. Outras opções: resolução, seed, tamanho do atlas do motor e `skip_decimation`
(só para depuração: mantém a malha em resolução total do motor, que pode ter 8 M+ de faces).

### Orçamento de polígonos: o estágio low-poly
Os motores produzem malhas muito densas (centenas de milhares a milhões de triângulos). Um jogo precisa de umas cem vezes menos e o
objeto ainda tem de ser reconhecível; por isso, depois do motor, o worker roda um **estágio low-poly** (`pipeline/optimization/assetforge_optimization/lowpoly.py`; sem Blender, sem GPU):

1. **Amostra a superfície do master** (milhões de pontos com posição, normal suave e cor lida da textura do master).
2. **Simplificação por colapso de arestas (quádricas)** até o orçamento. Silhueta e grandes volumes sobrevivem; o detalhe pequeno é descartado.
3. **Novo atlas de UV** (xatlas) para a malha leve, de modo que as UVs do master não precisem sobreviver à simplificação.
4. **Bake**: cada texel do novo atlas recebe a cor e a normal da superfície do master mais próxima (virada para o mesmo lado, para
   paredes finas não vazarem). Saída: textura de cor base e um mapa de normais em espaço tangente (OpenGL, verde para cima) que recria o detalhe pequeno.
5. **Conferência**: a contagem de triângulos não pode passar do orçamento (senão o job falha) e o desvio da superfície (média / percentil 95 / máximo,
   em % da diagonal da caixa envolvente) é registrado.

| Parâmetro | Padrão | Significado |
|---|---|---|
| `polygon_budget` | `10000` | Triângulos do `model.glb`. `0` = pula o estágio e entrega a malha do motor. Mínimo, quando ligado: 200. |
| `lowpoly_texture_size` | `2048` | Textura de cor base e de normal do modelo leve (512–4096). |
| `bake_normals` | `true` | Assa o detalhe do master em um mapa de normais. |
| `keep_master` | `false` | Guarda também a malha densa como `master.glb` (grande). |

Predefinições no painel: **Low poly** 3.000 · **Mid poly** 10.000 (padrão) · **Detalhado** 30.000 · **Alta qualidade** 100.000 / 500.000 · **Sem redução** (malha densa do motor). Em **Outro valor…** você digita qualquer orçamento de 200 a 2.000.000 de triângulos. Com orçamento definido dá para escolher também a textura final (512–8192 px), desligar o mapa de normais assado e guardar a malha densa como `master.glb`. Orçamento acima da malha do motor só remapeia e retextura.
Medido em um modelo sintético texturizado de 287 mil triângulos: 10.000 triângulos, GLB de 1 MB, desvio médio de 0,04 % da diagonal, 10 s em CPU de notebook.
O estágio precisa de `fast-simplification`, `xatlas` e `scipy` (`requirements-lowpoly.txt`, instalados na imagem do worker de motor). O worker só anuncia
a capacidade `engine.polygon-budget` quando eles importam, e o scheduler só entrega jobs desta versão em diante — então um worker
antigo nunca recebe um job que não entende (ele apenas fica parado até ser atualizado).

**Limites (honestos):** a simplificação por quádricas não entende semântica — partes muito finas (antenas, fios, bordas de tecido) podem afinar ou
sumir em orçamentos pequenos, e o orçamento é um teto, não uma meta: o modelo usa quantos triângulos precisar até esse teto. Se um assunto
ficar irreconhecível com 3.000 triângulos, use 10.000 ou mais.

### Comportamentos conhecidos
* O trellis-cli dá falha de segmentação em malhas muito grandes quando o processo tem a pilha padrão de 8 MB; por isso o contêiner do
  worker roda com **pilha ilimitada** (`ulimits: stack: -1` no `docker-compose.engines.yml`).
* A resolução 1536 pode abortar por falta de memória em GPUs menores.
* Malhas leves e texturizadas têm a prévia por amostragem de superfície; as muito densas, por *splat* de vértices.

## Texto → imagem de referência
`reference.generate` usa o **Z-Image-Turbo** para criar uma referência de 1024 px a partir de um texto (até 1600 caracteres,
determinística pela seed). Essa imagem alimenta um motor. Só as máquinas com os pesos do Z-Image executam esta etapa.

## Visão (leitura de imagens)
A leitura de imagens passa pelo gateway LiteLLM (abaixo), com o apelido `assetforge-vision`. Ela responde a duas tarefas: a antiga *describe*,
estruturada, e a **identify**, de vocabulário aberto (assunto, descrição, faixa). O serviço local Qwen2.5-VL de `generators/vision`
(`Dockerfile.vlm`, `Dockerfile.vlm-gpu`) fica só para benchmarks offline (`scripts/vlm`); a API não o chama mais. Para usar um modelo local,
coloque-o atrás do gateway (por exemplo o Ollama da máquina de GPU) e aponte `assetforge-vision` para ele no `litellm.yaml`.

## Gateway LiteLLM (o único caminho da IA)
`ASSETFORGE_LLM_GATEWAY_URL` e `ASSETFORGE_LLM_GATEWAY_KEY` são o **único** caminho para a IA: toda consulta de IA da API vai para o gateway
LiteLLM (protocolo OpenAI, `/v1/chat/completions`), o mesmo padrão do AI Stream Clipper. Sem eles, as funções de IA ficam desligadas (o
planejador de texto usa as regras determinísticas). Não existem mais chaves diretas do Gemini/Grok, URLs de visão locais nem planejador Ollama:

* **Leitura de imagens** (Hank Assets, `/vision/*`): o gateway é a IA de visão (`device: gateway` em `/vision/status`). A mesma validação estrita
  de esquema vale; o que o modelo escreve nunca é executado.
* **Planejador de texto** (`/plan`) e o **pool de chaves** (especificação por IA, revisão visual): o gateway vira uma chave gerenciada do tipo
  `litellm`, criada e cifrada a partir do ambiente, com a maior prioridade e sem limite local (o gateway aplica os próprios orçamentos). Outras
  chaves de gateway (por exemplo um segundo gateway como reserva) podem ser cadastradas em **IA na nuvem**; um 429 ou orçamento esgotado põe a
  chave em espera e a próxima é tentada. Chaves dos antigos provedores diretos que ainda estejam no banco aparecem como "provedor removido" e
  nunca são usadas.
* **Apelidos próprios**: o AssetForge só conhece `assetforge-vision` (imagens) e `assetforge` (texto). Quem opera o gateway troca o modelo real
  sem mexer no AssetForge (`model_group_alias` no `litellm.yaml`). Cada chamada reserva `ASSETFORGE_LLM_GATEWAY_REASONING_TOKENS` (padrão 3072)
  além da resposta, porque modelos de raciocínio pensam antes.
* **Falha do gateway** nunca entrega dado sem validação: a leitura de imagem informa o erro, o planejador cai nas regras determinísticas.
* A chave do gateway é segredo (nunca no Git nem em logs). `/vision/status` mostra se o gateway responde com a chave e se oferece os dois apelidos.
* **Fora do gateway** (por enquanto): a geração de imagem por texto (`reference.generate`, Z-Image) e a reconstrução 3D rodam nos workers de GPU.

## Paralelismo adaptativo na GPU
Um worker NVIDIA pode rodar **vários jobs ao mesmo tempo**; quantos, quem decide é o servidor, sem número fixo por máquina:
* **Admissão por memória:** um job só entra se a VRAM/RAM livre (telemetria) menos o que os jobs em execução reservaram, menos uma margem, comporta o novo. A reserva vem do histórico de execuções **sozinhas** (percentil 80, não o pior caso). Falhas recentes aumentam a reserva e travam o motor por um tempo.
* **Governador de vazão:** o servidor mede, por GPU, os jobs/hora reais em cada nível de paralelismo (últimas 24 h). Sobe para o nível seguinte para explorar; se com mais jobs juntos a vazão não subiu pelo menos 5%, mantém o nível anterior (uma GPU saturada não ganha com mais jobs). Com dados novos ele volta a explorar.
* **Teto:** `ASSETFORGE_GPU_MAX_PARALLEL` (padrão 4). `GET /queue/state` mostra, por GPU, quantos jobs rodam e a vazão medida por nível (`gpus[].by_parallelism`), e a fila explica quando um job espera por isso.
* Na prática: a Spark (memória unificada de 128 GB) tende a rodar vários; a 4090 (24 GB) roda mais de um só quando os jobs são pequenos.

## Outros providers
* Os geradores **procedurais** não usam IA.
* **Intel AI (ComfyUI)** — texto/imagem para 3D por workflows Intel Arc. **Desabilitado por padrão** e nunca validado em hardware real.
* **TripoSR / Stable Fast 3D** — imagem para 3D em CPU/GPU de fases anteriores; permanecem no repositório, fora do setup NVIDIA atual.

## Licenças
Os modelos são de terceiros: TRELLIS.2 (MIT), Pixal3D, Z-Image-Turbo, Qwen2.5-VL e outros têm licenças próprias. Leia
`docs/MODEL_LICENSES.md` e `docs/INTEL_AI.md` §4 e confira o texto vigente antes de uso comercial. Isto não é parecer jurídico.
Os pesos só são baixados por ação explícita do operador, com SHA-256 verificado, e depois o sistema funciona offline.
