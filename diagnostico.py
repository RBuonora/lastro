"""Diagnóstico (workflow 'Lastro - diagnostico').

    python diagnostico.py --csv          -> colunas e valores dos CSVs da CVM
    python diagnostico.py Rumo Iguatemi  -> resumo da base + consulta desses grupos
"""
import io
import sys
import zipfile

import pandas as pd
import requests

from lastro.consulta import _imprimir, empresa
from lastro.cvm_ofertas import ARQS, URL
from lastro.db import conectar
from lastro.util import ler_texto, sniff_sep

args = [a for a in sys.argv[1:] if not a.startswith("--")]

if "--csv" in sys.argv:
    z = zipfile.ZipFile(io.BytesIO(requests.get(URL, timeout=120).content))
    for n in z.namelist():
        if n.lower() not in ARQS:
            continue
        t = ler_texto(z.read(n))
        df = pd.read_csv(io.StringIO(t), sep=sniff_sep(t), dtype=str, keep_default_na=False)
        print(f"\n### {n}: {len(df)} linhas")
        tcol = "Tipo_Ativo" if "Tipo_Ativo" in df else "Valor_Mobiliario"
        for c in df.columns:
            if any(k in c.lower() for k in ("incentiv", "status", "avaliador", "publico_alvo", "ultimo_comunicado")):
                vc = df[c].replace("", pd.NA).dropna()
                print(f"-- {c}: {vc.size} preenchidos | {vc.value_counts().head(12).to_dict()}"[:1400])
        deb = df[df[tcol].str.contains("deb", case=False)]
        print(f"   debêntures: {len(deb)}")
        for c in deb.columns:
            if "incentiv" in c.lower() or c in ("Data_Vencimento",):
                vc = deb[c].replace("", pd.NA).dropna()
                print(f"   DEB {c}: {vc.size} preenchidos | {vc.value_counts().head(6).to_dict()}"[:600])
else:
    con = conectar()
    q = lambda sql, *a: [dict(r) for r in con.execute(sql, a)]
    print("### Resumo dos grupos")
    print(q("SELECT COUNT(*) AS razoes, COUNT(DISTINCT grupo) AS grupos FROM entidades")[0])
    print("### Maiores grupos por volume")
    for r in q("SELECT grupo, COUNT(*) ent, ROUND(CAST(SUM(vol)/1e9 AS NUMERIC),1) vol_bi FROM entidades GROUP BY grupo ORDER BY SUM(vol) DESC LIMIT 25"):
        print(r)
    for nome in args or ["Rumo"]:
        print(f"\n### Consulta '{nome}'")
        _imprimir(empresa(con, nome))
