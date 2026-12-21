"""Contingência para acessos. Mutações continuam na transação do pedido."""
import json
import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

import database
from auditoria import contexto

logger = logging.getLogger(__name__)


def ocupado(exc):
    return getattr(exc, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _inserir(conn, evento):
    conn.execute("""INSERT INTO eventos_auditoria
        (ocorrido_em,ator,acao,pedido_id,resultado,origem,requisicao_id,detalhes)
        SELECT ?,?,?,?,?,?,?,? WHERE NOT EXISTS (
          SELECT 1 FROM eventos_auditoria WHERE requisicao_id=? AND acao=? AND pedido_id IS ?
        )""", (*evento, evento[6], evento[2], evento[3]))


def registrar_acesso(acao, pedido_id=None, detalhes=None, resultado="sucesso", ator=None):
    ctx = contexto()
    evento = (datetime.now(timezone.utc).isoformat(timespec="seconds"), ator or ctx["ator"],
              acao, pedido_id, resultado, ctx["origem"], ctx["requisicao"],
              json.dumps(detalhes or {}, ensure_ascii=False))
    caminho = database.DATABASE + ".pendentes.db"
    try:
        with database.conectar() as conn:
            conn.execute("PRAGMA busy_timeout=250")
            _inserir(conn, evento)
            conn.commit()
    except sqlite3.OperationalError as exc:
        if not ocupado(exc):
            raise
        with closing(sqlite3.connect(caminho)) as fila, fila:
            fila.execute("CREATE TABLE IF NOT EXISTS pendentes(id INTEGER PRIMARY KEY AUTOINCREMENT, evento TEXT NOT NULL)")
            fila.execute("INSERT INTO pendentes(evento) VALUES (?)", (json.dumps(evento),))
        logger.warning("Evento de acesso persistido para reprocessamento")
        return
    if os.path.exists(caminho):
        try:
            reprocessar()
        except sqlite3.Error:
            logger.exception("Falha ao reprocessar auditoria pendente")


def reprocessar():
    caminho = database.DATABASE + ".pendentes.db"
    if not os.path.exists(caminho):
        return
    with closing(sqlite3.connect(caminho)) as fila:
        lote = fila.execute("SELECT id, evento FROM pendentes ORDER BY id LIMIT 100").fetchall()
        if not lote:
            return
        with database.conectar() as conn:
            conn.execute("PRAGMA busy_timeout=250")
            for _, conteudo in lote:
                _inserir(conn, json.loads(conteudo))
            conn.commit()
        # Após interrupção entre commits, a chave da requisição evita duplicatas.
        with fila:
            fila.executemany("DELETE FROM pendentes WHERE id=?", [(i,) for i, _ in lote])
