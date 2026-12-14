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
import hashlib

from .util import achar_col, agencia_rating, ler_texto, norm_nome, num_br, parse_devedor, sniff_sep, so_digitos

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


def _iso(v):
    """'2024-06-27', '27/06/2024' ou '2024-06-27 00:00:00' -> '2024-06-27'."""
    if not isinstance(v, str) or not v.strip():
        return None
    v = v.strip()[:10]
    if len(v) == 10 and v[2] == "/" and v[5] == "/":
        return f"{v[6:]}-{v[3:5]}-{v[:2]}"
    return v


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
    op = lambda *p: achar_col(c, *p, obrigatorio=False)
    col = dict(
        proc=op(r"^numero_requerimento$", r"^numero_processo$"),
        reg=op(r"numero_registro_oferta", r"^numero_processo$"),
        tipo=achar_col(c, r"^valor_mobiliario$", r"^tipo_ativo$", r"valor_mobiliario", r"tipo_ativo"),
        cnpj=achar_col(c, r"^cnpj_emissor$", r"cnpj.*emissor"),
        nome=achar_col(c, r"^nome_emissor$", r"emissor$"),
        emissao=op(r"^emissao$"),
        serie=op(r"^serie$"),
        data=op(r"^data_encerramento", r"^data_registro", r"^data_inicio"),
        data2=op(r"^data_registro"), data3=op(r"^data_inicio_oferta$", r"^data_requerimento$"), data4=op(r"^data_emissao$", r"^data_protocolo$"),
        venc=op(r"^data_vencimento$"),
        vol=op(r"^valor_total_registrado$", r"^valor_total$", r"valor_total"),
        idx=op(r"^atualizacao_monetaria$"),
        juros=op(r"^juros$"),
        especie=op(r"^especie_ativo$"),
        gar=op(r"descricao_garantias"),
        lastro=op(r"descricao_lastro"),
        inc=op(r"incentiv"),
        lider=op(r"^nome_lider$"),
        dev=op(r"identificacao_devedores", r"devedor"),
        cdev=op(r"cnpj.*devedor"),
        st=op(r"^status", r"situacao"),
        rating=op(r"avaliador_risco"),
    )
    g = lambda k: df[col[k]] if col[k] else pd.Series([""] * len(df), index=df.index)
    chave = (arquivo[:6] + "|" + g("proc") + "|" + g("reg") + "|" + g("emissao") + "|" + g("serie") + "|" + g("tipo")
             + "|" + g("cnpj") + "|" + df.index.astype(str))
    parsed = g("dev").map(parse_devedor)
    dev_nome = parsed.map(lambda x: x[0])
    vazio = lambda s: s.where(s.astype(str).str.strip() != "", None)
    out = pd.DataFrame(dict(
        id=chave.map(lambda k: hashlib.md5(k.encode()).hexdigest()[:20]),
        arquivo=arquivo,
        tipo=g("tipo").map(tipo_padrao),
        cnpj_emissor=g("cnpj").map(so_digitos),
        emissor=g("nome"),
        emissor_n=g("nome").map(norm_nome),
        emissao=vazio(g("emissao")),
        serie=vazio(g("serie")),
        data=vazio(g("data")).fillna(vazio(g("data2"))).fillna(vazio(g("data3"))).fillna(vazio(g("data4"))).map(_iso),
        vencimento=vazio(g("venc")),
        volume=g("vol").map(num_br),
        indexador=vazio(g("idx")),
        juros=vazio(g("juros")),
        especie=vazio(g("especie")),
        garantias=vazio(g("gar")).map(lambda v: v[:1000] if isinstance(v, str) else v),
        lastro=vazio(g("lastro")).map(lambda v: v[:500] if isinstance(v, str) else v),
        incentivada=vazio(g("inc")),
        lider=vazio(g("lider")),
        devedor_texto=vazio(g("dev")).map(lambda v: v[:1000] if isinstance(v, str) else v),
        devedor=dev_nome,
        devedor_n=dev_nome.map(lambda v: norm_nome(v) if isinstance(v, str) and v else None),
        cnpj_devedor=[so_digitos(a) or b for a, b in zip(g("cdev"), parsed.map(lambda x: x[1]))],
        devedor_tipo=parsed.map(lambda x: x[2]),
        status=vazio(g("st")),
        agencia_rating=g("rating").map(agencia_rating),
    ))
    out["cnpj_devedor"] = out.cnpj_devedor.map(lambda v: v if isinstance(v, str) and v else None)
    out["devedor"] = out.devedor.map(lambda v: v if isinstance(v, str) and v else None)
    return out.drop_duplicates("id"), col


def gravar(con, df, arquivo=None):
    if arquivo:  # o CSV da CVM é um retrato completo: troca tudo daquele arquivo
        con.execute("DELETE FROM ofertas WHERE arquivo = ? OR arquivo IS NULL", (arquivo,))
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
    con.execute("DELETE FROM ofertas WHERE arquivo NOT IN (?, ?) OR arquivo IS NULL", ARQS) if con else None
    for nome, df in frames.items():
        if so_colunas:
            print(nome, "→", list(df.columns))
            continue
        pad, mapa = padronizar(df, nome)
        gravar(con, pad, nome)
        print(f"{nome}: {len(pad)} ofertas | colunas usadas: { {k: v for k, v in mapa.items() if v} }")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--colunas", action="store_true", help="só mostra o cabeçalho dos CSVs")
    ap.add_argument("--zip", help="usar um zip já baixado em vez de baixar")
    a = ap.parse_args()
    rodar(open(a.zip, "rb").read() if a.zip else None, so_colunas=a.colunas)
