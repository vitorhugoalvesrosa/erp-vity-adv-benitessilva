"""Importação de clientes por planilha (.xlsx ou .csv), com conferência na tela.

Fluxo: gerar_modelo() → o escritório preenche → ler_planilha() → analisar()
mostra o que será criado/atualizado/recusado → importar() grava.
"""

import csv
import io
import re
import unicodedata
from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .models import Conta

MAX_LINHAS = 2000
MAX_CONSULTAS_CEP = 300
UFS = (
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA",
    "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
)

# (campo, cabeçalho no modelo, largura, obrigatório, outros nomes aceitos no cabeçalho)
COLUNAS = (
    ("nome", "Nome / razão social", 34, True, ("nome", "razao social", "cliente", "nome completo")),
    ("documento", "CPF / CNPJ", 20, True, ("cpf", "cnpj", "cpf cnpj", "documento", "cpf/cnpj")),
    ("tipo_pessoa", "Tipo de pessoa (PF/PJ)", 12, False, ("tipo", "tipo de pessoa", "pessoa")),
    ("email", "E-mail", 28, False, ("email", "e mail")),
    ("telefone", "Telefone", 18, False, ("telefone", "celular", "whatsapp", "fone")),
    ("status", "Etapa (Lead/Negociação/Cliente)", 16, False, ("etapa", "status", "situacao")),
    ("origem", "Origem", 16, False, ("origem", "como conheceu")),
    ("nacionalidade", "Nacionalidade", 16, False, ("nacionalidade",)),
    ("estado_civil", "Estado civil", 16, False, ("estado civil",)),
    ("profissao", "Profissão", 20, False, ("profissao",)),
    ("rg", "RG", 16, False, ("rg", "identidade")),
    ("cep", "CEP", 12, False, ("cep",)),
    ("endereco", "Endereço (rua, número e complemento)", 40, False, ("endereco", "logradouro", "rua")),
    ("bairro", "Bairro", 20, False, ("bairro",)),
    ("cidade", "Cidade", 20, False, ("cidade", "municipio")),
    ("uf", "UF", 6, False, ("uf", "estado")),
    ("representante_nome", "Representante legal (PJ)", 28, False, ("representante", "representante legal")),
    ("representante_cpf", "CPF do representante", 18, False, ("cpf do representante",)),
    ("representante_rg", "RG do representante", 16, False, ("rg do representante",)),
    ("representante_nacionalidade", "Nacionalidade do representante", 16, False, ("nacionalidade do representante",)),
    ("representante_estado_civil", "Estado civil do representante", 16, False, ("estado civil do representante",)),
)
CAMPOS = tuple(coluna[0] for coluna in COLUNAS)


def _rotulo(titulo):
    titulo = titulo.split(" (")[0]
    return titulo if titulo.split()[0].isupper() else titulo[0].lower() + titulo[1:]


ROTULOS = {coluna[0]: _rotulo(coluna[1]) for coluna in COLUNAS}
# Os mesmos campos que o cadastro manual exige (core.forms.ContaForm). Na importação, a falta deles
# não impede a linha: vira aviso, para a base antiga entrar e ser completada depois.
OBRIGATORIOS_CADASTRO = ("telefone", "cep", "endereco", "bairro", "cidade", "uf")
OBRIGATORIOS_POR_TIPO = {
    Conta.TipoPessoa.PF: ("nacionalidade", "estado_civil", "profissao"),
    Conta.TipoPessoa.PJ: ("representante_nome", "representante_cpf", "representante_nacionalidade", "representante_estado_civil"),
}
STATUS = {
    "lead": Conta.Status.LEAD,
    "negociacao": Conta.Status.NEGOCIACAO,
    "em negociacao": Conta.Status.NEGOCIACAO,
    "cliente": Conta.Status.CLIENTE,
}
TIPOS = {
    "pf": Conta.TipoPessoa.PF,
    "pessoa fisica": Conta.TipoPessoa.PF,
    "fisica": Conta.TipoPessoa.PF,
    "pj": Conta.TipoPessoa.PJ,
    "pessoa juridica": Conta.TipoPessoa.PJ,
    "juridica": Conta.TipoPessoa.PJ,
}


class PlanilhaInvalida(Exception):
    pass


