# Benchmark Unity do AssetForge — `current` × `light` (Windows, Intel UHD, Direct3D 11)

Medido em 2026-11-28. Tudo vem de `frames.csv` / `scenes.csv` do player e dos contadores do Windows; contador não coletado = `unavailable`. Nada é estimativa, exceto onde está
escrito "ajuste" ou "hipótese". Arquivos: `results/current/` (perfil `current`), `results/light/` (perfil `light`) e `results/compare/` (comparação direta: `compare.csv`, `compare.json` e gráficos `cmp_*.png`).

* **`current`** = assets atuais (cadeia completa de LOD, NPC com ~72 mil vértices skinned, veículo segmentado).
* **`light`** = candidatos otimizados (LOD1 promovido nas construções e nos veículos; NPC com o mesmo rig aplicado ao LOD1).
* Mesmas cenas, mesma distribuição e mesma câmera, mesmos oclusores no bake, mesma resolução (1920×1080, janela), mesmo URP/D3D11. Só mudam as malhas/LODs e o movimento dos veículos (o `light` move a carroceria inteira).

## 1. Máquina

Windows 11 Pro 10.0.26200 · Intel Core i5-12450H (8 núcleos, 12 threads) · 2 × 8 GB DDR4 3200 MHz (15,7 GB; ≈ 6 GB livres antes dos testes) · **Intel UHD Graphics integrada** (driver 32.0.101.7082; **0 B de memória dedicada**, só compartilhada com a RAM) · Unity 6000.6.11f1, URP 17.6.0, build Development, Direct3D 11.
Cada modo mede 600 frames após 120 de aquecimento. 1% low = 1000 / média do tempo dos 1 % de frames mais lentos.

## 2. Comparação direta (modo `native`: LOD automático + frustum + oclusão desligada)

| Instâncias | Perfil | FPS | 1% low | ms médio | p99 (ms) | Draw calls | Triângulos | RSS pico | Driver gráfico | Compartilhada pico |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | `current` | 50,6 | 46,0 | 19,8 | 21,5 | 97 | 3,51 M | 655 MB | 208 MB | 380 MB |
| 100 | **`light`** | **397,2** | 206,9 | 2,5 | 4,0 | 97 | 0,07 M | 314 MB | 50 MB | 92 MB |
| 500 | `current` | 11,3 | 10,7 | 88,9 | 92,7 | 393 | 17,43 M | 2.690 MB | 761 MB | 1.510 MB |
| 500 | **`light`** | **206,7** | 138,3 | 4,8 | 6,8 | 394 | 0,33 M | 377 MB | 60 MB | 118 MB |
| 1.000 | `current` | **não executável** (RAM do PC esgotada) | | | | | | | | |
| 1.000 | `light` | 133,3 | 91,4 | 7,5 | 10,4 | 741 | 0,61 M | 416 MB | 73 MB | 151 MB |
| 2.000 | `light` | 75,9 | 48,2 | 13,2 | 19,4 | 1.348 | 1,06 M | 529 MB | 100 MB | 207 MB |
| 4.096 | `light` | 43,8 | 31,6 | 22,8 | 30,5 | 2.473 | 1,84 M | 912 MB | 155 MB | 287 MB |

* **`light` é 7,9× mais rápido a 100 instâncias e 18,4× a 500**, com ~50× menos triângulos e 2,1×/7,1× menos RSS. Os draw calls e a contagem dentro do frustum são **idênticos** (97 / 394; 82 / 317): a cena é a mesma, só a geometria muda.
* O `current` **não roda 1.000, 2.000 nem 4.096** neste PC (aborta por memória; a tentativa a 1.000 chegou a 0,02 GB livres). O `light` roda **todas as cinco cenas**, inclusive 4.096 instâncias a ~44 FPS com 0,9 GB de RSS.
* **Variação entre execuções**: repetindo a mesma cena e modo, o FPS variou 0–4,3 % (`current` 100: 3,9 %; `current` 500: 1,6 %; `light` 500: 0,0 %; `light` 4.096: 4,3 %; mais duas medições do `light` 100/500 com player diferente: 4,3 % e 3,2 %). Diferenças menores que ~4 % entre modos **não são conclusivas**.
* Valores de todos os modos e das repetições: `results/compare/compare.csv`. Gráficos: `cmp_fps.png`, `cmp_p99.png`, `cmp_rss.png`, `cmp_triangles.png`, `cmp_draws.png`, `cmp_gpu_shared.png`, `cmp_frame_decomposition.png`.

