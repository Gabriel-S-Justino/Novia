"""Homologação E2E em Chromium, com servidor e bancos exclusivamente temporários."""
from datetime import date, timedelta
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = Path(os.environ.get("E2E_ARTIFACTS", ROOT / "artifacts" / "e2e")).resolve()
USERNAME = "qa_novia"
PASSWORD = "Homologacao123"


def porta_livre():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def aguardar_servidor(processo, base):
    limite = time.monotonic() + 30
    while time.monotonic() < limite:
        if processo.poll() is not None:
            raise RuntimeError("Servidor terminou; consulte server.log")
        try:
            with urlopen(base + "/static/css/errors.css", timeout=1) as resposta:
                if resposta.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.25)
    raise RuntimeError("Servidor não respondeu; consulte server.log")


def monitorar(contexto, problemas):
    contexto.add_init_script("""
        document.addEventListener("securitypolicyviolation", event => {
            console.error("CSP_VIOLATION " + event.effectiveDirective + " " + event.blockedURI);
        });
    """)
    def observar(pagina):
        pagina.on("pageerror", lambda erro: problemas.append("JavaScript: " + str(erro)))
        pagina.on("console", lambda msg: problemas.append(msg.text)
                   if msg.text.startswith("CSP_VIOLATION ") else None)
        pagina.on("response", lambda resp: problemas.append("HTTP " + str(resp.status) + ": " + resp.url)
                   if resp.status >= 500 and resp.url.startswith(BASE + "/") else None)
    contexto.on("page", observar)


def captura(pagina, nome):
    pagina.screenshot(path=str(ARTIFACTS / (nome + ".png")), full_page=True,
                     animations="disabled")


def login(pagina):
    pagina.goto(BASE + "/login")
    expect(pagina.locator("#login-form")).to_be_visible()
    captura(pagina, "01-login")
    pagina.locator("#username").fill(USERNAME)
    pagina.locator("#senha").fill(PASSWORD)
    pagina.locator("#toggle-password").click()
    expect(pagina.locator("#senha")).to_have_attribute("type", "text")
    pagina.locator("#toggle-password").click()
    expect(pagina.locator("#senha")).to_have_attribute("type", "password")
    pagina.locator("#login-submit").click()
    expect(pagina).to_have_url(re.compile(r"/dashboard$"))
    captura(pagina, "02-dashboard")


def verifica_404(pagina, nome):
    resposta = pagina.goto(BASE + "/rota-inexistente-e2e")
    assert resposta.status == 404
    expect(pagina.get_by_role("heading", name="Não encontramos essa página")).to_be_visible()
    expect(pagina.get_by_role("link", name="Ir para o painel")).to_have_attribute("href", "/painel")
    expect(pagina.get_by_role("link", name="Ir para o login")).to_have_attribute("href", "/login")
    cab = resposta.headers
    for nome_cab in ("content-security-policy", "x-frame-options", "x-content-type-options",
                     "referrer-policy", "permissions-policy"):
        assert cab.get(nome_cab), nome_cab
    assert cab["x-frame-options"] == "DENY"
    assert cab["x-content-type-options"] == "nosniff"
    captura(pagina, nome)


def consultar_pedido(contexto, pedido_id, ativo=True):
    # APIRequestContext compartilha cookies, mas suas respostas não dependem
    # do documento do navegador, que pode ser destruído por location.reload().
    resposta = contexto.request.get(BASE + "/pedido/" + pedido_id,
                                    headers={"Accept": "application/json"},
                                    max_redirects=0)
    assert resposta.status == 200, resposta.status
    dados = resposta.json()
    assert dados["success"] is ativo, dados
    return dados.get("pedido")


def preencher_pedido(pagina, numero, responsavel, vendedor):
    pagina.get_by_role("button", name="+ Novo pedido", exact=True).click()
    modal = pagina.locator("#modalPedidoNovo")
    expect(modal).to_be_visible()
    form = modal.locator("#formNovo")
    hoje = date.today()
    dados = {
        "numero_pedido": numero, "fornecedor": "Fornecedor QA " + numero,
        "responsavel": responsavel, "vendedor": vendedor,
        "email": "qa@example.invalid", "transportadora": "Transporte QA",
        "data_pedido": hoje.strftime("%d-%m-%Y"),
        "previsao_chegada": (hoje + timedelta(days=5)).strftime("%d-%m-%Y"),
        "valor": "150,00", "valor_nota": "100,00", "valor_frete": "10,00",
        "observacao": "Pedido fictício de homologação",
    }
    for campo, valor in dados.items():
        form.locator('[name="' + campo + '"]').fill(valor)
    form.locator('[name="tipo_frete"]').select_option("Rodoviário")
    expect(form.locator("#percentual_frete_novo")).to_have_value("10,00%")
    return form


