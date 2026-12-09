// Campo "Processo" com busca: cole o número (com ou sem pontuação) ou digite cliente/título.
(() => {
  const iniciar = (caixa) => {
    const oculto = caixa.querySelector("[data-proc-id]");
    const texto = caixa.querySelector("[data-proc-texto]");
    const lista = caixa.querySelector("[data-proc-lista]");
    const info = caixa.querySelector("[data-proc-info]");
    let itens = [];
    let ativo = -1;
    let temporizador = null;
    let ultimaBusca = "";

    const avisar = (html, classe = "") => {
      info.className = `proc-busca-info ${classe}`.trim();
      info.innerHTML = html;
    };
    const escapar = (valor) => String(valor || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
    const fechar = () => { lista.hidden = true; ativo = -1; };

    const escolher = (item) => {
      oculto.value = item.id;
      texto.value = `${item.numero} · ${item.titulo}`;
      avisar(`✓ ${escapar([item.cliente, item.tribunal].filter(Boolean).join(" · ") || item.titulo)}`, "is-ok");
      fechar();
    };

    const desenhar = () => {
      lista.innerHTML = itens.map((item, i) => `
        <button type="button" class="proc-busca-item${i === ativo ? " is-ativo" : ""}" role="option" data-i="${i}">
          <strong class="num">${escapar(item.numero)}</strong>
          <span>${escapar(item.titulo)}</span>
          <small>${escapar([item.cliente, item.tribunal].filter(Boolean).join(" · "))}</small>
        </button>`).join("");
      lista.hidden = !itens.length;
    };

    const buscar = async () => {
      const q = texto.value.trim();
      if (q === ultimaBusca) return;
      ultimaBusca = q;
      if (q.length < 3) { itens = []; desenhar(); avisar(""); return; }
      try {
        const resposta = await fetch(`${caixa.dataset.url}?q=${encodeURIComponent(q)}`, { headers: { "X-Requested-With": "fetch" } });
        const dados = await resposta.json();
        if (texto.value.trim() !== q) return; // a pessoa continuou digitando
        itens = dados.resultados || [];
        if (dados.exato && itens.length === 1) { escolher(itens[0]); return; }
        ativo = itens.length ? 0 : -1;
        desenhar();
        if (dados.numero && !itens.length) {
          avisar(
            `O processo <strong class="num">${escapar(dados.numero)}</strong> não está cadastrado.` +
            (dados.cadastrar ? ` <a class="text-link" href="${escapar(dados.cadastrar)}" target="_blank" rel="noopener">Cadastrar agora ↗</a>` : ""),
            "is-erro",
          );
        } else if (!itens.length) {
          avisar("Nenhum processo encontrado.", "is-erro");
        } else {
          avisar(`${itens.length} processo${itens.length > 1 ? "s" : ""}: escolha na lista.`);
        }
      } catch (erro) {
        avisar("Não foi possível buscar agora. Tente de novo.", "is-erro");
      }
    };

    texto.addEventListener("input", () => {
      oculto.value = "";
      window.clearTimeout(temporizador);
      temporizador = window.setTimeout(buscar, 250);
    });
    texto.addEventListener("paste", () => window.setTimeout(buscar, 0)); // número colado: busca na hora
    texto.addEventListener("keydown", (evento) => {
      if (lista.hidden) return;
      if (evento.key === "ArrowDown" || evento.key === "ArrowUp") {
        evento.preventDefault();
        ativo = (ativo + (evento.key === "ArrowDown" ? 1 : -1) + itens.length) % itens.length;
        desenhar();
      } else if (evento.key === "Enter" && itens[ativo]) {
        evento.preventDefault();
        escolher(itens[ativo]);
      } else if (evento.key === "Escape") {
        fechar();
      }
    });
    lista.addEventListener("mousedown", (evento) => {
      const botao = evento.target.closest("[data-i]");
      if (!botao) return;
      evento.preventDefault();
      escolher(itens[Number(botao.dataset.i)]);
    });
    texto.addEventListener("blur", () => window.setTimeout(fechar, 150));
  };

  const ligar = () => document.querySelectorAll("[data-proc-busca]:not([data-proc-ligado])").forEach((caixa) => {
    caixa.dataset.procLigado = "1";
    iniciar(caixa);
  });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ligar);
  else ligar();
})();