def _norm(texto):
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    texto = re.sub(r"\(.*?\)|\*", " ", texto)
    return re.sub(r"[\s_\-/]+", " ", texto).strip().lower()


def _digitos(valor):
    return re.sub(r"\D", "", str(valor or ""))


def _campo_do_cabecalho(texto):
    t = _norm(texto)
    if not t:
        return None
    for campo, cabecalho, _largura, _obrigatorio, apelidos in COLUNAS:
        if t == _norm(cabecalho) or t in {_norm(a) for a in apelidos}:
            return campo
    return None


def _texto(valor):
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    if isinstance(valor, (datetime, date)):
        return valor.strftime("%d/%m/%Y")
    return re.sub(r"\s+", " ", str(valor)).strip()


def formatar_documento(valor):
    d = _digitos(valor)
    if len(d) == 11:
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    if len(d) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
    return str(valor or "").strip()


def cpf_valido(numero):
    d = _digitos(numero)
    if len(d) != 11 or d == d[0] * 11:
        return False
    for posicao in (9, 10):
        soma = sum(int(d[i]) * (posicao + 1 - i) for i in range(posicao))
        if (soma * 10 % 11) % 10 != int(d[posicao]):
            return False
    return True


def cnpj_valido(numero):
    d = _digitos(numero)
    if len(d) != 14 or d == d[0] * 14:
        return False
    for posicao, pesos in ((12, (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)), (13, (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2))):
        resto = sum(int(d[i]) * pesos[i] for i in range(posicao)) % 11
        if (0 if resto < 2 else 11 - resto) != int(d[posicao]):
            return False
    return True


# ---------------------------------------------------------------- modelo

def gerar_modelo():
    """Planilha modelo: aba Clientes (para preencher) e aba Instruções com exemplos."""
    livro = Workbook()
    aba = livro.active
    aba.title = "Clientes"
    cabecalho = Font(bold=True, color="FFFFFF")
    obrigatorio = PatternFill("solid", fgColor="0B7A83")
    opcional = PatternFill("solid", fgColor="5B6B7A")
    for indice, (_campo, titulo, largura, exigido, _apelidos) in enumerate(COLUNAS, start=1):
        celula = aba.cell(row=1, column=indice, value=f"{titulo} *" if exigido else titulo)
        celula.font = cabecalho
        celula.fill = obrigatorio if exigido else opcional
        celula.alignment = Alignment(vertical="center", wrap_text=True)
        aba.column_dimensions[get_column_letter(indice)].width = largura
    aba.row_dimensions[1].height = 34
    aba.freeze_panes = "A2"

    def lista(campo, opcoes):
        coluna = get_column_letter(CAMPOS.index(campo) + 1)
        validacao = DataValidation(type="list", formula1=f'"{",".join(opcoes)}"', allow_blank=True)
        validacao.error = "Escolha um valor da lista."
        validacao.errorTitle = "Valor inválido"
        aba.add_data_validation(validacao)
        validacao.add(f"{coluna}2:{coluna}{MAX_LINHAS + 1}")

    lista("tipo_pessoa", ("PF", "PJ"))
    lista("status", ("Lead", "Negociação", "Cliente"))
    lista("uf", UFS)
    # Documento, CEP e telefone como texto: o Excel apagaria zeros à esquerda.
    for campo in ("documento", "cep", "telefone", "representante_cpf", "rg", "representante_rg"):
        coluna = get_column_letter(CAMPOS.index(campo) + 1)
        for linha in range(2, 202):
            aba[f"{coluna}{linha}"].number_format = "@"

    ajuda = livro.create_sheet("Instruções")
    ajuda.column_dimensions["A"].width = 34
    ajuda.column_dimensions["B"].width = 90
    linhas = [
        ("Como preencher", ""),
        ("1.", "Preencha a aba “Clientes”, um cliente por linha, a partir da linha 2. Não mude a ordem nem o nome das colunas."),
        ("2.", "Colunas com * são obrigatórias: nome e CPF/CNPJ (com ou sem pontuação)."),
        ("3.", "Tipo de pessoa em branco: o sistema deduz pelo documento (11 dígitos = PF, 14 = PJ)."),
        ("4.", "Etapa em branco entra como Lead. Use Lead, Negociação ou Cliente."),
        ("5.", "Com o CEP preenchido, o sistema pode completar rua, bairro, cidade e UF pela base nacional."),
        ("6.", "CPF/CNPJ já cadastrado: o cliente é atualizado (se você marcar essa opção) só nos campos preenchidos na planilha."),
        ("7.", f"Até {MAX_LINHAS} clientes por arquivo. Também é aceito .csv separado por ponto e vírgula."),
        ("", ""),
        ("Exemplo (não importe esta aba)", ""),
    ]
    exemplo_pf = {
        "nome": "Maria da Silva", "documento": "123.456.789-09", "tipo_pessoa": "PF", "email": "maria@exemplo.com",
        "telefone": "(21) 99999-0000", "status": "Cliente", "nacionalidade": "brasileira", "estado_civil": "casada",
        "profissao": "professora", "rg": "12.345.678-9", "cep": "22640-100", "endereco": "Av. das Américas, 700, bloco 2",
    }
    exemplo_pj = {
        "nome": "Empresa Exemplo Ltda", "documento": "11.222.333/0001-81", "tipo_pessoa": "PJ",
        "email": "contato@exemplo.com.br", "status": "Lead", "cep": "01310-100", "endereco": "Av. Paulista, 1000, sala 12",
        "representante_nome": "João Souza", "representante_cpf": "987.654.321-00",
    }
    for texto, valor in linhas:
        ajuda.append([texto, valor])
    ajuda["A1"].font = Font(bold=True, size=13)
    ajuda[f"A{len(linhas)}"].font = Font(bold=True)
    for exemplo in (exemplo_pf, exemplo_pj):
        ajuda.append([])
        for campo, titulo, *_ in COLUNAS:
            if exemplo.get(campo):
                ajuda.append([titulo, exemplo[campo]])
    for linha in ajuda.iter_rows():
        for celula in linha:
            celula.alignment = Alignment(wrap_text=True, vertical="top")

    saida = io.BytesIO()
    livro.save(saida)
    return saida.getvalue()


