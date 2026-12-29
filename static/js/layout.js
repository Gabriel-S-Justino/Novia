// Tratamento compartilhado de respostas assíncronas e sessão.
window.requestJson = async function requestJson(url, options = {}, fallback = "Não foi possível concluir a solicitação.") {
    let response;
    try {
        const headers = new Headers(options.headers || {});
        headers.set("Accept", "application/json");
        response = await fetch(url, { ...options, headers });
    } catch (_) {
        throw new Error("Não foi possível conectar ao servidor. Verifique sua conexão e tente novamente.");
    }
    if (response.redirected && new URL(response.url).pathname.endsWith("/login")) {
        throw new Error("Sua sessão expirou. Entre novamente para continuar.");
    }
    if (!(response.headers.get("content-type") || "").includes("application/json")) {
        throw new Error(fallback);
    }
    let data;
    try { data = await response.json(); } catch (_) { throw new Error(fallback); }
    if (!response.ok) {
        const error = new Error(typeof data?.error === "string" ? data.error : fallback);
        error.status = response.status;
        error.data = data;
        throw error;
    }
    return data;
};

document.querySelectorAll(".flash").forEach(elemento => {
    window.setTimeout(() => elemento.remove(), 7000);
});
