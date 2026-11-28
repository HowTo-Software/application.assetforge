# Benchmarks AssetForge para Unity

Projeto isolado com Unity 6000.0.65f1 e URP 17.0.4. O editor importa três pacotes AssetForge, incluindo pacotes de esquema 2 com impostores, e cria a cena de benchmark, os prefabs, as colisões e os LODGroups. O player usa `city-loads.json` para gerar cenários de 256 e 1.024 instâncias por categoria e cidades mistas de 1.024 e 4.096 instâncias. O enquadramento inicial leva em conta a extensão do cenário.

Extraia os pacotes `building`, `npc` e `vehicle` em um diretório comum. O modo padrão exige os LODs definidos. Para um ensaio exploratório com níveis ausentes, defina `ASSETFORGE_BENCH_ALLOW_PARTIAL=1` no build e registre a escolha na comparação. Use `ASSETFORGE_BENCH_CASES_FILE` para substituir a matriz de cenários. Os rigs experimentais podem ser inspecionados em Blender ou em um importador glTF e ficam fora dos prefabs estáticos desta bateria.

```bash
bash integrations/unity-benchmark/run_docker.sh build /path/packages /path/results
bash integrations/unity-benchmark/run_docker.sh run /path/packages /path/results
python integrations/unity-benchmark/summarize.py /path/results/results
```

O build requer uma imagem do Editor com Linux Build Support e licença ativa provisionada por operação. Informe a imagem em `UNITY_EDITOR_IMAGE`. O player requer uma imagem de runtime com Vulkan e X11, indicada em `UNITY_PLAYER_IMAGE`, e um display acelerado com `DISPLAY` e `XAUTHORITY`. O editor pode compilar com `-nographics`. O player mede os frames com o dispositivo gráfico ativo.

O CSV inclui frame time, draw calls, triângulos submetidos ao renderizador, memória usada, memória de texturas, contagem de materiais, total de instâncias e mudanças de LOD entre níveis visíveis consecutivos. As colunas de contador permanecem vazias se o player não os expuser. O resumo inclui FPS médio e percentis de frame time. Compare com a mesma matéria-prima, qualidade gráfica, cenário e hardware.

Referências [ProfilerRecorder](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/Unity.Profiling.ProfilerRecorder.html) · [Contadores da Unity](https://docs.unity3d.com/6000.0/Documentation/Manual/ProfilerRendering.html)