### Modos (LOD, GPU Instancing, Occlusion, frustum)

* **LOD**: sem LOD (`no-lods`) o `current` renderiza +73 % de triângulos a 100 e +48 % a 500; o `light`, +68 % a +90 % (1.000–4.096). O FPS quase não muda no `light` (0,99–1,02×), pois a geometria já é leve.
* **GPU Instancing**: reduz os draw calls (−6 % a −13 %), mas o FPS fica em 0,94–1,01×: **nesta configuração o número de draw calls não é o gargalo**. Atenção: o benchmark desliga o SRP Batcher e o dynamic batching nas duas condições para isolar o instancing; um projeto real usaria o SRP Batcher, então o custo de draw call medido aqui não representa o jogo.
* **Occlusion (Umbra)**: funciona (o primeiro player não aplicava; módulo ativado), mas o ganho é pequeno com a câmera aérea: 2–5 % de triângulos no `light` (até ~4 % no `current` a 500). Os dados de oclusão **não são idênticos** entre os perfis (100: 19.806 B `current` × 16.117 B `light`; 500: 72.237 × 53.783), pois o Umbra usa a geometria dos objetos; por isso **cada perfil usa o seu próprio bake** (o do `light` é regerado de forma determinística com os mesmos oclusores) e a validação é pelo efeito medido.
* **Frustum estreito (28°)**: +8 % de FPS a 2.000 e 4.096 instâncias (−20 % a −24 % de draw calls); é o modo com ganho mais claro nas cenas grandes.

## 3. O gargalo é realmente geométrico?

**Para o perfil `current`, sim.** Ajuste do frame time médio com **7 pontos** (`native`: 2 do `current` + 5 do `light`), 3 parâmetros:

`frame_ms ≈ 1,92 + 0,0029 × instâncias + 4,91 × (milhões de triângulos)` — erro máximo de 0,33 ms em todos os pontos.

* No `current` (100 e 500 instâncias) **>97 % do frame time vem da geometria** (≈ 5 ms por milhão de triângulos). A utilização da GPU confirma: o motor 3D da Intel UHD fica a **91–94 %** (e a CPU, 70–81 % da máquina, somando todas as threads do processo).
* **Shaders e fill rate não são o fator**: o `light` usa o mesmo shader URP, a mesma resolução e o mesmo número de pixels e roda 7,9–18,4× mais rápido. Se o limite fosse pixel/shader, o FPS não escalaria assim.
* **No `light` o gargalo muda com a escala**: a 4.096 instâncias o termo **por instância** (≈ 2,9 µs/instância ⇒ 11,9 ms) passa a pesar mais que a geometria (9,0 ms) e o fixo (1,9 ms). Ali a GPU está a 64 % e a CPU a 44,5 % (nenhuma saturada), o que sugere custo por instância do lado da CPU/driver (animação de ~2.000 NPCs, culling, ~2.500 draw calls). Não consigo separar *thread principal* × *thread de render* × driver com os contadores que coletei.
* **Não foi possível medir** (hipóteses, **não** conclusões): largura de banda da memória compartilhada (sem contador), tempo de CPU × GPU por frame (`FrameTimingManager` não coletado), custo isolado do skinning/animação. O custo de memória do skinning do `current` (ver §4) sugere pressão de banda na memória compartilhada, mas não foi verificado.

## 4. Investigação de memória (~5 MB por instância no `current`)

Medido (RSS pico, native, delta por instância): `current` 100→500 = **5,09 MB** (contadores que se sobrepõem, não somam: memória Unity 1,41, driver gráfico 1,38 e GPU compartilhada 2,83 MB por instância); `light` 100→4.096 = **0,15 MB** (Unity 0,049, driver 0,026 e compartilhada 0,049 MB por instância), ≈ **34× menos**.
Auditoria estática das cenas (`Assets/Editor/CityBenchMemoryAudit.cs`, só leitura; estimativas do Editor, não do player), `current` a 500 instâncias:

