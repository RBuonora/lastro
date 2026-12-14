"""Coletor B3 — Boletim Diário do Mercado > Balcão > Renda Fixa > "Negócio a Negócio".

A B3 só guarda ~20 dias para consulta, então rode todo dia e acumule.
Primeira versão: lê os arquivos que você salvar em dados/b3/ (CSV, TXT ou XLSX
exportados do boletim). Aceita uma linha de título antes do cabeçalho.

Colunas do glossário B3: Instrumento Financeiro, Emissor, Código IF, Quantidade Negociada,
Preço Negócio, Volume Financeiro (R$), Taxa Negócio, Origem Negócio, Horário Negócio,
Data Negócio, Cód. Identificador do Negócio, Código Isin, Data Liquidação, Situação do Negócio.
"""
import argparse
import io
from pathlib import Path

import pandas as pd

from .db import conectar, upsert
from .util import achar_col, ler_texto, norm_nome, num_br, sniff_sep

PASTA = Path(__file__).resolve().parent.parent / "dados" / "b3"
TIPOS = {"DEB", "CRI", "CRA", "NC", "CFF", "CDCA", "LF", "LFS", "LFSN", "LFSC", "LIG", "COE"}


def _df_de_arquivo(p: Path):
    if p.suffix.lower() in (".xlsx", ".xls"):
        bruto = pd.read_excel(p, header=None, dtype=str).fillna("")
    else:
        linhas = ler_texto(p.read_bytes()).splitlines()
        ini = next((i for i, l in enumerate(linhas[:15]) if "digo if" in l.lower() or "ticker symbol" in l.lower()), None)
        if ini is None:
            raise ValueError(f"{p.name}: não achei o cabeçalho com 'Código IF'")
        txt = "\n".join(linhas[ini:])
        df = pd.read_csv(io.StringIO(txt), sep=sniff_sep(txt), dtype=str, keep_default_na=False)
        df.columns = [str(x).strip() for x in df.columns]
        return df
    # acha a linha do cabeçalho (a que contém "Código IF")
    for i in range(min(15, len(bruto))):
        linha = " ".join(map(str, bruto.iloc[i].tolist())).lower()
        if "digo if" in linha or "ticker symbol" in linha:
            df = bruto.iloc[i + 1:].copy()
            df.columns = [str(x).strip() for x in bruto.iloc[i]]
            return df.reset_index(drop=True)
    raise ValueError(f"{p.name}: não achei o cabeçalho com 'Código IF'")


def padronizar(df):
    c = df.columns
    col = dict(
        tipo=achar_col(c, r"instrumento", r"instrument_type"),
        emissor=achar_col(c, r"^emissor", r"issuer"),
        cod=achar_col(c, r"codigo_if", r"ticker"),
        qtd=achar_col(c, r"quantidade", r"traded_quantity"),
        pu=achar_col(c, r"preco", r"price"),
        vol=achar_col(c, r"volume"),
        taxa=achar_col(c, r"taxa", r"rate"),
        orig=achar_col(c, r"origem", obrigatorio=False),
        hora=achar_col(c, r"horario", r"time", obrigatorio=False),
        data=achar_col(c, r"data_negocio", r"trade_date"),
        id=achar_col(c, r"identificador", r"identification"),
        isin=achar_col(c, r"isin", obrigatorio=False),
        liq=achar_col(c, r"liquidacao", r"settlement", obrigatorio=False),
        sit=achar_col(c, r"situacao", r"status", obrigatorio=False),
    )
    g = lambda k: df[col[k]] if col[k] else pd.Series([None] * len(df), index=df.index)
    data = pd.to_datetime(g("data"), format="%d/%m/%Y", errors="coerce").dt.strftime("%Y-%m-%d")
    out = pd.DataFrame(dict(
        id_negocio=g("id").astype(str).str.strip(),
        tipo=g("tipo").str.strip().str.upper(),
        emissor=g("emissor").str.strip(),
        emissor_n=g("emissor").map(norm_nome),
        codigo_if=g("cod").str.strip().str.upper(),
        isin=g("isin"),
        quantidade=g("qtd").map(num_br),
        pu=g("pu").map(num_br),
        volume=g("vol").map(num_br),
        taxa=g("taxa").map(num_br),
        origem=g("orig"),
        hora=g("hora"),
        data=data,
        liquidacao=g("liq"),
        situacao=g("sit"),
    ))
    out = out[out.codigo_if.notna() & (out.codigo_if != "") & out.id_negocio.ne("")]
    return out.drop_duplicates("id_negocio")


def importar_pasta(pasta=PASTA, con=None):
    con = con or conectar()
    total = 0
    for p in sorted(Path(pasta).glob("*")):
        if p.suffix.lower() not in (".csv", ".txt", ".xlsx", ".xls"):
            continue
        df = padronizar(_df_de_arquivo(p))
        upsert(con, "negocios", list(df.columns), df.astype(object).where(df.notna(), None).itertuples(index=False, name=None))
        total += len(df)
        print(f"{p.name}: {len(df)} negócios")
    con.commit()
    return total


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pasta", default=str(PASTA))
    importar_pasta(ap.parse_args().pasta)
