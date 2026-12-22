"""Busca, no DJEN (Comunica PJe / CNJ), os processos em que uma OAB aparece nas publicações.

A API é pública, mas só atende acessos vindos do Brasil. Fora do Brasil (a VPS do ERP fica nos
EUA), aponte DJEN_BASE_URL para um ponto de acesso no Brasil — veja deploy/djen-proxy/.
"""

import hashlib
import json
import time
from datetime import date, timedelta
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .feriados import Calendario, local_do_processo
from .teor import limpar_teor
from .models import (
    Advogado,
    Processo,
    ProcessoEncontrado,
    Publicacao,
    PublicacaoDJEN,
    somente_digitos,
)

def _publicacao_em(calendarios, disponibilizacao, digitos, tribunal):
    """Publicação = primeiro dia útil após a disponibilização (Lei 11.419/2006, art. 4º, § 3º),
    com os feriados nacionais, forenses e do estado do tribunal."""
    local = local_do_processo(numero_cnj=digitos, tribunal=str(tribunal or ""))
    chave = (local.uf, local.federal)
    if chave not in calendarios:
        calendarios[chave] = Calendario(local, suspensao=False)
    return calendarios[chave].somar(disponibilizacao, 1)[0]


URL_OFICIAL = "https://comunicaapi.pje.jus.br/api/v1/comunicacao"
POR_PAGINA = 100
MAX_PAGINAS = 10
INTERVALO = 3  # segundos entre páginas: a API aceita cerca de 20 chamadas por minuto
TIMEOUT = 30


class DJENErro(Exception):
    pass


class DJENBloqueado(DJENErro):
    pass


def configuracao_proxy():
    """(url, token) do ponto de acesso no Brasil: Integrações e APIs tem prioridade sobre o ambiente."""
    from core.models import IntegracaoAPI, integracao

    config = integracao(IntegracaoAPI.Servico.DJEN)
    if config and config.endereco:
        try:
            token = config.chave()
        except Exception:  # noqa: BLE001 - chave ilegível: cai para o ambiente
            token = ""
        return config.endereco.strip(), token
    return (getattr(settings, "DJEN_BASE_URL", "") or "").strip(), (getattr(settings, "DJEN_PROXY_TOKEN", "") or "").strip()


def _url_base():
    url = configuracao_proxy()[0] or URL_OFICIAL
    if not url.startswith("https://") or any(ch.isspace() for ch in url):
        raise DJENErro(
            "DJEN_BASE_URL está inválido. Use o endereço completo, começando com https:// e terminando em "
            "/api/comunicacao, sem espaços (ex.: https://seu-projeto.vercel.app/api/comunicacao)."
        )
    return url.rstrip("/")


def _usa_proxy():
    return _url_base() != URL_OFICIAL


def formatar_cnj(numero):
    d = somente_digitos(numero)
    if len(d) != 20:
        return numero.strip()[:25]
    return f"{d[:7]}-{d[7:9]}.{d[9:13]}.{d[13]}.{d[14:16]}.{d[16:]}"


