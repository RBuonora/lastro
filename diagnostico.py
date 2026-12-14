"""Diagnóstico da base e dos arquivos da CVM (rodar pelo workflow 'diagnostico')."""
import io, zipfile, requests, pandas as pd
from lastro.cvm_ofertas import URL, ARQS
from lastro.util import ler_texto, sniff_sep
from lastro.db import conectar

import sys
if '--csv' in sys.argv:
  z = zipfile.ZipFile(io.BytesIO(requests.get(URL, timeout=120).content))
  for n in z.namelist():
      if n.lower() in ARQS:
          t = ler_texto(z.read(n)); df = pd.read_csv(io.StringIO(t), sep=sniff_sep(t), dtype=str, keep_default_na=False)
          print(f"\n### {n}: {len(df)} linhas\nCOLUNAS: {list(df.columns)}")
          for c in df.columns:
              if any(k in c.lower() for k in ("ativo", "valor_mobiliario", "devedor", "lastro", "serie", "codigo", "isin", "rating", "securit")):
                  vc = df[c].replace("", pd.NA).dropna()
                  print(f"\n-- {c}: {vc.size} preenchidos | exemplos: {vc.value_counts().head(8).to_dict()}"[:900])
from lastro.consulta import empresa, _imprimir
con = conectar()
q = lambda sql, *a: [dict(r) for r in con.execute(sql, a)]
print("### Resumo dos grupos")
print(q("SELECT COUNT(*) AS razoes, COUNT(DISTINCT grupo) AS grupos FROM entidades")[0])
print("### Maiores grupos por volume")
for r in q("SELECT grupo, COUNT(*) ent, ROUND(CAST(SUM(vol)/1e9 AS NUMERIC),1) vol_bi FROM entidades GROUP BY grupo ORDER BY SUM(vol) DESC LIMIT 25"):
    print(r)
print("### Grupos com mais razoes sociais (checar misturas)")
for r in q("SELECT grupo, COUNT(*) ent FROM entidades GROUP BY grupo ORDER BY COUNT(*) DESC LIMIT 25"):
    print(r)
for nome in [a for a in sys.argv[1:] if not a.startswith("--")] or ["Rumo"]:
    print(f"\n### Consulta '{nome}'")
    _imprimir(empresa(con, nome))
