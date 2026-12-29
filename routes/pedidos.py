# pedidos.py

import logging
from contextlib import ExitStack
from services.audit_queue import registrar_acesso
import os
import uuid
from datetime import datetime
from functools import wraps

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from itsdangerous import BadData, URLSafeTimedSerializer
from werkzeug.utils import secure_filename

from auditoria import registrar, alteracoes
from config import TIPOS_FRETE, UPLOAD_FOLDER, NOTIFICACOES_ATIVAS
from database import conectar
from helpers import (
    arquivo_upload_valido,
    converter_data,
    email_valido,
    formatar_data,
    formatar_moeda,
    gerar_pasta_upload,
    gerar_status_linha,
    obter_status_operacional,
    normalizar_valor,
    valor_monetario_valido,
)
from login.login import login_required, perfil_required

logger = logging.getLogger(__name__)

pedidos_bp = Blueprint("pedidos", __name__)

# =========================================================
# FORMATAR PEDIDO
# =========================================================

def adicionar_observacao(observacao_atual, nova_observacao):
    """
    Mantém o histórico existente e adiciona uma nova observação
    identificada pela data atual, sem alterar as demais regras do pedido.
    """
    nova_observacao = (nova_observacao or "").strip()
    if not nova_observacao:
        return (observacao_atual or "").strip() or None

    linha = f"{datetime.now().strftime('%d-%m-%Y')} >> {nova_observacao}"
    historico = (observacao_atual or "").strip()

    if historico:
        return f"{historico}\n{linha}"

    return linha


def formatar_pedido(p) -> dict:
    p = dict(p)

    # "valor" já é float (coluna REAL do SQLite) — normalizar_valor()
    # é para strings de formulário, não para valores já numéricos.
    p["valor"] = float(p.get("valor") or 0)
    p["valor_formatado"] = formatar_moeda(p["valor"])

    # valor_nota/valor_frete são opcionais — None significa "não informado"
    # e é mantido como None (em vez de 0,00) para diferenciar dos casos em
    # que o usuário realmente preencheu zero.
    valor_nota = p.get("valor_nota")
    p["valor_nota"] = float(valor_nota) if valor_nota is not None else None
    p["valor_nota_formatado"] = (
        formatar_moeda(p["valor_nota"]) if p["valor_nota"] is not None else None
    )

    valor_frete = p.get("valor_frete")
    p["valor_frete"] = float(valor_frete) if valor_frete is not None else None
    p["valor_frete_formatado"] = (
        formatar_moeda(p["valor_frete"]) if p["valor_frete"] is not None else None
    )

    status = obter_status_operacional(p.get("previsao_chegada"), p.get("entregue"), p.get("data_embarque"), p.get("data_pedido"))
    p["status_key"] = status["key"]
    p["status_label"] = status["label"]
    p["status_priority"] = status["priority"]
    p["dias_para_entrega"] = status.get("dias")
    p["status_linha"] = gerar_status_linha(p.get("previsao_chegada"), p.get("entregue"))

    return p


# =========================================================
# OBTER PEDIDOS
# =========================================================

