# 2. Arquitetura

```
 Navegador ──HTTP/SSE──▶  API (FastAPI) ──SQL──▶ SQL Server (SQLite em dev/testes)
 Agente IA ─HTTP────▶      │  scheduler + reaper (dentro do processo da API)
                           │  cliente do HTS AI Gateway: lê imagens, planeja, revisa
                           │  storage: assets/<id>/v<n>/…  (disco local ou volume)
        ▲ lease / heartbeat / eventos / upload (HTTP, um token por worker)
        │
 Workers (cpu · intel · hybrid · nvidia) — cada job roda em um subprocesso isolado
        │
        └── contêineres de motor (TRELLIS.2 / Pixal3D, CUDA) — imagem → 3D
```

## Componentes

| Caminho | Função |
|---|---|
| `apps/api` | App FastAPI, scheduler, reaper, storage, autenticação, SSE. Routers: `assets`, `jobs`, `workers`, `uploads`, `shipments`, `references`, `vision`, `ai`, `diagnostics`, `auth`, `system`. `ai/` é a única conexão com o HTS AI Gateway. |
| `apps/dashboard` | React + TypeScript + Vite + Three.js. As páginas estão em `src/nav.ts`; as cores HTS AI, em `src/styles/tokens.css`. |
| `workers/cpu` | O agente de worker (`assetforge_worker`): portão de política, reserva de recursos, executor de jobs, job de motor NVIDIA (`engine_job.py`), renderizador de miniaturas. |
| `generators/*` | `procedural` (edifícios, texturas, planner), `vision` (esquemas de resposta; VLM local para benchmarks), `intel_ai` (provider ComfyUI, desabilitado por padrão), `trellis2`, `mesh`, `image`, `animation`. |
| `pipeline/*` | `optimization`, `validation`, `export` (motor GLB, scripts Blender). |
| `packages/asset-contract` | Contrato Pydantic compartilhado por API e workers: parâmetros de job, manifesto, orçamentos, catálogo de motores. |
| `deployment`, `scripts`, `tests` | Dockerfiles e composes, scripts operacionais, suíte de testes. |

## Tipos de job

| `job_type` | Finalidade |
|---|---|
| `experimental.reconstruct` | Imagem → 3D com um motor de reconstrução (a fila do Hank Assets gera estes). |
| `reference.generate` | Texto → imagem de referência (Z-Image-Turbo). |
| `asset.prepare` | Limpeza, LODs, colisões, bake e exportação de um asset existente. |
| `ai.text_to_3d`, `ai.image_to_3d` | Provider Intel/ComfyUI (desabilitado por padrão). |
| procedural | Geração determinística de edifícios. |

## Decisões principais

**Fila puxada em banco de dados (sem Celery/Redis).** Os workers *puxam* jobs por lease. Rotear por capacidade e recursos é uma
consulta SQL, todo o estado é durável e há um serviço a menos para operar. O claim é atômico (`UPDATE … WHERE status='queued'`, um
vencedor). Cada lease tem um token opaco; eventos, uploads e conclusão exigem o token (workers zumbis recebem HTTP 409). Um lease
sem heartbeat vira tentativa `abandoned` e o job volta à fila com backoff até `max_attempts`.

**Progresso real.** O worker envia um plano de etapas com pesos; o servidor só avança o progresso quando uma etapa termina de fato.
O ETA só aparece depois de pelo menos três execuções reais do mesmo tipo.

**"Concluído" significa arquivos.** `POST /worker/jobs/{id}/complete` recalcula SHA-256 e tamanho de cada arquivo enviado, exige
`model.glb`, `thumbnail.png`, `manifest.json`, `validation.json`, relê o GLB e confere o manifesto com o lease. Só então a versão do
asset é registrada. A operação é idempotente.

**Tempo real por SSE** lendo a tabela `events`, o que funciona com várias réplicas da API. O navegador recebe um token de download de
vida curta (EventSource, `<img>` e WebGL não enviam cabeçalhos) válido só para GET.

**Coexistência.** O worker só *inicia* um job dentro da janela de horário, com a CPU do host abaixo do limite e sem nenhum processo da
lista "ceder" em execução; roda com prioridade reduzida; o Docker aplica limites rígidos. Jobs em andamento nunca são mortos pelo portão.

**Escolha de máquina.** Cada job de reconstrução pode listar `machines` (por exemplo a máquina RTX 4090 e/ou a DGX Spark). O scheduler
casa com a máquina que o worker informa pela telemetria `engine_gpu` ou pelo nome.

**Identificação de vocabulário aberto.** O modelo de visão no gateway responde `task=identify` com um nome livre do assunto (inglês e português).
A faixa grosseira (`tier_of` / `infer_tier`) é derivada internamente; o campo do contrato `category: "auto"` significa "ninguém precisa escolher".

**Renderização da miniatura.** O worker renderiza a miniatura a partir do GLB: *splat* de vértices para malhas muito densas; nas
demais, amostragem aleatória de pontos na superfície com leitura da textura UV, z-buffer por ordenação de profundidade e preenchimento
de buracos — por isso a miniatura é colorida, não cinza.

O histórico de projeto (ADRs, medições) está no `docs/ARCHITECTURE.md` histórico.