# ---------------------------------------------------------------- leitura

def _linhas_xlsx(arquivo):
    try:
        livro = load_workbook(arquivo, read_only=True, data_only=True)
    except Exception as exc:  # arquivo corrompido ou não é Excel
        raise PlanilhaInvalida("Não foi possível abrir a planilha. Envie um arquivo .xlsx válido.") from exc
    aba = livro["Clientes"] if "Clientes" in livro.sheetnames else livro.worksheets[0]
    return list(aba.iter_rows(values_only=True))


def _linhas_csv(arquivo):
    bruto = arquivo.read()
    for codificacao in ("utf-8-sig", "cp1252"):
        try:
            texto = bruto.decode(codificacao)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise PlanilhaInvalida("Não foi possível ler o CSV. Salve-o em UTF-8.")
    primeira = texto.split("\n", 1)[0]
    separador = ";" if primeira.count(";") >= primeira.count(",") else ","
    return list(csv.reader(io.StringIO(texto), delimiter=separador))


def ler_planilha(arquivo, nome_arquivo):
    """Lê o arquivo e devolve [(número da linha, {campo: texto})]."""
    nome = (nome_arquivo or "").lower()
    if nome.endswith((".xlsx", ".xlsm")):
        linhas = _linhas_xlsx(arquivo)
    elif nome.endswith(".csv"):
        linhas = _linhas_csv(arquivo)
    else:
        raise PlanilhaInvalida("Envie a planilha em .xlsx (Excel) ou .csv.")

    indice_cabecalho, mapa = None, {}
    for indice, linha in enumerate(linhas[:10]):
        candidato = {}
        for coluna, valor in enumerate(linha or ()):
            campo = _campo_do_cabecalho(valor)
            if campo and campo not in candidato.values():
                candidato[coluna] = campo
        if {"nome", "documento"} <= set(candidato.values()):
            indice_cabecalho, mapa = indice, candidato
            break
    if indice_cabecalho is None:
        raise PlanilhaInvalida(
            "Não encontrei o cabeçalho com as colunas “Nome” e “CPF / CNPJ”. Use a planilha modelo."
        )

    registros = []
    for numero, linha in enumerate(linhas[indice_cabecalho + 1:], start=indice_cabecalho + 2):
        dados = {campo: _texto(linha[coluna]) if coluna < len(linha) else "" for coluna, campo in mapa.items()}
        if not any(dados.values()):
            continue
        registros.append((numero, dados))
    if not registros:
        raise PlanilhaInvalida("A planilha não tem clientes preenchidos abaixo do cabeçalho.")
    if len(registros) > MAX_LINHAS:
        raise PlanilhaInvalida(f"A planilha tem {len(registros)} clientes; o limite é {MAX_LINHAS} por arquivo.")
    return registros


