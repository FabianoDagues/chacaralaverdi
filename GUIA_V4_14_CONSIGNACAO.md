# Horta Pedidos v4.14 — consignação

## Fluxo de trabalho

1. Cadastre a matriz em **Matrizes e filiais**. No cadastro interno de cada cliente, vincule a filial à matriz. O cadastro público continua igual.
2. Entre em **Consignação → Lançar entregas**. Escolha a matriz; o segundo campo mostra apenas suas filiais. Escolha a filial e a data, carregue os produtos e informe as quantidades com +/− ou digitando, como no pedido normal.
3. Registre a entrega. A matriz e a data ficam selecionadas e a filial é liberada para escolher a próxima. O histórico abaixo permite abrir e imprimir os romaneios individuais.
4. No fechamento semanal, entre em **Informar vendidos**. Selecione a matriz e a data final das entregas. O sistema soma TODAS as entregas consignadas ainda pendentes até essa data, inclusive as de semanas anteriores. Entregas futuras ficam fora.
5. Informe uma quantidade vendida por filial/produto. Preencha zero se nada foi vendido. Não é permitido vender mais do que foi entregue. O restante é perda, sem saldo para o período seguinte.
6. Clique **Salvar apuração e conferir fechamento**. Esta etapa salva uma prévia e ainda não gera cobrança. É possível descartar a prévia e corrigir a apuração antes de confirmar.
7. Em **Confirmar fechamento e gerar cobranças**, o sistema grava uma cobrança por filial, pelo vendido, e fecha todas as entregas incluídas. Repetir a confirmação não duplica cobranças. Não há edição/reabertura de fechamento confirmado nesta versão.
8. Imprima o relatório da matriz com suas filiais, produtos, entregue, vendido, perda, preços utilizados e subtotais. O relatório fica disponível para reimpressão em **Fechamentos**, com filtros por matriz e data final da apuração.

Exemplo: foram entregues 100, vendidos 60 e perdidos 40. Com preço de R$ 2,00, a cobrança é R$ 120,00. Se foram entregues 50 a R$ 2,00 e 50 a R$ 3,00, a venda de 60 usa primeiro as 50 unidades antigas e depois 10 da entrega seguinte: R$ 130,00. Essa alocação é automática, ordenada pela data e pelo número interno da entrega.

## Regras e integração

- Há uma entrega/pedido por filial/data neste lançamento. Se já existir, o sistema avisa e não substitui nem soma automaticamente.
- Apenas produtos ativos e disponíveis para a data são aceitos. O saldo considera pedidos normais e entregas consignadas. O estoque é conferido novamente ao salvar.
- Filiais inativas, bloqueadas ou com impedimentos financeiros existentes são verificadas antes do lançamento.
- Entregas usam números CON; continuam no dashboard, em Totais por produto, Total para colher, pedidos por data/cliente, alertas de impressão e romaneios separados, tanto antes quanto depois do fechamento.
- O valor de uma entrega é o valor nominal entregue, não uma cobrança. A perda não devolve unidades ao estoque nem à colheita.
- A cobrança usa um documento FEC por filial, com os itens efetivamente vendidos e os preços de cada entrega. O vencimento é a data de confirmação do fechamento mais o prazo da filial. A baixa e os recibos usam o fluxo existente de contas a receber.
- Filial sem vendidos não gera documento de venda nem título a receber. Vendas com valor zero não geram cobrança.
- Os documentos FEC não entram na separação, colheita ou romaneios de entrega. Relatórios de vendas, mais vendidos e diagnóstico consideram apenas o vendido, na data do fechamento, sem duplicar as entregas. As vendas normais continuam incluídas.
- O relatório antigo Totais por matriz e filial continua sendo uma visão de entregas pelo vínculo atual do cadastro. Para valores vendidos, perdas e matriz histórica, use o relatório do fechamento, que preserva os nomes e a matriz da apuração.
- Se novas entregas entrarem para o período enquanto a prévia estiver aberta, a confirmação é bloqueada: descarte a prévia e refaça a apuração para incluí-las.
- Há uma prévia aberta por matriz; todos os operadores podem consultá-la e um deles confirma. Matriz e filial são sempre verificadas dentro da empresa do operador.
- Os pedidos normais do portal continuam com o formulário e a cobrança anteriores. Entregas consignadas não podem ser editadas/excluídas pelo cliente.

## Menu, versão e backup

O menu foi agrupado em Operação, Consignação, Cadastros e financeiro, Relatórios e Administração, com ícones padronizados, rolagem independente e rodapé visível. Mostra nome, perfil do operador (ADMIN/OPERADOR), v4.14 e data/hora do último backup confirmado, no horário de Brasília.

A data só é registrada após a rotina própria exportar o PostgreSQL, enviar o arquivo ao armazenamento externo e conferir tamanho e SHA-256 da cópia baixada. A rotina não inventa datas de backups anteriores ou de backups nativos da Railway. Sem registro, mostra **Sem confirmação registrada**. Após mais de 26 horas sem sucesso, pede para verificar a rotina.

