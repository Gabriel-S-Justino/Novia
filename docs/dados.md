# Dados e migrações

O SQLite de pedidos contém a tabela `pedidos` e a trilha `eventos_auditoria`; o SQLite de usuários contém `usuarios` e `eventos_contas`. O primeiro armazena dados de pedido, valores, status, datas, flags de notificação e caminho relativo do anexo. O segundo armazena login, hash de senha, bloqueio, perfil e situação da conta. Não armazena senha em texto puro.

Ao iniciar pelo `server.py`, migrações aditivas criam colunas e tabelas ausentes. Nas instalações antigas, `perfil` recebe `operador` e `ativo` recebe `1`; os dados e senhas existentes são preservados. A promoção inicial exige um comando local explícito e é auditada. Nunca execute a migração sobre a única cópia do banco: siga [migração](migracao.md).

Operações de pedido e seus eventos são confirmados na mesma transação do banco de pedidos. Criação de conta e alterações de permissões são confirmadas junto com seus eventos no banco de usuários. A tela de auditoria combina leitura dos dois. O evento de login é gravado em outra conexão após a validação: não há atomicidade entre os dois bancos nesse fluxo. A transmissão SMTP também não faz parte de uma transação distribuída com o banco.

Datas operacionais são armazenadas em ISO (`aaaa-mm-dd`) e exibidas em `dd-mm-aaaa`. Eventos de auditoria usam UTC. Os dois bancos, anexos e `.env` fazem parte do plano de backup; logs antigos podem ser necessários à retenção da organização. Triggers de auditoria impedem atualização e exclusão acidentais por comandos normais, mas não protegem contra alguém com controle administrativo sobre o arquivo SQLite.

## Números repetidos

O ID interno identifica cada registro. A coluna opcional `numero_pedido` aceita repetições. O índice parcial não exclusivo `idx_pedidos_numero_ativo` cobre `trim(numero_pedido) COLLATE NOCASE` para `deletado=0`. A comparação do SQLite ignora a caixa das letras ASCII. O cadastro e a edição usam `BEGIN IMMEDIATE` para verificar e gravar na mesma transação. Nenhum bloqueio é mantido enquanto o usuário decide.
