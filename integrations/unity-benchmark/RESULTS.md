# Benchmark Unity do AssetForge — resultados reais (Windows, Intel UHD, Direct3D 11)

Medido em 2026-11-28. **Perfil `current`** (assets atuais). O perfil `light` (candidatos otimizados) **ainda não foi compilado nem medido**, portanto **não há comparação atual × otimizado**.
Nada aqui é estimativa: tudo vem de `frames.csv`/`scenes.csv` do player e dos contadores do Windows. Contador não coletado = `unavailable`.
Arquivos: `results/current/results.csv`, `results.json` e os gráficos `*.png` desta pasta de resultados.

## 1. Máquina e configuração

| Item | Valor |
| --- | --- |
| Sistema | Windows 11 Pro 10.0.26200 |
| CPU | 12th Gen Intel Core i5-12450H (8 núcleos, 12 threads) |
| RAM | 2 × 8 GB a 3200 MHz = **15,7 GB** utilizáveis (≈ 6,3 GB livres antes dos testes) |
| GPU | **Intel UHD Graphics (integrada)**, driver 32.0.101.7082. **Memória dedicada: 0 B**; a memória gráfica é **compartilhada** com a RAM |
| Unity / render | Unity 6000.6.11f1, URP 17.6.0, **Direct3D 11**, janela 1920×1080 (não tela cheia), build Development |
| Condições | mesmas cenas, mesma câmera de city builder (deslocamento, giro e aproximação), 120 frames de aquecimento + 600 medidos por modo |

Modos: `native` (LOD + frustum), `no-lods` (nível 0 forçado), `instancing` (GPU Instancing; SRP Batcher e dynamic batching desligados nas duas condições), `occlusion` (Umbra com dados pré-calculados), `narrow-frustum` (FOV 28° contra 44°, sem oclusão).
Cenas: 100, 500, 1.000, 2.000 e 4.096 instâncias (construções + NPCs animados + veículos em movimento).

## 2. O que foi concluído e o que não foi

| Cena | Estado |
| --- | --- |
| city-0100 (100 inst.) | **Completa**, 5 modos |
| city-0500 (500 inst.) | **Completa**, 5 modos |
| city-1000 | **Abortada por memória** (RAM livre do PC chegou a 0,02 GB com o player em ≈ 5,4 GB). O 1º modo gravou frames sob pressão extrema e foi **descartado como comprometido** (arquivado em `runs_discarded`/`_incomplete`) |
| city-2000, city-4096 | **Não executadas**: a carga já ultrapassava a RAM livre (o vigia abortou em 0,46 GB livres). Resultado real: **esta máquina de 16 GB não comporta ≥ 1.000 instâncias com estes assets** |

Correções feitas nesta sessão (em vez de repetir builds): (1) o primeiro player ignorava a oclusão porque o módulo **Umbra estava desativado** no build (`'OcclusionCullingData' is not supported because the module Umbra is disabled`);
foi adicionado `com.unity.modules.umbra` ao manifest e **só o player foi recompilado** (`-PlayerOnly`: sem reimportar, sem refazer o bake). (2) As medições do primeiro player (`local-a1`) foram **descartadas** (arquivadas) e 100/500 foram refeitas com o player final.

## 3. Resultados (média de 600 frames por linha)

| Cena | Modo | FPS | 1% low | ms médio | p95 | p99 | Draw calls | Triângulos | RSS pico | Unity (MB) | Driver gráfico (MB) | GPU compartilhada pico (MB) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | native | 50,6 | 46,0 | 19,8 | 20,9 | 21,5 | 97 | 3,51 M | 655 MB | 326 | 208 | 380 |
| 100 | no-lods | 44,6 | 40,9 | 22,4 | 23,5 | 24,1 | 147 | 6,08 M | 1372 MB | 327 | 208 | 393 |
| 100 | instancing | 49,5 | 44,8 | 20,2 | 21,3 | 21,8 | 81 | 3,51 M | 1056 MB | 327 | 208 | 393 |
| 100 | occlusion | 50,5 | 45,2 | 19,8 | 21,1 | 21,6 | 97 | 3,51 M | 1096 MB | 327 | 208 | 393 |
| 100 | narrow-frustum | 49,8 | 44,7 | 20,1 | 21,2 | 21,8 | 90 | 3,51 M | 1105 MB | 327 | 208 | 393 |
| 500 | native | 11,3 | 10,7 | 88,9 | 91,9 | 92,7 | 393 | 17,43 M | 2690 MB | 889 | 761 | 1510 |
| 500 | no-lods | 10,6 | 9,5 | 94,3 | 101,3 | 104,8 | 549 | 25,74 M | 1998 MB | 893 | 761 | 1522 |
| 500 | instancing | 11,6 | 10,8 | 86,4 | 89,6 | 91,1 | 334 | 17,43 M | 1998 MB | 893 | 761 | 1523 |
| 500 | occlusion | 11,9 | 10,9 | 84,2 | 90,4 | 91,8 | 382 | 16,75 M | 2001 MB | 893 | 761 | 1522 |
| 500 | narrow-frustum | 11,9 | 11,1 | 84,2 | 87,4 | 88,8 | 338 | 17,02 M | 2005 MB | 893 | 761 | 1522 |

Não coletado (`unavailable`): utilização de CPU e de GPU, transições de LOD e tempo de carregamento (o `start_utc` é gravado depois do aquecimento). O RSS do primeiro modo de cada cena inclui a carga da cena (por isso `native` mostra mais que os seguintes).

