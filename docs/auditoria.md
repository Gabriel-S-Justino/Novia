# Auditoria

Gestores e administradores acessam **Auditoria**; operadores recebem acesso negado no servidor. A página filtra por ID interno do pedido, usuário, ação e intervalo de datas UTC, e usa paginação. O painel inclui um atalho **Histórico** para usuários autorizados.

Eventos de pedido incluem criação, edição, entrega/desfazimento, lixeira, restauração e acesso a anexos. Uma alteração de pedido e seu evento são gravados na mesma transação do banco de pedidos. Os registros incluem horário UTC, ator, ação, resultado, origem, ID da requisição e alterações permitidas. Mudanças em e-mail, observação e anexo são indicadas sem armazenar seu conteúdo. Autenticação e notificações também geram eventos.

Tentativas de acesso negado e falhas de cadastro também geram eventos. Criação de conta e alteração de perfil/situação são registradas no banco de usuários na mesma transação da alteração, sem senha ou e-mail. A tela reúne eventos dos dois bancos; por isso, ambos precisam estar disponíveis. Consultas da tela também são registradas. A autenticação e o envio SMTP envolvem componentes distintos e não têm garantia transacional integral com o registro: falhas são registradas no log técnico quando possível.

As tabelas de auditoria são criadas de forma aditiva. Não inventam ações anteriores à instalação. Triggers bloqueiam alteração/exclusão acidental, mas um administrador do arquivo SQLite pode removê-los; eles não fornecem imutabilidade criptográfica. Proteja acesso aos dois bancos e faça cópias independentes, com retenção definida pela organização. Configure proxy apenas quando a origem encaminhada for confiável e acesso direto estiver bloqueado.

Quando o usuário escolhe **Salvar mesmo assim** para um número repetido, os detalhes do evento `pedido_criado` ou `pedido_editado` incluem `duplicidade_confirmada_com`. A tela exibe esse ID interno em **Ver detalhes → Número repetido confirmado**. Voltar para revisar não gera evento de criação ou edição.