def criar_pedido(pagina, numero, responsavel, vendedor, testar_anexo=False):
    form = preencher_pedido(pagina, numero, responsavel, vendedor)
    modal = pagina.locator("#modalPedidoNovo")
    if testar_anexo:
        form.locator('[name="arquivo"]').set_input_files({
            "name": "falso.pdf", "mimeType": "application/pdf", "buffer": b"nao e pdf"
        })
        with pagina.expect_response(lambda r: r.url.endswith("/salvar") and r.request.method == "POST") as evento:
            form.get_by_role("button", name="Salvar pedido", exact=True).click()
        assert evento.value.status == 400
        expect(form.locator(".form-feedback")).to_contain_text("arquivo não permitido")
        expect(modal).to_be_visible()
        captura(pagina, "03-upload-rejeitado")
        form.locator('[name="arquivo"]').set_input_files([])
    # Registrar as duas esperas antes do clique; a resposta POST pode
    # perder seu corpo no Chromium assim que a aplicação recarrega.
    with pagina.expect_navigation(wait_until="domcontentloaded"), pagina.expect_response(
        lambda r: r.url.endswith("/salvar") and r.request.method == "POST"
    ) as evento:
        form.get_by_role("button", name="Salvar pedido", exact=True).click()
    assert evento.value.status == 200, evento.value.status
    expect(modal).to_be_hidden()
    linha = pagina.locator(".order-row").filter(has_text="#" + numero)
    expect(linha).to_have_count(1)
    pedido_id = linha.get_attribute("id").removeprefix("linha-pedido-")
    pedido = consultar_pedido(pagina.context, pedido_id)
    assert str(pedido["numero_pedido"]) == numero
    assert pedido["responsavel"] == responsavel
    assert pedido["vendedor"] == vendedor
    assert float(pedido["valor"]) == 150.0


def verificar_duplicidade(pagina):
    linhas = pagina.locator(".order-row").filter(has_text="#QA-101")
    expect(linhas).to_have_count(1)
    form = preencher_pedido(pagina, "QA-101", "Equipe Oeste", "Vendedor C")
    form.locator('[name="arquivo"]').set_input_files({
        "name": "parcial.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 teste"
    })
    salvar = form.get_by_role("button", name="Salvar pedido", exact=True)
    aviso = pagina.get_by_role("dialog", name="Número de pedido já usado")
    voltar = aviso.get_by_role("button", name="Voltar e revisar")
    confirmar = aviso.get_by_role("button", name="Salvar mesmo assim")
    salvar.click()
    expect(voltar).to_be_focused()
    expect(aviso).to_contain_text("Fornecedor QA QA-101")
    captura(pagina, "13-confirmacao-duplicidade")
    voltar.click()
    expect(form.locator('[name="numero_pedido"]')).to_be_focused()
    expect(form.locator('[name="responsavel"]')).to_have_value("Equipe Oeste")
    expect(form.locator('[name="arquivo"]')).to_have_value(re.compile("parcial.pdf$"))
    salvar.click()
    with pagina.expect_navigation(wait_until="domcontentloaded"):
        confirmar.click()
    expect(linhas).to_have_count(2)

    linha = pagina.locator(".order-row").filter(has_text="#QA-202")
    linha.get_by_role("button", name="Editar", exact=True).click()
    edicao = pagina.locator("#formEditar")
    edicao.locator('[name="numero_pedido"]').fill("QA-101")
    alterar = edicao.get_by_role("button", name="Salvar alterações")
    alterar.click()
    expect(aviso).to_be_visible()
    pagina.keyboard.press("Escape")
    expect(aviso).to_be_hidden()
    expect(edicao.locator('[name="numero_pedido"]')).to_be_focused()
    expect(linha).to_have_count(1)
    alterar.click()
    with pagina.expect_navigation(wait_until="domcontentloaded"):
        confirmar.click()
    expect(linhas).to_have_count(3)
    expect(linha).to_have_count(0)


