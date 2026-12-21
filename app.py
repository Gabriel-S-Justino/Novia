import os
import sqlite3
from services.audit_queue import ocupado
import logging
import ipaddress
from datetime import timedelta
from datetime import datetime

from flask import Flask, abort, request, session, g, jsonify, render_template
from flask_wtf.csrf import CSRFError
from werkzeug.middleware.proxy_fix import ProxyFix

from config import MAX_CONTENT_LENGTH, SECRET_KEY
from helpers import formatar_data
from extensions import csrf, limiter
from login.login import login_bp
from routes.pedidos import pedidos_bp

# =========================================================
# APP
# =========================================================
app = Flask(__name__)
app.jinja_env.filters["data_br"] = formatar_data
logger = logging.getLogger(__name__)

# =========================================================
# CONFIGURAÇÕES
# =========================================================
app.secret_key = SECRET_KEY
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH


# =========================================================
# TRATAMENTO DE ERROS E CABEÇALHOS HTTP
# =========================================================
# Os endpoints de pedidos abaixo retornam JSON mesmo quando chamados
# por fetch() sem X-Requested-With ou Accept: application/json.
_ENDPOINTS_JSON = frozenset({
    "pedidos.editar",
    "pedidos.entregar",
    "pedidos.apagar",
    "pedidos.restaurar",
    "pedidos.obter_pedido",
    "pedidos.historico_pedido",
})


def _solicita_json():
    return (
        request.endpoint in _ENDPOINTS_JSON
        or request.is_json
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes["application/json"] > request.accept_mimetypes["text/html"]
    )


@app.errorhandler(sqlite3.OperationalError)
def erro_operacional(erro):
    if not ocupado(erro):
        logger.error("Erro operacional do banco", exc_info=True)
        return "Erro interno.", 500
    mensagem = "Banco ocupado. Tente novamente em instantes."
    resposta = jsonify(success=False, error=mensagem) if _solicita_json() else mensagem
    return resposta, 503, {"Retry-After": "2"}


@app.errorhandler(404)
def pagina_nao_encontrada(_erro):
    if _solicita_json():
        return jsonify(success=False, error="Recurso não encontrado."), 404
    return render_template("404.html"), 404


@app.errorhandler(CSRFError)
def erro_csrf(_erro):
    if _solicita_json():
        return jsonify(success=False, code="csrf_error", error="Não foi possível confirmar a segurança da solicitação. Atualize a página e tente novamente."), 400
    return render_template("csrf_error.html"), 400


@app.after_request
def adicionar_cabecalhos_de_seguranca(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()",
    )
    # As folhas de estilo atuais importam fontes do Google. Restringir
    # a exceção aos dois domínios necessários para não quebrar a interface.
    # Estilos e scripts inline legados ainda são permitidos; migrá-los
    # para arquivos externos/nonces é uma etapa posterior de endurecimento.
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; base-uri 'self'; form-action 'self'; "
        "frame-ancestors 'none'; object-src 'none'; img-src 'self' data:; "
        "font-src 'self' https://fonts.gstatic.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "script-src 'self' 'unsafe-inline'; connect-src 'self'",
    )
    return response


# =========================================================
# VERSÃO
# =========================================================
APP_VERSION = "9.1.1"


@app.context_processor
def inject_app_version():
    return {
        "app_version": APP_VERSION
    }

@app.context_processor
def inject_app_info():
    return {
        "app_version": APP_VERSION,
        "current_year": datetime.now().year,
        "pode_auditar": getattr(g, "usuario_atual", {}).get("perfil") in ("admin", "gestor"),
        "pode_gerenciar_usuarios": getattr(g, "usuario_atual", {}).get("perfil") == "admin",
    }
# =========================================================
# PROXY / SESSÃO
# =========================================================
# Defina ATRAS_DE_PROXY=true apenas quando a aplicação estiver
# atrás de um reverse proxy (Nginx, Apache, Cloudflare, etc.)
ATRAS_DE_PROXY = (
    os.getenv("ATRAS_DE_PROXY", "false")
    .strip()
    .lower()
    == "true"
)

if ATRAS_DE_PROXY:
    app.wsgi_app = ProxyFix(
        app.wsgi_app,
        x_for=1,
        x_proto=1,
    )

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = ATRAS_DE_PROXY
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(minutes=30)

# =========================================================
# EXTENSÕES DE SEGURANÇA (CSRF + rate limiting)
# =========================================================
csrf.init_app(app)
limiter.init_app(app)

# =========================================================
# SEGURANÇA
# =========================================================
@app.before_request
def bloquear_acessos_externos():
    try:
        ip_remoto = request.remote_addr
        if not ip_remoto:
            logger.warning("Requisição sem IP de origem.")
            abort(403)
        ip = ipaddress.ip_address(ip_remoto)
        if not (ip.is_private or ip.is_loopback):
            logger.warning(
                "Tentativa de acesso externo bloqueada | "
                "IP=%s | Método=%s | URL=%s",
                ip_remoto,
                request.method,
                request.url,
            )
            abort(403)
    except (ValueError, TypeError):
        logger.warning(
            "IP inválido recebido | IP=%s",
            request.remote_addr,
        )
        abort(403)


# =========================================================
# BLUEPRINTS
# =========================================================
app.register_blueprint(login_bp)
app.register_blueprint(pedidos_bp)

# =========================================================
# MAIN
# =========================================================
if __name__ == "__main__":
    # ATENÇÃO: debug=True nunca deve ir para produção — habilita o
    # debugger interativo do Werkzeug, que permite execução remota de
    # código caso a porta fique acessível. Controle isso por variável
    # de ambiente e mantenha False fora do desenvolvimento local.
    debug_mode = os.getenv("FLASK_DEBUG", "false").strip().lower() == "true"

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=debug_mode,
    )
