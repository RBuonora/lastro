"""Mapa papel → devedor efetivo do risco.

Fonte da verdade: mapa_risco.csv (na raiz do projeto), que você mantém.
Colunas: codigo_if;tipo;veiculo;devedor;cnpj_devedor;grupo;lastro;fonte

`python -m lastro.mapa_risco` importa o CSV e gera dados/mapa_pendentes.csv com os
CRI/CRA que negociaram na B3 e ainda não têm devedor — é só preencher e importar de novo.
Próximas fontes para preencher sozinho: ANBIMA Data (cedentes/devedores, ofertas desde
dez/2025) e leitura do termo de securitização por IA.
"""
import io
from pathlib import Path

import pandas as pd

from .db import conectar, upsert
from .util import ler_texto, norm_nome, sniff_sep, so_digitos

RAIZ = Path(__file__).resolve().parent.parent
CSV = RAIZ / "mapa_risco.csv"
PEND = RAIZ / "dados" / "mapa_pendentes.csv"
COLS = ["codigo_if", "tipo", "veiculo", "devedor", "cnpj_devedor", "grupo", "lastro", "fonte"]


def importar(con=None, caminho=CSV):
    con = con or conectar()
    txt = ler_texto(Path(caminho).read_bytes())
    df = pd.read_csv(io.StringIO(txt), sep=sniff_sep(txt), dtype=str, keep_default_na=False)
    df.columns = [c.strip().lower() for c in df.columns]
    for c in COLS:
        if c not in df:
            df[c] = ""
    df = df[df.codigo_if.str.strip() != ""]
    df["codigo_if"] = df.codigo_if.str.strip().str.upper()
    df["devedor_n"] = df.devedor.map(norm_nome)
    df["cnpj_devedor"] = df.cnpj_devedor.map(so_digitos)
    cols = COLS + ["devedor_n"]
    upsert(con, "mapa_risco", cols, df[cols].itertuples(index=False, name=None))
    return len(df)


def pendentes(con=None):
    con = con or conectar()
    rows = con.execute("""
        SELECT n.codigo_if, MAX(n.tipo) AS tipo, MAX(n.emissor) AS veiculo, COUNT(*) AS negocios,
               SUM(n.volume) AS volume, MAX(n.data) AS ultimo
        FROM negocios n LEFT JOIN mapa_risco m ON m.codigo_if = n.codigo_if
        WHERE n.tipo IN ('CRI','CRA') AND m.codigo_if IS NULL
        GROUP BY n.codigo_if ORDER BY volume DESC""").fetchall()
    df = pd.DataFrame([dict(r) for r in rows], columns=["codigo_if", "tipo", "veiculo", "negocios", "volume", "ultimo"])
    for c in ("devedor", "cnpj_devedor", "grupo", "lastro"):
        df[c] = ""
    df["fonte"] = "manual"
    PEND.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(PEND, sep=";", index=False)
    return df


if __name__ == "__main__":
    n = importar() if CSV.exists() else 0
    p = pendentes()
    print(f"mapa_risco: {n} papéis mapeados | {len(p)} CRI/CRA negociados sem devedor → {PEND}")