def obter_pedidos(deletado: int = 0, filtros: dict | None = None) -> list:
    """
    filtros aceita fornecedor, pedido, vendedor, transportadora, nota_fiscal e referencia.
    Todas são opcionais e combináveis (AND). "pedido" filtra pelo campo
    numero_pedido (correspondência parcial, ex.: "PED-12" encontra
    pedidos cujo número contenha esse trecho). Campos de texto usam
    LIKE (case-insensitive por padrão no SQLite para ASCII) para
    permitir busca parcial.
    """
    condicoes = ["deletado=?"]
    parametros: list = [deletado]

    if filtros:
        fornecedor = (filtros.get("fornecedor") or "").strip()
        numero_pedido_filtro = (filtros.get("pedido") or "").strip()
        vendedor = (filtros.get("vendedor") or "").strip()
        responsavel = (filtros.get("responsavel") or "").strip()
        referencia = (filtros.get("referencia") or "").strip()
        transportadora = (filtros.get("transportadora") or "").strip()
        nota_fiscal = (filtros.get("nota_fiscal") or "").strip() 

        if fornecedor:
            condicoes.append("fornecedor LIKE ?")
            parametros.append(f"%{fornecedor}%")

        if numero_pedido_filtro:
            condicoes.append("numero_pedido LIKE ?")
            parametros.append(f"%{numero_pedido_filtro}%")
            
        if nota_fiscal:
            condicoes.append("nota_fiscal LIKE ?")
            parametros.append(f"%{nota_fiscal}%")

        if referencia:
            # Os caracteres especiais são tratados como parte literal da referência.
            referencia_literal = referencia.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            condicoes.append("observacao LIKE ? ESCAPE '\\'")
            parametros.append(f"%{referencia_literal}%")

        if vendedor:
            condicoes.append("vendedor LIKE ?")
            parametros.append(f"%{vendedor}%")

        if responsavel:
            condicoes.append("responsavel LIKE ?")
            parametros.append(f"%{responsavel}%")

        if transportadora:
            condicoes.append("transportadora LIKE ?")
            parametros.append(f"%{transportadora}%")

    query = (
        "SELECT * FROM pedidos WHERE "
        + " AND ".join(condicoes)
        + " ORDER BY id DESC"
    )

    with conectar() as conn:
        pedidos = conn.execute(query, parametros).fetchall()

    resultado = [formatar_pedido(p) for p in pedidos]
    status = ((filtros or {}).get("status") or "").strip()
    proximos = ((filtros or {}).get("proximos") or "").strip()
    if status:
        resultado = [p for p in resultado if p["status_label"] == status]
    if proximos == "1":
        resultado = [p for p in resultado if p["status_key"] == "proximo"]
    resultado.sort(key=lambda p: (p.get("status_priority", 99), converter_data(p.get("previsao_chegada")) or datetime.max.date(), -(p.get("id", 0) or 0)))
    return resultado


# =========================================================
# INDEX
# =========================================================

@pedidos_bp.route("/")
@login_required
def index():
    return redirect(url_for("pedidos.dashboard"))


# =========================================================
# DASHBOARD
# =========================================================

@pedidos_bp.route("/dashboard")
@login_required
def dashboard():
    # Links antigos de filtros continuam levando à lista operacional.
    if request.args:
        return redirect(url_for("pedidos.painel", **request.args.to_dict()))
    pedidos = obter_pedidos()
    total = len(pedidos)
    abertos = [p for p in pedidos if not p.get("entregue")]
    atrasados = [p for p in pedidos if p["status_key"] == "atrasado"]
    proximos = [p for p in pedidos if p["status_key"] == "proximo"]
    transito = [p for p in pedidos if p["status_key"] == "transito"]
    entregues = [p for p in pedidos if p["status_key"] == "entregue"]
    aguardando = [p for p in pedidos if p["status_key"] in ("novo", "aguardando")]
    categorias = [
        {"label": "Atrasados", "total": len(atrasados), "status": "Atrasado", "key": "atrasado"},
        {"label": "Próximos do prazo", "total": len(proximos), "status": "Próximo do prazo", "key": "proximo"},
        {"label": "Em trânsito", "total": len(transito), "status": "Em trânsito", "key": "transito"},
        {"label": "Entregues", "total": len(entregues), "status": "Entregue", "key": "entregue"},
    ]
    for item in categorias:
        item["percentual"] = round(item["total"] * 100 / total) if total else 0
    return render_template("resumo.html", total=total, abertos=len(abertos),
        atrasados=len(atrasados), proximos=len(proximos), transito=len(transito),
        entregues=len(entregues), aguardando=len(aguardando), categorias=categorias,
        valor_aberto=formatar_moeda(sum(p["valor"] for p in abertos)),
        valor_atrasado=formatar_moeda(sum(p["valor"] for p in atrasados)),
        taxa_entregues=round(len(entregues) * 100 / total) if total else 0,
        prioridades=(atrasados + proximos)[:5])


