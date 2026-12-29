# Migração da aplicação de pedidos para a Nóvia

Este roteiro é para a instalação existente em Windows. Ele cria uma pasta nova com o código e **cópias** dos dados; não substitua os arquivos da instalação atual. Execute com uma pessoa responsável pelo sistema durante uma janela em que ninguém esteja usando a aplicação. Os nomes e caminhos abaixo são exemplos: confirme os seus antes de copiar.

## 1. Identifique os dados e pare a aplicação antiga

1. Anote a pasta onde o sistema atual está instalado, o endereço/porta e como o servidor é iniciado. Localize `databases/pedidos.db`, `databases/usuarios.db`, a pasta `uploads` e o arquivo `.env`. O caminho do banco de pedidos ou dos anexos pode ter sido alterado nas variáveis `DATABASE` e `UPLOAD_FOLDER` do `.env`.
2. Avise os usuários, encerre a aplicação antiga e confirme que não há outro processo ou tarefa agendada usando os bancos. **Aguarde todos os processos terminarem antes do backup.** Como o SQLite pode usar WAL, copiar apenas o arquivo `.db` com o servidor ligado pode produzir um backup incompleto.
3. Faça uma cópia integral da pasta antiga em um local seguro e separado. Guarde também uma segunda cópia intacta dos arquivos de banco, `.env` e `uploads`. Se existirem arquivos `-wal` ou `-shm`, mantenha-os junto aos respectivos bancos na cópia integral; não os descarte enquanto não tiver um backup consistente. Proteja esse backup: ele contém dados de usuários e credenciais.
4. Não ligue novamente a versão antiga enquanto a nova estiver em uso; duas versões escrevendo em bancos diferentes causariam perda de alterações na troca.

## 2. Baixe e prepare a nova pasta

1. No GitHub, abra a versão Nóvia indicada na entrega, selecione **Code → Download ZIP**, extraia em uma **pasta nova**, por exemplo `C:\Novia`. Não extraia por cima da instalação antiga.
2. Instale Python 3.10 ou superior e confirme no PowerShell com `py --version`. No PowerShell, entre na pasta extraída (aquela que contém `server.py`):

```powershell
cd C:\Novia
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements\requirements.txt
```

3. Copie o `.env` da instalação antiga para a raiz da nova pasta. Se não existir, copie `.env.example` para `.env` e configure os valores obrigatórios. Preserve a `SECRET_KEY` e as configurações SMTP existentes; não compartilhe nem publique o `.env`.
4. Abra o novo `.env` em um editor e confira `DATABASE` e `UPLOAD_FOLDER`. Para manter a cópia isolada, use os caminhos relativos abaixo (remova ou altere valores absolutos antigos):

```dotenv
DATABASE=databases/pedidos.db
UPLOAD_FOLDER=uploads
NOTIFICACOES_ATIVAS=false
```

Mantenha as variáveis SMTP e `SECRET_KEY` já existentes. `NOTIFICACOES_ATIVAS=false` desativa o scheduler e o envio ao marcar entrega. Configure `APP_BASE_URL` com o endereço real somente se desejar links nos e-mails. Ao utilizar o mesmo IP e porta da instalação antiga, não deixe as duas versões ligadas ao mesmo tempo.

## 3. Copie e confira os dados

1. Crie a pasta `databases` na instalação nova. Copie para ela **as cópias** dos bancos de pedidos e de usuários da instalação antiga, renomeando-os para `pedidos.db` e `usuarios.db` se necessário. Por padrão, o arquivo de usuários deve estar em `databases/usuarios.db` (ou no caminho configurado em `USERS_DATABASE`); as senhas existentes continuam válidas.
2. Copie a pasta de anexos antiga inteira para `uploads` na raiz nova, mantendo a estrutura de subpastas. Não copie apenas arquivos isolados.
3. Antes de iniciar a nova versão, execute:

```powershell
.\.venv\Scripts\python.exe scripts\verificar_dados.py
```

O comando é somente de leitura e mostra a integridade dos dois bancos, a quantidade de registros e quantos anexos referenciados estão ausentes. Anote os resultados. Se ele indicar erro ou anexos ausentes, **pare e corrija a cópia antes de continuar**. A quantidade inclui pedidos na lixeira; o painel exibe apenas pedidos não excluídos.

**Administrador inicial:** os usuários existentes são mantidos com perfil operador. Com o servidor parado, após copiar os bancos e configurar o `.env`, execute:

```powershell
.\.venv\Scripts\python.exe scripts\definir_admin_inicial.py --usuario GABRIELJ
```

O login deve existir exatamente como escrito e estar ativo. O comando só promove a conta quando não existe outro administrador ativo; não altera senha. Verifique a mensagem de sucesso. Se falhar, não libere a aplicação: confira o banco e o login. Depois, entre como `GABRIELJ` e atribua gestores, operadores e administradores pela tela **Usuários**. Faça essa etapa com o sistema ainda isolado dos usuários.

## 4. Inicialize e valide a cópia

1. Ainda na pasta nova, execute:

```powershell
.\.venv\Scripts\python.exe server.py
```