## 4. O que os números dizem

* **A Intel UHD é o gargalo, e é por triângulos.** O frame time cresce quase linearmente com os triângulos renderizados: 19,8 ms a 3,51 M e 88,9 ms a 17,43 M (≈ **5,0 ms por milhão de triângulos** e ≈ 2,3 ms fixos). Com 100 instâncias o jogo roda a ~50 FPS; com 500, a ~11 FPS.
* **LOD vale a pena de forma mensurável**: `no-lods` renderiza **+73 %** de triângulos a 100 instâncias (6,08 M contra 3,51 M) e **+48 %** a 500, e custa 12 % e 6 % de FPS.
* **GPU Instancing reduziu os draw calls** (−17 % a 100, −15 % a 500), mas o FPS quase não mudou (−2 % / +3 %): a cena é limitada por triângulos, não por draw calls.
* **Occlusion culling (Umbra) funciona, com ganho pequeno**: a 500 instâncias reduziu draw calls em 2,7 % e triângulos em 3,9 % (FPS +5,6 %); a 100 não mudou nada. (O primeiro player não aplicava a oclusão por causa do módulo desativado; esse dado foi descartado.) A vista aérea do city builder oclui pouco.
* **Frustum**: o campo de visão estreito (28°) não reduziu os triângulos de forma relevante (−2,4 % a 500), pois a câmera aproxima e afasta ao longo da trajetória.
* **Memória**: RSS cresce de ≈ 0,7 GB (100) para ≈ 2,0–2,7 GB (500), cerca de 5 MB por instância no pico; a 1.000 o player passou de 5 GB e o PC (≈ 6,3 GB livres) ficou sem memória. Memória Unity: 326 → 889 MB; driver gráfico 208 → 761 MB; GPU compartilhada pico ≈ 1,5 GB; **dedicada = 0** (iGPU). Não confundir a memória compartilhada com VRAM.
* **Estabilidade**: 1% low próximo da média (relação ≈ 0,9) e p99 ≈ 1,09× a média; sem travamentos nas cenas completas. As falhas foram só de memória a partir de 1.000 instâncias.

## 5. Orçamentos geométricos iniciais sugeridos para o CITY+++ (derivados, a validar)

Base: ajuste linear de **apenas dois pontos** (100 e 500 instâncias) na Intel UHD: `frame_ms ≈ 2,3 + 5,0 × (M triângulos)`.

| Alvo nesta iGPU | Triângulos renderizados por frame |
| --- | --- |
| 60 FPS (16,7 ms) | ≈ 2,9 M |
| 30 FPS (33,3 ms) | ≈ 6,2 M |

Triângulos por instância visível nos assets atuais: **≈ 43 mil** (100 inst.: 3,51 M / 82 visíveis) e **≈ 55 mil** (500 inst.: 17,43 M / 317 visíveis). Para caber em ~6 M com ~300 instâncias visíveis é preciso **≈ 20 mil triângulos médios por instância visível**
(≈ 2,5× menos que hoje). Valores iniciais por categoria (ponto de partida, **não** comprovados): construção em LOD0 ≤ 15 mil com LOD1 7,5 mil / LOD2 2,5 mil / LOD3 500; NPC animado ≤ 5 mil; veículo ≤ 5 mil; usar LOD agressivo e impostores à distância.
Isto é um orçamento **para uma iGPU fraca**: uma GPU dedicada permitirá valores muito maiores; refazer o ajuste na GPU alvo.

## 6. Limitações dos testes

* **Hardware fraco e não representativo**: Intel UHD integrada, 16 GB de RAM com pouco livre; janela, não tela cheia; build Development (mais lento que Release).
* **Só dois pontos de escala medidos** (100 e 500); 1.000, 2.000 e 4.096 **não foram medidos**. O ajuste linear mistura triângulos e draw calls (crescem juntos com as instâncias) e não separa as causas.
* **Sem comparação atual × otimizado**: o perfil `light` não foi construído (exige novo import e bake de oclusão, que já estourou a RAM uma vez a 2.000 instâncias).
* Sem uso de CPU/GPU, transições de LOD e tempo de carga; uma repetição por modo (sem estatística entre execuções).
* Oclusão com ganho pequeno pode refletir a câmera aérea e os oclusores leves usados no bake, não um limite geral da técnica.

## 7. Como reproduzir / retomar (Windows)

```powershell
# (já feito) build do player; para recompilar só o player sem reimportar nem refazer o bake:
& .\integrations\unity-benchmark\run_windows.ps1 -Mode build -Profile current -Packages <input> -Motion <input> -Output <output> -AllowPartial -PlayerOnly
# executar cenas uma a uma com vigia de RAM (aborta só o benchmark se a RAM livre < 0,7 GB):
& .\integrations\unity-benchmark\run_sequence.ps1 -Output <output> -Profile current -Scenes city-1000
python integrations\unity-benchmark\consolidate.py --out results\current --run probe-umbra=<runs>\probe-umbra --run full-city-0500=<runs>\full-city-0500
```
Use `& 'caminho\script.ps1'` (não `-File`): com caminhos que têm acento o `$PSScriptRoot` chega vazio. Pré-requisito para ≥ 1.000 instâncias: **liberar RAM** (fechar navegador/apps) ou usar uma máquina com mais memória; o perfil `light` (LOD1 promovido) deve reduzir a memória e precisa ser medido.