@pedidos_bp.route("/painel")
@login_required
def painel():
    pedidos_kpi = obter_pedidos()
    atrasados = sum(p["status_key"] == "atrasado" for p in pedidos_kpi)
    alertas = sum(p["status_key"] == "proximo" for p in pedidos_kpi)
    entregues = sum(p["status_key"] == "entregue" for p in pedidos_kpi)
    em_transito = sum(p["status_key"] == "transito" for p in pedidos_kpi)
    valor_total = sum(p["valor"] for p in pedidos_kpi)
    valor_transito = sum(p["valor"] for p in pedidos_kpi if p["status_key"] == "transito")
    valor_atrasado = sum(p["valor"] for p in pedidos_kpi if p["status_key"] == "atrasado")
    filtros = {
        "fornecedor": request.args.get("fornecedor", "").strip(),
        "pedido": request.args.get("pedido", "").strip(),
        "vendedor": request.args.get("vendedor", "").strip(),
        "referencia": request.args.get("referencia", "").strip(),
        "transportadora": request.args.get("transportadora", "").strip(),
        "responsavel": request.args.get("responsavel", "").strip(),
        "status": request.args.get("status", "").strip(),
        "proximos": request.args.get("proximos", "").strip(),
        "nota_fiscal": request.args.get("nota_fiscal", "").strip(),
    }
    resultados = obter_pedidos(filtros=filtros)
    por_pagina = 25
    paginas = max(1, (len(resultados) + por_pagina - 1) // por_pagina)
    pagina = max(1, min(request.args.get("pagina", 1, type=int) or 1, paginas))
    pedidos = resultados[(pagina - 1) * por_pagina:pagina * por_pagina]
    parametros_paginacao = {k: v for k, v in request.args.items() if k not in ("pagina", "novo")}
    return render_template("painel.html", pagina=pagina, paginas=paginas, total_resultados=len(resultados), parametros_paginacao=parametros_paginacao, pedidos=pedidos, total_pedidos=len(pedidos_kpi), atrasados=atrasados, alertas=alertas, entregues=entregues, em_transito=em_transito, valor_total=formatar_moeda(valor_total), valor_transito=formatar_moeda(valor_transito), valor_atrasado=formatar_moeda(valor_atrasado), filtros=filtros)

# =========================================================
# SALVAR
# =========================================================

def erro_cadastro(mensagem):
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"success": False, "error": mensagem}), 400
    flash(mensagem)
    return redirect(url_for("pedidos.painel"))


def validar_dados_comuns(form):
    if not form.get("fornecedor", "").strip(): return "Fornecedor obrigatório"
    if not form.get("transportadora", "").strip(): return "Transportadora obrigatória"
    if form.get("tipo_frete", "").strip() not in TIPOS_FRETE: return "Tipo de frete inválido"
    if not form.get("responsavel", "").strip(): return "Responsável obrigatório"
    if not email_valido(form.get("email", "").strip()): return "E-mail inválido"
    for nome, titulo, obrigatorio in (("valor", "Valor total", True), ("valor_nota", "Valor da nota", False), ("valor_frete", "Valor do frete", False)):
        if not valor_monetario_valido(form.get(nome), obrigatorio): return f"{titulo}: informe um valor válido e não negativo."
    return None