| Item | Achado |
| --- | --- |
| Duplicação de meshes | **Não há**: 3 meshes únicos para 150 construções, 1 para 250 NPCs, 7 para 100 veículos (`sharedMesh` correto) |
| Duplicação de materiais | **Não há**: 3/1/3 materiais únicos; **0** cópias `(Instance)` |
| Duplicação de texturas | **Não há**: 6+0+2 texturas únicas, ≈ 13 MB no total e **constante** com a escala |
| Mesh/textura com cópia na CPU (Read/Write) | 1 mesh legível por categoria (construção e veículo), custo ≈ 0 MB; texturas legíveis: 0 |
| Memória de meshes únicos | 15 MB no total (2,1 + 6,3 + 6,6), **constante** (não escala com instâncias) |
| GameObjects / componentes | 7.256 GameObjects e 11.563 componentes (construção 4 GO/13 comp.; NPC **22 GO/25 comp.**; veículo 10 GO/29 comp.) — custo estimado na casa de dezenas de MB, não GB |
| **NPC animado** | **19 ossos, 1 `SkinnedMeshRenderer`, 1 `Animation` e ~72,5 mil vértices por instância** (70 mil triângulos somando os LODs): cada skinned renderer mantém o seu buffer de saída de skinning. 250 NPCs × ~72,5 mil vértices explicam o crescimento do driver gráfico (+553 MB) |

**Conclusão**: o consumo por instância **não vem de duplicação de assets**, e sim da **geometria skinned dos NPCs** (e, em menor grau, das construções/veículos pesados). Com o `light` (NPC de ~1,4 mil vértices) o custo cai ≈ 34×. Não testei Entities Graphics / DOTS (exigem outra arquitetura e ficam **fora** do benchmark original para não comprometer a comparação); o termo por instância medido (≈ 2,9 µs) indica que, acima de ~4 mil instâncias, o custo por instância da CPU (animação, culling, draw) é o que DOTS/GPU-animation atacariam.

## 5. O que isto permite dizer — e o que não

* **Faixa observada** (não é orçamento): o `light` (somando todos os LODs presentes: construção ≈ 2,4 mil, NPC ≈ 1,2 mil e veículo ≈ 1,2 mil triângulos por instância) sustentou **44 FPS a 4.096 instâncias** na Intel UHD (≈ 1,84 M de triângulos visíveis, 2.473 draw calls); o `current` (≈ 39 mil / 70 mil / 99 mil por instância) ficou em **11 FPS a 500**.
* **Orçamento geométrico definitivo: NÃO estabelecido.** Há só **dois perfis de asset**, muito distantes entre si (≈ 40–100× em triângulos por instância); **faltam pontos intermediários** (por exemplo 5 mil, 10 mil, 20 mil). O ajuste de §3 vale para esta GPU, esta câmera aérea e este layout, com 7 pontos e 3 parâmetros.

## 6. Limitações

* **Uma máquina fraca e não representativa** (iGPU, 16 GB de RAM com pouco livre), janela em vez de tela cheia, build Development.
* **Uma repetição por ponto** (variação medida entre execuções: até ~4 %); sem estatística robusta.
* CPU/GPU % vêm de WMI a cada 2 s (`windows-utilization.csv`), são médias do processo (CPU somando todas as threads) e adicionam um pouco de sobrecarga; só foram coletados em execuções de repetição.
* Não coletados (`unavailable`): transições de LOD, tempo de carregamento, largura de banda da memória, tempo de CPU × GPU por frame.
* O benchmark desliga o SRP Batcher e o dynamic batching (isola o instancing); o `current` não foi medido além de 500 instâncias.
* A comparação `current` × `light` mede a **soma de vários efeitos** (menos triângulos, menos vértices skinned, veículo inteiro em vez de segmentado, menos GameObjects); não isola cada um.

## 7. Como reproduzir / retomar (Windows)

