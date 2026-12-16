"""Grupos econômicos ("aglomerados"): a unidade de risco do site.

1. Automático: razões sociais que começam com a mesma palavra característica viram um grupo
   (RUMO S.A., RUMO MALHA PAULISTA, RUMO MALHA CENTRAL -> RUMO). Nome que começa com palavra
   genérica (BANCO, COMPANHIA, CONCESSIONARIA...) fica sozinho até você agrupar.
2. Manual: grupos.csv  (grupo;contem)  — toda entidade cujo nome contém `contem` (palavra inteira)
   ou cuja raiz de CNPJ (8 dígitos) é `contem` vai para `grupo`. A regra mais longa vence.
       RUMO AGRO;RUMO AGRONEGOCIOS        -> tira a Rumo Agronegócios do grupo RUMO
       SIMPAR;VAMOS LOCACAO               -> põe a Vamos dentro da Simpar
       SABESP;COMPANHIA DE SANEAMENTO BASICO DO ESTADO DE SAO PAULO

    python -m lastro.grupos           # reconstrói a tabela entidades
"""
import io
import re
import unicodedata
from pathlib import Path

import pandas as pd

from .db import conectar, upsert
from .util import ler_texto, norm_nome, sniff_sep, so_digitos

CSV = Path(__file__).resolve().parent.parent / "grupos.csv"

GENERICAS = set("""
A O OS AS DE DA DO DAS DOS E EM
BANCO BCO CIA COMPANHIA CONCESSIONARIA CONCESSAO CONSORCIO EMPRESA EMPRESAS EMPREENDIMENTO EMPREENDIMENTOS
SPE SOCIEDADE CENTRAIS CENTRAL COOPERATIVA COOP AGRO AGROPECUARIA AGRICOLA TRANSMISSORA TRANSMISSAO
ENERGIA ENERGETICA GERACAO GERADORA DISTRIBUIDORA DISTRIBUICAO RODOVIAS RODOVIA AUTOPISTA AEROPORTO AEROPORTOS
SANEAMENTO INDUSTRIA INDUSTRIAS COMERCIO COMERCIAL INCORPORADORA INCORPORACOES INCORPORACAO CONSTRUTORA
CONSTRUCOES SERVICOS PARQUE PARQUES EOLICO EOLICA EOLICAS SOLAR FOTOVOLTAICA UTE UHE PCH GRUPO REDE LOJAS
BRASIL BRASILEIRA BRASILEIRO NACIONAL FUNDO INVESTIMENTO INVESTIMENTOS IMOBILIARIO IMOBILIARIA NOVA NOVO
SAO SANTA SANTO RIO PORTO TERMINAL TERMINAIS LINHAS LINHA HOSPITAL ESTADO MUNICIPIO GOVERNO SECRETARIA
USINA USINAS ACUCAR ALCOOL BIOENERGIA LOGISTICA TRANSPORTES TRANSPORTE LOCACAO LOCADORA SECURITIZADORA
CREDITO FINANCEIRA FINANCEIRO SHOPPING CENTER CENTERS EDUCACIONAL ASSOCIACAO INSTITUTO FAZENDA FAZENDAS
DEVEDORA DEVEDOR DEVEDORES CEDENTE CEDENTES PESSOAS PESSOA FISICAS JURIDICAS VENTOS AGUAS AGUA VILA INFRAESTRUTURA
UFV VIA VIAS SERRA CASA CASAS METALURGICA ACOS ACO IND INDS INDUSTRIAL TELECOMUNICACOES TELECOM REFRIGERACAO
ECONOMICO MINERACAO MINERADORA SIDERURGICA SIDERURGIA PETROLEO PETROQUIMICA GAS QUIMICA PAPEL CELULOSE ALIMENTOS
FRIGORIFICO HOTEL HOTEIS CLINICA SAUDE TECNOLOGIA RESIDENCIAL CONDOMINIO LOTEAMENTO LOTEADORA URBANISMO
ADMINISTRADORA ADMINISTRACAO GESTAO BENS IMOVEIS IMOVEL PROPERTIES REALTY DESENVOLVIMENTO NEGOCIOS TRADING
PRINCIPAL PRINCIPAIS BRAZIL BRAZILIAN ACUCAREIRA PAULISTA PAULISTANA ESTADUAL ESTADUAIS MUNICIPAL MINEIRA MINEIRO CARIOCA FLUMINENSE GAUCHA GAUCHO PARANAENSE
BAIANA BAIANO CATARINENSE AMAZONAS NORDESTE NORTE SUL SUDESTE CENTRO OESTE LESTE INTERIOR LITORAL
FERROVIA FERROVIAS FERROVIARIA METRO METROVIARIA TRENS TRANSPORTADORA PORTUARIA
COMERCIALIZADORA EXPORTADORA IMPORTADORA ARMAZENS CEREAIS GRAOS SEMENTES INSUMOS FERTILIZANTES TERRAS
""".split())

MARCA_PJ = re.compile(r"\b(S\.?\s?A|S/A|LTDA|EIRELI|ME|EPP|SPE|FUNDO|FII|COOPERATIVA|COMPANHIA|CIA|BANCO|HOLDING|"
                      r"PARTICIPA\w*|EMPREEND\w*|INCORPORA\w*|AGRO\w*|ENERGIA|CONSTRU\w*|COMERCI\w*|INDUSTRIA\w*|"
                      r"SERVICOS|ASSOCIACAO|INSTITUTO|USINA|ADMINISTRA\w*)\b", re.I)
ANTIGO = "2005-01-01"   # ofertas antes disso: volumes em moedas antigas e emissores extintos


def eh_pj(nome):
    t = unicodedata.normalize("NFKD", str(nome or "")).encode("ascii", "ignore").decode()
    return bool(MARCA_PJ.search(t))


