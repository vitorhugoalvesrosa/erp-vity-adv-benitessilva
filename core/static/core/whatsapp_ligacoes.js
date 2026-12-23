/* Ligações pelo WhatsApp, em qualquer tela do ERP.
 *
 * - Avisa quando uma ligação chega (consulta o ERP a cada poucos segundos).
 * - Pelo QR code: a voz fica no celular; o aviso leva à conversa.
 * - Pela API oficial da Meta com as ligações ligadas: atende, recusa e liga direto pelo
 *   navegador (WebRTC). O ERP só repassa o SDP para a Meta.
 */
(() => {
    const camada = document.querySelector("[data-ligacoes]");
    if (!camada || !window.fetch) return;

    const INTERVALO = 5000;
    const ICE = [{ urls: "stun:stun.l.google.com:19302" }];
    const dispensadas = new Set();
    let emLigacao = null; // { id, pc, fluxo, audio, estadoUrl, encerrarUrl, anotarUrl, inicio }
    let avisoAtual = null;
    let toque = null;
    let consultando = false;

    const csrf = camada.dataset.csrf;
    const postar = async (url, dados) => {
        const resposta = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": csrf, "X-Requested-With": "fetch" },
            body: JSON.stringify(dados || {}),
        });
        const corpo = await resposta.json().catch(() => ({}));
        if (!resposta.ok) throw new Error(corpo.erro || "O WhatsApp recusou o pedido.");
        return corpo;
    };
    const tempo = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
    const icone = (caminho) => {
        const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        svg.setAttribute("viewBox", "0 0 24 24");
        svg.setAttribute("class", "icon");
        svg.setAttribute("aria-hidden", "true");
        svg.setAttribute("fill", "none");
        svg.setAttribute("stroke", "currentColor");
        svg.setAttribute("stroke-width", "2");
        svg.setAttribute("stroke-linecap", "round");
        svg.setAttribute("stroke-linejoin", "round");
        caminho.split("|").forEach((d) => {
            const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
            path.setAttribute("d", d);
            svg.appendChild(path);
        });
        return svg;
    };
    const TELEFONE = "M22 16.9v3a2 2 0 0 1-2.2 2A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L8 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2z";
    const DESLIGAR = "M3 15.5c5-4.7 13-4.7 18 0l-2.3 2.3-3.4-1.7v-2.6a12 12 0 0 0-6.6 0v2.6l-3.4 1.7z";
    const FECHAR = "M18 6 6 18|M6 6l12 12";
    const MUDO = "m2 2 20 20|M9 9v2a3 3 0 0 0 5.1 2.1|M15 9.3V6a3 3 0 0 0-5.9-.7|M19 11a7 7 0 0 1-1.2 3.9|M5 11a7 7 0 0 0 11.5 5.4|M12 18v3";
    const elemento = (tag, classe, texto) => {
        const el = document.createElement(tag);
        if (classe) el.className = classe;
        if (texto) el.textContent = texto;
        return el;
    };
    const botao = (classe, rotulo, caminho, acao) => {
        const b = elemento("button", `wa-call-action ${classe}`);
        b.type = "button";
        b.setAttribute("aria-label", rotulo);
        b.appendChild(icone(caminho));
        b.appendChild(elemento("span", "", rotulo));
        b.addEventListener("click", acao);
        return b;
    };

    // --- Toque (som curto, se o navegador deixar) -------------------------------------
    const tocar = () => {
        if (toque) return;
        try {
            const Contexto = window.AudioContext || window.webkitAudioContext;
            const ctx = new Contexto();
            const bip = () => {
                [0, 0.35].forEach((atraso) => {
                    const osc = ctx.createOscillator();
                    const ganho = ctx.createGain();
                    osc.frequency.value = 880;
                    ganho.gain.setValueAtTime(0.0001, ctx.currentTime + atraso);
                    ganho.gain.exponentialRampToValueAtTime(0.15, ctx.currentTime + atraso + 0.02);
                    ganho.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + atraso + 0.25);
                    osc.connect(ganho).connect(ctx.destination);
                    osc.start(ctx.currentTime + atraso);
                    osc.stop(ctx.currentTime + atraso + 0.3);
                });
            };
            bip();
            toque = { ctx, intervalo: window.setInterval(bip, 2500) };
        } catch (erro) {
            toque = null;
        }
    };
    const pararToque = () => {
        if (!toque) return;
        window.clearInterval(toque.intervalo);
        toque.ctx.close().catch(() => {});
        toque = null;
    };

    // --- Aviso de ligação chegando ----------------------------------------------------
    const fecharAviso = () => {
        pararToque();
        if (avisoAtual) avisoAtual.el.remove();
        avisoAtual = null;
    };

    const mostrarAviso = (ligacao) => {
        if (avisoAtual && avisoAtual.id === ligacao.id) return;
        fecharAviso();
        const card = elemento("section", "wa-call-toast");
        card.setAttribute("role", "alertdialog");
        card.setAttribute("aria-label", `Ligação de ${ligacao.nome}`);
        const topo = elemento("p", "wa-call-toast-kind");
        topo.appendChild(elemento("span", "wa-dot"));
        topo.appendChild(document.createTextNode(ligacao.video ? "Ligação de vídeo pelo WhatsApp" : "Ligação de voz pelo WhatsApp"));
        card.appendChild(topo);
        card.appendChild(elemento("strong", "wa-call-toast-name", ligacao.nome));
        card.appendChild(elemento("span", "wa-call-toast-phone num", ligacao.telefone));
        const acoes = elemento("div", "wa-call-toast-actions");
        if (ligacao.voz && camada.dataset.atender === "1") {
            acoes.appendChild(botao("is-danger", "Recusar", FECHAR, () => recusar(ligacao)));
            acoes.appendChild(botao("is-success", "Atender", TELEFONE, () => atender(ligacao)));
        } else {
            card.appendChild(elemento("p", "wa-call-toast-hint", "Atenda no celular do escritório. A ligação fica registrada na conversa."));
        }
        const rodape = elemento("div", "wa-call-toast-links");
        const abrir = elemento("a", "text-link", "Abrir a conversa");
        abrir.href = ligacao.conversa_url;
        rodape.appendChild(abrir);
        const dispensar = elemento("button", "text-link", "Dispensar aviso");
        dispensar.type = "button";
        dispensar.addEventListener("click", () => { dispensadas.add(ligacao.id); fecharAviso(); });
        rodape.appendChild(dispensar);
        if (acoes.childElementCount) card.appendChild(acoes);
        card.appendChild(rodape);
        camada.appendChild(card);
        avisoAtual = { id: ligacao.id, el: card };
        tocar();
    };

    const consultar = async () => {
        if (consultando || document.hidden || emLigacao) return;
        consultando = true;
        try {
            const resposta = await fetch(camada.dataset.url, { headers: { "X-Requested-With": "fetch" } });
            if (!resposta.ok) return;
            const dados = await resposta.json();
            const ligacao = (dados.ligacoes || []).find((item) => !dispensadas.has(item.id));
            if (ligacao) mostrarAviso(ligacao);
            else fecharAviso();
        } catch (erro) {
            // Sem conexão: tenta no próximo ciclo.
        } finally {
            consultando = false;
        }
    };
    window.setInterval(consultar, INTERVALO);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) consultar(); });
    consultar();

    // --- Voz pelo navegador (API oficial da Meta) ---------------------------------------
    const prepararMidia = async () => {
        const fluxo = await navigator.mediaDevices.getUserMedia({ audio: true });
        const pc = new RTCPeerConnection({ iceServers: ICE });
        fluxo.getTracks().forEach((faixa) => pc.addTrack(faixa, fluxo));
        const audio = new Audio();
        audio.autoplay = true;
        pc.addEventListener("track", (evento) => {
            audio.srcObject = evento.streams[0];
            audio.play().catch(() => {});
        });
        return { fluxo, pc, audio };
    };
    const esperarCandidatos = (pc) => new Promise((pronto) => {
        // A Meta não recebe candidatos depois: o SDP vai completo.
        if (pc.iceGatheringState === "complete") return pronto();
        const limite = window.setTimeout(pronto, 3000);
        pc.addEventListener("icegatheringstatechange", () => {
            if (pc.iceGatheringState === "complete") { window.clearTimeout(limite); pronto(); }
        });
    });
    const liberarMidia = (sessao) => {
        if (!sessao) return;
        try { sessao.pc.close(); } catch (erro) {}
        sessao.fluxo.getTracks().forEach((faixa) => faixa.stop());
        sessao.audio.srcObject = null;
    };

    const painelLigacao = (nome, situacao) => {
        const painel = elemento("section", "wa-call-live");
        painel.setAttribute("aria-label", `Ligação com ${nome}`);
        painel.appendChild(elemento("span", "wa-call-live-kind", situacao));
        painel.appendChild(elemento("strong", "wa-call-live-name", nome));
        const relogio = elemento("span", "wa-call-live-time num", "00:00");
        painel.appendChild(relogio);
        const erro = elemento("p", "wa-call-live-error");
        erro.hidden = true;
        const nota = elemento("textarea", "form-control wa-call-live-note");
        nota.rows = 2;
        nota.placeholder = "Anotação da ligação (fica no histórico)";
        nota.setAttribute("aria-label", "Anotação da ligação");
        nota.hidden = true;
        const acoes = elemento("div", "wa-call-toast-actions");
        const mudo = botao("is-muted", "Mudo", MUDO, () => {
            if (!emLigacao) return;
            const ligado = !mudo.classList.toggle("is-on");
            emLigacao.fluxo.getAudioTracks().forEach((faixa) => { faixa.enabled = ligado; });
            mudo.setAttribute("aria-pressed", ligado ? "false" : "true");
        });
        mudo.setAttribute("aria-pressed", "false");
        const anotar = botao("is-muted", "Anotar", "M12 20h9|M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z", () => {
            nota.hidden = !nota.hidden;
            if (!nota.hidden) nota.focus();
        });
        const desligar = botao("is-danger", "Desligar", DESLIGAR, () => encerrar());
        acoes.append(mudo, desligar, anotar);
        painel.append(acoes, nota, erro);
        camada.appendChild(painel);
        return { painel, relogio, erro, nota, situacao: painel.querySelector(".wa-call-live-kind") };
    };

    const mostrarErro = (tela, mensagem) => {
        tela.erro.textContent = mensagem;
        tela.erro.hidden = false;
    };

    const acompanhar = () => {
        const sessao = emLigacao;
        if (!sessao) return;
        let respostaAplicada = false;
        const ciclo = async () => {
            if (emLigacao !== sessao) return;
            try {
                const resposta = await fetch(sessao.estadoUrl, { headers: { "X-Requested-With": "fetch" } });
                const estado = await resposta.json();
                if (estado.sdp_resposta && !respostaAplicada && sessao.pc.signalingState === "have-local-offer") {
                    respostaAplicada = true;
                    await sessao.pc.setRemoteDescription({ type: "answer", sdp: estado.sdp_resposta });
                }
                if (estado.status === "em_andamento" && !sessao.inicio) {
                    sessao.inicio = Date.now();
                    sessao.tela.situacao.textContent = "Em ligação com";
                }
                if (estado.finalizada) {
                    finalizar(estado.descricao);
                    return;
                }
            } catch (erro) {
                // tenta de novo
            }
            window.setTimeout(ciclo, 2000);
        };
        ciclo();
        sessao.relogioIntervalo = window.setInterval(() => {
            if (sessao.inicio) sessao.tela.relogio.textContent = tempo((Date.now() - sessao.inicio) / 1000);
        }, 500);
    };

    const finalizar = async (descricao) => {
        const sessao = emLigacao;
        if (!sessao) return;
        emLigacao = null;
        window.clearInterval(sessao.relogioIntervalo);
        liberarMidia(sessao);
        const anotacao = sessao.tela.nota.value.trim();
        if (anotacao && sessao.anotarUrl) {
            const dados = new FormData();
            dados.append("anotacao", anotacao);
            dados.append("csrfmiddlewaretoken", csrf);
            fetch(sessao.anotarUrl, { method: "POST", body: dados, headers: { "X-Requested-With": "fetch" } }).catch(() => {});
        }
        sessao.tela.situacao.textContent = descricao || "Ligação encerrada";
        window.setTimeout(() => sessao.tela.painel.remove(), 4000);
    };

    const encerrar = async () => {
        const sessao = emLigacao;
        if (!sessao) return;
        try {
            const estado = await postar(sessao.encerrarUrl);
            finalizar(estado.descricao);
        } catch (erro) {
            finalizar("Ligação encerrada");
        }
    };

    const atender = async (ligacao) => {
        fecharAviso();
        const tela = painelLigacao(ligacao.nome, "Conectando…");
        let midia = null;
        try {
            midia = await prepararMidia();
            await midia.pc.setRemoteDescription({ type: "offer", sdp: ligacao.sdp });
            await midia.pc.setLocalDescription(await midia.pc.createAnswer());
            await esperarCandidatos(midia.pc);
            const estado = await postar(ligacao.atender_url, { sdp: midia.pc.localDescription.sdp });
            emLigacao = { ...midia, id: ligacao.id, tela, estadoUrl: estado.estado_url, encerrarUrl: estado.encerrar_url, anotarUrl: estado.anotar_url, inicio: Date.now() };
            tela.situacao.textContent = "Em ligação com";
            acompanhar();
        } catch (erro) {
            liberarMidia(midia);
            mostrarErro(tela, erro.name === "NotAllowedError" ? "Permita o microfone no navegador para atender." : erro.message);
            window.setTimeout(() => tela.painel.remove(), 6000);
        }
    };

    const recusar = async (ligacao) => {
        dispensadas.add(ligacao.id);
        fecharAviso();
        try { await postar(ligacao.recusar_url); } catch (erro) { /* o aviso some de qualquer jeito */ }
    };

    const ligar = async (url, nome) => {
        if (emLigacao) return;
        const tela = painelLigacao(nome, "Chamando…");
        let midia = null;
        try {
            midia = await prepararMidia();
            await midia.pc.setLocalDescription(await midia.pc.createOffer());
            await esperarCandidatos(midia.pc);
            const estado = await postar(url, { sdp: midia.pc.localDescription.sdp });
            emLigacao = { ...midia, id: estado.id, tela, estadoUrl: estado.estado_url, encerrarUrl: estado.encerrar_url, anotarUrl: estado.anotar_url, inicio: 0 };
            acompanhar();
        } catch (erro) {
            liberarMidia(midia);
            mostrarErro(tela, erro.name === "NotAllowedError" ? "Permita o microfone no navegador para ligar." : erro.message);
            window.setTimeout(() => tela.painel.remove(), 8000);
        }
    };

    document.addEventListener("click", (evento) => {
        const alvo = evento.target.closest("[data-ligar-erp]");
        if (!alvo) return;
        evento.preventDefault();
        ligar(alvo.dataset.ligarErp, alvo.dataset.nome || "Cliente");
    });

    window.addEventListener("beforeunload", (evento) => {
        if (!emLigacao) return;
        evento.preventDefault();
        evento.returnValue = "";
    });
})();
