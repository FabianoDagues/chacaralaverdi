# v4.16 — correção da apuração e total por filial

O botão Corrigir apuração (manter valores) recupera os vendidos de todas as filiais e produtos da prévia, inclusive os zeros. Altere apenas o necessário e salve outra prévia. A prévia anterior é preservada como descartada; nenhuma cobrança é criada ao corrigir. Atualizar a página de correção mantém os valores recuperados.

Se as entregas mudaram, a tela avisa: mantém os números vendidos dos produtos ainda pendentes, deixa produtos novos em branco e não reduz automaticamente os valores. Quantidade vendida maior que a entregue continua bloqueada ao salvar. Fechamentos já confirmados não são reabertos.

Pedidos por matriz e filial agora mostra uma linha destacada Total geral da filial abaixo dos pedidos de cada filial, inclusive na impressão. É o total monetário dos pedidos do período, não o valor vendido da consignação; o fechamento continua sendo o relatório financeiro da consignação.

Pacote completo com base na v4.15. Não acrescenta tabelas nem altera os registros existentes na atualização. Preserve PostgreSQL, variáveis e raiz horta_pedidos_v3. Faça backup antes da publicação.

Oito cenários HTTP passaram em banco SQLite temporário, incluindo recuperação dos valores, zeros, correção de apenas uma filial, preservação das demais e ausência de cobrança na prévia. Nenhuma alteração ou exclusão de pedidos/cobranças da produção foi realizada. Este pacote não contém limpeza automática de dados de teste.