A inicialização cria colunas ausentes no banco copiado, inclusive `data_entrega`, sem apagar os registros. O banco de usuários também recebe eventuais colunas necessárias. Não interrompa o processo durante essa etapa. Use o endereço mostrado no terminal e entre como `GABRIELJ`.
2. Confirme pedidos ativos, entregues e na lixeira; fornecedores, valores, datas, observações e pesquisa por referência. Abra anexos antigos e verifique se o dashboard e o painel mostram os dados esperados. Teste edição e restauração com um registro de teste, se disponível.
3. Após encerrar a aplicação nova, execute novamente `scripts\verificar_dados.py` e compare com os números anotados. Mudanças de contagem devem corresponder apenas aos testes realizados. Preserve o backup original intocado.
4. Se algo estiver incorreto, não prossiga: desligue a versão nova, mantenha os arquivos para análise e restaure a instalação antiga a partir do backup. Caso a nova versão tenha recebido alterações reais, não volte para o banco antigo sem reconciliá-las.

## 5. Ative notificações e libere aos usuários

1. Quando a cópia estiver validada, configure e teste o SMTP com destinatários autorizados. Com a aplicação parada, altere `NOTIFICACOES_ATIVAS=true` no `.env` e inicie `server.py`. O scheduler poderá enviar avisos pendentes assim que iniciar; confirme destinatários e estado dos pedidos antes de ativá-lo.
2. A migração preserva as flags existentes de notificações. A data de entrega de registros antigos pode não estar registrada; nesses casos a aplicação informa que a data é desconhecida, sem inventá-la.
3. Depois da validação com a equipe, substitua o atalho de inicialização para apontar para a nova pasta. Mantenha o backup e monitore os logs.

**Limite de notificação:** se o processo cair depois de o servidor SMTP aceitar uma mensagem e antes de o banco confirmar o envio, ela pode ser repetida. Teste com uma conta SMTP apropriada antes do uso real.

## Auditoria

A nova versão acrescenta, na inicialização, a tabela `eventos_auditoria` ao banco de pedidos. Ela não modifica nem inventa eventos anteriores à instalação. Guarde os logs antigos conforme a política da organização.

Somente contas com perfil **gestor** ou **administrador** consultam a tela de auditoria e sua API. A permissão vem do cadastro, não de `AUDITORES` no `.env`. A consulta permite filtrar por ID interno do pedido, usuário, ação e datas UTC. Os eventos de criação e alteração de contas ficam no banco de usuários e aparecem junto aos eventos do banco de pedidos; ambos precisam ser copiados e incluídos nos backups.

As alterações de pedidos e os respectivos eventos são gravados na mesma transação. A autenticação utiliza um banco de usuários separado: seu registro de auditoria é melhor esforço e uma falha é registrada no log técnico, sem bloquear o login. Criação de conta e mudança de perfil ou situação são gravadas na mesma transação de seus eventos no banco de usuários. Registros de e-mail dependem da confirmação do SMTP e permanecem sujeitos ao risco de duplicação após interrupção entre o envio e o commit. O horário é armazenado em UTC. O endereço de origem é o interpretado pelo servidor; configure proxy reverso somente quando conexões diretas não confiáveis forem bloqueadas.

Triggers dificultam edição ou exclusão acidental dos eventos pela aplicação, mas não impedem que um administrador do banco os altere ou remova os triggers. Mantenha cópias independentes protegidas, defina quem pode acessá-las e uma política de retenção com a organização. O backup deve incluir os dois bancos e suas tabelas de auditoria. A aplicação não automatiza a exportação imutável nem a eliminação por retenção.

## Atualização da 9.1.0 para a 9.1.1

Com o serviço parado, siga as instruções de backup acima. Preserve o ambiente,
os dois bancos e os anexos. A inicialização por `python server.py` cria índices,
gatilhos e a tabela `reservas_notificacao` automaticamente. O diretório do banco
de pedidos precisa permitir a criação de arquivos. Teste primeiro em cópias
com `NOTIFICACOES_ATIVAS=false` para evitar mensagens reais.

- O agendador seleciona pedidos pendentes. A reserva por pedido dura 15 minutos
  e a comunicação SMTP ocorre sem transação aberta. Falhas geram espera de
  1 a 60 minutos, com nova tentativa no próximo ciclo elegível. Se o processo
  cair depois da aceitação pelo SMTP e antes da confirmação local, ou o envio
  exceder a reserva, pode haver reenvio. Confira o provedor antes de intervir.
- Durante bloqueio, eventos de acesso podem aguardar em
  `pedidos.db.pendentes.db` ao lado do banco configurado. Proteja e inclua esse
  arquivo nos backups. A inicialização e os acessos bem-sucedidos recuperam
  até 100 eventos por vez. Verifique o log e consulte a auditoria após liberar
  o bloqueio. Alterações de pedido mantêm a auditoria na própria transação.
- Valide login, consulta de auditoria, edição com anexo e envio controlado.
  Em caso de HTTP 503, confira o estado do pedido antes de repetir a operação.
  Se precisar voltar, preserve também os eventos pendentes e reconcilie os
  envios já aceitos antes de religar as notificações.

## Atualização com aviso de número repetido

Atualize o servidor, os modelos HTML, o JavaScript e o CSS juntos. Execute `python server.py` para criar o índice não exclusivo `idx_pedidos_numero_ativo` automaticamente. Os números repetidos já existentes são preservados. Não é necessário alterar o arquivo `.env` nem corrigir os registros antigos.

Em uma cópia, recarregue o painel e teste [as duas opções do aviso](pedidos.md#número-de-pedido-já-usado). Confira que voltar mantém os campos, que confirmar cria apenas um novo registro e que o histórico mostra o ID de referência. Teste também a alteração de um número na edição.
