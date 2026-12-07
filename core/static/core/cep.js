// Consulta de CEP: em qualquer campo com data-cep-url, ao digitar os 8 dígitos
// busca o endereço na base nacional (pelo servidor) e preenche os campos
// indicados em data-cep-campos, ex.: {"logradouro": "id_endereco", "cidade": "id_cidade"}.
(() => {
    const iniciar = (campoCep) => {
        let mapa;
        try {
            mapa = JSON.parse(campoCep.dataset.cepCampos || "{}");
        } catch (erro) {
            return;
        }
        const status = document.createElement("span");
        status.className = "helptext cep-status";
        status.setAttribute("role", "status");
        status.setAttribute("aria-live", "polite");
        campoCep.insertAdjacentElement("afterend", status);

        // Guarda o que o próprio sistema preencheu: se o CEP mudar, esses valores podem ser trocados.
        const preenchidos = {};
        let ultimo = campoCep.value.replace(/\D/g, "");
        // Cadastro já salvo: se o CEP for trocado, o endereço que veio com o CEP antigo também é trocado.
        if (ultimo) {
            Object.values(mapa).forEach((id) => {
                const campo = document.getElementById(id);
                if (campo && campo.value.trim()) preenchidos[id] = campo.value.trim();
            });
        }
        let consultado = "";
        let controlador = null;

        const aviso = (texto, tipo) => {
            status.textContent = texto;
            status.dataset.tipo = tipo || "";
        };

        const buscar = async () => {
            const digitos = campoCep.value.replace(/\D/g, "");
            if (digitos.length !== 8) {
                if (digitos.length > 0 && document.activeElement !== campoCep) aviso("O CEP tem 8 dígitos.", "erro");
                return;
            }
            campoCep.value = `${digitos.slice(0, 5)}-${digitos.slice(5)}`;
            if (digitos === consultado) return;
            consultado = digitos;
            const mudou = digitos !== ultimo;
            ultimo = digitos;
            if (controlador) controlador.abort();
            controlador = new AbortController();
            aviso("Buscando endereço…", "carregando");
            try {
                const resposta = await fetch(campoCep.dataset.cepUrl.replace("00000000", digitos), {
                    headers: { Accept: "application/json" },
                    signal: controlador.signal,
                });
                const dados = await resposta.json();
                if (!resposta.ok) {
                    if (resposta.status >= 500) consultado = "";
                    aviso(dados.erro || "Não foi possível consultar o CEP.", "erro");
                    return;
                }
                let alterados = 0;
                Object.entries(mapa).forEach(([chave, id]) => {
                    const campo = document.getElementById(id);
                    const valor = dados[chave];
                    if (!campo || !valor) return;
                    const atual = campo.value.trim();
                    // Preenche vazios; troca só o que o sistema preencheu antes, se o CEP mudou.
                    if (!atual || (mudou && preenchidos[id] !== undefined && atual === preenchidos[id])) {
                        let novo = valor;
                        if (campo.dataset.cepSufixo !== undefined) novo = `${valor}${campo.dataset.cepSufixo}`;
                        if (campo.tagName === "SELECT" && ![...campo.options].some((opcao) => opcao.value === novo)) return;
                        campo.value = novo;
                        preenchidos[id] = novo.trim();
                        campo.dispatchEvent(new Event("change", { bubbles: true }));
                        alterados += 1;
                    }
                });
                aviso(
                    alterados
                        ? `Endereço preenchido: ${[dados.cidade, dados.uf].filter(Boolean).join("/")}. Confira o número e o complemento.`
                        : `CEP de ${[dados.cidade, dados.uf].filter(Boolean).join("/")}. Os campos já preenchidos foram mantidos.`,
                    "ok",
                );
                const foco = campoCep.dataset.cepFoco && document.getElementById(campoCep.dataset.cepFoco);
                if (alterados && foco) foco.focus();
            } catch (erro) {
                if (erro.name === "AbortError") return;
                consultado = "";
                aviso("Não foi possível consultar o CEP agora. Preencha o endereço manualmente.", "erro");
            }
        };

        campoCep.addEventListener("input", () => {
            if (campoCep.value.replace(/\D/g, "").length === 8) buscar();
            else aviso("", "");
        });
        campoCep.addEventListener("blur", buscar);
    };

    document.querySelectorAll("[data-cep-url]").forEach(iniciar);
})();
