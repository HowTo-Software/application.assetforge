# 5. Hank Assets

**Hank Assets** (`/hank`, antes "Remessas"; `/shipments` redireciona) é o caminho em massa das imagens de referência até os modelos 3D.
Detalhes técnicos e limites do código de envio/importação também estão no `docs/SHIPMENTS.md` histórico.

## Fluxo

```
soltar imagens e/ou arquivos ──▶ envio em partes ──▶ importação segura ──▶ agrupamento em assets ──▶ IA de visão lê cada asset
        ──▶ revisão (assunto, descrição, motor, máquina) ──▶ fila ──▶ um job de reconstrução por asset ──▶ Biblioteca
```

1. **Solte os arquivos.** Imagens soltas são empacotadas no navegador em um zip sem compressão; arquivos compactados vão como estão.
   Aceitos pelo conteúdo, não pela extensão: `.zip`, `.tar`, `.tar.gz`/`.tgz`, `.tar.bz2`, `.tar.xz`. `.7z` e `.rar` são recusados com mensagem clara.
2. **Escolha a IA de visão** que lê as imagens (lista de `GET /shipments/vision`: os modelos do LiteLLM que a chave do AssetForge pode usar, com o apelido `assetforge-vision` primeiro, como padrão; os que o gateway marca como só texto ficam desabilitados).
3. **Envio.** O arquivo é fatiado em partes de 8 MiB, quatro em paralelo, cada uma com SHA-256; um envio interrompido continua de
   onde parou. Limite: 5 GB por arquivo (`ASSETFORGE_MAX_ARCHIVE_GB`), sem limite de quantidade de arquivos.
4. **Importação.** Nada é extraído para o disco. Cada imagem é lida em memória e validada (PNG/JPEG/WEBP, 64–4096 px, até 10 MB) e
   reencodada como PNG sem metadados. Defesas: path traversal, caminhos absolutos, links simbólicos, membros criptografados, zip
   bombs (limites de itens e de bytes descompactados), cabeçalhos mentirosos, arquivos de lixo (`__MACOSX`, `.DS_Store`, `Thumbs.db`).
5. **Agrupamento.** Um nome terminando em vista (`van__front.jpg`, `front.png` dentro de `van/`) vira um asset multivista. Uma pasta sem
   nomes de vista gera um asset por imagem. Frontais idênticas viram duplicadas e são ignoradas. Vistas: `front`, `right`, `back`,
   `three_quarter` (com apelidos em inglês e português). Um `manifest.csv` opcional (`asset,category,engine,name`) define nome e motor
   por asset.
6. **Leitura.** O serviço de visão descreve cada asset: um **assunto** livre ("cachorro", "revólver", "moto"), uma **descrição**
   detalhada (cores, materiais, partes) e uma faixa grosseira. Você pode editar assunto e descrição ou refazer a leitura
   (`POST /shipments/{id}/reanalyze`).
7. **Revisão e fila.** Escolha o orçamento de polígonos, o motor de reconstrução e a(s) máquina(s) (RTX 4090 e/ou DGX Spark; nenhuma marcada = automático) para
   a remessa inteira ou por item, e envie para a fila. Cada asset vira um job `experimental.reconstruct`.

## Sem categorias fixas
Ninguém escolhe "casa / apartamento / veículo". O serviço de visão responde de forma aberta (`task=identify`) e o sistema deriva a
faixa interna sozinho. O valor de contrato `category: "auto"` é o padrão em todo lugar. A faixa só influencia as estimativas de tempo
e memória e a sugestão provisória do modo *auto* (prédios e objetos → TRELLIS.2; veículos e NPCs → Pixal3D single-view).

## Limites honestos
* Os motores 3D recebem **só imagens**; não recebem texto. A descrição cataloga o asset e ajuda a escolher o motor, mas não muda a
  geometria. A precisão da leitura depende do modelo de visão (o Qwen2.5-VL 7B na GPU mediu cerca de 81 % dos campos estruturados em prédios).
