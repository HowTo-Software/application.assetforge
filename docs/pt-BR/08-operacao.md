# 8. Operação

## Verificações diárias
* Página **Visão geral**: workers online, tamanho da fila, falhas recentes.
* Página **Workers**: último heartbeat e telemetria (RAM/VRAM livres, temperatura). Um worker mudo por mais tempo que o lease é
  tratado como ausente; o job dele volta à fila.
* `GET /health` (veja a [Referência da API](12-api-reference.md)) para checar se a API está viva.

## Backup e restauração
```bash
./scripts/backup.sh [--with-models]      # assets, estado dos workers, cópia do .env; o banco no servidor dele  → backups/<data-hora>/ (modo 700)
./scripts/restore.sh backups/<data-hora> # DESTRUTIVO: substitui os assets (pede confirmação)
```
Os pesos dos modelos ficam de fora por padrão (dezenas de GB, baixáveis de novo com SHA-256). O backup contém segredos: proteja-o.
O `restore.sh` confere o `SHA256SUMS` primeiro. O banco não fica nessa pasta: o `backup.sh` grava `AssetForge_predeploy.bak` na pasta de backup
do próprio SQL Server, e quem administra o banco o restaura (ou um dos backups regulares do servidor) antes de rodar o `restore.sh`.

## Ciclo de vida do worker
* Cadastre, gire e revogue tokens no painel. Só um hash fica no servidor; um token perdido precisa ser substituído.
* **Pausar/drenar** um worker impede novos leases enquanto o job em andamento termina.
* Depois de reinstalar uma máquina, reimplante o contêiner do worker e os pesos e cadastre-o de novo; os jobs antigos dele expiram e são repetidos.

## Manejo da fila
* Um job falho guarda erro e log. Repita pela página da fila, ou corrija a causa antes (veja [Solução de problemas](11-solucao-de-problemas.md)).
* `max_attempts` e o backoff limitam as repetições automáticas; um job cancelado para na próxima fronteira de etapa.
* **Apague** pedidos terminados do histórico (ícone de lixeira, ou *Limpar falhas e cancelados* / o filtro de status atual); pedidos
  ativos precisam ser cancelados antes, e os modelos da Biblioteca que produziram ficam. Um pedido em execução cujo worker não para em
  `ASSETFORGE_CANCEL_GRACE_SECONDS` (300) depois de *Cancelar* é fechado pelo servidor; o resultado atrasado do worker é recusado.
* Remessas do Hank Assets podem ser apagadas (depois de cancelar seus jobs 3D): os itens e as imagens sem uso saem, os modelos da Biblioteca ficam.
* Jobs de reconstrução rodam em série por GPU. Não aumente a concorrência além da VRAM que a reserva permite.

## Armazenamento
Os assets ficam em `assets/<id>/v<n>/`. Sessões de envio que nunca terminam são removidas após 72 h. Monitore o disco livre: a importação
confere `ASSETFORGE_IMPORT_MIN_FREE_GB` (padrão 10) e as saídas dos motores podem ter centenas de MB cada quando a decimação está desligada.

### Assets no NAS
A API pode guardar os assets num compartilhamento SMB/CIFS (`deployment/docker-compose.nas.yml`). Só a API o monta: se o NAS cair,
só a API para. `scripts/ops/nas_storage.sh plan|apply //<nas>/<compartilhamento>/<pasta>` faz a mudança num nó em produção: cria
`<pasta>/assets` e `<pasta>/backups` e os volumes `assetforge-nas-assets` / `assetforge-nas-backups` (a senha SMB fica só nas
opções do volume, nunca no `.env`). Para só a API, copia e compara os assets e sobe a API no NAS; em qualquer falha volta para o
volume local, que não é alterado. `backup.sh` e `restore.sh` usam o volume que a API realmente monta.

## Logs e diagnóstico
**Diagnóstico** (só administradores) é o primeiro lugar a olhar:

* **Funções** usa cada parte do servidor uma vez e dá a cada uma um resultado com nome, tempo e, na falha, o motivo: login, arquivos do
  painel, banco (leitura, gravação, esquema), armazenamento, fila (recuperação, despacho, leases, jobs que nenhum worker pode pegar), workers,
  gateway, Memória IA, gerador e importações. *Incluir respostas da IA* também pede ao gateway uma resposta de texto e uma de imagem, o que gasta alguns tokens.
  O mesmo teste é `POST /diagnostics/checks`, e o resultado pode ser baixado como relatório.
* **Registros do servidor** mostra as últimas 2.000 linhas do processo da API, com filtro por nível e texto.
* **Este navegador** lista os últimos 300 pedidos da aba aberta, com status, tempo e ID da requisição.

Toda resposta leva um `X-Request-ID`, as mensagens de erro do painel o mostram, e toda linha de log causada por aquela requisição o tem: procure o ID nos
registros do servidor para achar a causa. Quem chama pode mandar o próprio `X-Request-ID`.

`ASSETFORGE_LOG_LEVEL` define o nível normal da API e dos workers, e `ASSETFORGE_LOG_JSON=true` imprime um objeto JSON por linha. **Registro detalhado
por 30 min**, na página Diagnóstico, põe a API em `DEBUG` sem reiniciar e volta sozinho (`PUT /diagnostics/logs/verbose` aceita até 240 minutos). Chaves, senhas e tokens são removidos de toda
linha, e a query string nunca é registrada.

`docker logs <contêiner>` tem as mesmas linhas de cada serviço. Os logs dos jobs e os eventos de etapa estão no painel. O log de auditoria registra
logins e ações administrativas. Para questões de hardware, `scripts/diagnose_hardware.py` gera um relatório.

## Janelas de manutenção
Os workers respeitam janelas de horário e limites de CPU apenas ao *iniciar* trabalho. Para tirar uma máquina do ar, drene-a, espere o
job em andamento e então pare o contêiner. Nunca rode `docker compose down` em um projeto que você não criou em um host compartilhado.
