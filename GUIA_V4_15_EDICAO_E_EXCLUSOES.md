# Horta Pedidos v4.15 — edição de entregas e histórico de exclusões

## Como usar

- Em Consignação → Lançar entregas, selecione matriz, filial e data. Se houver entrega consignada pendente, a tela mostra **Editando CON-...**, preenche quantidades e observação e oferece **Salvar alterações do pedido**.
- As quantidades digitadas são o TOTAL desejado, não um acréscimo. Os preços dos itens existentes são mantidos; produtos adicionados usam o preço atual da disponibilidade.
- O estoque é revalidado sem descontar duas vezes o próprio pedido. Se um produto deixou de estar disponível/ativo, sua quantidade anterior ainda aparece e pode ser mantida ou reduzida, nunca aumentada.
- A revisão de impressão avança após salvar: uma entrega já impressa volta a aparecer como alterada nas pendências de impressão. Se outra pessoa modificar o pedido enquanto a tela estiver aberta, o envio antigo é bloqueado para não sobrescrever a alteração.
- O botão **Excluir pedido** aparece na edição. Solicita confirmação antes de enviar. Após excluir, o estoque é liberado, o pedido sai dos totais de colheita e das pendências de fechamento e pode ser lançado outro pedido para a filial/data.
- **Histórico de exclusões**, no topo de Lançar entregas, mostra pedido, filial, data de entrega, data/hora da exclusão (Brasília), nome e ID do operador, produtos, quantidades e valores anteriores.
- A exclusão é lógica: o registro original permanece para auditoria, com situação Excluída. A tabela nova `order_deletion_logs` conserva uma cópia dos itens e do nome do operador. Repetir o mesmo envio de exclusão não duplica o registro.
- Entregas fechadas ou com cobrança e pedidos normais do portal NÃO podem ser editados/excluídos por essa tela. O formulário normal dos clientes continua com seu fluxo anterior.
- Se uma entrega de uma prévia aberta for editada/excluída, a confirmação do fechamento exige descartar a prévia e refazer a apuração.

## Datas futuras em Informar vendidos

O filtro aceita datas futuras, tanto para consultar quanto para salvar a apuração. A tela avisa quando a data é futura.

**A prévia não gera cobranças. Confirmar o fechamento gera cobranças reais e fecha as entregas, mesmo com data futura.** Para simular, prefira o banco de testes ou mantenha apenas a prévia e descarte-a após conferir. O vencimento da cobrança continua sendo calculado pela data da confirmação mais o prazo da filial.

## Atualização

Pacote completo baseado na v4.14, incluindo menu, versão no rodapé e indicador do último backup. Preserve a raiz `horta_pedidos_v3/`, o PostgreSQL e as variáveis existentes. Leia também o guia v4.14 para configuração do backup.

Antes de publicar, faça backup atual da produção e teste a restauração em banco isolado. Nesta entrega não houve acesso, backup ou mudança no banco online.

Na inicialização é criada apenas a nova tabela de auditoria; não há alteração de estrutura nas tabelas antigas nem conversão ou exclusão de seus registros. Não execute limpeza da base nem substitua o banco para instalar a versão.

## Verificação

Sete cenários automatizados HTTP, em SQLite temporário, cobrem o fluxo anterior e edição, estoque, preços preservados, conflito entre edições, exclusão com confirmação, auditoria sem duplicação, liberação de estoque, invalidação de prévia, datas futuras e proteção de entregas fechadas. Migração v4.14 → v4.15 executada duas vezes em banco de teste com registros antigos preservados. PostgreSQL real/concorrência e publicação não foram executados.
