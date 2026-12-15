> **DOCUMENTO HISTÓRICO / HISTORICAL DOCUMENT.** Diário técnico de uma fase anterior; pode estar desatualizado. A documentação vigente está em [docs/pt-BR](pt-BR/README.md) e [docs/en](en/README.md). / Engineering log of an earlier phase; may be outdated. Current docs: [docs/en](en/README.md), [docs/pt-BR](pt-BR/README.md).

# Hank Assets (antes "Remessas"): envio em massa, leitura aberta pela IA e fila de modelos 3D

**Tela:** menu **Hank Assets** (`/hank`; `/shipments` redireciona). Solte imagens soltas (empacotadas no navegador em um zip sem compressão) e/ou arquivos compactados; escolha o **modelo do LiteLLM que lê as imagens** (lista de `GET /shipments/vision`: os modelos que a chave do AssetForge pode usar; padrão `assetforge-vision`), a **IA que gera o 3D** e a **máquina**. Cada asset aparece como um cartão com a imagem, **o que é**, a descrição, cores, materiais e partes; dá para **corrigir** o assunto e a descrição, **ler de novo com outro modelo** (`POST /shipments/{id}/reanalyze`, os itens corrigidos à mão ficam como estão) e **gerar os modelos 3D**.

## Sem categorias fixas
Ninguém escolhe mais "prédio, veículo, personagem, objeto". O serviço de visão faz uma leitura **aberta** (`task=identify`, `assetforge_vision/identify.py`): nome livre do assunto em inglês e português (cachorro, gato, revólver, moto, avião…), `kind` aberto, descrição para artista 3D, cores, materiais, partes e confiança. O agendador e a tabela da IA automática ainda precisam de um grupo grosseiro (`building/vehicle/npc/prop`); ele é **derivado** das palavras do assunto (`tier_of`) e fica escondido. Sem leitura, o item vira `prop` genérico e **não trava** a fila. Na criação 3D normal, o tipo é "Reconhecer sozinho" (`category: "auto"` no contrato, inferido do texto do prompt). Um serviço de visão antigo, que não conhece `identify`, cai na leitura de lista fechada (`task=analysis`).
**Limite honesto:** a descrição e o assunto catalogam e ajudam a escolher a IA; os motores de imagem para 3D (TRELLIS.2, Pixal3D) **não recebem texto**, então a descrição não muda a geometria. A precisão da leitura vem do modelo de visão e ainda não foi medida para objetos que não sejam casas.

## Envio, importação e fila (detalhes técnicos)

Para enviar muitas imagens de referência de uma vez (por exemplo, os assets do Hank), gerar os modelos 3D em fila e escolher a IA de reconstrução de cada asset.

```
cliente (navegador ou scripts/upload_archive.py)
   │  fatia o arquivo em partes (8 MiB), envia 4 em paralelo, cada parte com SHA-256, retoma se cair
   ▼
POST /uploads → PUT /uploads/{id}/chunks/{n} … → POST /uploads/{id}/complete      (até 5 GB por arquivo)
   ▼
POST /shipments {upload_id, engine, default_category, analyze, auto_enqueue}
   ▼  em segundo plano, 1 thread de baixa prioridade na API
varredura do arquivo → leitura segura em memória → validação das imagens → agrupamento em assets → detecção de duplicadas
   → (opcional) leitura de cada imagem por um modelo do LiteLLM (categoria e assunto) → itens "prontos"
   ▼
revisão no painel (categoria e IA por item ou em massa) → POST /shipments/{id}/enqueue  (ou auto_enqueue)
   ▼
um lote (batch) com um job `experimental.reconstruct` por asset → o agendador escolhe o worker respeitando os limites de cada máquina
```