Use `& 'caminho\script.ps1'` (não `-File`): com acento no caminho o `$PSScriptRoot` chega vazio. Entradas em `reports_out\engines\unity-local\input`; saídas em `...\output\<perfil>`.

```powershell
# build (current já existe; recompilar só o player: -PlayerOnly). light com as 5 cenas:
& .\integrations\unity-benchmark\run_windows.ps1 -Mode build -Profile light -Packages <input> -Motion <input> -Output <output> -AllowPartial -Cases .\integrations\unity-benchmark\city-loads.json
# executar cenas uma a uma com vigia de RAM (aborta só o benchmark); -Utilization adiciona CPU/GPU %
& .\integrations\unity-benchmark\run_sequence.ps1 -Output <output> -Profile light -RunPrefix p5 -MinFreeGb 1.0 -Scenes city-0100,city-0500,city-1000,city-2000,city-4096
python integrations\unity-benchmark\consolidate.py --out results\light --run ...        # um perfil
python integrations\unity-benchmark\compare_profiles.py --out results\compare --current ... --light ... [--rep-current ... --rep-light ...]
python integrations\unity-benchmark\compare_charts.py results\compare
```

Auditoria de memória (Editor em batch, uma por perfil, **sem benchmark ativo**): `Unity.exe -batchmode -nographics -projectPath <projeto> -executeMethod CityBenchMemoryAudit.Run` com `ASSETFORGE_AUDIT_SCENES` e `ASSETFORGE_AUDIT_OUT`.

## 8. Próximos passos sugeridos

1. Gerar perfis **intermediários** (assets com 5 mil, 10 mil e 20 mil triângulos) para derivar um orçamento com mais de dois pontos.
2. Coletar `FrameTimingManager` (CPU × GPU por frame) e testar com SRP Batcher ligado; isolar NPCs (com e sem animação) para medir skinning e animação separadamente.
3. Repetir em GPU dedicada e com mais RAM; refazer o ajuste.
4. Avaliar Entities Graphics / animação por GPU como **ramo de arquitetura separado** do benchmark original.


---

# Perfis intermediários (p5k, p10k, p20k) — 2026-11-28

Perfis derivados do LOD0 do `current` por decimação (Blender, `scripts/engines/derive_intermediate_profiles.py`): LOD0 de prédio e veículo e a malha inteira do NPC com ≈ 5.000, 10.000 e 20.000 triângulos (medidos: 5.000 / 10.000 (NPC 9.999) / 20.000); LOD1+ idênticos ao `current`; rig de 19 ossos, pesos, UVs, texturas e clipes Walk/Run mantidos. Veículo rígido (sem rodas animadas), como no `light`. **A qualidade visual desses meshes NÃO foi avaliada nem aprovada** (a decimação cega do p5k está visivelmente áspera): eles servem para medir custo, não são arte final. Os masters e os resultados de `current` e `light` não foram alterados.

Mesmas cenas, câmera, modos, aquecimento (120) e janela (600 quadros), mesmo player e mesma máquina (Intel UHD, 15,7 GB). Dados: `results/intermediate/{light,p5k,p10k,p20k}/` e a comparação `results/intermediate/compare_all.{csv,md,png}` (só o que foi medido; execuções `util-*` são repetições e ficam de fora). O `compare_all.md` é a fonte dos números (1% low, tempo de quadro, draw calls, triângulos e RSS por cena).

## Resultado (modo native; FPS médio)

| Instâncias | current | light | p5k | p10k | p20k |
|---:|---:|---:|---:|---:|---:|
| 100 | 50,6 | 397,2 | 182,2 | 195,1 | 147,9 |
| 500 | 11,2 | 206,7 | 98,4 | 94,4 | 58,2 |
| 1.000 | — | 133,3 | 64,2 | 52,8 | 34,1 |
| 2.000 | — | 75,8 | 42,1 | 33,1 | 20,4 |
| 4.096 | — | 43,8 | 33,4 | 31,8 | — (não coube na RAM) |

Achados medidos:

* **Limite de memória do p20k**: a cena de 4.096 instâncias foi **abortada pelo vigia de RAM** (0,36 GB livres, limite 0,7 GB) neste PC. Registrada como `aborted_memory` em `sequence.csv`; **não é uma medição de FPS** e o p20k fica parcial (100 a 2.000 instâncias). RSS em 2.000 instâncias: p20k 3.397 MB, p10k 2.116 MB, p5k 1.444 MB.
* **Modelo de custo com todos os pontos** (21 medições native: current, light, p5k, p10k, p20k): `frame_ms ≈ 3,30 + 0,0029 × instâncias + 4,78 × Mtri`; erro médio 1,56 ms e **erro máximo 4,90 ms**. Só intermediários (14 pontos): `4,46 + 0,0032 × inst + 4,33 × Mtri`. Os coeficientes ficaram estáveis em relação ao ajuste de 7 pontos (0,0029 e 4,91), mas é uma aproximação, não um orçamento.
* **Draw calls**: com a cadeia de LOD completa dos perfis p* (519 em 1.000 instâncias) caem em relação ao `light` (741), enquanto os triângulos sobem.
* A 4.096 instâncias o p5k (33,4) e o p10k (31,8) ficam quase iguais: o custo passa a ser **por instância na CPU/driver**, não por triângulo, consistente com a análise anterior do `light`.

## Verificação das animações dos NPCs (condição para validar os números)

* Falha corrigida antes de qualquer medição válida: o primeiro export Blender dos NPCs derivados trazia o clipe **Run chapado** (199 curvas, 0 variando) e nomes de clipe com prefixo duplicado (`A|A|Walk`), o que quebrava `Animation["Walk"]` (NullReferenceException em `CityBenchScene.cs:45`). Corrigido com exportação por trilhas NLA com slot explícito; `Walk`/`Run` variam como no original (amplitudes 0,429 / 0,563). `CityBenchBuild.NameNpcClips` mapeia os takes para `Walk`/`Run` só quando os nomes não são exatos (nada muda para `current` e `light`).
* Teste de fumaça com 1 NPC no **player compilado** (`smoke_npc.ps1`): estados existem, estão tocando, o tempo avança e os ossos se movem (rotação máx. 39,7° no Walk e 48,0° no Run) em `light` (controle), p5k, p10k e p20k.
* Checagem nas cenas geradas (`CityBenchAnimationCheck`): `allMove=true` em p5k, p10k e p20k.
* Limitação: nos perfis derivados os ossos têm translação máx. 0,025–0,053 contra 0,0003 no `light` (efeito do export NLA); as rotações são idênticas.

## Diferenças metodológicas e limitações

* Derivação do LOD0 do `current` (36.525 / 97.931 / 70.002 triângulos), não do master de ≈ 1 M triângulos; as texturas foram geradas para os UVs atuais.
* NPCs dos perfis intermediários **não passaram pela triagem de movimento do importador** (`review.json` = `needs_review`, com nota explícita).
* Uma repetição por ponto (variação entre execuções de 0 a 4,3 % medida antes). O p10k ficar acima do p5k em 100 instâncias (195,1 × 182,2) não foi repetido e deve ser lido como dentro do ruído.
* Os players dos perfis intermediários incluem a classe `CityBenchSmoke` (inativa, nenhuma cena a referencia); `current` e `light` foram medidos antes dela existir.
* **Nenhum orçamento geométrico definitivo é proposto**: falta a avaliação visual dos perfis e a repetição em hardware com GPU dedicada.

## DOTS/ECS (ramo independente)

O projeto `integrations/unity-dots-benchmark/` está escrito (Entities 6.6.0 e Entities Graphics 6.6.0; LOD dinâmico e movimento por jobs Burst; animação por textura de vértices na GPU), mas **não foi compilado nem medido**. A primeira tentativa de build apontou um único erro de tipo no código de Editor (corrigido) e a segunda falhou por caminho longo do cache de pacotes do Unity no Windows (corrigido movendo o projeto para um caminho curto). O dono decidiu parar por ora. **Nenhum número DOTS/ECS existe nem deve ser inferido.** Ver `integrations/unity-dots-benchmark/README.md`.