* **Orçamento de polígonos.** Todo modelo é entregue **leve**: no máximo **10.000 triângulos** por padrão (Low poly 3.000 · Mid poly 10.000 ·
  Detalhado 30.000 · ou "sem redução"), escolhido por remessa no seletor *Polígonos*. Veja [Motores e IA](06-motores-e-ia.md#orçamento-de-polígonos-o-estágio-low-poly).
  A malha densa do motor serve apenas de fonte para assar o modelo leve e não é guardada, a menos que você peça.
* Escolher uma máquina não contorna os limites dela (RAM/VRAM livres, temperatura).

## Pela linha de comando
```bash
ASSETFORGE_PASSWORD=... python scripts/upload_archive.py lote.zip --url http://servidor:8000 --name "Lote do Hank" --engine auto --enqueue
python scripts/upload_archive.py lote.zip --url ... --resume upl_xxxxxxxxxxxx     # continua um envio interrompido
```

## Trabalhando com muitos itens
Os itens carregam uma página por vez (**Mostrar** 5, 10, 25, 50, 100 ou Todos; 5 por padrão, lembrado pelo navegador), em **Lista** ou
grade. Marque itens, ou *Selecionar a página* e depois *Selecionar todos os N desta aba*, e aplique uma ação a todos: **Ler com a IA**
(o modelo de visão do LiteLLM escolhido lê de novo e preenche *o que é*; nunca enfileira jobs 3D sozinho), **Excluir**, **Incluir**
ou **Apagar** (as imagens saem junto, a não ser que um job 3D ainda as use). API: `GET /shipments/{id}?status=&q=&limit=&offset=`
(com `items_total`) e `POST /shipments/{id}/items/bulk {action, ids | all + status/q}`.

## Importar de uma pasta do NAS
Quando o servidor tem uma origem só de leitura (`ASSETFORGE_IMPORT_SOURCES`, configurada por `scripts\ops\add-nas-source.ps1` →
`scripts/ops/nas_source.sh`), o Hank Assets mostra **Importar de uma pasta do NAS**. Navegue até a pasta e importe, em qualquer
profundidade: **cada imagem vira um item próprio do Hank Assets** (com o nome da pasta de cima quando é a única imagem dela, senão
`Pasta - imagem`; mapas de textura como normal/roughness/albedo ou o que estiver em `textures/` são pulados), lido pelo modelo do
LiteLLM escolhido e gerado em 3D pela fila (marque "Enfileirar tudo ao terminar a leitura" para enfileirar todos); as malhas prontas (`.glb`, `.gltf`, `.obj`, `.fbx`) vão direto para a
**Biblioteca** (a mesma malha em vários formatos: GLB, depois glTF, FBX, OBJ), convertidas para GLB (OBJ/glTF com trimesh, FBX com assimp; o FBX original continua disponível), com a tag
`imported` e a imagem da pasta como miniatura. A origem nunca é alterada. Importar de novo pula as malhas iguais e cria uma nova
versão quando o arquivo mudou. API: `GET /shipments/sources`, `GET /shipments/sources/{nome}?path=...`, `POST /shipments/from-folder`.

**Os workers de CPU fazem as conversões.** Enquanto houver um worker de CPU online que ofereça `import.mesh` (todos a partir do 0.6.0; FBX
precisa de um com assimp, `import.mesh-fbx`), a API só lê, calcula o hash e compara cada malha, e põe as alteradas na fila como jobs
`import.mesh`, um lote por importação. Os workers baixam cada malha com as texturas pela API, convertem e validam, e o resultado vira a
versão da Biblioteca, igual a uma importação local. A remessa mostra quantas malhas foram para os workers, os jobs aparecem em **Jobs** e
cancelar a remessa cancela os jobs. Sem um worker assim online, ou com `ASSETFORGE_IMPORT_OFFLOAD=off`, a própria API converte, uma por vez.