## Envio em partes
* O arquivo **não é recomprimido nem recriado**: o cliente lê faixas de bytes e o servidor grava cada faixa na posição certa de um arquivo do tamanho final. Não há etapa de remontagem; o pico de disco é o próprio tamanho do arquivo.
* Parte padrão de 8 MiB (máximo 64 MiB), abaixo dos limites de corpo de 100 MB comuns em proxies. Até 6 partes simultâneas.
* Cada parte vai com `X-Chunk-SHA256` (o navegador só calcula em contexto seguro: https ou localhost; em http na LAN o servidor confere o tamanho exato da parte). Partes com falha são reenviadas com espera crescente.
* `GET /uploads/{id}` informa as partes recebidas, então um envio interrompido continua de onde parou (`--resume <id>` no script). Sessões incompletas somem após 72 h.
* `sha256` do arquivo inteiro é opcional (`--whole-hash`): custa uma leitura sequencial extra, mas o servidor confere o resultado final.
* Limite: `ASSETFORGE_MAX_ARCHIVE_GB` (padrão 5). Acima disso, divida em vários arquivos; **não há limite de quantidade de arquivos nem de imagens por remessa** (`ASSETFORGE_IMPORT_MAX_FILES`, padrão 100 000 por arquivo).

## Formatos e segurança da extração
Aceitos, pelo conteúdo e não pela extensão: `.zip`, `.tar`, `.tar.gz`/`.tgz`, `.tar.bz2`, `.tar.xz`. `.7z` e `.rar` são recusados com mensagem clara (ainda não suportados).
Nada é extraído para o disco: cada imagem é lida em memória, validada (PNG/JPEG/WEBP, 64 a 4096 px, até 10 MB, reencodada como PNG sem metadados) e guardada como referência.
Defesas: caminhos com `..`, absolutos ou com letra de unidade; links simbólicos e arquivos especiais; membros criptografados; limite de itens e de bytes descompactados (`ASSETFORGE_IMPORT_MAX_UNCOMPRESSED_GB`, padrão 20) contra zip bombs; tamanho lido de fato limitado (o cabeçalho pode mentir); arquivos de lixo (`__MACOSX`, `.DS_Store`, `Thumbs.db`). Itens recusados aparecem nos avisos da importação, sem derrubar a remessa. Depois da importação o arquivo enviado é apagado (a menos que `keep_archive`).

## Como as imagens viram assets
* Nome terminando em vista (`van__front.jpg`, `van_back.png`, ou `front.png` dentro de `van/`): vira uma só entrada com várias vistas. Vistas: `front|frente`, `right|direita`, `back|rear|tras|costas`, `three_quarter|3q`. `left|esquerda` é reconhecida e ignorada (os motores não usam).
* Pasta em que alguma imagem tem vista: **um asset multivista**. Pasta sem nenhuma vista: **um asset por imagem**. Arquivo solto sem vista: um asset com uma só vista.
* `manifest.csv` opcional na raiz do arquivo, colunas `asset,category,engine,name`, define categoria, IA e nome por asset.
* Imagens frontais idênticas viram **duplicadas** (não entram na fila).

## Escolha da IA
Por remessa (`auto` ou um motor), em massa por categoria (`POST /shipments/{id}/items/assign`), ou por item. Motores: TRELLIS.2 GGUF, Pixal3D Single-View, Pixal3D Multi-View (exige as 4 vistas), Pixal3D Python. O modo **auto** usa uma tabela **provisória** (prédio e objeto → TRELLIS.2; veículo e NPC → Pixal3D SV), tirada de três pareceres do Gemini no HANDOFF; é conselho, não ranking medido. Itens sem categoria ou sem as vistas exigidas pelo motor **não entram na fila** e voltam com o motivo.
A categoria vem, nesta ordem, do manifesto, da leitura pela IA, da categoria padrão da remessa ou da sua escolha.

