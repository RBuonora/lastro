"""Coletor CVM — Ofertas Públicas de Distribuição (dados.cvm.gov.br).

Baixa oferta_distribuicao.zip, lê oferta_distribuicao.csv e oferta_resolucao_160.csv
e grava em `ofertas`. As colunas são achadas por nome (a CVM já mudou o layout antes);
rode `python -m lastro.cvm_ofertas --colunas` para ver o cabeçalho real.
"""
import argparse
import io
import zipfile

import pandas as pd
import requests

from .db import conectar, upsert
from .util import achar_col, ler_texto, norm_nome, num_br, sniff_sep, so_digitos

URL = "https://dados.cvm.gov.br/dados/OFERTA/DISTRIB/DADOS/oferta_distribuicao.zip"
ARQS = ("oferta_distribuicao.csv", "oferta_resolucao_160.csv")


def tipo_padrao(v):
    s = norm_nome(v)
    if "IMOBILIARIO" in s or s.startswith("CRI"):
        return "CRI"
    if "AGRONEGOCIO" in s or s.startswith("CRA"):
        return "CRA"
    if "DEBENTURE" in s:
        return "DEB"
    if "NOTA COMERCIAL" in s or "NOTAS COMERCIAIS" in s:
        return "NC"
    if "DIREITOS CREDITORIOS" in s or "FIDC" in s:
        return "FIDC"
    return s[:30] or None


def ler_zip(conteudo: bytes):
    frames = {}
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        for nome in z.namelist():
            if nome.lower() in ARQS:
                txt = ler_texto(z.read(nome))
                frames[nome.lower()] = pd.read_csv(io.StringIO(txt), sep=sniff_sep(txt), dtype=str, keep_default_na=False)
    return frames


def padronizar(df, arquivo):
    c = df.columns
    col = dict(
        id=achar_col(c, r"numero_requerimento", r"numero_processo", r"^id", r"protocolo"),
        tipo=achar_col(c, r"valor_mobiliario", r"tipo_ativo", r"^ativo", r"tipo_.*(titulo|valor)"),
        cnpj=achar_col(c, r"cnpj_emissor", r"cnpj.*emissor", r"^cnpj"),
        nome=achar_col(c, r"nome_emissor", r"emissor$", r"denom.*emissor", r"razao_social"),
        serie=achar_col(c, r"serie", obrigatorio=False),
        data=achar_col(c, r"data_encerramento", r"data_registro", r"data_.*(oferta|inicio|requerimento)", r"^data", obrigatorio=False),
        vol=achar_col(c, r"valor_total", r"volume", r"valor_.*(registrado|ofertado|emissao)", obrigatorio=False),
        dev=achar_col(c, r"nome.*devedor", r"devedor", r"cedente", obrigatorio=False),
        cdev=achar_col(c, r"cnpj.*devedor", r"cnpj.*cedente", obrigatorio=False),
        st=achar_col(c, r"status", r"situacao", obrigatorio=False),
    )
    g = lambda k: df[col[k]] if col[k] else pd.Series([None] * len(df), index=df.index)
    out = pd.DataFrame(dict(
        id=arquivo[:6] + ":" + g("id").astype(str),
        arquivo=arquivo,
        tipo=g("tipo").map(tipo_padrao),
        cnpj_emissor=g("cnpj").map(so_digitos),
        emissor=g("nome"),
        emissor_n=g("nome").map(norm_nome),
        serie=g("serie"),
        data=g("data"),
        volume=g("vol").map(num_br),
        devedor=g("dev"),
        cnpj_devedor=g("cdev").map(lambda v: so_digitos(v) or None),
        status=g("st"),
    ))
    return out.drop_duplicates("id"), col


def gravar(con, df):
    upsert(con, "ofertas", list(df.columns), df.astype(object).where(df.notna(), None).itertuples(index=False, name=None))


def rodar(conteudo=None, so_colunas=False):
    if conteudo is None:
        r = requests.get(URL, timeout=120)
        r.raise_for_status()
        conteudo = r.content
    frames = ler_zip(conteudo)
    if not frames:
        raise RuntimeError("ZIP sem os CSVs esperados — confira o layout no dicionário da CVM.")
    con = conectar() if not so_colunas else None
    for nome, df in frames.items():
        if so_colunas:
            print(nome, "→", list(df.columns))
            continue
        pad, mapa = padronizar(df, nome)
        gravar(con, pad)
        print(f"{nome}: {len(pad)} ofertas | colunas usadas: { {k: v for k, v in mapa.items() if v} }")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--colunas", action="store_true", help="só mostra o cabeçalho dos CSVs")
    ap.add_argument("--zip", help="usar um zip já baixado em vez de baixar")
    a = ap.parse_args()
    rodar(open(a.zip, "rb").read() if a.zip else None, so_colunas=a.colunas)
