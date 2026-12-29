# Operação dos pedidos

O **Dashboard** apresenta pedidos em aberto, atrasados, próximos do prazo, valores e distribuição de status. O **Painel de pedidos** reúne pesquisa, filtros e operações. O filtro de referência procura texto contido no histórico de observações e pode ser combinado com os demais filtros; em SQLite a comparação sem diferenciar maiúsculas e minúsculas cobre caracteres ASCII.

Use **Novo pedido** para abrir o modal. Preencha os campos obrigatórios, datas no formato `dd-mm-aaaa` e valores válidos. O formulário aceita anexos PDF, PNG, JPG/JPEG e XLSX, dentro do limite configurado. A edição mantém o histórico de observações e permite anexar uma nova observação. Um novo arquivo substitui o anterior após a atualização; mantenha backups quando precisar conservar versões antigas.

A tabela permite visualizar, editar, marcar/desmarcar entrega e mover para a lixeira. A lixeira permite restaurar. Para gestores e administradores, **Histórico** abre os eventos de um pedido na auditoria. Há paginação no painel.

Os status são exclusivos, em ordem de regra: entregue, atrasado, próximo do prazo (hoje até três dias), em trânsito, novo e aguardando envio. Um pedido próximo do prazo ou atrasado pode já ter embarcado. O painel e a auditoria não devem ser interpretados como comprovantes externos de entrega.

## Número de pedido já usado

Ao salvar um novo pedido ou alterar o número de um pedido existente, a Nóvia procura o mesmo número entre todos os fornecedores. A verificação inclui entregues e ignora a lixeira. O aviso mostra o fornecedor e a data do pedido com o maior ID interno entre os registros encontrados.

- **Voltar e revisar** ou **Esc** devolve o foco ao número. Os campos e o anexo selecionado permanecem no formulário. Nenhuma alteração é gravada.
- **Salvar mesmo assim** confirma a repetição, por exemplo, para outra entrega parcial. No cadastro, cada pedido recebe seu próprio ID. Na edição, somente o pedido aberto é atualizado.

O número continua opcional. Espaços nas pontas e diferenças entre letras maiúsculas e minúsculas de A a Z são ignorados na busca. Os zeros à esquerda contam. Por exemplo, `PC-012` e `pc-012` geram aviso, enquanto `PC-12` é distinto. Editar outros campos sem mudar o número e restaurar da lixeira mantêm o fluxo anterior.

Se o aviso reaparecer após a confirmação, confira os dados novamente. A confirmação vale por cinco minutos e a referência pode ter mudado enquanto o formulário estava aberto.
