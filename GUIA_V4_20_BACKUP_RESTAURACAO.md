# v4.20 — Backup e recuperação segura

## Antes de publicar
A base é a v4.19. Não há alteração no esquema de dados nem nas regras de pedidos, contas a receber ou consignação. Faça uma cópia independente antes do deploy. Não exclua os pedidos de teste até verificar e testar uma restauração. O volume existente `chacaralaverdi-volume` permanece montado em `/backups`; não crie outro nem altere o volume do PostgreSQL.

A v4.20 usa `BACKUP_VOLUME_PATH` quando presente e `RAILWAY_VOLUME_MOUNT_PATH` como alternativa. Se ambos estiverem presentes, os caminhos devem coincidir. A montagem é verificada pelo sistema operacional e a gravação é testada pelo processo Python. Não salva backups no armazenamento temporário do aplicativo.

## Backup
1. Atualize o conteúdo da pasta `horta_pedidos_v3` no mesmo repositório e confira o deploy da v4.20.
2. Entre com o administrador principal (ADMIN_EMAIL) e abra Administração → Backup do banco.
3. Confira o diagnóstico: volume /backups, montado sim, gravação sim, pg_dump e pg_restore disponíveis.
4. Clique em Realizar backup agora. Atualize a situação e confirme o sucesso. Baixe o .dump e guarde em armazenamento externo protegido. O arquivo inclui dados pessoais e financeiros; restrinja o acesso.
5. Configure o backup automático às 00:00, horário de São Paulo. Retenção de 30 dias. O aplicativo precisa estar em execução. O backup automático não é uma cópia externa; o volume pode ser perdido com o projeto.

## Restauração pelo painel (não destrutiva)
A recuperação é deliberadamente feita em PostgreSQL separado e vazio, nunca por cima da produção. Essa opção exige um destino novo somente quando precisar testar ou recuperar. Um serviço novo pode gerar custos Railway. Não use o PostgreSQL da cotação.
1. Crie um PostgreSQL novo e vazio, de versão compatível, no ambiente Railway (por exemplo `Postgres-Recovery`). Não conecte o aplicativo de produção a ele.
2. No serviço `chacaralaverdi`, configure `RESTORE_TARGET_DATABASE_URL` como referência à DATABASE_URL desse novo banco: `${{Postgres-Recovery.DATABASE_URL}}` (ajuste o nome ao serviço real). Mantenha `DATABASE_URL` inalterada. Aplique as mudanças e confira o deploy.
3. Abra Administração → Backup do banco → Restaurar backup em banco separado. Escolha uma cópia do histórico, digite `RESTAURAR EM BANCO SEPARADO`, confirme. O procedimento verifica nome, tamanho, SHA-256, identidade e ausência de objetos no destino. Não aceita arquivo arbitrário nem usa --clean. A restauração utiliza pg_restore em transação única, sem restaurar donos/privilégios. Não permita outros acessos de escrita no destino durante a recuperação.
4. Atualize a situação até aparecer sucesso ou erro. O resultado e o operador são registrados no volume. O banco de produção não é substituído.
5. Confira tabelas, quantidades, pedidos, cobranças, clientes, produtos, vínculos e fechamentos no banco recuperado. Teste uma aplicação isolada, sem envio de mensagens ou cobranças externas. Uma restauração de versão antiga também pode exigir migrações do aplicativo. O sucesso do pg_restore não equivale à validação funcional.
6. Somente se precisar ativar a recuperação: interrompa as operações de escrita em produção, faça e valide um backup final do banco atual (se acessível), avalie os dados posteriores à data da cópia, e faça a troca manual da DATABASE_URL para o banco recuperado. Preserve o banco original e suas credenciais para eventual retorno. Não faça essa troca apenas para testar. A troca deve ser supervisionada, não é automática. Retire RESTORE_TARGET_DATABASE_URL após concluir.

## Se o volume ou o aplicativo estiver indisponível
Use o .dump baixado para restaurar em outro PostgreSQL novo e vazio, com pg_restore compatível. O painel exige que o banco atual esteja acessível para comparar sua identidade com a do destino; em desastre total use ferramentas externas (pgAdmin ou pg_restore) em ambiente separado. Nunca use o banco atual como destino. Se tiver o SHA-256 anotado, compare antes. Com pg_restore configure as variáveis PGHOST, PGPORT, PGDATABASE, PGUSER e PGPASSWORD do destino isolado (não exponha senhas), confirme o destino e execute `pg_restore --single-transaction --exit-on-error --no-owner --no-privileges --no-password --dbname="$PGDATABASE" arquivo.dump`. Não use --clean. Valide o conteúdo antes de qualquer mudança da conexão de produção.

## Validação desta entrega
Testes locais: 9 de consignação, 3 do backup externo, 5 do gerenciador e 8 novos de montagem/restauração. Os testes da restauração simulam pg_restore e o PostgreSQL; não foi executada restauração real neste ambiente. O Docker e a Railway precisam ser validados. Não houve intervenção no banco de produção.