def _verificar_duplicidade(conn, numero, pedido=None):
    """Verifica dentro da transação de escrita. Nunca espera pelo usuário com o banco bloqueado."""
    if not numero or (pedido is not None and numero == pedido["numero_pedido"]):
        return None, None

    outro = conn.execute(
        """SELECT id, fornecedor, data_pedido FROM pedidos
           WHERE deletado=0 AND trim(numero_pedido) = ? COLLATE NOCASE
             AND id IS NOT ?
           ORDER BY id DESC LIMIT 1""",
        (numero, pedido["id"] if pedido is not None else None),
    ).fetchone()
    if outro is None:
        return None, None

    # A confirmação vale apenas para este usuário, operação e registro exibido.
    assinatura = URLSafeTimedSerializer(current_app.secret_key, salt="pedido-duplicado")
    contexto = [session["usuario"], request.path, numero, dict(outro)]
    token = request.form.get("confirmacao_duplicidade")
    if token:
        try:
            if assinatura.loads(token, max_age=300) == contexto:
                return None, outro["id"]
        except BadData:
            pass  # Confirmação inválida ou vencida exige uma nova decisão.

    aviso = jsonify(
        success=False, code="numero_pedido_duplicado",
        error="Já existe um pedido com esse número.",
        numero_pedido=numero, fornecedor=outro["fornecedor"],
        data_pedido=formatar_data(outro["data_pedido"]),
        confirmacao_duplicidade=assinatura.dumps(contexto),
    )
    return (aviso, 409), None


def _salvar_anexo(arquivo, limpeza):
    """Remove o novo arquivo se o pedido não for confirmado na transação."""
    if not arquivo or not arquivo.filename:
        return None
    nome = f"{uuid.uuid4().hex}_{secure_filename(arquivo.filename)}"
    caminho = os.path.join(gerar_pasta_upload(UPLOAD_FOLDER), nome)
    limpeza.callback(_descartar_arquivo, caminho)
    arquivo.save(caminho)
    return os.path.relpath(caminho, UPLOAD_FOLDER).replace(os.sep, "/")


@pedidos_bp.route("/salvar", methods=["POST"])
@login_required
def salvar():
    erro = validar_dados_comuns(request.form)
    if erro: return erro_cadastro(erro)
    fornecedor = request.form.get("fornecedor", "").strip()
    transportadora = request.form.get("transportadora", "").strip()
    tipo_frete = request.form.get("tipo_frete", "").strip()
    data_pedido_raw = request.form.get("data_pedido", "").strip()
    previsao_raw = request.form.get("previsao_chegada", "").strip()
    previsao_chegada = converter_data(previsao_raw)
    responsavel = request.form.get("responsavel", "").strip()
    email = request.form.get("email", "").strip()

    # Novos campos — todos opcionais, não alteram nenhuma regra de
    # obrigatoriedade já existente.
    numero_pedido = request.form.get("numero_pedido", "").strip() or None
    vendedor = request.form.get("vendedor", "").strip() or None
    nota_fiscal = request.form.get("nota_fiscal", "").strip() or None
    cte = request.form.get("cte", "").strip() or None
    observacao = adicionar_observacao(None, request.form.get("observacao", ""))

    valor_nota_raw = request.form.get("valor_nota", "").strip()
    valor_nota = normalizar_valor(valor_nota_raw) if valor_nota_raw else None

    valor_frete_raw = request.form.get("valor_frete", "").strip()
    valor_frete = normalizar_valor(valor_frete_raw) if valor_frete_raw else None

    data_embarque_raw = request.form.get("data_embarque", "").strip()
    data_embarque = None
    if data_embarque_raw:
        data_embarque_convertida = converter_data(data_embarque_raw)
        if not data_embarque_convertida:
            return erro_cadastro("Data de embarque inválida")
        data_embarque = data_embarque_raw

    if not fornecedor:
        return erro_cadastro("Fornecedor obrigatório")

    if not transportadora:
        return erro_cadastro("Transportadora obrigatória")

    if tipo_frete not in TIPOS_FRETE:
        return erro_cadastro("Tipo de frete inválido")

    if not responsavel:
        return erro_cadastro("Responsável obrigatório")

    if not email_valido(email):
        return erro_cadastro("Email inválido")

    data_pedido = converter_data(data_pedido_raw)
    if not data_pedido:
        return erro_cadastro("Data do pedido inválida")

    previsao_chegada = converter_data(previsao_raw)
    if not previsao_chegada:
        return erro_cadastro("Previsão de chegada inválida")

    if previsao_chegada < data_pedido:
        return erro_cadastro("Previsão de chegada não pode ser anterior à data do pedido")

    data_pedido_raw = data_pedido.isoformat()
    previsao_raw = previsao_chegada.isoformat()
    if data_embarque:
        data_embarque = converter_data(data_embarque).isoformat()

    arquivo = request.files.get("arquivo")
    if arquivo and arquivo.filename and not arquivo_upload_valido(arquivo):
        return erro_cadastro("Tipo ou conteúdo de arquivo não permitido")

    with ExitStack() as limpeza, conectar() as conn:
        arquivo_nome = _salvar_anexo(arquivo, limpeza)
        conn.execute("BEGIN IMMEDIATE")
        aviso, duplicado_id = _verificar_duplicidade(conn, numero_pedido)
        if aviso:
            return aviso

        cursor = conn.execute(
            """
            INSERT INTO pedidos(
                fornecedor, transportadora, tipo_frete,
                data_pedido, previsao_chegada,
                valor, responsavel, email, arquivo,
                entregue, deletado,
                vendedor, nota_fiscal, cte, data_embarque, observacao,
                valor_nota, valor_frete, numero_pedido
            )
            VALUES (?,?,?,?,?,?,?,?,?,0,0,?,?,?,?,?,?,?,?)
            """,
            (
                fornecedor,
                transportadora,
                tipo_frete,
                data_pedido_raw,
                previsao_raw,
                normalizar_valor(request.form.get("valor")),
                responsavel,
                email,
                arquivo_nome,
                vendedor,
                nota_fiscal,
                cte,
                data_embarque,
                observacao,
                valor_nota,
                valor_frete,
                numero_pedido,
            ),
        )
        
        pedido_id = cursor.lastrowid
        novo_pedido = conn.execute("SELECT * FROM pedidos WHERE id=?", (pedido_id,)).fetchone()
        detalhes = {"alteracoes": alteracoes({}, novo_pedido)}
        if duplicado_id is not None:
            detalhes["duplicidade_confirmada_com"] = duplicado_id
        registrar(conn, "pedido_criado", pedido_id, detalhes)
        conn.commit()
        limpeza.pop_all()
        

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"success": True})
    return redirect(url_for("pedidos.painel"))
    