def fluxo_desktop(pagina, contexto):
    verifica_404(pagina, "00-404-sem-sessao")
    login(pagina)
    pagina.locator('.sidebar-nav a[href="/painel"]').click()
    expect(pagina).to_have_url(re.compile(r"/painel$"))
    criar_pedido(pagina, "QA-101", "Equipe Norte", "Vendedor A", testar_anexo=True)
    criar_pedido(pagina, "QA-202", "Equipe Sul", "Vendedor B")
    captura(pagina, "04-painel")
    for campo, valor in (("responsavel", "Equipe Norte"), ("vendedor", "Vendedor A")):
        pagina.goto(BASE + "/painel")
        pagina.locator("#filtro_" + campo).fill(valor)
        with pagina.expect_navigation(wait_until="domcontentloaded"):
            pagina.get_by_role("button", name="Aplicar filtros").click()
        expect(pagina.locator(".orders-table")).to_contain_text("#QA-101")
        expect(pagina.locator(".orders-table")).not_to_contain_text("#QA-202")
        expect(pagina.locator("#filtro_" + campo)).to_have_value(valor)
    captura(pagina, "05-filtro")
    linha = pagina.locator(".order-row").filter(has_text="#QA-101")
    pedido_id = linha.get_attribute("id").removeprefix("linha-pedido-")
    linha.get_by_role("button", name="Ver", exact=True).click()
    expect(pagina.locator("#visualizarConteudo")).to_contain_text("Equipe Norte")
    captura(pagina, "06-detalhes")
    pagina.keyboard.press("Escape")
    expect(pagina.locator("#modalVisualizar")).to_be_hidden()
    linha.get_by_role("button", name="Editar", exact=True).click()
    form = pagina.locator("#formEditar")
    expect(form).to_be_visible()
    expect(form.locator('[name="observacao"]')).to_have_attribute("readonly", "")
    form.locator('[name="nova_observacao"]').fill("Observação adicional QA")
    with pagina.expect_navigation(wait_until="domcontentloaded"), pagina.expect_response(
        lambda r: r.url.endswith("/editar/" + pedido_id) and r.request.method == "POST"
    ) as evento:
        form.get_by_role("button", name="Salvar alterações").click()
    assert evento.value.status == 200, evento.value.status
    expect(pagina.locator("#modalEditar")).to_be_hidden()
    pedido = consultar_pedido(contexto, pedido_id)
    assert "Pedido fictício de homologação" in pedido["observacao"]
    assert "Observação adicional QA" in pedido["observacao"]
    linha.get_by_role("button", name="Ver", exact=True).click()
    expect(pagina.locator("#visualizarConteudo")).to_contain_text("Observação adicional QA")
    pagina.keyboard.press("Escape")
    expect(pagina.locator("#modalVisualizar")).to_be_hidden()
    # Erros intencionais: preservar JSON/400, sem desativar a proteção.
    resposta = contexto.request.post(BASE + "/editar/" + pedido_id,
                                    headers={"Accept": "application/json"})
    assert resposta.status == 400 and resposta.json()["code"] == "csrf_error"
    pagina.evaluate("""() => {
        const form = document.createElement('form');
        form.method = 'POST'; form.action = '/logout';
        document.body.append(form); form.submit();
    }""")
    expect(pagina.get_by_role("heading", name="Sua sessão de segurança precisa ser renovada")).to_be_visible()
    captura(pagina, "07-csrf")
    pagina.get_by_role("link", name="Voltar ao sistema").click()
    expect(pagina).to_have_url(re.compile(r"/painel$"))
    linha = pagina.locator(".order-row").filter(has_text="#QA-101")
    with pagina.expect_navigation(wait_until="domcontentloaded"), pagina.expect_response(
        lambda r: r.url.endswith("/entregar/" + pedido_id) and r.request.method == "POST"
    ) as evento:
        linha.locator("label.switch").click()
    assert evento.value.status == 200, evento.value.status
    expect(linha).to_contain_text("Entregue")
    assert int(consultar_pedido(contexto, pedido_id)["entregue"]) == 1
    pagina.once("dialog", lambda d: d.accept())
    with pagina.expect_navigation(wait_until="domcontentloaded"), pagina.expect_response(
        lambda r: r.url.endswith("/apagar/" + pedido_id) and r.request.method == "POST"
    ) as evento:
        linha.get_by_role("button", name="Excluir", exact=True).click()
    assert evento.value.status == 200, evento.value.status
    expect(linha).to_have_count(0)
    consultar_pedido(contexto, pedido_id, ativo=False)
    pagina.locator('.sidebar-nav a[href="/lixeira"]').click()
    linha_lixeira = pagina.locator("tbody tr").filter(has_text="Fornecedor QA QA-101")
    expect(linha_lixeira).to_be_visible()
    captura(pagina, "08-lixeira")
    pagina.once("dialog", lambda d: d.accept())
    with pagina.expect_response(
        lambda r: r.url.endswith("/restaurar/" + pedido_id) and r.request.method == "POST"
    ) as evento:
        linha_lixeira.get_by_role("button", name="Restaurar").click()
    assert evento.value.status == 200, evento.value.status
    expect(linha_lixeira).to_have_count(0)
    pedido = consultar_pedido(contexto, pedido_id)
    assert int(pedido["entregue"]) == 1
    pagina.reload(wait_until="domcontentloaded")
    expect(linha_lixeira).to_have_count(0)
    pagina.locator('.sidebar-nav a[href="/auditoria"]').click()
    expect(pagina.get_by_role("heading", name=re.compile("Auditoria"))).to_be_visible()
    captura(pagina, "09-auditoria")
    pagina.locator('.sidebar-nav a[href="/usuarios"]').click()
    expect(pagina.get_by_role("heading", name=re.compile("Usuários e permissões"))).to_be_visible()
    captura(pagina, "10-usuarios")
    verifica_404(pagina, "11-404-autenticado")
    pagina.get_by_role("link", name="Ir para o painel").click()
    expect(pagina.locator(".orders-table")).to_contain_text("#QA-101")
    verificar_duplicidade(pagina)
    pagina.get_by_role("button", name="Sair", exact=True).click()
    expect(pagina).to_have_url(re.compile(r"/login$"))
    assert contexto.request.get(BASE + "/painel", max_redirects=0).status == 302


