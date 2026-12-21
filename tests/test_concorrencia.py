"""Regressões do bloqueio durante o SMTP, sem rede e sem bancos reais."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
import unittest
from unittest.mock import patch

import test_fluxos
from database import get_connection
from services import notification_service as notificacoes
from services.audit_queue import reprocessar


class ConcorrenciaTest(unittest.TestCase):
    def setUp(self):
        self.base = test_fluxos.FluxosTest()
        self.base.setUp()
        self.client = self.base.client
        self.client.post("/salvar", data=self.base.pedido())
        with closing(get_connection()) as conn:
            self.id = conn.execute("SELECT id FROM pedidos").fetchone()[0]

    def test_consulta_e_edicao_durante_smtp(self):
        iniciado, liberar = Event(), Event()

        def enviar(*args):
            iniciado.set()
            self.assertTrue(liberar.wait(15))
            return True

        with patch.object(notificacoes, "email_alerta", side_effect=enviar) as smtp:
            with ThreadPoolExecutor(1) as pool:
                tarefa = pool.submit(notificacoes.verificar_pedido, self.id)
                try:
                    self.assertTrue(iniciado.wait(3))
                    self.assertEqual(self.client.get("/auditoria").status_code, 200)
                    notificacoes.verificar_pedido(self.id)
                    smtp.assert_called_once()
                    with closing(get_connection()) as conn, conn:
                        conn.execute("UPDATE pedidos SET previsao_chegada='2099-12-31' WHERE id=?", (self.id,))
                finally:
                    liberar.set()
                tarefa.result()
        with closing(get_connection()) as conn:
            self.assertEqual(conn.execute("SELECT email_alerta_enviado FROM pedidos").fetchone()[0], 0)

    def test_falha_respeita_espera_e_expiracao(self):
        with patch.object(notificacoes, "email_alerta", side_effect=[False, True]) as smtp:
            notificacoes.verificar_pedidos()
            notificacoes.verificar_pedidos()
            smtp.assert_called_once()
            with closing(get_connection()) as conn, conn:
                conn.execute("UPDATE reservas_notificacao SET disponivel_em=0")
            notificacoes.verificar_pedidos()
            self.assertEqual(smtp.call_count, 2)
        with closing(get_connection()) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM reservas_notificacao").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT email_alerta_enviado FROM pedidos").fetchone()[0], 1)

    def test_acesso_pendente_preservado(self):
        from login.login import auditar_autenticacao
        with closing(get_connection()) as conn:
            ultimo = conn.execute("SELECT coalesce(max(id),0) FROM eventos_auditoria").fetchone()[0]
            conn.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.client.get("/auditoria").status_code, 200)
            auditar_autenticacao("login", "teste", False)
            conn.rollback()
            reprocessar()
            reprocessar()
            eventos = conn.execute("SELECT acao, resultado FROM eventos_auditoria WHERE id>? ORDER BY id",
                                   (ultimo,)).fetchall()
            self.assertEqual(list(map(tuple, eventos)), [("auditoria_consultada", "sucesso"), ("login", "falha")])

    def test_pedido_futuro_nao_reserva(self):
        with closing(get_connection()) as conn, conn:
            conn.execute("UPDATE pedidos SET previsao_chegada='2099-01-01'")
        with patch.object(notificacoes, "_reservar") as reserva:
            notificacoes.verificar_pedidos()
            reserva.assert_not_called()
