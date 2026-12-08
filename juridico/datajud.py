"""Consulta nacional no DataJud (CNJ): andamento de processos de qualquer tribunal do Brasil.

O tribunal sai do próprio número CNJ (NNNNNNN-DD.AAAA.J.TR.OOOO): J é o ramo da Justiça e TR o
tribunal. Não é preciso cadastrar cada tribunal.
"""

import json
from datetime import date
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Movimentacao, Processo, ProcessoInstancia, somente_digitos

URL = "https://api-publica.datajud.cnj.jus.br/api_publica_{alias}/_search"
# Chave pública divulgada pelo CNJ na wiki do DataJud. Pode ser trocada em Integrações e APIs.
CHAVE_PUBLICA_CNJ = "cDZHYzlZa0JadVREZDJCendQbXY6SkJlTzNjLV9TRENyQk1RdnFKZGRQdw=="
TIMEOUT = 30
ORIGEM = "datajud"

UF_POR_CODIGO = {
    "01": "ac", "02": "al", "03": "ap", "04": "am", "05": "ba", "06": "ce", "07": "df", "08": "es", "09": "go",
    "10": "ma", "11": "mt", "12": "ms", "13": "mg", "14": "pa", "15": "pb", "16": "pr", "17": "pe", "18": "pi",
    "19": "rj", "20": "rn", "21": "rs", "22": "ro", "23": "rr", "24": "sc", "25": "se", "26": "sp", "27": "to",
}
MILITAR_ESTADUAL = {"13": "tjmmg", "21": "tjmrs", "26": "tjmsp"}


class DataJudErro(Exception):
    pass


def alias_do_tribunal(numero_cnj):
    """Devolve o alias do DataJud (ex.: 'tjrj', 'trf2', 'trt1', 'tre-sp') ou None se não houver."""
    d = somente_digitos(numero_cnj)
    if len(d) != 20:
        return None
    ramo, tr = d[13], d[14:16]
    if ramo == "8":
        uf = UF_POR_CODIGO.get(tr)
        return None if not uf else ("tjdft" if uf == "df" else f"tj{uf}")
    if ramo == "4":
        return f"trf{int(tr)}" if 1 <= int(tr) <= 6 else None
    if ramo == "5":
        return "tst" if tr == "00" else (f"trt{int(tr)}" if 1 <= int(tr) <= 24 else None)
    if ramo == "6":
        if tr == "00":
            return "tse"
        uf = UF_POR_CODIGO.get(tr)
        return f"tre-{uf}" if uf else None
    if ramo == "7":
        return "stm"
    if ramo == "9":
        return MILITAR_ESTADUAL.get(tr)
    if ramo == "3":
        return "stj"
    return None


def _chave():
    from core.models import IntegracaoAPI, integracao

    config = integracao(IntegracaoAPI.Servico.DATAJUD)
    if config and config.tem_chave:
        try:
            return config.chave()
        except Exception as exc:  # noqa: BLE001
            raise DataJudErro("Não foi possível ler a chave do DataJud. Verifique CONFIG_ENCRYPTION_KEY.") from exc
    return (getattr(settings, "DATAJUD_API_KEY", "") or "").strip() or CHAVE_PUBLICA_CNJ


def _proxy():
    """Endereço da rota /api/datajud no ponto de acesso do DJEN (mesmo projeto na Vercel), se houver."""
    from .djen import configuracao_proxy

    url, token = configuracao_proxy()
    if url and url.rstrip("/").endswith("/api/comunicacao"):
        return url.rstrip("/")[: -len("/api/comunicacao")] + "/api/datajud", token
    return "", ""


def _post(alias, numero, size=10):
    chave = _chave()
    url_proxy, token = _proxy()
    if url_proxy:
        corpo = json.dumps({"alias": alias, "numeroProcesso": numero}).encode()
        headers = {"X-Proxy-Token": token, "X-Datajud-Key": chave, "Content-Type": "application/json", "User-Agent": "ERP-Vity-ADV/1.0"}
        url = url_proxy
    else:
        corpo = json.dumps({"query": {"match": {"numeroProcesso": numero}}, "size": size}).encode()
        headers = {"Authorization": f"APIKey {chave}", "Content-Type": "application/json", "User-Agent": "ERP-Vity-ADV/1.0"}
        url = URL.format(alias=alias)
    try:
        with urlopen(Request(url, data=corpo, method="POST", headers=headers), timeout=TIMEOUT) as resposta:
            return json.loads(resposta.read() or b"{}")
    except HTTPError as exc:
        if exc.code == 401 and url_proxy:
            raise DataJudErro("O ponto de acesso recusou a senha (PROXY_TOKEN). Confira em Integrações e APIs → DJEN.") from exc
        if exc.code == 404 and url_proxy:
            raise DataJudErro("O ponto de acesso ainda não tem a rota do DataJud: faça um novo deploy do deploy/djen-proxy na Vercel.") from exc
        if exc.code in (401, 403):
            raise DataJudErro(
                "O DataJud recusou a chave. Atualize a chave pública do CNJ em Administração → Integrações e APIs → DataJud."
            ) from exc
        raise DataJudErro(f"O DataJud respondeu com erro {exc.code}. Tente de novo em alguns minutos.") from exc
    except (URLError, TimeoutError, OSError, HTTPException, ValueError) as exc:
        dica = "" if url_proxy else (
            " O DataJud costuma não responder a servidores fora do Brasil: configure o ponto de acesso em "
            "Integrações e APIs → DJEN (o mesmo projeto atende o DataJud)."
        )
        raise DataJudErro(f"Não foi possível consultar o DataJud ({type(exc).__name__}).{dica}") from exc


