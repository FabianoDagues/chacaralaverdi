# Horta Pedidos v4.11 — matrizes, filiais e backup

Base utilizada: v4.10 desta conversa. Não foi consultado o repositório atual nem o banco de produção.
Se houve alterações fora desta conversa, conciliar o código antes da publicação.

## O que foi acrescentado

- Menu Matrizes e filiais: razão social/nome, documento, contato, ativação e edição da matriz.
- A matriz é uma entidade interna de agrupamento. Não é outra empresa fornecedora da horta e não cria um login de cliente.
- Clientes → Novo/Editar: campo opcional Matriz/rede. Clientes antigos continuam independentes até o operador vinculá-los.
- O cadastro público e o formulário de pedidos do cliente permanecem como estavam.
- Menu Pedido por rede: selecionar matriz e entrega, carregar filiais, marcar as filiais participantes e preencher as quantidades por produto.
- O operador pode lançar para hoje ou data futura, sem depender do corte do portal.
- Salva todos os pedidos do envio em uma transação: ou todos são gravados ou nenhum. Confere estoque somado das filiais, situação de cada cliente e limite de crédito.
- Uma filial que já tenha pedido para aquela data deve ser desmarcada. O envio não substitui, soma ou apaga o pedido existente.
- Repetir o envio do mesmo formulário não duplica pedidos.
- Cada filial recebe pedido, romaneio, contas a receber e prazo próprios. Os pedidos entram naturalmente nos totais de colheita, dashboard, relatórios e pendências de impressão existentes.
- Relatórios → Totais por matriz e filial: período por data de entrega, pedidos, valores e quantidades por produto/unidade, sem somar unidades incompatíveis.
- O relatório considera o vínculo ATUAL da filial e inclui pedidos do portal e do operador. Se transferir uma filial para outra matriz, o histórico será agrupado pela nova associação. O lote original do operador preserva sua matriz de lançamento.
- A geração de pedidos fica registrada por lote e operador.

## Preservação dos dados

Esta atualização acrescenta quatro tabelas: retail_networks, client_networks, network_batches e network_batch_orders.
Não adiciona colunas nem reescreve registros nas tabelas antigas por causa das redes.
As migrações e o mecanismo de startup anteriores permanecem na base.
Não executar comandos de limpeza, manutenção destrutiva, drop, reset ou restauração na produção.

Antes de publicar:
1. Identificar o serviço e o banco da HORTA (não o banco da cotação).
2. Fazer um backup atual do banco e guardar em armazenamento externo.
3. Registrar data/hora do backup, local da cópia e código do commit atual.
4. Testar a restauração da cópia em OUTRO PostgreSQL vazio e isolado; conferir clientes, pedidos, recebíveis e acesso.
5. Só depois enviar a versão ao GitHub e publicar na Railway.
6. Manter DATABASE_URL, SECRET_KEY e demais variáveis do aplicativo. Não apontar para outro banco.
7. Preservar a raiz do projeto: o ZIP contém horta_pedidos_v3, como nas entregas anteriores.
   Atualize o conteúdo dessa pasta, sem criar outra horta_pedidos_v3 dentro dela.
8. Depois da publicação: conferir clientes antigos, pedido do portal, novo lote de duas filiais, total de colheita e romaneios separados.

Se for preciso voltar o código, manter o banco atual. As quatro tabelas novas podem permanecer; não é preciso apagá-las.
Não restaurar um backup antigo por cima do banco ativo apenas para voltar a versão do aplicativo: isso descartaria operações posteriores ao backup.

## Backup automático — serviço separado

O diretório backup/ contém Dockerfile, railway.toml e run_backup.py.
O serviço de backup NÃO está ativo até ser configurado e implantado na sua Railway.
Nenhum backup de produção foi feito pelo assistente nesta conversa.

Criar um NOVO serviço de backup no mesmo projeto do PostgreSQL:
- Repositório: o mesmo do app.
- Root Directory: /horta_pedidos_v3/backup (ou o caminho real de backup/ no repositório).
- Arquivo de configuração: /horta_pedidos_v3/backup/railway.toml, ajustando se a pasta do repositório for diferente. Conferir no painel que o cron está carregado.
- Dockerfile: o que está dentro de backup/.
- Cron: 0 3 * * * — 03h UTC = 00h em São Paulo (UTC−3).
- Comando: python3 /backup/run_backup.py.
- Restart policy: Never. O processo faz uma cópia e termina.
- Não aplicar esse cron nem esse Dockerfile ao serviço WEB.
- Não montar nem reutilizar o volume de dados ativo do PostgreSQL.

A imagem usa cliente PostgreSQL 18 por padrão. Conferir a versão do servidor.
Se o servidor for mais recente, ajustar POSTGRES_MAJOR no Dockerfile para uma versão compatível antes do build.
pg_dump mais antigo que o servidor não é aceito.

Variáveis exclusivas do serviço de backup:
- DATABASE_URL: referência ao PostgreSQL da horta. Usar conexão privada quando estiver no mesmo projeto.
- BACKUP_BUCKET: nome de bucket PRIVADO externo compatível com S3.
- BACKUP_ENDPOINT_URL: URL HTTPS do serviço S3, se não for AWS S3 padrão.
- AWS_ACCESS_KEY_ID e AWS_SECRET_ACCESS_KEY: credenciais restritas ao destino.
- AWS_DEFAULT_REGION: região exigida pelo provedor.
- BACKUP_PREFIX: horta (padrão); use prefixo exclusivo para esta base.
- BACKUP_SSE: opcional, AES256 no AWS S3 quando adequado ao provedor.

Permissões do bucket precisam permitir enviar e ler os backups, incluindo multipart quando necessário.
O backup contém dados pessoais e financeiros: não publicar o bucket nem colocar credenciais no GitHub.
Os dados temporários são apagados ao terminar; a cópia durável fica no bucket.
A rotina faz pg_dump em formato custom, verifica o índice com pg_restore e compara SHA-256 com a cópia baixada após upload.
A verificação do índice/hash não substitui teste de restauração.
Não exclui backups automaticamente. Configurar retenção no bucket, por exemplo 30 cópias diárias, considerando política da empresa.
Configure alertas de falha do serviço na Railway. Falha de conexão, dump, upload ou verificação termina com erro.
Execute uma vez manualmente, confira BACKUP_OK no log e o arquivo no bucket, e faça uma restauração de teste antes de considerar o serviço validado.

Se o serviço estiver parado ou faltar credencial, não haverá backup. O ZIP sozinho não habilita a agenda.

Referências oficiais consultadas:
https://docs.railway.com/cron-jobs
https://railway.com/guides/postgres-backups-restores
https://www.postgresql.org/docs/current/app-pgdump.html

## Validação desta entrega

- Testes HTTP locais em SQLite temporário: pedidos por filial, idempotência, soma na colheita, bloqueios de estoque/crédito, autorização entre empresas, cadastro interno e portal do cliente.
- Atualização v4.10 → v4.11 executada duas vezes em base de teste com dados antigos: todos os registros das tabelas anteriores preservados.
- Fluxo de backup testado com pg_dump/S3 simulados: cópia válida, cópia remota corrompida e falha de exportação.
- Não foram executados testes de concorrência em PostgreSQL real nem backup/upload reais de produção.
- Não houve alteração no serviço online ou publicação na Railway.