def _get(params, espera=time.sleep):
    url = f"{_url_base()}?{urlencode(params)}"
    headers = {"Accept": "application/json", "User-Agent": "ERP-Vity-ADV/1.0"}
    token = configuracao_proxy()[1]
    if token and not token.isascii():
        raise DJENErro("DJEN_PROXY_TOKEN tem acentos ou caracteres especiais. Use só letras sem acento e números.")
    if token:
        headers["X-Proxy-Token"] = token
    for tentativa in range(3):
        try:
            with urlopen(Request(url, headers=headers), timeout=TIMEOUT) as resposta:
                corpo = resposta.read()
                restante = resposta.headers.get("x-ratelimit-remaining")
        except HTTPError as exc:
            proxy = _usa_proxy()
            if exc.code == 401 and proxy:
                raise DJENErro(
                    "O ponto de acesso recusou a senha: DJEN_PROXY_TOKEN no .env do servidor precisa ser igual ao "
                    "PROXY_TOKEN na Vercel (e a Vercel precisa de um novo Deploy depois de criar a variável)."
                ) from exc
            if exc.code == 404 and proxy:
                raise DJENErro(
                    "Endereço do ponto de acesso não encontrado. Confira se DJEN_BASE_URL termina em "
                    "/api/comunicacao e se o Root Directory na Vercel é deploy/djen-proxy."
                ) from exc
            if exc.code == 403:
                if proxy:
                    raise DJENBloqueado(
                        "O acesso foi recusado (403). Na Vercel, desligue a proteção do projeto em "
                        "Settings → Deployment Protection, ou confira se a função está na região de São Paulo (gru1)."
                    ) from exc
                raise DJENBloqueado(
                    "O DJEN recusou o acesso (ele só atende conexões do Brasil). "
                    "Configure o ponto de acesso no Brasil (DJEN_BASE_URL)."
                ) from exc
            if exc.code in (429, 503) and tentativa < 2:
                espera(20)
                continue
            raise DJENErro(f"O DJEN respondeu com erro {exc.code}. Tente de novo em alguns minutos.") from exc
        except (URLError, TimeoutError, OSError, HTTPException, ValueError) as exc:
            raise DJENErro(
                f"Não foi possível conectar ao {'ponto de acesso' if _usa_proxy() else 'DJEN'} "
                f"({type(exc).__name__}). Confira DJEN_BASE_URL e tente de novo."
            ) from exc
        try:
            dados = json.loads(corpo)
        except ValueError as exc:
            raise DJENErro("O DJEN devolveu uma resposta inesperada.") from exc
        if not isinstance(dados, dict) or not isinstance(dados.get("items"), list):
            raise DJENErro("O DJEN devolveu uma resposta sem a lista de publicações.")
        if restante is not None and restante.isdigit() and int(restante) <= 2:
            espera(60)
        return dados
    raise DJENErro("O DJEN está ocupado. Tente de novo em alguns minutos.")


def buscar_publicacoes(numero_oab, uf_oab, dias=365, espera=time.sleep):
    """Devolve (itens, total_informado). Lê no máximo MAX_PAGINAS páginas de 100."""
    hoje = timezone.localdate()
    params = {
        "numeroOab": somente_digitos(numero_oab).lstrip("0"),
        "ufOab": uf_oab.upper(),
        "dataDisponibilizacaoInicio": (hoje - timedelta(days=dias)).isoformat(),
        "dataDisponibilizacaoFim": hoje.isoformat(),
        "itensPorPagina": POR_PAGINA,
    }
    itens, total = [], 0
    for pagina in range(1, MAX_PAGINAS + 1):
        if pagina > 1:
            espera(INTERVALO)
        dados = _get({**params, "pagina": pagina}, espera=espera)
        total = dados.get("count") or total
        lote = dados["items"]
        itens.extend(lote)
        if len(lote) < POR_PAGINA or len(itens) >= (total or 0):
            break
    return itens, total


def _data(texto):
    try:
        return date.fromisoformat(str(texto)[:10])
    except ValueError:
        return None


def agrupar_por_processo(itens):
    processos = {}
    for item in itens:
        if not isinstance(item, dict):
            continue
        digitos = somente_digitos(item.get("numero_processo") or item.get("numeroprocessocommascara"))
        if len(digitos) != 20:
            continue
        info = processos.setdefault(
            digitos,
            {
                "numero_cnj": formatar_cnj(digitos), "total": 0, "ativo": set(), "passivo": set(), "data": None,
                "publicacoes": [], "advogados": {},
            },
        )
        info["total"] += 1
        citados = advogados_citados(item)
        for adv in citados:
            info["advogados"].setdefault((adv["oab_numero"], adv["oab_uf"]), adv)
        djen_id = str(item.get("id") or item.get("hash") or "").strip()[:40]
        if djen_id:
            link_item = str(item.get("link") or "")
            info["publicacoes"].append(
                {
                    "djen_id": djen_id,
                    "data": _data(item.get("data_disponibilizacao") or item.get("datadisponibilizacao") or ""),
                    "tribunal": str(item.get("siglaTribunal") or "")[:30],
                    "orgao": str(item.get("nomeOrgao") or "")[:255],
                    "tipo": str(item.get("tipoComunicacao") or item.get("tipoDocumento") or "")[:120],
                    "texto": limpar_teor(item.get("texto")),
                    "link": link_item[:500] if link_item.startswith("https://") else "",
                    "advogados": "; ".join(f"{a['nome']} (OAB/{a['oab_uf']} {a['oab_numero']})" for a in citados)[:1000],
                }
            )
        data = _data(item.get("data_disponibilizacao") or item.get("datadisponibilizacao") or "")
        if data and (info["data"] is None or data >= info["data"]):
            info["data"] = data
            info["tribunal"] = str(item.get("siglaTribunal") or "")[:30]
            info["orgao"] = str(item.get("nomeOrgao") or "")[:255]
            info["classe"] = str(item.get("nomeClasse") or "")[:255]
            link = str(item.get("link") or "")
            info["link"] = link[:500] if link.startswith("https://") else ""
        for parte in item.get("destinatarios") or []:
            if not isinstance(parte, dict) or not parte.get("nome"):
                continue
            polo = str(parte.get("polo") or "").upper()
            if polo.startswith("A"):
                info["ativo"].add(parte["nome"].strip())
            elif polo.startswith("P"):
                info["passivo"].add(parte["nome"].strip())
    return processos


