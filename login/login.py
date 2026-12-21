"""
login.py

Blueprint responsável pela autenticação da aplicação.

Correção aplicada neste review (ver relatório de code review):
- Sanitização do `username` antes de logar, para evitar log injection
  (um username contendo '\\r'/'\\n' podia forjar linhas de log falsas,
  já que o valor não passa por validação de formato antes deste ponto
  no fluxo de login).
"""

import logging
import os
from contextlib import closing
from functools import wraps

from flask import (
    Blueprint,
    abort,
    g,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from extensions import limiter
from auditoria import registrar_conta
from services.audit_queue import registrar_acesso
from .login_database import (
    cadastrar_conta, atualizar_conta, listar_usuarios, buscar_usuario_por_username, get_connection,
    init_db,
    segundos_restantes_bloqueio,
    validar_login,
)

logger = logging.getLogger(__name__)

login_bp = Blueprint(
    "login_bp",
    __name__,
    template_folder="templates",
)

# Cria a tabela de usuários caso ainda não exista
init_db()

# Limite defensivo para evitar payloads muito grandes vindos do form
MAX_INPUT_LEN = 256

# Chave de sessão que lembra QUAL usuário acabou de ser bloqueado neste
# navegador. É apenas uma dica de interface: permite que um F5 (GET, sem
# username) continue exibindo o contador. O tempo restante NUNCA vem daqui,
# é sempre recalculado a partir de `bloqueado_ate` no banco.
_SESSION_BLOQUEIO_KEY = "login_bloqueio_usuario"


def _sanitizar_para_log(valor: str) -> str:
    """Remove caracteres de quebra de linha antes de gravar em log.

    Evita log injection (CRLF injection): sem isso, um usuário poderia
    enviar um "username" contendo '\\r'/'\\n' para forjar linhas de log
    falsas e dificultar auditoria/forense.
    """
    if not valor:
        return valor
    return valor.replace("\r", "").replace("\n", "")



def login_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        username = session.get('usuario')
        if not username:
            flash('Você precisa fazer login para acessar esta página.', 'error')
            return redirect(url_for('login_bp.login'))
        usuario = buscar_usuario_por_username(username)
        if not usuario or not usuario['ativo'] or usuario['perfil'] not in ('admin', 'gestor', 'operador'):
            session.clear()
            flash('Sua conta não está disponível. Entre em contato com o administrador.', 'error')
            return redirect(url_for('login_bp.login'))
        g.usuario_atual = usuario
        return view_func(*args, **kwargs)
    return wrapper


def perfil_required(*perfis):
    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def wrapper(*args, **kwargs):
            if g.usuario_atual['perfil'] not in perfis:
                with closing(get_connection()) as conn:
                    registrar_conta(conn, 'acesso_negado', {'recurso': request.endpoint or 'desconhecido'}, resultado='falha')
                    conn.commit()
                abort(403)
            return view_func(*args, **kwargs)
        return wrapper
    return decorator

def auditar_autenticacao(acao, usuario, sucesso):
    # O banco de usuários é separado: registrar falhas sem impedir o login.
    try:
        registrar_acesso(acao, resultado="sucesso" if sucesso else "falha",
                         ator=_sanitizar_para_log(usuario)[:30] or "anonimo")
    except Exception:
        logger.exception("Falha ao registrar evento de autenticação")


@login_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per minute")
def login():
    """Tela de login."""

    if request.method == "POST":
        username = request.form.get("username", "").strip()[:MAX_INPUT_LEN]
        senha = request.form.get("senha", "")[:MAX_INPUT_LEN]

        sucesso, mensagem = validar_login(username, senha)
        auditar_autenticacao("login", username, sucesso)

        # Nunca logar a senha, mesmo truncada ou com erro.
        # Username sanitizado para evitar log injection (ver docstring
        # de _sanitizar_para_log).
        logger.info(
            "Tentativa de login | usuario=%s | sucesso=%s",
            _sanitizar_para_log(username),
            sucesso,
        )

        if sucesso:
            # Regenera a sessão no login para mitigar session fixation
            session.clear()
            session["usuario"] = username
            return redirect(url_for("pedidos.index"))

        # Se a falha deixou (ou já encontrou) a conta bloqueada, a tela mostra
        # o aviso de bloqueio com contador no lugar da mensagem de erro.
        # A decisão de bloquear continua em validar_login(); aqui só lemos.
        restante = segundos_restantes_bloqueio(username)
        if restante > 0:
            session[_SESSION_BLOQUEIO_KEY] = username
            return render_template(
                "login.html",
                username=username,
                bloqueio_segundos=restante,
            )

        session.pop(_SESSION_BLOQUEIO_KEY, None)
        flash(mensagem, "error")

        return render_template(
            "login.html",
            username=username,
        )

    # GET (ex.: F5 durante o bloqueio): retoma o contador com o tempo REAL
    # restante, calculado pelo banco, em vez de reiniciar os 15 minutos.
    username_bloqueado = session.get(_SESSION_BLOQUEIO_KEY)
    if username_bloqueado:
        restante = segundos_restantes_bloqueio(username_bloqueado)
        if restante > 0:
            return render_template(
                "login.html",
                username=username_bloqueado,
                bloqueio_segundos=restante,
            )
        session.pop(_SESSION_BLOQUEIO_KEY, None)

    return render_template("login.html")


@login_bp.route("/logout", methods=["POST"])
def logout():
    """Encerra a sessão do usuário."""

    if session.get("usuario"):
        auditar_autenticacao("logout", session["usuario"], True)
    session.clear()
    flash("Você saiu da sua conta.", "success")

    return redirect(url_for("login_bp.login"))


@login_bp.route("/usuarios")
@perfil_required('admin')
def usuarios():
    return render_template('usuarios.html', usuarios=listar_usuarios())


@login_bp.route("/cadastro", methods=["GET", "POST"])
@limiter.limit("10 per minute")
@perfil_required('admin')
def cadastro():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()[:MAX_INPUT_LEN]
        email = request.form.get('email', '').strip()[:MAX_INPUT_LEN] or None
        senha = request.form.get('senha', '')[:MAX_INPUT_LEN]
        perfil = request.form.get('perfil', '')
        if senha != request.form.get('confirmar_senha', '')[:MAX_INPUT_LEN]:
            with closing(get_connection()) as conn:
                registrar_conta(conn, 'cadastro_usuario_falhou', {'usuario': username[:30]}, resultado='falha')
                conn.commit()
            flash('As senhas não coincidem.', 'error')
        else:
            sucesso, mensagem = cadastrar_conta(username, senha, email, perfil)
            if sucesso:
                flash(mensagem, 'success')
                return redirect(url_for('login_bp.usuarios'))
            with closing(get_connection()) as conn:
                registrar_conta(conn, 'cadastro_usuario_falhou', {'usuario': username[:30]}, resultado='falha')
                conn.commit()
            flash(mensagem, 'error')
        return render_template('cadastro.html', username=username, email=email, perfil=perfil)
    return render_template('cadastro.html')


@login_bp.route('/usuarios/<int:usuario_id>/permissoes', methods=['POST'])
@perfil_required('admin')
def permissoes(usuario_id):
    perfil = request.form.get('perfil', '')
    ativo_raw = request.form.get('ativo', '')
    if ativo_raw not in ('0', '1'): abort(400)
    sucesso, mensagem = atualizar_conta(usuario_id, perfil, int(ativo_raw))
    flash(mensagem, 'success' if sucesso else 'error')
    return redirect(url_for('login_bp.usuarios'))
