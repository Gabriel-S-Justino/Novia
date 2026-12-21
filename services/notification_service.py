
# services/notification_service.py
"""Regras de disparo das notificações automáticas dos pedidos."""

import logging
import os
import threading
import time
import uuid
from datetime import datetime
from urllib.parse import quote

import config
from auditoria import registrar
from config import NOTIFICATION_INTERVAL
from database import conectar
from helpers import converter_data
from services.email_service import email_alerta, email_atrasado, email_entregue

logger = logging.getLogger(__name__)

DIAS_ALERTA = 3


def _link_pedido(pedido_id) -> str | None:
    base_url = getattr(config, "APP_BASE_URL", None)
    if not base_url or pedido_id is None:
        return None
    return f"{base_url.rstrip('/')}/painel?abrir={quote(str(pedido_id), safe='')}"


def _preparar_pedido(pedido: dict) -> dict:
    """
    Mantém os dados originais do banco e acrescenta apenas metadados
    necessários à infraestrutura de notificação.
    """
    pedido["_link_sistema"] = _link_pedido(pedido.get("id"))

    arquivo = pedido.get("arquivo")
    pedido["_anexo_nome"] = os.path.basename(arquivo) if arquivo else None

    return pedido


RESERVA_SEGUNDOS = 900
FLAGS = {"entrega": "email_entregue_enviado", "atraso": "email_atraso_enviado",
         "prazo": "email_alerta_enviado"}


def _pendencia(pedido, hoje):
    if not pedido["email"] or pedido["deletado"]:
        return None
    if pedido["entregue"]:
        return None if pedido["email_entregue_enviado"] else "entrega"
    previsao = converter_data(pedido["previsao_chegada"])
    if not previsao:
        return None
    dias = (previsao - hoje).days
    if dias < 0:
        return None if pedido["email_atraso_enviado"] else "atraso"
    if dias <= DIAS_ALERTA and not pedido["email_alerta_enviado"]:
        return "prazo"
    return None


def _reservar(pedido_id, hoje):
    with conectar() as conn:
        conn.execute("BEGIN IMMEDIATE")
        linha = conn.execute("SELECT * FROM pedidos WHERE id=?", (pedido_id,)).fetchone()
        tipo = _pendencia(linha, hoje) if linha else None
        if not tipo:
            return None
        agora = int(time.time())
        token = uuid.uuid4().hex
        reserva = conn.execute("""INSERT INTO reservas_notificacao
            (pedido_id, token, tipo, disponivel_em, tentativas) VALUES (?,?,?,?,1)
            ON CONFLICT(pedido_id) DO UPDATE SET token=excluded.token,
            tipo=excluded.tipo, disponivel_em=excluded.disponivel_em,
            tentativas=CASE WHEN tipo=excluded.tipo THEN tentativas+1 ELSE 1 END
            WHERE disponivel_em<=?""",
            (pedido_id, token, tipo, agora + RESERVA_SEGUNDOS, agora))
        conn.commit()
        return (dict(linha), tipo, token) if reserva.rowcount else None


def _enviar(pedido, tipo, hoje):
    destino = pedido["email"]
    if tipo == "entrega":
        return email_entregue(destino, pedido, converter_data(pedido["data_entrega"]))
    dias = (converter_data(pedido["previsao_chegada"]) - hoje).days
    if tipo == "atraso":
        return email_atrasado(destino, pedido, abs(dias))
    return email_alerta(destino, pedido, dias)


def _finalizar(pedido_id, tipo, token, enviado):
    with conectar() as conn:
        conn.execute("BEGIN IMMEDIATE")
        reserva = conn.execute("""SELECT tentativas FROM reservas_notificacao
            WHERE pedido_id=? AND token=?""", (pedido_id, token)).fetchone()
        registrar(conn, "notificacao_" + tipo, pedido_id,
                  detalhes={} if reserva else {"reserva_invalidada": True},
                  resultado="sucesso" if enviado else "falha", ator="sistema")
        # Uma edição ou nova reserva pode ter ocorrido durante o SMTP.
        if reserva and enviado:
            conn.execute(f"UPDATE pedidos SET {FLAGS[tipo]}=1 WHERE id=?", (pedido_id,))
            conn.execute("DELETE FROM reservas_notificacao WHERE pedido_id=?", (pedido_id,))
        elif reserva:
            espera = min(3600, 60 * 2 ** min(reserva["tentativas"] - 1, 6))
            conn.execute("UPDATE reservas_notificacao SET disponivel_em=? WHERE pedido_id=?",
                         (int(time.time()) + espera, pedido_id))
        conn.commit()


def verificar_pedido(pedido_id) -> None:
    hoje = datetime.now().date()
    reserva = _reservar(pedido_id, hoje)
    if not reserva:
        return
    pedido, tipo, token = reserva
    enviado = False
    try:
        enviado = _enviar(_preparar_pedido(pedido), tipo, hoje)
    finally:
        _finalizar(pedido_id, tipo, token, enviado)


def verificar_pedidos() -> None:
    hoje = datetime.now().date()
    with conectar() as conn:
        linhas = conn.execute("""SELECT p.id, email, deletado, entregue, previsao_chegada,
            email_atraso_enviado, email_alerta_enviado, email_entregue_enviado
            FROM pedidos p LEFT JOIN reservas_notificacao r ON p.id=r.pedido_id
            WHERE deletado=0 AND email IS NOT NULL AND email<>''
            AND (r.disponivel_em IS NULL OR r.disponivel_em<=?)
            AND ((entregue=1 AND coalesce(email_entregue_enviado,0)=0)
              OR (coalesce(entregue,0)=0 AND previsao_chegada IS NOT NULL
              AND (coalesce(email_atraso_enviado,0)=0 OR coalesce(email_alerta_enviado,0)=0)))""",
            (int(time.time()),))
        ids = [row["id"] for row in linhas if _pendencia(row, hoje)]
    for pedido_id in ids:
        try:
            verificar_pedido(pedido_id)
        except Exception:
            logger.exception("Erro ao processar pedido id=%s", pedido_id)


def scheduler() -> None:
    logger.info("Scheduler de notificações iniciado.")

    while True:
        try:
            verificar_pedidos()
        except Exception:
            logger.exception("Erro no ciclo do scheduler.")

        time.sleep(NOTIFICATION_INTERVAL)


def iniciar_scheduler() -> None:
    thread = threading.Thread(
        target=scheduler,
        daemon=True,
        name="notification-scheduler",
    )
    thread.start()
    logger.info("Thread do scheduler iniciada.")