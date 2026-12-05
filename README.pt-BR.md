# AssetForge

[English](README.md) · **Português**

Uma **fábrica de assets 3D self-hosted e distribuída** para jogos. Entregue imagens de referência (ou um texto) e ela produz modelos 3D
prontos para jogo (GLB, BLEND/FBX opcionais, LODs, miniaturas, manifesto e relatório de validação), cataloga tudo em uma biblioteca e
divide o trabalho entre as suas próprias máquinas. Sem serviço de nuvem pago.

- **Hank Assets** — solte imagens ou zips em massa; uma IA de visão local nomeia e descreve cada assunto (vocabulário aberto: cachorro,
  revólver, moto…); um modelo 3D por asset entra na fila.
- **Reconstrução 3D** — imagem para 3D com TRELLIS.2 e Pixal3D em GPUs NVIDIA; texto para referência com Z-Image-Turbo.
- **Geradores procedurais**, **preparação de assets** (limpeza, LODs, colisões, bake, exportação) e uma **biblioteca** versionada com visualizador 3D.
- **Fila distribuída por pull** com leases, novas tentativas e admissão por telemetria de hardware.

## Documentação

Documentação completa em dois idiomas: **[Português (pt-BR)](docs/pt-BR/README.md)** · **[English](docs/en/README.md)**

Comece pelos [Primeiros passos](docs/pt-BR/03-primeiros-passos.md), depois o [Guia do usuário](docs/pt-BR/04-guia-do-usuario.md) e o
[Hank Assets](docs/pt-BR/05-hank-assets.md). Operadores: [Máquinas e implantação](docs/pt-BR/07-maquinas-e-implantacao.md),
[Operação](docs/pt-BR/08-operacao.md), [Segurança](docs/pt-BR/09-seguranca.md). Integradores: [Referência da API](docs/pt-BR/12-api-reference.md).

## Início rápido (desenvolvimento, sem Docker, sem GPU)

```bash
git clone https://github.com/HowTo-Software/assetforge.git && cd assetforge
python -m venv .venv && .venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip
cd apps/dashboard && npm ci && npm run build && cd ../..
BLENDER_BIN=/caminho/blender python tests/e2e/stack.py --port 8130      # API + painel + worker, banco temporário
# abra http://127.0.0.1:8130 (a senha de admin aparece no console)
```

Testes: `pytest` e `cd apps/dashboard && npm test && npx playwright test`.

## Estrutura do repositório

```
apps/api               API FastAPI + scheduler
apps/dashboard         React + TypeScript + Vite + Three.js
workers/cpu            agente de worker (cpu / intel / hybrid / nvidia)
generators/            procedural, vision (serviço VLM), intel_ai, trellis2, mesh, image, animation
pipeline/              optimization, validation, export
packages/asset-contract  contrato Pydantic compartilhado por API e workers
deployment · scripts · tests · docs
```

## Política de honestidade
Nada é simulado: uma funcionalidade só é descrita como funcional depois de uma execução real, e os limites são documentados como
limites. Os arquivos diretamente em `docs/` são um diário técnico histórico; `docs/pt-BR` e `docs/en` são a documentação vigente.

## Licença e modelos de terceiros
Os modelos usados pelos motores (TRELLIS.2, Pixal3D, Z-Image-Turbo, Qwen2.5-VL, …) têm licenças próprias; veja
[Motores e IA](docs/pt-BR/06-motores-e-ia.md#licenças). O Blender é usado como executável externo.