# ---------------------------------------------------------------- conferência

def _limite(campo):
    return Conta._meta.get_field(campo).max_length


def _documentos_existentes():
    existentes = {}
    for pk, documento, nome in Conta.objects.values_list("pk", "documento", "nome"):
        existentes.setdefault(_digitos(documento) or documento, (pk, nome))
    return existentes


def analisar(registros, atualizar_existentes=False, completar_cep=False, consultar_cep=None):
    """Confere cada linha e diz o que será feito.

    Devolve uma lista de dicts serializáveis em JSON (vão para a sessão):
    {linha, dados, acao: novo|atualizar|ignorar|erro, conta_id, erros, avisos}
    """
    existentes = _documentos_existentes()
    vistos = {}
    consultas = 0
    itens = []
    for numero, bruto in registros:
        erros, avisos = [], []
        dados = {campo: (bruto.get(campo) or "").strip() for campo in CAMPOS}

        if not dados["nome"]:
            erros.append("Nome em branco.")
        digitos = _digitos(dados["documento"])
        if not digitos:
            erros.append("CPF/CNPJ em branco.")
        elif len(digitos) not in (11, 14):
            erros.append(f"CPF/CNPJ com {len(digitos)} dígitos (CPF tem 11, CNPJ tem 14).")

        tipo_texto = _norm(dados["tipo_pessoa"])
        tipo = TIPOS.get(tipo_texto)
        if tipo_texto and not tipo:
            erros.append(f"Tipo de pessoa “{dados['tipo_pessoa']}” inválido: use PF ou PJ.")
        if not tipo and len(digitos) in (11, 14):
            tipo = Conta.TipoPessoa.PF if len(digitos) == 11 else Conta.TipoPessoa.PJ
        if tipo == Conta.TipoPessoa.PF and len(digitos) == 14:
            erros.append("Marcado como PF, mas o documento é um CNPJ.")
        if tipo == Conta.TipoPessoa.PJ and len(digitos) == 11:
            erros.append("Marcado como PJ, mas o documento é um CPF.")
        dados["tipo_pessoa"] = tipo or Conta.TipoPessoa.NAO_INFORMADO
        if len(digitos) == 11 and not cpf_valido(digitos):
            avisos.append("CPF com dígito verificador inválido: confira o número.")
        if len(digitos) == 14 and not cnpj_valido(digitos):
            avisos.append("CNPJ com dígito verificador inválido: confira o número.")
        if digitos:
            dados["documento"] = formatar_documento(digitos)

        status_texto = _norm(dados["status"])
        if status_texto and status_texto not in STATUS:
            erros.append(f"Etapa “{dados['status']}” inválida: use Lead, Negociação ou Cliente.")
        dados["status"] = STATUS.get(status_texto, "")

        if dados["email"]:
            dados["email"] = dados["email"].lower()
            try:
                validate_email(dados["email"])
            except ValidationError:
                erros.append(f"E-mail “{dados['email']}” inválido.")

        cep = _digitos(dados["cep"])
        if cep and len(cep) != 8:
            erros.append(f"CEP “{dados['cep']}” inválido: precisa ter 8 dígitos.")
        elif cep:
            dados["cep"] = f"{cep[:5]}-{cep[5:]}"

        cpf_rep = _digitos(dados["representante_cpf"])
        if cpf_rep:
            if len(cpf_rep) != 11:
                erros.append("CPF do representante precisa ter 11 dígitos.")
            else:
                dados["representante_cpf"] = formatar_documento(cpf_rep)

        if dados["uf"]:
            dados["uf"] = dados["uf"].upper()
            if dados["uf"] not in UFS:
                erros.append(f"UF “{dados['uf']}” inválida.")

        if (
            completar_cep and consultar_cep and len(cep) == 8 and not erros
            and not (dados["endereco"] and dados["bairro"] and dados["cidade"] and dados["uf"])
        ):
            if consultas >= MAX_CONSULTAS_CEP:
                avisos.append("Endereço não completado: limite de consultas de CEP por importação.")
            else:
                consultas += 1
                try:
                    endereco = consultar_cep(cep)
                except Exception:
                    endereco = None
                    avisos.append("Serviço de CEP indisponível: endereço não completado.")
                else:
                    if endereco is None:
                        avisos.append("CEP não encontrado na base nacional.")
                if endereco:
                    completados = []
                    for campo, chave in (("endereco", "logradouro"), ("bairro", "bairro"), ("cidade", "cidade"), ("uf", "uf")):
                        if not dados[campo] and endereco.get(chave):
                            dados[campo] = endereco[chave]
                            completados.append(campo)
                    if dados["uf"] and endereco.get("uf") and dados["uf"] != endereco["uf"]:
                        avisos.append(f"A UF informada ({dados['uf']}) difere da UF do CEP ({endereco['uf']}).")
                    if completados:
                        avisos.append("Endereço completado pelo CEP: confira o número.")

        for campo in CAMPOS:
            limite = _limite(campo)
            if limite and len(dados[campo]) > limite:
                dados[campo] = dados[campo][:limite]
                avisos.append(f"{dict((c[0], c[1]) for c in COLUNAS)[campo]} cortado em {limite} caracteres.")

        acao, conta_id = "novo", None
        if erros:
            acao = "erro"
        elif digitos in vistos:
            acao = "erro"
            erros.append(f"CPF/CNPJ repetido na planilha (já está na linha {vistos[digitos]}).")
        elif digitos in existentes:
            conta_id, nome_atual = existentes[digitos]
            if atualizar_existentes:
                acao = "atualizar"
                avisos.append(f"Já cadastrado como “{nome_atual}”: os campos preenchidos serão atualizados.")
            else:
                acao = "ignorar"
                avisos.append(f"Já cadastrado como “{nome_atual}”: não será alterado.")
        if digitos and digitos not in vistos:
            vistos[digitos] = numero

        if acao == "novo":
            exigidos = OBRIGATORIOS_CADASTRO + OBRIGATORIOS_POR_TIPO.get(dados["tipo_pessoa"], ())
            faltando = [ROTULOS[campo] for campo in exigidos if not dados.get(campo)]
            if faltando:
                avisos.append("Cadastro incompleto (complete depois no cliente): falta " + ", ".join(faltando) + ".")

        itens.append(
            {"linha": numero, "dados": dados, "acao": acao, "conta_id": conta_id, "erros": erros, "avisos": avisos}
        )
    return itens