def chave_auto(nome_n, nome=None, papeis=""):
    toks = (nome_n or "").split()
    if not toks:
        return None
    if "emissor" not in (papeis or "") and nome is not None and not eh_pj(nome):
        return nome_n          # parece pessoa física (devedor de CRA/CRI): não agrupa pelo primeiro nome
    if toks[0] in GENERICAS or len(toks[0]) < 3 or toks[0].isdigit():
        return nome_n          # nome genérico: não agrupa sozinho
    return toks[0]


def carregar_regras(caminho=CSV):
    if not Path(caminho).exists():
        return []
    txt = ler_texto(Path(caminho).read_bytes())
    df = pd.read_csv(io.StringIO(txt), sep=sniff_sep(txt), dtype=str, keep_default_na=False)
    df.columns = [c.strip().lower() for c in df.columns]
    regras = []
    for g, c in zip(df["grupo"], df["contem"]):
        g, c = norm_nome(g), c.strip()
        if not g or not c:
            continue
        d = so_digitos(c)
        regras.append((g, d[:8], "cnpj") if len(d) >= 8 and d == c.replace(".", "").replace("/", "").replace("-", "")
                      else (g, norm_nome(c), "nome"))
    return sorted(regras, key=lambda r: -len(r[1]))


def grupo_de(nome_n, cnpj, regras, nome=None, papeis=""):
    raiz = cnpj[:8] if isinstance(cnpj, str) else ""
    for g, padrao, tipo in regras:
        if tipo == "cnpj" and raiz and raiz == padrao:
            return g, "manual"
        if tipo == "nome" and f" {padrao} " in f" {nome_n} ":
            return g, "manual"
    return chave_auto(nome_n, nome, papeis), "auto"


def entidades_brutas(con):
    """Toda razão social que carrega risco: emissor direto (DEB/NC/NP) ou devedor de CRI/CRA."""
    sql = [
        ("SELECT emissor AS nome, emissor_n AS nome_n, cnpj_emissor AS cnpj, 'emissor' AS papel, COUNT(*) AS n, SUM(volume) AS vol "
         "FROM ofertas WHERE tipo IN ('DEB','NC','NOTAS PROMISSORIAS') AND data >= '%s' AND UPPER(COALESCE(status,'')) NOT IN ('REGISTRO CADUCADO','OFERTA REVOGADA','REQUERIMENTO EXPIRADO') GROUP BY emissor, emissor_n, cnpj_emissor"),
        ("SELECT devedor AS nome, devedor_n AS nome_n, cnpj_devedor AS cnpj, 'devedor' AS papel, COUNT(*) AS n, SUM(volume) AS vol "
         "FROM ofertas WHERE tipo IN ('CRI','CRA','OUTROS TITULOS DE SECURITIZACA') AND devedor_n IS NOT NULL AND devedor_n NOT LIKE '%SECURITIZ%' AND data >= '%s' AND UPPER(COALESCE(status,'')) NOT IN ('REGISTRO CADUCADO','OFERTA REVOGADA','REQUERIMENTO EXPIRADO') GROUP BY devedor, devedor_n, cnpj_devedor"),
        ("SELECT devedor AS nome, devedor_n AS nome_n, cnpj_devedor AS cnpj, 'devedor' AS papel, COUNT(*) AS n, 0 AS vol "
         "FROM mapa_risco WHERE devedor_n <> '' GROUP BY devedor, devedor_n, cnpj_devedor"),
        ("SELECT emissor AS nome, emissor_n AS nome_n, NULL AS cnpj, 'emissor' AS papel, COUNT(*) AS n, 0 AS vol "
         "FROM negocios WHERE tipo NOT IN ('CRI','CRA') GROUP BY emissor, emissor_n"),
    ]
    rows = []
    for s in sql:
        rows += [dict(r) for r in con.execute(s.replace("'%s'", "'" + ANTIGO + "'"))]
    df = pd.DataFrame(rows, columns=["nome", "nome_n", "cnpj", "papel", "n", "vol"])
    df = df[df.nome_n.notna() & (df.nome_n.astype(str).str.len() > 0)]
    df["vol"] = pd.to_numeric(df.vol, errors="coerce").fillna(0)
    # uma linha por nome normalizado: nome mais usado, CNPJ mais frequente, totais somados
    agg = (df.sort_values("n", ascending=False)
             .groupby("nome_n", as_index=False)
             .agg(nome=("nome", "first"), cnpj=("cnpj", lambda s: next((x for x in s if isinstance(x, str) and x), None)),
                  papeis=("papel", lambda s: ",".join(sorted(set(s)))), n=("n", "sum"), vol=("vol", "sum")))
    return agg


def reconstruir(con=None, caminho=CSV):
    con = con or conectar()
    regras = carregar_regras(caminho)
    ent = entidades_brutas(con)
    gs = [grupo_de(n, c, regras, nm, p) for n, c, nm, p in zip(ent.nome_n, ent.cnpj, ent.nome, ent.papeis)]
    ent["grupo"] = [g for g, _ in gs]
    ent["origem"] = [o for _, o in gs]
    con.execute("DELETE FROM entidades")
    cols = ["nome_n", "nome", "cnpj", "grupo", "origem", "papeis", "n", "vol"]
    upsert(con, "entidades", cols, ent[cols].astype(object).where(ent[cols].notna(), None).itertuples(index=False, name=None))
    return ent


if __name__ == "__main__":
    e = reconstruir()
    top = e.groupby("grupo").agg(ent=("nome", "count"), vol=("vol", "sum")).sort_values("vol", ascending=False)
    print(f"{len(e)} razões sociais em {e.grupo.nunique()} grupos ({(e.origem == 'manual').sum()} por regra manual)")
    print(top.head(20).to_string())
