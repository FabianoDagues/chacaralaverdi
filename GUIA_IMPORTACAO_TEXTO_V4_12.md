# Horta Pedidos v4.12 — importar pedidos por texto

Base: v4.11 desta conversa, com todas as alterações anteriores.
Não foi publicada nem foi acessado o banco de produção.

## Uso
1. Retaguarda → Importar pedidos por texto.
2. Escolher data de entrega (hoje ou futura).
3. Opcionalmente filtrar a matriz para distinguir nomes iguais entre redes.
4. Colar os blocos, por exemplo:

Loja 12
18 de alface crespa
60 cebolinha

Loja 10
18 de alface crespa
60 cebolinha

5. Clicar Analisar pedidos. A análise não salva pedidos.
6. Conferir clientes, documentos, data, produtos, quantidades, unidades, preços do dia e totais.
7. Clicar Confirmar e criar pedidos.
8. Consultar a lista gerada e imprimir cada romaneio.

## Identificação
Aceita nome fantasia, razão social ou CNPJ no cabeçalho. CNPJ pode estar formatado.
Aceita CNPJ sozinho ou na linha seguinte ao nome, antes dos itens.
Se nome e CNPJ divergirem, pede correção.
Ignora diferenças de caixa, acentos e espaços repetidos. A palavra “de” após a quantidade é opcional.
Não faz aproximação automática entre produtos parecidos. Use os nomes cadastrados, incluindo a variedade.
Não utiliza API de IA/OCR nem envia o texto a um fornecedor externo.
Usa quantidades inteiras positivas, conforme o formulário atual.
Limite: 50 clientes e 50.000 caracteres por análise.
Produtos repetidos dentro do mesmo bloco têm quantidades somadas e aparecem consolidados na prévia.
Um cliente repetido em blocos diferentes bloqueia a análise; juntar em um bloco.
Cliente ambíguo: informar CNPJ ou selecionar a matriz correta.
Todos os clientes podem ser importados, independentemente de vínculo com matriz.

## Regras
Não cria cliente nem produto automaticamente.
Não altera pedidos existentes. Se o cliente já tiver pedido na data, remover seu bloco e tratar o pedido existente pelo fluxo atual.
Produto não cadastrado, inativo, indisponível, saldo insuficiente/esgotado, bloqueio de cliente ou limite de crédito impedem a confirmação.
O estoque considera o conjunto de TODAS as lojas mais os pedidos já gravados.
Na confirmação, verifica novamente estoque, preços, cliente e pedidos existentes.
Se preço mudou desde a prévia, exige nova análise.
O envio é transacional: todos os pedidos são criados juntos ou nenhum é criado.
Reenviar a mesma confirmação não duplica os pedidos.
Cada cliente tem pedido, vencimento, recebível, romaneio e pendência de impressão próprios.
Os itens aparecem automaticamente no dashboard, nos totais de colheita e nos relatórios existentes.

## Produção e dados
A versão acrescenta apenas a tabela text_imports em relação à v4.11.
Não muda o cadastro público ou o formulário atual do cliente.
Mantém a rotina de backup preparada na v4.11, sem ativá-la automaticamente.
Faça e valide um backup REAL antes de atualizar; esta entrega não contém backup do banco.
Se a produção teve mudanças fora desta conversa, concilie o código antes de publicar.
Atualizar a pasta horta_pedidos_v3 existente, sem criar pastas aninhadas e sem trocar DATABASE_URL ou SECRET_KEY.

## Testes
Testes HTTP com banco SQLite temporário e exemplo das três lojas: 3 pedidos, 30 linhas e 504 unidades.
Casos de falta de estoque somada, produto indisponível, nome ambíguo, CNPJ, normalização, preço alterado, quantidade inválida, envio repetido e acesso sem login.
Os testes não acessam produção. Ainda é necessário validar PostgreSQL real antes da publicação.