# =========================================================
# EDITAR
# =========================================================

def _descartar_arquivo(caminho):
    try:
        os.remove(caminho)
    except FileNotFoundError:
        pass
    except OSError:
        logger.exception("Falha ao remover upload não confirmado")


@pedidos_bp.route("/editar/<int:id>", methods=["POST"])
@login_required
def editar(id):
    erro = validar_dados_comuns(request.form)
    if erro: return jsonify({"success": False, "error": erro}), 400

    fornecedor = request.form.get("fornecedor", "").strip()
    transportadora = request.form.get("transportadora", "").strip()
    tipo_frete = request.form.get("tipo_frete", "").strip()
    data_pedido = request.form.get("data_pedido", "").strip()
    previsao = request.form.get("previsao_chegada", "").strip()
    responsavel = request.form.get("responsavel", "").strip()
    email = request.form.get("email", "").strip()
    valor = normalizar_valor(request.form.get("valor"))

    # Novos campos — todos opcionais, não alteram nenhuma regra de
    # obrigatoriedade já existente.
    numero_pedido = request.form.get("numero_pedido", "").strip() or None
    vendedor = request.form.get("vendedor", "").strip() or None
    nota_fiscal = request.form.get("nota_fiscal", "").strip() or None
    cte = request.form.get("cte", "").strip() or None
    nova_observacao = request.form.get("nova_observacao", "").strip()

    valor_nota_raw = request.form.get("valor_nota", "").strip()
    valor_nota = normalizar_valor(valor_nota_raw) if valor_nota_raw else None

    valor_frete_raw = request.form.get("valor_frete", "").strip()
    valor_frete = normalizar_valor(valor_frete_raw) if valor_frete_raw else None

    data_embarque_raw = request.form.get("data_embarque", "").strip()
    data_embarque = None
    if data_embarque_raw:
        if not converter_data(data_embarque_raw):
            return jsonify(
                {"success": False, "error": "Data de embarque inválida"}
            )
        data_embarque = data_embarque_raw

    if not fornecedor:
        return jsonify({"success": False, "error": "Fornecedor obrigatório"})
    data_pedido_valida = converter_data(data_pedido)
    previsao_valida = converter_data(previsao)
    if not data_pedido_valida or not previsao_valida:
        return jsonify({"success": False, "error": "Informe datas válidas no formato DD-MM-AAAA."})
    if previsao_valida < data_pedido_valida:
        return jsonify({"success": False, "error": "A previsão não pode ser anterior à data do pedido."})
    data_pedido = data_pedido_valida.isoformat()
    previsao = previsao_valida.isoformat()
    if data_embarque:
        data_embarque = converter_data(data_embarque).isoformat()

    arquivo = request.files.get("arquivo")
    if arquivo and arquivo.filename and not arquivo_upload_valido(arquivo):
        return jsonify({"success": False, "error": "Tipo ou conteúdo de arquivo não permitido"}), 400

    with ExitStack() as limpeza, conectar() as conn:
        novo_arquivo = _salvar_anexo(arquivo, limpeza)
        conn.execute("BEGIN IMMEDIATE")
        pedido = conn.execute(
            "SELECT * FROM pedidos WHERE id=? AND deletado=0",
            (id,),
        ).fetchone()

        if not pedido:
            return jsonify({"success": False})

        aviso, duplicado_id = _verificar_duplicidade(conn, numero_pedido, pedido)
        if aviso:
            return aviso

        observacao = adicionar_observacao(
            pedido["observacao"],
            nova_observacao,
        )

        arquivo_antigo = pedido["arquivo"]
        arquivo_nome = novo_arquivo or arquivo_antigo
        prazo_alterado = converter_data(pedido["previsao_chegada"]) != previsao_valida
        if prazo_alterado:
            conn.execute("UPDATE pedidos SET email_alerta_enviado=0, email_atraso_enviado=0 WHERE id=?", (id,))
        conn.execute(
            """
            UPDATE pedidos
            SET
                fornecedor=?,
                transportadora=?,
                tipo_frete=?,
                data_pedido=?,
                previsao_chegada=?,
                valor=?,
                responsavel=?,
                email=?,
                vendedor=?,
                nota_fiscal=?,
                cte=?,
                data_embarque=?,
                observacao=?,
                valor_nota=?,
                valor_frete=?,
                arquivo=?,
                numero_pedido=?
            WHERE id=?
            """,
            (
                fornecedor,
                transportadora,
                tipo_frete,
                data_pedido,
                previsao,
                valor,
                responsavel,
                email,
                vendedor,
                nota_fiscal,
                cte,
                data_embarque,
                observacao,
                valor_nota,
                valor_frete,
                arquivo_nome,
                numero_pedido,
                id,
            ),
        )

        atualizado = conn.execute("SELECT * FROM pedidos WHERE id=?", (id,)).fetchone()
        diferencas = alteracoes(pedido, atualizado)
        if diferencas:
            detalhes = {"alteracoes": diferencas}
            if duplicado_id is not None:
                detalhes["duplicidade_confirmada_com"] = duplicado_id
            registrar(conn, "pedido_editado", id, detalhes)
        conn.commit()

        limpeza.pop_all()
        # Só remove o arquivo antigo do disco depois do commit ter dado
        # certo, e só quando ele foi de fato substituído — nunca apaga
        # o arquivo atual se nada novo foi enviado.
        if arquivo_nome != arquivo_antigo and arquivo_antigo:
            try:
                os.remove(os.path.join(UPLOAD_FOLDER, arquivo_antigo))
            except OSError as e:
                logger.warning(
                    "Não foi possível remover arquivo antigo | ID=%s | Arquivo=%s | Erro=%s",
                    id, arquivo_antigo, e,
                )


    return jsonify({"success": True})
    