def advogados_citados(item):
    """Advogados intimados na publicação: [{nome, oab_numero, oab_uf}]."""
    citados = []
    for registro in item.get("destinatarioadvogados") or []:
        if not isinstance(registro, dict):
            continue
        adv = registro.get("advogado") if isinstance(registro.get("advogado"), dict) else registro
        numero = somente_digitos(adv.get("numero_oab") or adv.get("numeroOab")).lstrip("0")
        uf = str(adv.get("uf_oab") or adv.get("ufOab") or "").upper()[:2]
        nome = str(adv.get("nome") or "").strip()[:255]
        if numero and uf and nome:
            citados.append({"nome": nome, "oab_numero": numero[:10], "oab_uf": uf})
    return citados


def _separar(texto):
    return {nome.strip() for nome in (texto or "").split(", ") if nome.strip()}


def _juntar(nomes):
    return ", ".join(sorted(nomes))[:500]


def _texto(item):
    return limpar_teor(item.get("texto"))


def _djen_id(item, digitos, data, texto):
    chave = str(item.get("id") or item.get("hash") or "").strip()
    if chave:
        return chave[:64]
    return hashlib.sha1(f"{digitos}|{data}|{texto[:500]}".encode()).hexdigest()


def salvar_publicacoes(itens, advogado, processos_por_digitos):
    """Grava cada comunicação do DJEN como publicação não tratada. Devolve quantas eram novas."""
    novas = []
    vistos = set()
    calendarios = {}
    for item in itens:
        if not isinstance(item, dict):
            continue
        digitos = somente_digitos(item.get("numero_processo") or item.get("numeroprocessocommascara"))
        data = _data(item.get("data_disponibilizacao") or item.get("datadisponibilizacao") or "")
        if not data:
            continue
        texto = _texto(item)
        chave = _djen_id(item, digitos, data, texto)
        if chave in vistos:
            continue
        vistos.add(chave)
        tipo = str(item.get("tipoComunicacao") or "").strip()
        classe = str(item.get("nomeClasse") or "").strip()
        link = str(item.get("link") or "")
        novas.append(
            Publicacao(
                djen_id=chave,
                processo=processos_por_digitos.get(digitos),
                numero_processo=formatar_cnj(digitos) if len(digitos) == 20 else "",
                monitoramento=f"{advogado.nome} ({advogado.oab})"[:255],
                tribunal=str(item.get("siglaTribunal") or "DJEN")[:100],
                orgao=str(item.get("nomeOrgao") or "")[:255],
                tipo_comunicacao=tipo[:100],
                titulo=(" · ".join(filter(None, [tipo or "Comunicação", classe])))[:255],
                conteudo=texto or "Publicação sem texto no DJEN. Abra o inteiro teor.",
                disponibilizada_em=data,
                publicada_em=_publicacao_em(calendarios, data, digitos, item.get("siglaTribunal")),
                link=link[:500] if link.startswith("https://") else "",
            )
        )
    existentes = set(
        Publicacao.objects.filter(djen_id__in=[p.djen_id for p in novas]).values_list("djen_id", flat=True)
    )
    novas = [p for p in novas if p.djen_id not in existentes]
    Publicacao.objects.bulk_create(novas, ignore_conflicts=True)
    return len(novas)


