# 10. Desenvolvimento

## Preparação
```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt     # Windows: .venv\Scripts\pip
cd apps/dashboard && npm ci && cd ../..
```
Os pacotes Python são diretórios simples adicionados ao `PYTHONPATH` pelo `pyproject.toml` (`tool.pytest.ini_options.pythonpath`):
`apps/api`, `workers/cpu`, `generators/*`, `pipeline/*`, `packages/asset-contract` e `tests`. Fora do pytest (scripts, gerador de
documentação) exporte a mesma lista você mesmo.

## Testes
```bash
pytest                                   # backend: unitários + integração (SQLite)
cd apps/dashboard && npm test            # Vitest
cd apps/dashboard && npx playwright test # ponta a ponta no navegador (sobe tests/e2e/stack.py)
```
Defina `ASSETFORGE_TEST_MSSQL_URL` (um SQL Server descartável e um login que possa criar bancos) para rodar a suíte contra SQL Server; a CI faz isso. Testes que precisam de Blender ou GPUs reais são pulados ou usam
servidores simulados claramente marcados; uma funcionalidade não deve ser descrita como validada com base em simulação.

## Convenções
* **O contrato é a fonte única da verdade** (`packages/asset-contract`). Mude parâmetros de job e campos do manifesto lá primeiro.
* Mantenha as strings visíveis do painel em português e adicione o texto em inglês em `apps/dashboard/src/english.ts`.
* Todo comportamento novo vem com teste; uma regressão ganha um teste que falha sem a correção.
* Sem fallbacks silenciosos que fingem sucesso: recuse e explique por quê (por exemplo BLEND/FBX sem Blender).
* Commits: `tipo(escopo): resumo` (por exemplo `fix(engines): …`), com o *porquê* no corpo.

## Documentação gerada
`docs/*/12-api-reference.md` e `13-configuration.md` são **gerados**; não edite à mão.
```bash
PYTHONPATH="<caminhos do pyproject>" python scripts/docs/generate_reference.py          # reescreve
PYTHONPATH="<caminhos do pyproject>" python scripts/docs/generate_reference.py --check  # falha se estiver desatualizado (usado por um teste)
```
O gerador percorre os routers FastAPI (método, caminho, nível de acesso, resumo) e a classe de configurações. Para descrever uma nova
variável de ambiente, acrescente o texto (EN e PT-BR) em `DESCRIPTIONS` no gerador.

## Acrescentar coisas
* **Um novo motor:** inclua em `ENGINES` no contrato, implemente a execução em `workers/cpu/assetforge_worker/engine_job.py`, adicione um
  teste e uma entrada de Dockerfile/compose.
* **Um novo endpoint:** coloque em um router com a dependência `require_*` correta, uma linha de resumo e um teste; depois regenere a referência.
* **Uma nova página do painel:** crie em `apps/dashboard/src/pages`, registre em `App.tsx`, traduza as strings e adicione um teste e2e.

## Estrutura do repositório
Veja [Arquitetura](02-arquitetura.md#componentes). As notas técnicas históricas continuam em `docs/*.md` (sem tradução).