# =========================================================
# OBTER PEDIDO
# =========================================================

@pedidos_bp.route("/pedido/<int:id>")
@login_required
def obter_pedido(id):
    with conectar() as conn:
        pedido = conn.execute(
            "SELECT * FROM pedidos WHERE id=? AND deletado=0",
            (id,),
        ).fetchone()

    if not pedido:
        return jsonify({"success": False})

    return jsonify(
        {
            "success": True,
            "pedido": formatar_pedido(pedido),
        }
    )


# =========================================================
# ENTREGAR
# =========================================================

@pedidos_bp.route("/entregar/<int:id>", methods=["POST"])
@login_required
def entregar(id):
    with conectar() as conn:
        conn.execute("BEGIN IMMEDIATE")
        pedido = conn.execute(
            "SELECT * FROM pedidos WHERE id=? AND deletado=0",
            (id,),
        ).fetchone()

        if not pedido:
            return jsonify({"success": False})

        pedido = dict(pedido)
        novo = 1 if int(pedido["entregue"] or 0) == 0 else 0

        conn.execute(
            "UPDATE pedidos SET entregue=?, data_entrega=?, email_entregue_enviado=0 WHERE id=?",
            (novo, datetime.now().date().isoformat() if novo else None, id),
        )
        registrar(conn, "entrega_marcada" if novo else "entrega_desfeita", id)
        conn.commit()

    if novo == 1 and NOTIFICACOES_ATIVAS:
        from services.notification_service import verificar_pedido
        try:
            verificar_pedido(id)
        except Exception:
            logger.exception("Erro ao notificar entrega | pedido_id=%s", id)

    return jsonify({
        "success": True,
        "entregue": bool(novo),
    })