O diretório **backup/** contém o serviço separado. Ele precisa ser configurado e implantado; enviar o ZIP ao GitHub não ativa esse serviço sozinho. O cron incluído é `0 3 * * *`, equivalente a 00:00 em São Paulo. Confira as instruções de criação do serviço e variáveis no GUIA_ATUALIZACAO_V4_11.md, seção Backup automático.

Nesta versão o Dockerfile de backup também instala psycopg2. Após verificar a cópia externa, grava a confirmação em `backup_runs` no mesmo PostgreSQL. A aplicação v4.14 deve ter iniciado e criado essa tabela antes de usar o serviço de backup atualizado. O usuário de conexão do backup precisa ler o banco e inserir nessa tabela. Falha ao registrar a confirmação termina com erro, mesmo se a cópia externa já estiver salva; confira os logs e o bucket.

Nunca coloque senhas, DATABASE_URL ou credenciais do armazenamento no repositório. Configure-as nas variáveis dos respectivos serviços. A rotina não apaga backups. A conferência do hash não substitui testar a restauração em outro banco.

## Atualização da produção com preservação dos dados

Base utilizada: código v4.12 desta conversa, com melhoria de menu v4.13. O repositório e o banco atualmente publicados não foram acessados. Se houver alterações externas posteriores, concilie-as antes do deploy.

1. Faça um backup atual do PostgreSQL da HORTA, guarde a cópia fora do serviço e registre o commit em produção. Confirme a restauração em um PostgreSQL vazio e isolado. **Nenhum backup real de produção foi realizado durante a preparação deste pacote.**
2. Teste esta versão em uma cópia isolada do banco. Confira cadastros, pedidos anteriores, contas a receber e recibos antes de publicar.
3. Substitua o código do projeto, mantendo a raiz `horta_pedidos_v3/`. Não crie uma segunda pasta com esse nome dentro da existente. Não substitua o PostgreSQL, volume, DATABASE_URL, SECRET_KEY ou credenciais do aplicativo.
4. Publique a aplicação. Na inicialização são criadas três novas tabelas: `consignment_deliveries`, `consignment_settlements` e `backup_runs`. Não há conversão, exclusão ou reclassificação dos pedidos, recebíveis e cadastros existentes. O mecanismo anterior de migração permanece no projeto.
5. As rotas de Pedido por rede e Importar pedidos por texto foram retiradas. Suas tabelas e os dados anteriores permanecem no banco; pedidos de teste existentes não se tornam consignação automaticamente e não são apagados.
6. Confira o rodapé v4.14, cadastros antigos, um pedido normal, a consulta por data da colheita e os saldos financeiros. Faça os testes completos da consignação primeiramente no ambiente isolado.
7. Atualize/configure o serviço separado de backup, execute uma vez e confira a data no rodapé, o arquivo no armazenamento e o teste de restauração. Mantenha o aplicativo web em funcionamento contínuo; não aplique o cron ao serviço web.

A limpeza de manutenção fica bloqueada quando há consignações para preservar seu histórico. Operadores com entregas ou apurações são desativados em vez de excluídos.

Para reverter código: antes de registrar consignações, é possível retornar ao commit anterior preservando as tabelas novas. Depois de haver consignações, versões antigas não reconhecem seus status e podem omiti-las de estoque/colheita; não retorne simplesmente ao código antigo. Corrija com uma versão compatível e mantenha o banco atual. Restaurar backup antigo sobre produção perderia movimentos posteriores ao backup.

## Validação realizada

- Testes HTTP em SQLite temporário: seleção de filial, entrega, quantidade inteira, estoque, repetição de envio, preço por entrega, 100 entregues/60 vendidos/40 perdidos, múltiplas filiais, prévia sem cobrança, confirmação sem duplicação, prévia desatualizada, perda integral sem título, baixa e recibo, isolamento entre empresas, bloqueio de edição pelo portal, pedido normal e rodapé.
- Atualização v4.12 → v4.14 executada duas vezes sobre banco de teste: todos os registros das tabelas anteriores permaneceram idênticos; apenas três tabelas novas foram criadas.
- Backup com exportação/S3 simulados: confirmação só ocorre após cópia verificada; falha na exportação ou cópia corrompida não registra sucesso.
- Templates e sintaxe Python validados. Não foi possível validar visualmente com navegador local disponível.
- Não foi feito teste de concorrência em PostgreSQL real nem implantação ou backup real da produção. As gravações de consignação usam transações e bloqueios de matriz/disponibilidade para coordenar acessos no PostgreSQL.

Testes locais: instale requirements.txt e httpx e execute separadamente `python tests/test_consignment.py` e `python tests/test_backup.py`. Os testes criam dados temporários; não usam a conexão de produção.
