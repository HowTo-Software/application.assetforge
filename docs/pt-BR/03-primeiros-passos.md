# 3. Primeiros passos

## Opção A — testar localmente (sem Docker, sem GPU)

Requisitos: Python 3.11+, Node.js 20+ e, opcionalmente, Blender 4.5 LTS (necessário para BLEND/FBX e miniaturas Cycles).

```bash
git clone https://github.com/HowTo-Software/assetforge.git
cd assetforge
python -m venv .venv
.venv/bin/pip install -r requirements.txt          # Windows: .venv\Scripts\pip
cd apps/dashboard && npm ci && npm run build && cd ../..
BLENDER_BIN=/caminho/blender python tests/e2e/stack.py --port 8130   # API + painel + um worker, banco temporário
```

Abra `http://127.0.0.1:8130`. A senha de admin gerada aparece no console. Sem o Blender, o motor próprio ainda exporta GLB e uma
miniatura por software; `.blend` e `.fbx` são **recusados** (nunca simulados) quando o Blender não existe.

Esse modo cobre os geradores procedurais, a fila, a biblioteca e o painel. Ele **não** roda os motores de IA: esses exigem GPUs NVIDIA
(veja [Máquinas e implantação](07-maquinas-e-implantacao.md)).

## Opção B — instalação real

1. **Nó central** (API, painel, scheduler, banco, serviço de visão). Os arquivos Docker Compose ficam em `deployment/`;
   `scripts/install_single_node.sh standalone` (PostgreSQL local) ou `external-db` sobe tudo. Defina ao menos `ENV=production`,
   `SECRET_KEY` e `ADMIN_PASSWORD` (veja [Configuração](13-configuration.md)); em produção a API se recusa a iniciar sem eles.
2. **Máquinas de worker.** Cadastre um worker no painel (Infraestrutura → Workers) para receber o token e inicie o contêiner do
   worker na máquina com esse token. Os workers de motor NVIDIA usam `deployment/docker-compose.engines.yml`.
3. **Pesos dos modelos.** Os motores precisam dos pesos na máquina com GPU (montados somente leitura no worker). Os checksums são
   verificados na instalação. Veja [Motores e IA](06-motores-e-ia.md).
4. **Primeiro job.** Abra **Hank Assets**, solte uma imagem, espere a leitura e envie para a fila. Uma miniatura colorida e um GLB na
   Biblioteca significam que a cadeia funciona de ponta a ponta.

## Onde encontrar cada coisa

| Você quer… | Vá para |
|---|---|
| Usar o painel | [Guia do usuário](04-guia-do-usuario.md) |
| Enviar muitas imagens | [Hank Assets](05-hank-assets.md) |
| Adicionar uma máquina | [Máquinas e implantação](07-maquinas-e-implantacao.md) |
| Chamar a API por script | [Referência da API](12-api-reference.md), `scripts/upload_archive.py` |
| Mexer no código | [Desenvolvimento](10-desenvolvimento.md) |
