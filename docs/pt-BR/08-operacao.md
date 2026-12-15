# 8. Operação

## Verificações diárias
* Página **Visão geral**: workers online, tamanho da fila, falhas recentes.
* **Infraestrutura → Workers**: último heartbeat e telemetria (RAM/VRAM livres, temperatura). Um worker mudo por mais tempo que o lease é
  tratado como ausente; o job dele volta à fila.
* `GET /health` (veja a [Referência da API](12-api-reference.md)) para checar se a API está viva.

## Backup e restauração
```bash
./scripts/backup.sh [--with-models]      # banco, assets, estado dos workers, cópia do .env  → backups/<data-hora>/ (modo 700)
./scripts/restore.sh backups/<data-hora> # DESTRUTIVO: substitui o banco e os assets (pede confirmação)
```
Os pesos dos modelos ficam de fora por padrão (dezenas de GB, baixáveis de novo com SHA-256). O backup contém segredos: proteja-o.
O `restore.sh` confere o `SHA256SUMS` primeiro e, com banco externo, restaura somente no banco dedicado do AssetForge.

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
volume local, que não é alterado. Também agenda `scripts/backup_db_to_volume.sh` todas as noites (03:15, 30 dumps em
`<pasta>/backups/db`, só guardado se o `pg_dump` terminou e o `pg_restore` o lê por inteiro). `backup.sh` e `restore.sh` usam o volume que a API realmente monta.
Para restaurar um desses dumps:
`docker run --rm -v assetforge-nas-backups:/b:ro alpine cat /b/db/<arquivo>.dump | docker exec -i assetforge-postgres-1 pg_restore -U assetforge -d assetforge --clean --if-exists --no-owner`.

## Logs e diagnóstico
`docker logs <contêiner>` para cada serviço. Os logs dos jobs e os eventos de etapa estão no painel. O log de auditoria registra logins e
ações administrativas. Para questões de hardware, `scripts/diagnose_hardware.py` gera um relatório.

## Janelas de manutenção
Os workers respeitam janelas de horário e limites de CPU apenas ao *iniciar* trabalho. Para tirar uma máquina do ar, drene-a, espere o
job em andamento e então pare o contêiner. Nunca rode `docker compose down` em um projeto que você não criou em um host compartilhado.
