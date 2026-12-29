"""Confirmação de número repetido em bancos temporários."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import time
import unittest
from unittest.mock import patch

import test_fluxos
from database import criar_banco, get_connection


class DuplicidadeTest(unittest.TestCase):
    def setUp(self):
        base = test_fluxos.FluxosTest()
        base.setUp()
        self.client = base.client
        self.pedido = base.pedido
        self.headers = {"X-Requested-With": "XMLHttpRequest"}

    def consultar(self, sql, parametros=()):
        with closing(get_connection()) as conn:
            return conn.execute(sql, parametros).fetchone()[0]

    def criar(self, numero):
        resposta = self.client.post("/salvar", data=self.pedido(numero), headers=self.headers)
        self.assertTrue(resposta.json["success"])
        return self.consultar("SELECT max(id) FROM pedidos")

    def aviso(self, dados, rota="/salvar"):
        resposta = self.client.post(rota, data=dados, headers=self.headers)
        self.assertEqual(resposta.status_code, 409)
        self.assertFalse(resposta.json["success"])
        self.assertEqual(resposta.json["code"], "numero_pedido_duplicado")
        self.assertEqual(resposta.json["fornecedor"], "Fornecedor teste")
        return resposta.json["confirmacao_duplicidade"]

    def test_aviso_entre_fornecedores_confirmacao_e_auditoria(self):
        primeiro = self.criar("ABC-012")
        dados = dict(self.pedido(" abc-012 "), fornecedor="Segundo fornecedor")
        token = self.aviso(dados)
        self.assertEqual(self.consultar("SELECT count(*) FROM pedidos"), 1)
        dados["confirmacao_duplicidade"] = token
        self.assertTrue(self.client.post("/salvar", data=dados, headers=self.headers).json["success"])
        self.assertEqual(self.consultar("SELECT count(*) FROM pedidos"), 2)
        detalhes = self.consultar("SELECT detalhes FROM eventos_auditoria WHERE acao='pedido_criado' ORDER BY id DESC")
        self.assertEqual(json.loads(detalhes)["duplicidade_confirmada_com"], primeiro)
        self.assertIn("Número repetido confirmado", self.client.get("/auditoria").get_data(as_text=True))

    def test_confirmacao_invalida_vencida_ou_de_outro_contexto(self):
        self.criar("100")
        outro = self.criar("200")
        dados = self.pedido("100")
        token = self.aviso(dados)
        self.aviso(dict(dados, confirmacao_duplicidade="sim"))
        self.aviso(dict(self.pedido("200"), confirmacao_duplicidade=token))
        self.aviso(dict(dados, confirmacao_duplicidade=token), f"/editar/{outro}")
        with patch("itsdangerous.timed.TimestampSigner.get_timestamp", return_value=int(time()) + 301):
            self.aviso(dict(dados, confirmacao_duplicidade=token))
        self.assertEqual(self.consultar("SELECT count(*) FROM pedidos"), 2)

    def test_revalida_referencia_apos_outro_cadastro(self):
        self.criar("16")
        dados = self.pedido("16")
        dados["confirmacao_duplicidade"] = self.aviso(dados)
        self.assertEqual(self.client.post("/salvar", data=dados).status_code, 302)
        self.aviso(dados)
        self.assertEqual(self.consultar("SELECT count(*) FROM pedidos"), 2)

    def test_edicao_preserva_original_ate_confirmar_e_nao_repete_aviso(self):
        primeiro = self.criar("A")
        segundo = self.criar("B")
        rota = f"/editar/{segundo}"
        dados = dict(self.pedido("A"), nova_observacao="Segunda entrega")
        dados["confirmacao_duplicidade"] = self.aviso(dados, rota)
        self.assertEqual(self.consultar("SELECT numero_pedido FROM pedidos WHERE id=?", (segundo,)), "B")
        self.assertEqual(self.consultar("SELECT count(*) FROM eventos_auditoria WHERE pedido_id=?", (segundo,)), 1)
        self.assertTrue(self.client.post(rota, data=dados).json["success"])
        detalhes = self.consultar("SELECT detalhes FROM eventos_auditoria WHERE pedido_id=? AND acao='pedido_editado'", (segundo,))
        self.assertEqual(json.loads(detalhes)["duplicidade_confirmada_com"], primeiro)
        self.assertTrue(self.client.post(rota, data=dict(self.pedido("A"), valor="200")).json["success"])
        pedido = self.client.get(f"/pedido/{segundo}").json["pedido"]
        self.assertEqual(pedido["numero_pedido"], "A")
        self.assertEqual(pedido["observacao"].count("Segunda entrega"), 1)

    def test_vazios_zeros_entregue_e_lixeira(self):
        self.criar("")
        self.criar("  ")
        self.criar("001")
        pedido_id = self.criar("1")
        with patch("routes.pedidos.NOTIFICACOES_ATIVAS", False):
            self.client.post(f"/entregar/{pedido_id}")
        self.aviso(self.pedido("1"))
        self.client.post(f"/apagar/{pedido_id}")
        self.criar("1")

    def test_aviso_descarta_anexo_provisorio_e_preserva_anterior(self):
        def com_pdf(numero):
            return dict(self.pedido(numero), arquivo=(io.BytesIO(b"%PDF-1.4 teste"), "pedido.pdf"))

        with TemporaryDirectory() as pasta, patch("routes.pedidos.UPLOAD_FOLDER", pasta):
            self.criar("A")
            self.aviso(com_pdf("A"))
            self.assertEqual(list(Path(pasta).rglob("*.pdf")), [])
            self.client.post("/salvar", data=com_pdf("B"))
            original, = Path(pasta).rglob("*.pdf")
            rota = "/editar/" + str(self.consultar("SELECT max(id) FROM pedidos"))
            token = self.aviso(com_pdf("A"), rota)
            self.assertEqual(list(Path(pasta).rglob("*.pdf")), [original])
            resposta = self.client.post(rota, data=dict(com_pdf("A"), confirmacao_duplicidade=token))
            self.assertTrue(resposta.json["success"])
            self.assertFalse(original.exists())
            self.assertEqual(len(list(Path(pasta).rglob("*.pdf"))), 1)

    def test_migracao_preserva_duplicidades_anteriores(self):
        with closing(get_connection()) as conn, conn:
            conn.execute("DROP INDEX idx_pedidos_numero_ativo")
            conn.executemany("INSERT INTO pedidos (numero_pedido, deletado) VALUES (?, 0)", [("ABC",), ("ABC",)])
        criar_banco()
        criar_banco()
        self.assertEqual(self.consultar("SELECT count(*) FROM pedidos WHERE numero_pedido='ABC'"), 2)
        self.assertEqual(self.consultar(
            "SELECT count(*) FROM sqlite_master WHERE type='index' AND name='idx_pedidos_numero_ativo'"
        ), 1)

    def test_dois_cadastros_simultaneos_exigem_uma_confirmacao(self):
        inicio = Barrier(2)

        def salvar():
            cliente = test_fluxos.app.test_client()
            with cliente.session_transaction() as sessao:
                sessao["usuario"] = "teste"
            inicio.wait(timeout=5)
            return cliente.post("/salvar", data=self.pedido("42"), headers=self.headers).status_code

        with ThreadPoolExecutor(2) as pool:
            respostas = [pool.submit(salvar) for _ in range(2)]
            self.assertCountEqual([f.result() for f in respostas], [200, 409])
        self.assertEqual(self.consultar("SELECT count(*) FROM pedidos"), 1)