# =========================================================
# APAGAR
# =========================================================

@pedidos_bp.route("/apagar/<int:id>", methods=["POST"])
@login_required
def apagar(id):
    with conectar() as conn:
        cursor = conn.execute("UPDATE pedidos SET deletado=1 WHERE id=? AND deletado=0", (id,))
        sucesso = cursor.rowcount > 0
        if sucesso: registrar(conn, "pedido_excluido", id)
        conn.commit()

    return jsonify({"success": sucesso})


# =========================================================
# LIXEIRA
# =========================================================

@pedidos_bp.route("/lixeira")
@login_required
def lixeira():
    return render_template("lixeira.html", pedidos=obter_pedidos(1))


# =========================================================
# RESTAURAR
# =========================================================

@pedidos_bp.route("/restaurar/<int:id>", methods=["POST"])
@login_required
def restaurar(id):
    with conectar() as conn:
        cursor = conn.execute(
            "UPDATE pedidos SET deletado=0 WHERE id=? AND deletado=1",
            (id,),
        )
        sucesso = cursor.rowcount > 0
        if sucesso: registrar(conn, "pedido_restaurado", id)
        conn.commit()

    return jsonify({"success": sucesso})


@pedidos_bp.route("/pedido/<int:id>/historico")
@perfil_required("admin", "gestor")
def historico_pedido(id):
    antes = request.args.get("antes", type=int)
    with conectar() as conn:
        if not conn.execute("SELECT 1 FROM pedidos WHERE id=?", (id,)).fetchone():
            return jsonify({"success": False, "error": "Pedido não encontrado"}), 404
        eventos = conn.execute("""SELECT id, ocorrido_em, ator, acao, resultado, detalhes
            FROM eventos_auditoria WHERE pedido_id=? AND (? IS NULL OR id < ?)
            ORDER BY id DESC LIMIT 51""", (id, antes, antes)).fetchall()
    registrar_acesso("auditoria_consultada", id, {"tipo": "historico_pedido"})
    import json
    itens = [dict(e) for e in eventos[:50]]
    for item in itens: item['detalhes'] = json.loads(item['detalhes'])
    return jsonify({'success': True, 'eventos': itens, 'proximo': itens[-1]['id'] if len(eventos) > 50 else None})