def executar_browser():
    problemas = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        contexto = browser.new_context(viewport={"width": 1440, "height": 900},
                                      locale="pt-BR", reduced_motion="reduce")
        monitorar(contexto, problemas)
        pagina = contexto.new_page()
        try:
            fluxo_desktop(pagina, contexto)
        except Exception:
            captura(pagina, "falha-desktop")
            raise
        finally:
            contexto.close()
        mobile = browser.new_context(viewport={"width": 390, "height": 844},
                                    device_scale_factor=1, is_mobile=True, has_touch=True,
                                    locale="pt-BR", reduced_motion="reduce")
        monitorar(mobile, problemas)
        pagina = mobile.new_page()
        try:
            verifica_404(pagina, "12-404-mobile")
            assert pagina.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        except Exception:
            captura(pagina, "falha-mobile")
            raise
        finally:
            mobile.close()
            browser.close()
    assert not problemas, "\n".join(problemas)
    print("Homologação E2E concluída: fluxos desktop, 404 mobile e CSP sem violações detectadas.")


if __name__ == "__main__":
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="novia-e2e-") as pasta:
        raiz = Path(pasta)
        porta = porta_livre()
        BASE = f"http://127.0.0.1:{porta}"
        env = os.environ.copy()
        env.update(SECRET_KEY=os.urandom(32).hex(), DATABASE=str(raiz / "pedidos.db"),
                   USERS_DATABASE=str(raiz / "usuarios.db"), UPLOAD_FOLDER=str(raiz / "uploads"),
                   LOG_FOLDER=str(raiz / "logs"), SMTP_USER="qa@example.invalid", SMTP_PASSWORD="ficticia",
                   NOTIFICACOES_ATIVAS="false", RATELIMIT_STORAGE_URI="memory://",
                   SERVER_HOST="127.0.0.1", SERVER_PORT=str(porta),
                   ATRAS_DE_PROXY="false", FLASK_DEBUG="false", APP_BASE_URL=BASE)
        subprocess.run([sys.executable, "-c",
                        "from login.login_database import init_db, criar_admin_inicial; "
                        "init_db(); ok, mensagem = criar_admin_inicial('qa_novia', 'Homologacao123'); "
                        "assert ok, mensagem"], cwd=ROOT, env=env, check=True)
        with (ARTIFACTS / "server.log").open("w", encoding="utf-8") as log:
            processo = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env,
                                        stdout=log, stderr=subprocess.STDOUT)
            try:
                aguardar_servidor(processo, BASE)
                executar_browser()
            finally:
                processo.terminate()
                try:
                    processo.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    processo.kill()
                    processo.wait()