def sincronizar_advogado(advogado: Advogado, dias=365, espera=time.sleep):
    """Busca a OAB no DJEN, grava os processos encontrados e vincula os que já estão no ERP."""
    try:
        itens, total = buscar_publicacoes(advogado.oab_numero, advogado.oab_uf, dias=dias, espera=espera)
    except DJENErro as exc:
        Advogado.objects.filter(pk=advogado.pk).update(
            ultima_busca_em=timezone.now(), ultima_busca_mensagem=str(exc)[:255]
        )
        raise

    encontrados = agrupar_por_processo(itens)
    existentes = {somente_digitos(p.numero_cnj): p for p in Processo.objects.only("pk", "numero_cnj")}
    cadastrados = {(a.oab_numero, a.oab_uf): a for a in Advogado.objects.filter(ativo=True)}
    resumo = {
        "publicacoes": len(itens), "processos": len(encontrados), "vinculados": 0, "novos": 0, "parceiros": 0,
    }
    with transaction.atomic():
        for digitos, info in encontrados.items():
            registro, _ = ProcessoEncontrado.objects.get_or_create(numero_cnj=info["numero_cnj"])
            registro.tribunal = info.get("tribunal") or registro.tribunal
            registro.orgao = info.get("orgao") or registro.orgao
            registro.classe = info.get("classe") or registro.classe
            # Soma ao que já existia: a atualização diária só lê os últimos dias.
            registro.polo_ativo = _juntar(info["ativo"] | _separar(registro.polo_ativo))
            registro.polo_passivo = _juntar(info["passivo"] | _separar(registro.polo_passivo))
            if not registro.ultima_publicacao or (info["data"] and info["data"] >= registro.ultima_publicacao):
                registro.ultima_publicacao = info["data"]
                registro.link = info.get("link", "") or registro.link
            registro.total_publicacoes = max(registro.total_publicacoes or 0, info["total"])
            outros = {
                (o["oab_numero"], o["oab_uf"]): o for o in registro.outros_advogados or [] if isinstance(o, dict)
            }
            for chave, adv in info["advogados"].items():
                if chave != (advogado.oab_numero, advogado.oab_uf):
                    outros[chave] = adv
            registro.outros_advogados = sorted(outros.values(), key=lambda o: o["nome"])
            # Parceiros e associados já cadastrados que aparecem na mesma publicação também ficam ligados.
            parceiros = [cadastrados[chave] for chave in outros if chave in cadastrados]
            processo = existentes.get(digitos)
            if processo:
                processo.advogados.add(advogado, *parceiros)
                registro.processo = processo
                registro.situacao = ProcessoEncontrado.Situacao.VINCULADO
                resumo["vinculados"] += 1
            elif registro.situacao != ProcessoEncontrado.Situacao.IGNORADO:
                registro.situacao = ProcessoEncontrado.Situacao.NOVO
                resumo["novos"] += 1
            registro.save()
            registro.advogados.add(advogado, *parceiros)
            resumo["parceiros"] += len(parceiros)
            for pub in info["publicacoes"]:
                PublicacaoDJEN.objects.update_or_create(
                    djen_id=pub["djen_id"], defaults={**pub, "encontrado": registro}
                )
            if info["publicacoes"]:
                total_salvo = registro.publicacoes.count()
                if total_salvo > registro.total_publicacoes:
                    ProcessoEncontrado.objects.filter(pk=registro.pk).update(total_publicacoes=total_salvo)
        # Cada comunicação nova também entra na fila de Publicações como não tratada.
        resumo["novas_publicacoes"] = salvar_publicacoes(itens, advogado, existentes)
    mensagem = f"{resumo['processos']} processo(s) em {resumo['publicacoes']} publicação(ões)"
    if total and total > len(itens):
        mensagem += f" — lidas {len(itens)} de {total}; busque de novo com período menor"
        resumo["incompleto"] = True
    Advogado.objects.filter(pk=advogado.pk).update(ultima_busca_em=timezone.now(), ultima_busca_mensagem=mensagem[:255])
    return resumo
