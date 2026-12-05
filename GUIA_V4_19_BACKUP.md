# Horta Pedidos 4.19 — backup administrativo

Base: ZIP 4.18, sem alteração nas regras de pedidos, consignação, colheita ou contas a receber. Não há nova migração específica para backup; reaproveita a tabela backup_runs. O backup é um dump lógico integral do banco PostgreSQL conectado por DATABASE_URL, incluindo dados e esquema; não inclui outros bancos, configurações Railway ou senhas/roles globais do servidor. Não há restauração pelo painel, para evitar sobrescrever a produção.

## Antes de atualizar

Faça uma cópia independente e valide a restauração em outro PostgreSQL. A tela nova só estará disponível depois do deploy, portanto não substitui o backup anterior à atualização. Use pgAdmin/pg_dump ou o serviço separado já incluído em backup/ (requer bucket S3 compatível e configuração conforme GUIA_ATUALIZACAO_V4_11.md). Não execute a limpeza de testes antes de conferir a cópia. Nunca use o banco da cotação.

## Instalação na Railway

1. Atualize o repositório mantendo a pasta /horta_pedidos_v3 e todos os arquivos, especialmente Dockerfile e app. Não suba .env real.
2. Adicione um volume persistente ao serviço **chacaralaverdi**, não ao Postgres-4uGz. Configure o caminho de montagem `/backups`. Não remova nem modifique o volume do PostgreSQL. O volume pode gerar cobrança de armazenamento e deve ter espaço para 30 cópias mais uma em execução. Volumes podem exigir um breve período de indisponibilidade no deploy.
3. Em Variables do aplicativo, adicione `BACKUP_VOLUME_PATH=/backups`. Preserve DATABASE_URL apontando ao Postgres-4uGz e todas as variáveis existentes. Não exponha credenciais. O Dockerfile instala pg_dump/pg_restore PostgreSQL 18; confira se a versão do servidor é 18 ou inferior. O build precisa acessar o repositório oficial PGDG.
4. Aplique o deploy. Use uma réplica do aplicativo, sem suspensão automática, para a rotina diária funcionar. Acesse com o usuário ADMIN cujo e-mail é ADMIN_EMAIL. Outros administradores não podem baixar o banco completo, pois ele pode conter dados de várias empresas.
5. Abra Administração > Backup do banco. Ative e salve o horário 00:00 (America/Sao_Paulo). Por padrão, o agendamento está ativo assim que o volume estiver configurado; verifica a cada minuto e tenta após voltar ao ar se perdeu o horário no mesmo dia. Em caso de falha automática tenta de novo após uma hora. Não há garantia de execução se o aplicativo permanecer desligado.
6. Clique em Realizar backup agora. Atualize a página para ver o resultado. Baixe o .dump e guarde em local protegido, fora da Railway. O histórico mostra responsável, data, tamanho e hash SHA-256; o Dashboard avisa falhas recentes ou backup desatualizado. O backup local é confirmado após pg_dump, leitura do catálogo e decodificação do arquivo por pg_restore, e registro de sucesso. Isso não é teste real de restauração.
7. Retenção: após uma cópia nova bem-sucedida, a rotina remove apenas arquivos próprios com mais de 30 dias no volume; o último arquivo permanece. O serviço externo anterior é independente e continua disponível, com retenção configurada no bucket. Esta versão não configura Google Drive nem transferência automática externa no painel. Baixe periodicamente a cópia para outro local ou configure o serviço S3 separado.

## Validar recuperação

Em uma máquina com cliente PostgreSQL compatível, `pg_restore --list arquivo.dump` confere o catálogo. Para validar de verdade, crie um banco NOVO e isolado, sem qualquer conexão com a produção. Execute `pg_restore --exit-on-error --no-owner --no-privileges --dbname=NOME_DO_BANCO_ISOLADO arquivo.dump` usando as credenciais exclusivamente desse ambiente de teste, confira contagens e registros de clientes, pedidos e recebíveis. Não use a URL de produção, nem opções de limpeza. A restauração de produção deve ser planejada separadamente.

## Testes locais

Execute separadamente `python tests/test_consignment.py`, `python tests/test_backup.py`, `python tests/test_backup_manager.py`. Total: 17 testes aprovados no ambiente de desenvolvimento, usando SQLite temporário e simulações de pg_dump/pg_restore/S3. Build Docker, montagem Railway e restauração PostgreSQL real ainda não testados. Nenhum dado online foi acessado, excluído ou alterado.
