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
A leitura de imagens passa pelo HTS AI Gateway (abaixo), com o apelido `assetforge-vision`. Ela responde a duas tarefas: a antiga *describe*,
estruturada, e a **identify**, de vocabulário aberto (assunto, descrição, faixa). O serviço local Qwen2.5-VL de `generators/vision`
(`Dockerfile.vlm`, `Dockerfile.vlm-gpu`) fica só para benchmarks offline (`scripts/vlm`); a API não o chama mais. Para usar um modelo local,
coloque-o atrás do gateway (por exemplo o Ollama da máquina de GPU) e aponte `assetforge-vision` para ele lá.

## HTS AI Gateway (o único caminho da IA)
`ASSETFORGE_LLM_GATEWAY_URL` e `ASSETFORGE_LLM_GATEWAY_KEY`, definidas no ambiente do servidor, são o **único** caminho para a IA: uma conexão só
(protocolo OpenAI, `/v1/chat/completions`), como nos outros aplicativos HTS AI. Sem elas, as funções de IA ficam desligadas e o planejador de texto
usa as regras determinísticas. O AssetForge não guarda chaves de IA: outras chaves, limites, orçamentos e reservas são do gateway.

* **Leitura de imagens** (Hank Assets, `/vision/*`), **planejador de texto** (`/plan`) e **especificação por IA com revisão visual** usam essa mesma
  conexão. A mesma validação estrita de esquema vale para toda resposta. O que o modelo escreve nunca é executado, com uma
  exceção: os scripts do Blender do [agente de IA](#agente-de-ia-com-blender-sem-gpu), que rodam em uma sandbox.
* **Apelidos próprios**: o AssetForge pede `assetforge-vision` (imagens) e `assetforge` (texto). Quem opera o gateway troca o modelo real sem mexer
  no AssetForge. Cada chamada reserva `ASSETFORGE_LLM_GATEWAY_REASONING_TOKENS` (padrão 3072) além da resposta, porque modelos de raciocínio
  pensam antes.
* **Quando o gateway recusa**, o AssetForge espera em vez de insistir: o tempo que o gateway pedir (ou 60 s) depois de um limite de requisições, até
  o próximo dia UTC com o orçamento esgotado, 10 minutos com a chave recusada e 30 segundos em qualquer outra falha. Os jobs que precisam da IA
  são adiados, não falham. A correção da chave vale a partir do próximo reinício.
* **Uma falha nunca entrega dado sem validação**: a leitura de imagem informa o erro e o planejador cai nas regras determinísticas.
* A chave é segredo (nunca no Git, nos logs nem na API). A página **HTS AI Gateway** mostra se a conexão responde, os modelos que ela oferece e as
  requisições e os tokens do AssetForge; o endereço só aparece para administradores.
* **Fora do gateway** (por enquanto): a geração de imagem por texto (`reference.generate`, Z-Image) e a reconstrução 3D rodam nos workers de GPU.

## Agente de IA com Blender (sem GPU)
`agent.object` constrói o objeto de uma imagem sem motor de reconstrução: o modelo de visão do gateway **escreve um script do Blender**, o worker o
executa, renderiza o modelo e devolve os renders, e o modelo dá uma nota à semelhança e corrige o script. A rodada com a melhor nota vira o asset.
Escolha **AI agent (Blender)** como IA do 3D no Hank Assets, ou envie `job_type: "agent.object"` com `reference_ids`, `polygon_budget`,
`max_iterations` e `target_score`.

* **Worker:** qualquer worker de CPU com Blender em Linux com Landlock (kernel 6.12 ou mais novo). Ao iniciar, o worker constrói um modelo
  pequeno na sandbox; se falhar, ele não oferece `agent.object`, e o log diz por quê.
* **Sandbox** (`pipeline/export/assetforge_export/sandbox.py`): o script não tem rede, segredos, outros processos nem programas, e só grava na própria
  pasta. Memória (4 GB), disco (512 MB) e tempo (5 minutos) são limitados. O que ele criou também é medido e renderizado na sandbox, e um GLB que aponte
  para outros arquivos é recusado.
* **Imagens:** recortes (fundo transparente) funcionam melhor. O contorno e as cores são medidos, e cada render é comparado com o contorno real no ângulo
  de câmera que o modelo estimou. No fim, a própria imagem é projetada no modelo: rótulos, ferrugem e veios são reais. Com fundo nada pode ser medido
  nem projetado: o modelo julga a olho e o resultado fica em cores lisas.
* **Partes do contorno real:** para tudo o que é visto pelo lado largo, o script chama `cut()`, que tira uma parte direto do contorno do recorte e lhe dá
  profundidade e uma borda arredondada. A IA só decide as partes, a profundidade e os materiais. Com 92% do contorno e nota 6 ou melhor, não há mais rodadas.
* **Resultado:** modelos leves, muito próximos da imagem vistos de frente: ferramentas, roupas, animais, comida. De lado são um relevo arredondado da imagem,
  e o verso repete a frente. Coisas fotografadas de cima em ângulo (latas, panelas, aparelhos) são construídas livremente e são menos exatas; o que a
  imagem não mostra fica em cores lisas.
* **Tempo:** quase todo ele é o modelo escrevendo, cerca de dois minutos por modelo com `cut()` em um modelo local, e até um quarto de hora em uma construção livre. O asset guarda `agent/script.json` (o script) e cada rodada
  em `agent/history.json`; a Biblioteca os mostra abaixo do preview 3D.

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