@pedidos_bp.route("/auditoria")
@perfil_required("admin", "gestor")
def auditoria():
    pedido = request.args.get("pedido", "").strip()
    ator = request.args.get("ator", "").strip()[:100]
    acao = request.args.get("acao", "").strip()[:100]
    de = request.args.get("de", "").strip()
    ate = request.args.get("ate", "").strip()
    cursor_data = request.args.get("cursor_data", "")[:40]
    cursor_fonte = request.args.get("cursor_fonte", "")
    cursor_id = request.args.get("cursor_id", type=int)
    condicoes, valores = ["1=1"], []
    if pedido:
        if not pedido.isdecimal() or len(pedido) > 19 or int(pedido) > 9223372036854775807:
            return render_template("auditoria.html", eventos=[], erro="Informe o ID numérico do pedido.", filtros=request.args, proximo=None)
        condicoes.append("pedido_id=?"); valores.append(int(pedido))
    for data_texto, operador in ((de, ">="), (ate, "<=")):
        if data_texto:
            try: data = datetime.strptime(data_texto, "%Y-%m-%d").date().isoformat()
            except ValueError: return render_template("auditoria.html", eventos=[], erro="Informe datas válidas.", filtros=request.args, proximo=None)
            condicoes.append("substr(ocorrido_em, 1, 10) " + operador + " ?"); valores.append(data)
    if ator: condicoes.append("ator=?"); valores.append(ator)
    if acao: condicoes.append("acao=?"); valores.append(acao)
    if cursor_data and cursor_fonte in ('pedidos', 'contas') and cursor_id and cursor_id > 0:
        condicoes.append("(ocorrido_em < ? OR (ocorrido_em = ? AND fonte < ?) OR (ocorrido_em = ? AND fonte = ? AND id < ?))")
        valores.extend([cursor_data, cursor_data, cursor_fonte, cursor_data, cursor_fonte, cursor_id])
    import json
    import login.login_database as banco_usuarios
    with conectar() as conn:
        conn.execute("ATTACH DATABASE ? AS contas", (banco_usuarios.DB_PATH,))
        consulta = """SELECT * FROM (
            SELECT id, ocorrido_em, ator, acao, pedido_id, resultado, origem, requisicao_id, detalhes, 'pedidos' AS fonte FROM eventos_auditoria
            UNION ALL
            SELECT id, ocorrido_em, ator, acao, NULL AS pedido_id, resultado, origem, requisicao_id, detalhes, 'contas' AS fonte FROM contas.eventos_contas
        ) WHERE """ + " AND ".join(condicoes) + " ORDER BY ocorrido_em DESC, fonte DESC, id DESC LIMIT 51"
        eventos = conn.execute(consulta, valores).fetchall()
    registrar_acesso("auditoria_consultada", detalhes={"tipo": "lista"})
    itens = [dict(e) for e in eventos[:50]]
    for item in itens: item['detalhes'] = json.loads(item['detalhes'])
    filtros = {'pedido': pedido, 'ator': ator, 'acao': acao, 'de': de, 'ate': ate}
    return render_template("auditoria.html", eventos=itens, erro=None, filtros=filtros, proximo={**filtros, 'cursor_data': itens[-1]['ocorrido_em'], 'cursor_fonte': itens[-1]['fonte'], 'cursor_id': itens[-1]['id']} if len(eventos) > 50 else None)


# =========================================================
# DOWNLOAD
# =========================================================

@pedidos_bp.route("/uploads/<path:filename>")
@login_required
def uploads(filename):
    resposta = send_from_directory(UPLOAD_FOLDER, filename)
    with conectar() as conn:
        pedidos = conn.execute("SELECT id FROM pedidos WHERE arquivo=? AND deletado=0", (filename,)).fetchall()
    for pedido in pedidos:
        registrar_acesso("anexo_acessado", pedido["id"])
    return resposta