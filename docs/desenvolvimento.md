# Arquitetura, desenvolvimento e testes

A aplicação usa Flask, Jinja, JavaScript, SQLite e Waitress. `app.py` configura a aplicação; `server.py` inicializa os bancos, o scheduler opcional e o servidor. `routes/pedidos.py` contém fluxos operacionais e consultas de auditoria; `login/` trata autenticação, perfis e persistência de usuários; `auditoria.py` grava eventos; `services/` concentra e-mails e notificações; `templates/` e `static/` compõem a interface.

Existem dois bancos: pedidos (inclui `eventos_auditoria`) e usuários (inclui perfis, estado e `eventos_contas`). Mudanças administrativas e seu evento são confirmados juntos no banco de usuários; operações de pedido e seus eventos são confirmados juntos no banco de pedidos. A tela de auditoria usa leitura combinada dos dois. Triggers de proteção não substituem controles do sistema de arquivos ou armazenamento independente.

## Testes

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Os testes usam bancos temporários e simulam SMTP. Incluem migração sintética, permissões, fluxo de pedidos, validação e auditoria. Não substituem teste em uma cópia dos dados reais, teste real de SMTP, teste de carga ou avaliação externa de segurança.

Migrações são aplicadas na inicialização e devem ser aditivas e idempotentes. Preserve os campos antigos, faça testes com cópias e nunca armazene credenciais ou dados reais no repositório. Antes de integrar mudanças, confira a branch principal, os testes, o guia de migração e o comportamento com dados existentes.

## Testes de duplicidade

A suíte acima inclui `tests/test_duplicidade.py`. Ela cobre números opcionais, fornecedores diferentes, pedidos entregues ou na lixeira, confirmação vencida, troca de referência, anexos, auditoria e cadastros simultâneos. Para validar a interação no Chromium com a aplicação local e dados temporários, execute no ambiente de desenvolvimento com as dependências da aplicação instaladas.

```powershell
python -m pip install playwright
python -m playwright install chromium
python tests/e2e_homologacao.py
```

O teste abre o aviso no cadastro e na edição, volta pelo botão e pela tecla Esc, verifica a preservação do formulário e confirma as duas operações. As capturas e o log ficam em `artifacts/e2e` ou na pasta definida por `E2E_ARTIFACTS`.
