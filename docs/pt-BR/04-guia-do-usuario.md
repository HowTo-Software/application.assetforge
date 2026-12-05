# 4. Guia do usuário

O painel tem seis seções no menu lateral. A interface é em português por padrão e tem um modo em inglês.

| Menu | Rota | Finalidade |
|---|---|---|
| Visão geral | `/dashboard` | Saúde do sistema: workers online, fila, jobs e assets recentes. |
| Reconstrução 3D | `/engines` | O Engine Lab: roda uma reconstrução manualmente, com controle total. |
| Hank Assets | `/hank` | Envio em massa e geração 3D automática. Veja [Hank Assets](05-hank-assets.md). |
| Preparação de assets | `/prepare` | Limpeza, LODs, colisões, bake e exportação de um asset existente. |
| Biblioteca | `/library` | Todos os assets produzidos, com visualizador 3D. |
| Infraestrutura | `/infra` | Workers, fila, lotes e configurações de IA (também em `/workers`, `/queue`, `/batch`, `/ai`). |

## Entrar
Use a conta admin definida na instalação. Senhas erradas repetidas do mesmo usuário e endereço são bloqueadas por cinco minutos
(HTTP 429). Os papéis limitam o que cada conta pode fazer (veja [Segurança](09-seguranca.md)).

## Reconstrução 3D (Engine Lab)
1. Escolha um motor (TRELLIS.2 GGUF, Pixal3D single-view, Pixal3D multi-view, Pixal3D Python) e uma resolução que ele suporte.
2. Informe a(s) imagem(ns) de referência: uma vista frontal, ou até quatro (frontal, direita, traseira, três-quartos) nos motores multi-view.
   Ou escreva um texto e deixe a etapa texto→referência criar a imagem antes.
3. Escolha a(s) máquina(s) autorizadas a rodar e envie. A página mostra o progresso etapa por etapa.
4. Deixe a *categoria* em **auto**: ela é inferida do texto ou da leitura da imagem; ninguém precisa escolher "prédio" ou "veículo".

## Preparação de assets
Selecione um asset da Biblioteca e escolha as etapas: limpeza, LODs (pelo tamanho na tela), colisões, bake de texturas e os formatos
de exportação (GLB sempre; BLEND/FBX exigem Blender). O resultado é uma nova versão do mesmo asset, nunca uma sobrescrita.

## Biblioteca
Cada asset mostra miniatura colorida, visualizador Three.js, versões, manifesto, relatório de validação e downloads. Você pode editar
o assunto e a descrição e apagar um asset de que não precisa mais.

## Infraestrutura
* **Workers**: estado online/offline, tipo (`cpu`, `intel`, `hybrid`, `nvidia`), núcleos/RAM/VRAM reservados (editáveis), última
  telemetria, pausar/drenar e cadastro de token.
* **Fila**: todos os jobs com status, tentativas, máquina e cancelar/repetir.
* **Lote**: grupos de jobs gerados juntos.
* **IA**: configurações dos serviços locais de visão e linguagem.

## Dicas
* Um job *falho* guarda a mensagem de erro e o log; leia antes de repetir.
* Motores pesados rodam em série por máquina: vários jobs na mesma GPU apenas esperam a vez.
* A miniatura é uma prévia. O GLB para download é a entrega real.
