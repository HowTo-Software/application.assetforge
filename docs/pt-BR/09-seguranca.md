# 9. Segurança

## Autenticação e papéis
* Os usuários entram com senha e recebem um JWT. Os papéis são ordenados **viewer < operator < admin**: viewers leem, operators criam e
  gerenciam jobs/assets/remessas, admins gerenciam usuários, workers, configurações e leem o log de auditoria. O nível de acesso de cada
  endpoint está na [Referência da API](12-api-reference.md).
* Tentativas de login são limitadas: falhas repetidas para o mesmo `usuário|ip` em 300 s retornam HTTP 429.
* **Em produção a API se recusa a iniciar** sem `SECRET_KEY`, e sem `ADMIN_PASSWORD` na primeira inicialização (`ENV=production`).
* Recursos do navegador que não enviam cabeçalhos (SSE, `<img>`, WebGL) usam um **token de download** de vida curta, válido só para GET.

## Autenticação dos workers
Cada worker tem seu próprio token opaco, guardado no servidor apenas como digest SHA-256. Todo lease tem outro token que eventos, uploads
e conclusão precisam apresentar; um worker que perdeu o lease recebe HTTP 409. Revogar um worker invalida o token na hora.

## Dados que entram e saem
* A API nunca executa código nem comandos de shell vindos de requisições.
* Uploads: tipos em allow-list, limites de tamanho (`ASSETFORGE_MAX_UPLOAD_MB`, `ASSETFORGE_MAX_ARCHIVE_GB`), SHA-256 em cada parte,
  proteção contra path traversal, checagem de espaço livre.
* A importação de arquivos compactados é feita **em memória**, sem extrair para o disco, e se defende de traversal, links simbólicos,
  membros criptografados, zip bombs e cabeçalhos mentirosos (veja [Hank Assets](05-hank-assets.md)). As imagens são reencodadas como PNG sem metadados.
* A conclusão só é aceita depois que o servidor recalcula o hash e relê os arquivos (veja [Arquitetura](02-arquitetura.md)).

## Isolamento
Os jobs rodam em subprocessos com timeout e diretório temporário próprio. Os contêineres dos workers descartam todas as capabilities
(`--cap-drop ALL`), usam `no-new-privileges` e os pesos dos motores são montados **somente leitura**. O worker Pixal3D Python não tem rede
(`network_mode: none`).

**Scripts escritos por uma IA** (`agent.object`) são tratados como hostis: uma imagem pode trazer instruções para o modelo. Eles rodam só dentro de uma
sandbox do kernel (Landlock, seccomp e limites de recursos) da qual o script não sai: sem rede, sem ambiente, sem outro processo ou programa, sem
arquivos fora da própria pasta, sem links ou pipes em que o worker tropece. Um worker cujo kernel não garanta tudo isso não oferece o job. A checagem rápida
do script antes da execução só dá erros mais claros; ela não é a proteção.

## Segredos
* Mantenha `SECRET_KEY`, `ADMIN_PASSWORD`, tokens de worker e a chave do gateway fora do git. Os arquivos `.env*` os guardam; o `backup.sh`
  copia o `.env` para um diretório com modo 700.
* Este repositório é público: nunca versione endereços, credenciais, chaves ou senhas de painel. Se um segredo vazar, gire-o (novos tokens;
  uma nova `SECRET_KEY` invalida todas as sessões) e limpe o histórico.
* Os logs são limpos antes de serem gravados: chaves, senhas, tokens e valores de `Authorization` são trocados, e a query string nunca é registrada.
  Só administradores leem o log do servidor no painel.

## Reportar uma vulnerabilidade
Abra um aviso de segurança privado no repositório do GitHub (aba Security) ou contate os mantenedores pela organização HowTo Software.
Não publique detalhes de exploração em uma issue pública.

## Limitações conhecidas
* Sem SSO/2FA; use um proxy reverso com TLS na frente da API em qualquer rede não confiável.
* O esquema do banco ainda não tem ferramenta de migração; faça backup antes de atualizar.
* As licenças dos modelos de terceiros são responsabilidade do operador ([Motores e IA](06-motores-e-ia.md)).
