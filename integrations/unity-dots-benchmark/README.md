# Benchmark DOTS/ECS + Entities Graphics (independente do benchmark GameObject)

Projeto separado de `integrations/unity-benchmark/`. O benchmark GameObject **não é modificado**: este projeto só reutiliza, por cópia no momento do build (`run_dots.ps1`), o código de importação (`CityBenchBuild.cs`) e os arquivos da cena de referência (`CityBench.cs`, `CityBenchScene.cs`).

## Versões

* Unity 6000.6.11f1, URP 17.0.4, Direct3D 11, build de desenvolvimento, 1920×1080 em janela.
* Entities 6.6.0, Entities Graphics 6.6.0, Burst 2.0.0, Collections 6.6.0, Mathematics 1.4.0 (todos já instalados com o Editor).

## Mesma base que o GameObject

* Mesmas entradas (`input/<perfil>/`), mesma geometria de LOD, mesmas cenas (100, 500, 1.000, 2.000, 4.096 instâncias), mesma distribuição de prédios/NPCs/veículos (`city-loads.json`), mesma trajetória de câmera, mesmos 120 quadros de aquecimento e 600 medidos, mesmo esquema de `frames.csv` e `scenes.csv`, mesma análise (`consolidate.py`).
* Mesmas configurações de projeto (`ProjectSettings` copiado do benchmark GameObject).

## Diferenças metodológicas (obrigatórias para qualquer comparação)

| Aspecto | GameObject (`current`/`light`/`pNk`) | DOTS/ECS (`*-dots`) |
|---|---|---|
| Modos medidos | native, no-lods, instancing, occlusion, narrow-frustum | native, no-lods, narrow-frustum (instancing e occlusion não se aplicam: Entities Graphics sempre usa BatchRendererGroup, e não há Umbra) |
| Instanciação | `enableInstancing` no material + SRP Batcher desligado | Entities Graphics (BatchRendererGroup); SRP Batcher ligado, porque é o caminho do Entities Graphics |
| LOD | LODGroup do Unity | seleção por job Burst (`LodSelectJob`) com a mesma regra de `screenRelativeTransitionHeight` e o mesmo `size`/`localReferencePoint` do LODGroup |
| Culling por frustum | `GeometryUtility` sobre os renderers | caixa aproximada (tamanho do LODGroup em torno do ponto de referência), só para a coluna `frustum_inside`; não afeta o desenho |
| Animação dos NPCs | `Animation` legacy, avaliada na CPU por NPC | textura de vértices (VAT) baked a partir dos clipes Walk/Run, avaliada na GPU (`Assets/Shaders/VatNpc.shader`); normais ficam na pose de repouso |
| Movimento dos veículos | CPU, em `CityBenchScene.Step` | job Burst paralelo (`VehicleMotionJob`) |
| Oclusão (Umbra) | dados baked por perfil | não usada |
| Rodas dos veículos | segmentadas (`current`) | veículo rígido (sem animação de roda) |

Um `*-dots` mede **a arquitetura de entidades com a mesma geometria**, não o mesmo pipeline de animação: o custo do VAT é diferente do custo do skinning por CPU. Por isso o relatório separa "arquitetura" de "animação".

## Verificações antes de medir

* `DotsBenchBuild` aborta o build se o VAT não tiver movimento (quadro 0 e quadro do meio idênticos) e grava `npc_vat_max_motion_m` em `dots-build-info.txt`.
* `run_dots.ps1` verifica o exit code do Unity e a existência do player.
* A sequência de validação (`orchestrate_intermediate.ps1`) exige 1.800 linhas de quadro por cena e nenhuma exceção no `player.log`.

## Como executar

Pela sequência automatizada (recomendado), ver `docs/HANDOFF.md`. Manualmente, para um perfil:

```powershell
.\run_dots.ps1 -Profile light -InputRoot <input> -Output <output>
```

Resultados em `<output>\dots\<perfil>\runs\`. Nunca rodar junto com outra carga.

## Limitações conhecidas

* Compilação e execução ainda **não validadas** neste ramo (ver RESULTS.md, quando a sequência terminar).
* O VAT usa normais de repouso: sombreamento de NPC em movimento não é fiel ao GameObject.
* A textura do VAT é `RGBAHalf` 4096 de largura: o tamanho cresce com vértices × quadros de Walk+Run (ver `dots-build-info.txt`).