## Máquina de renderização (RTX 4090 e/ou DGX Spark)
Vale para as remessas **e** para a criação 3D normal (Reconstrução 3D): marque **RTX 4090**, **DGX Spark** ou as duas. Nada marcado = automático (o agendador escolhe a melhor máquina livre). Com as duas marcadas, o job roda na que estiver livre.
* Contrato: `machines: ["4090" | "spark"]` no `JobCreate` (e em `POST /shipments`, `PATCH /shipments/{id}`, `PATCH /shipments/{id}/items/{item}` e `POST /shipments/{id}/items/assign` com `set_machines`). Na remessa, a escolha do item prevalece sobre a da remessa; lista vazia no item = segue a remessa.
* O agendador recusa o job em qualquer worker cuja máquina não esteja na lista, tanto no ranking quanto no lease. A máquina de um worker vem da telemetria (`unified` ou GPU `GB10` → Spark; GPU `4090` → 4090), com o nome do worker como reserva. Um worker cuja máquina não dá para identificar **não** recebe jobs com máquina escolhida. `GET /workers` informa `machine`; `GET /engines/recommend?machines=spark` considera só essas máquinas.
* Se a máquina escolhida não tiver worker com o motor, o job espera na fila (a tela mostra quantos workers existem em cada máquina).
* Na criação por **descrição de texto**, a imagem de referência (Z-Image) continua sendo gerada onde houver Z-Image (hoje a Spark); a máquina escolhida vale para o modelo 3D.
* Os limites de cada máquina continuam do agendador (RAM/VRAM livres, temperatura); escolher uma máquina não os contorna.

## Leitura pela IA
Cada imagem frontal pronta é enviada ao gateway LiteLLM (apelido `assetforge-vision`; `ASSETFORGE_LLM_GATEWAY_URL/KEY`), uma por vez para não competir com os jobs. A resposta passa pelo esquema estrito; se vier inválida, há uma segunda tentativa. Mapeamento: house→building, vehicle→vehicle, character→npc, tree/prop→prop; `other` fica sem categoria. Se o serviço cair no meio, a remessa continua utilizável e o painel avisa até onde a leitura foi.
**O que isto não é:** não melhora a precisão do modelo de visão. As medições do Qwen2.5-VL 7B (81% dos campos; janelas, volumes e parede inferior mal lidos) valem para a categoria e o assunto só indiretamente; a evolução da leitura (várias leituras e votação, outros modelos) é um trabalho à parte.

## Limites das máquinas
A fila respeita o que cada worker declara (núcleos, RAM, VRAM, janelas) e o agendador só escolhe workers com folga; a importação em si roda **na API**, em uma thread por padrão (`ASSETFORGE_IMPORT_WORKERS`), com `nice 19` no Linux e checagem de espaço livre (`ASSETFORGE_IMPORT_MIN_FREE_GB`, padrão 10). Isso **não** é um teto de 10% de CPU: se a API ficar numa máquina com limite rígido (a 206, 10%), o teto precisa ser imposto pelo contêiner (`cpus`, `mem_limit`) ou a API deve ir para outra máquina. Decodificar milhares de imagens grandes custa CPU e disco (as referências ficam em `storage/references`).

## Usar
Painel: **Remessas**. Linha de comando:
```bash
ASSETFORGE_PASSWORD=... python scripts/upload_archive.py lote.zip --url http://servidor:8000 --name "Lote do Hank" --engine auto --enqueue
python scripts/upload_archive.py lote.zip --url ... --resume upl_xxxxxxxxxxxx      # continua um envio interrompido
```

## Testado
`tests/integration/test_machine_choice.py` (6 testes: máquina do worker, só 4090, só Spark, ambas, conflitos, recomendação e remessa), `apps/dashboard/e2e/shipments.spec.ts` (navegador real: envio em partes de um `.tar`, importação, máquina por remessa e por item, fila) e `tests/integration/test_shipments.py` (10 testes: partes fora de ordem, retomada, hash errado, limite, zip e tar.gz, links simbólicos, caminhos inseguros, zip bomb, duplicadas, manifesto, escolha da IA em massa e por item, idempotência da fila, retomada após reinício, queda da IA local) e `apps/dashboard/tests/chunkUpload.test.ts`. Execução real: arquivo de 236 MB com 300 imagens por `upload_archive.py` contra um servidor uvicorn, em loopback, ~120 MiB/s, 300 assets importados e 300 jobs enfileirados.
**Não testado:** arquivos de vários GB, rede real entre o cliente e o servidor, workers executando os jobs de uma remessa, o serviço de visão real, e a escolha de máquina contra a 4090 e a Spark reais (nos testes os dois workers são simulados).