def consultar(numero_cnj):
    """Busca o processo no tribunal certo. Devolve (alias, registros) — um registro por grau/instância."""
    alias = alias_do_tribunal(numero_cnj)
    if not alias:
        raise DataJudErro("Não foi possível identificar o tribunal pelo número CNJ (ou o tribunal não está no DataJud).")
    dados = _post(alias, somente_digitos(numero_cnj))
    hits = ((dados or {}).get("hits") or {}).get("hits") or []
    return alias, [h.get("_source") or {} for h in hits if isinstance(h, dict)]


def _data(texto):
    try:
        return date.fromisoformat(str(texto)[:10])
    except ValueError:
        return None


def _descricao(movimento):
    nome = str(movimento.get("nome") or "").strip()
    complementos = [
        str(c.get("nome") or c.get("descricao") or "").strip()
        for c in movimento.get("complementosTabelados") or []
        if isinstance(c, dict)
    ]
    complementos = [c for c in complementos if c and c.lower() != nome.lower()]
    texto = f"{nome} — {'; '.join(complementos)}" if complementos else nome
    return texto[:500]


def _texto(valor, limite):
    return str(valor or "").strip()[:limite]


def sincronizar_processo(processo: Processo):
    """Importa do DataJud as instâncias do processo (1º grau, recurso no tribunal, turma recursal...) e as
    movimentações de cada uma que ainda não estão no processo. Devolve um resumo."""
    alias, registros = consultar(processo.numero_cnj)
    if not registros:
        return {"tribunal": alias.upper(), "encontrado": False, "novas": 0, "instancias": []}
    # Movimentações antigas, de antes de separar por instância, valem para qualquer uma.
    antigas = set(processo.movimentacoes.filter(instancia="").values_list("data", "descricao"))
    existentes = set(processo.movimentacoes.values_list("data", "descricao", "instancia"))
    novas = []
    instancias = []
    for registro in registros:
        grau = _texto(registro.get("grau"), 10).upper() or "G1"
        instancia = ProcessoInstancia(
            processo=processo, tribunal=alias, grau=grau,
            classe=_texto((registro.get("classe") or {}).get("nome"), 255),
            orgao=_texto((registro.get("orgaoJulgador") or {}).get("nome"), 255),
            assuntos=_texto(", ".join(
                str(a.get("nome") or "") for a in registro.get("assuntos") or [] if isinstance(a, dict) and a.get("nome")
            ), 500),
            sistema=_texto((registro.get("sistema") or {}).get("nome"), 60),
            ajuizamento=_data(registro.get("dataAjuizamento") or ""),
            ultima_atualizacao=_data(registro.get("dataHoraUltimaAtualizacao") or ""),
        )
        instancias.append(instancia)
        rotulo = instancia.rotulo[:60]
        for movimento in registro.get("movimentos") or []:
            if not isinstance(movimento, dict):
                continue
            data, descricao = _data(movimento.get("dataHora") or ""), _descricao(movimento)
            if not data or not descricao or (data, descricao) in antigas or (data, descricao, rotulo) in existentes:
                continue
            existentes.add((data, descricao, rotulo))
            novas.append(Movimentacao(processo=processo, data=data, descricao=descricao, origem=ORIGEM, instancia=rotulo))
    principal = max(registros, key=lambda r: str(r.get("dataHoraUltimaAtualizacao") or ""))
    primeiro_grau = next((r for r in registros if str(r.get("grau") or "").upper() in ("G1", "JE")), principal)
    with transaction.atomic():
        Movimentacao.objects.bulk_create(novas)
        for instancia in instancias:
            ProcessoInstancia.objects.update_or_create(
                processo=processo, tribunal=instancia.tribunal, grau=instancia.grau,
                defaults={campo: getattr(instancia, campo) for campo in (
                    "classe", "orgao", "assuntos", "sistema", "ajuizamento", "ultima_atualizacao"
                )},
            )
        campos = ["atualizado_em"]
        orgao = str((primeiro_grau.get("orgaoJulgador") or {}).get("nome") or "")[:120]
        if orgao and not processo.vara:
            processo.vara = orgao
            campos.append("vara")
        processo.save(update_fields=campos)
    return {
        "tribunal": alias.upper(),
        "encontrado": True,
        "novas": len(novas),
        "classe": str((principal.get("classe") or {}).get("nome") or ""),
        "orgao": orgao,
        "atualizado": _data(principal.get("dataHoraUltimaAtualizacao") or ""),
        "instancias": [i.rotulo for i in instancias],
        "recurso": any(i.recurso for i in instancias),
    }


def testar():
    """Consulta leve (número inexistente) no TJRJ: responde se a chave e o caminho funcionam."""
    try:
        _post("tjrj", "0" * 20, size=1)
    except DataJudErro as exc:
        return False, str(exc)
    via = " pelo ponto de acesso no Brasil" if _proxy()[0] else ""
    return True, f"DataJud respondeu{via}: chave aceita."


def sincronizar_todos(limite=500):
    resultado = {"processos": 0, "novas": 0, "erros": 0}
    for processo in Processo.objects.filter(status=Processo.Status.ATIVO).order_by("atualizado_em")[:limite]:
        resultado["processos"] += 1
        try:
            resultado["novas"] += sincronizar_processo(processo)["novas"]
        except DataJudErro:
            resultado["erros"] += 1
    resultado["em"] = timezone.now()
    return resultado
