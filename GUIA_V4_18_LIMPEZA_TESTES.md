# Horta Pedidos v4.18

Base: ZIP v4.16, com recuperação da melhoria v4.17 (matriz no dashboard).

## Antes do deploy
1. Gere um backup completo do PostgreSQL de produção e valide a restauração em banco separado. O rodapé informa o último backup registrado, mas não prova que um backup recente esteja disponível. A rotina de backup anterior foi mantida.
2. Substitua o código no mesmo diretório do GitHub, preservando as variáveis Railway e o banco existente. Não recrie o banco. Não há nova tabela ou migração específica desta versão.
3. Valide em ambiente separado com PostgreSQL antes de publicar. Os testes incluídos foram executados localmente com SQLite e simulações de backup.

## Limpeza de testes indicados
As imagens mostram quatro entregas: CON-20261207-00304 (Loja 10), CON-20261207-00303 (Loja 07), CON-20261206-00300 (Loja 10) e CON-20261206-00299 (Loja 07). Os títulos em aberto mostrados são dois da Loja 07 (R$ 18,00 somados) e um da Loja 10 (R$ 28,00), com vencimento exibido 05/03/2027. Total R$ 46,00. Os IDs dos títulos e dos fechamentos não são visíveis; não se presume o vínculo sem consultar a prévia.

- Entre como ADMIN, abra Consignação > Lançar entregas, escolha a matriz e use Ver fechamento na entrega fechada. Alternativamente, use Fechamentos, com filtro de matriz e período.
- Abra Excluir dados de teste deste fechamento. Confira todos os números de entregas, documentos financeiros e títulos, valores e filiais.
- A operação cancela o fechamento INTEIRO. Se incluir registros que não estão na lista de testes, não confirme. Não existe exclusão parcial nesta versão.
- Confirme o backup validado, digite EXCLUIR TESTE e confirme. Repita somente para os fechamentos exclusivamente de teste. Confira se a soma de títulos excluídos corresponde aos registros pretendidos.
- As entregas e documentos financeiros ficam logicamente excluídos, fora dos totais e do estoque reservado. Os títulos sem pagamento são removidos. O fechamento fica Teste cancelado. A auditoria guarda operador, data, itens e identificação dos títulos. Pagamentos/recibos ou divergência de vínculo bloqueiam a operação. A confirmação usa uma transação e verifica novamente a prévia.
- Não há exclusão automática na instalação. Nenhum cadastro, pedido normal ou conta desvinculada é alvo desta rotina.

## Informar vendidos
Selecione matriz e data final. Além das pendências, a tela mostra apurações já lançadas até a data, com link para consultar vendidos, perdas e valores. Fechamentos confirmados são somente leitura. Prévia substituída/em correção é um registro histórico, não um pedido excluído.

## Testes
python tests/test_consignment.py
python tests/test_backup.py