def resumo(itens):
    contagem = {"novo": 0, "atualizar": 0, "ignorar": 0, "erro": 0}
    for item in itens:
        contagem[item["acao"]] += 1
    contagem["total"] = len(itens)
    return contagem


# ---------------------------------------------------------------- gravação

@transaction.atomic
def importar(itens):
    """Grava as linhas conferidas. Nas atualizações, só sobrescreve o que veio preenchido."""
    existentes = _documentos_existentes()
    criados = atualizados = ignorados = 0
    for item in itens:
        if item["acao"] not in ("novo", "atualizar"):
            continue
        dados = dict(item["dados"])
        digitos = _digitos(dados["documento"])
        atual = existentes.get(digitos)
        if item["acao"] == "novo":
            if atual:
                # Cadastrado por outra pessoa entre a conferência e a confirmação.
                ignorados += 1
                continue
            dados["status"] = dados["status"] or Conta.Status.LEAD
            conta = Conta.objects.create(**dados)
            existentes[digitos] = (conta.pk, conta.nome)
            criados += 1
            continue
        if not atual:
            ignorados += 1
            continue
        conta = Conta.objects.get(pk=atual[0])
        alterados = []
        for campo, valor in dados.items():
            if campo == "documento" or not valor:
                continue
            if campo == "tipo_pessoa" and valor == Conta.TipoPessoa.NAO_INFORMADO:
                continue
            if getattr(conta, campo) != valor:
                setattr(conta, campo, valor)
                alterados.append(campo)
        if alterados:
            conta.save(update_fields=alterados)
            atualizados += 1
        else:
            ignorados += 1
    return {"criados": criados, "atualizados": atualizados, "ignorados": ignorados}
