# Validação de jogo do AssetForge na Unity

Projeto independente em Unity 6000.0.65f1 e URP 17.0.4. O build cria cinco cenas com 100, 500, 1.000, 2.000 e 4.096 instâncias de construções, NPCs e veículos. As cenas usam os mesmos lotes e uma câmera de city builder com deslocamento, giro e aproximação. Os NPCs tocam caminhada e corrida. Os veículos percorrem trajetórias, e as rodas disponíveis giram na variante segmentada.

| Modo | O que muda |
| --- | --- |
| `native` | LODGroup e frustum culling da câmera |
| `no-lods` | Primeiro nível da variante forçado, com o mesmo frustum |
| `instancing` | Instancing de malhas estáticas com material e malha compartilhados |
| `occlusion` | Dados de oclusão pré-calculados por cena, com construções como oclusores |
| `narrow-frustum` | Campo vertical de 28° com a mesma trajetória e oclusão desligada. O controle usa 44° |

O frustum culling nativo fica ativo em todos os modos. A sonda de frustum conta bounds por instância em uma posição fixa e fica fora da amostragem de frames. A variante de GPU Instancing desliga o SRP Batcher e o dynamic batching nas duas condições para isolar o efeito do instancing. NPCs com skinning rodam como renderizadores skinned. [GPU Instancing](https://docs.unity3d.com/6000.0/Documentation/Manual/GPUInstancing.html) · [Occlusion Culling](https://docs.unity3d.com/6000.0/Documentation/Manual/OcclusionCulling.html)

## Preparar e executar

Use um diretório de pacotes com `building`, `npc` e `vehicle` do AssetForge. Cada perfil reaproveita os arquivos existentes. O perfil `current` usa a cadeia da construção, o veículo segmentado no primeiro nível e o NPC com skinning aplicado ao LOD0. O perfil `light` promove o LOD1 disponível da construção e do veículo e aplica o mesmo rigging ao LOD1 do NPC. O veículo mais leve se desloca com a carroceria inteira. Os perfis preservam os LODs subsequentes presentes nos pacotes, inclusive impostores. Cada NPC animado tem um nível de geometria com culling à distância. Compare os cortes e a animação antes de tomar decisões sobre orçamento geométrico.

O exemplo arquivado está na 206 em `~/assetforge-phase3/category-040-unity-packages`. Esse conjunto tem lacunas na cadeia de LOD. O estágio Docker grava os FBXs e as revisões em uma pasta nova e confere o SHA-256 dos GLBs de entrada. Os ensaios incluem derivados experimentais com avisos de revisão. O build registra apenas os níveis disponíveis.

No Windows, copie os pacotes e o diretório de movimento já preparado para a máquina local. O script usa o Editor instalado pelo Hub ou o caminho informado em `-Editor`, seleciona o URP do template local quando disponível e gera um player Direct3D 11. O Editor precisa ter Windows Standalone Build Support e licença ativa. O benchmark coleta memória gráfica dedicada e compartilhada por processo pelo WDDM quando o contador está disponível.

```powershell
.\integrations\unity-benchmark\run_windows.ps1 -Mode build -Packages C:\Bench\packages -Motion C:\Bench\motion -Output C:\Bench\out -AllowPartial
.\integrations\unity-benchmark\run_windows.ps1 -Mode build -Profile light -Packages C:\Bench\packages -Motion C:\Bench\motion -Output C:\Bench\out -AllowPartial
.\integrations\unity-benchmark\run_windows.ps1 -Mode run -Output C:\Bench\out -RunId ab1
.\integrations\unity-benchmark\run_windows.ps1 -Mode run -Output C:\Bench\out -Profile light -RunId ab1
python integrations/unity-benchmark/summarize.py C:\Bench\out\current\runs\ab1 C:\Bench\out\light\runs\ab1
```

```sh
export ASSETFORGE_WORKER_IMAGE=assetforge-worker:city-category-040-webp
export ASSETFORGE_BENCH_ALLOW_PARTIAL=1
bash integrations/unity-benchmark/run_docker.sh stage /path/packages /path/bench
bash integrations/unity-benchmark/run_docker.sh build /path/packages /path/bench current
bash integrations/unity-benchmark/run_docker.sh build /path/packages /path/bench light
ASSETFORGE_BENCH_RUN_ID=ab1 bash integrations/unity-benchmark/run_docker.sh run /path/packages /path/bench current
ASSETFORGE_BENCH_RUN_ID=ab1 bash integrations/unity-benchmark/run_docker.sh run /path/packages /path/bench light
python integrations/unity-benchmark/summarize.py /path/bench/current/runs/ab1 /path/bench/light/runs/ab1
```

O build requer `UNITY_EDITOR_IMAGE` com Editor ativado e Linux Build Support. O player requer `UNITY_PLAYER_IMAGE` com Vulkan e X11 e uma sessão gráfica acessível via `DISPLAY` e `XAUTHORITY`. Use `ASSETFORGE_BENCH_GPU=device=0` ou o UUID da GPU se precisar escolher o dispositivo Docker. O estágio do Blender pode rodar sem Editor. Use `ASSETFORGE_BENCH_CASES_FILE` no build para substituir a matriz e `ASSETFORGE_BENCH_SCENES=city-0100` ou `ASSETFORGE_BENCH_MODES=native,instancing` no player para um ensaio menor. Use o mesmo dispositivo, resolução, ordem de casos e condições de carga nos dois perfis.

O player registra 600 frames após 120 de aquecimento. O 1% low é o inverso da média do tempo dos 1% de frames mais lentos. O CSV inclui draw calls, lotes, triângulos, memória Unity, RSS do processo e alocação do driver gráfico. Contadores indisponíveis ficam vazios. Com `ASSETFORGE_BENCH_VRAM_SAMPLE=1` e `nvidia-smi` acessível, o player também coleta memória usada por GPU via Docker. O valor do dispositivo inclui outros processos. A alocação do driver da Unity é reportada separadamente. O resumo recusa ensaios incompletos e rejeita comparações com composição, resolução ou dispositivo divergentes. [Contadores da Unity](https://docs.unity3d.com/6000.0/Documentation/Manual/ProfilerRendering.html) · [Memória do driver](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/Profiling.Profiler.GetAllocatedMemoryForGraphicsDriver.html)

Os ensaios gráficos desta matriz ainda aguardam um Editor licenciado e um player rodando com GPU. Os FBXs foram exportados e reimportados no Blender em Docker.
