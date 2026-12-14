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
from lastro.consulta import empresa
con = conectar()
q = lambda sql, *a: [dict(r) for r in con.execute(sql, a)]
print("### Ofertas por tipo (top 12)")
for r in q("SELECT tipo, COUNT(*) n, SUM(CASE WHEN devedor_tipo='identificado' THEN 1 ELSE 0 END) dev_ident, SUM(CASE WHEN devedor_tipo='pulverizado' THEN 1 ELSE 0 END) pulv, SUM(CASE WHEN cnpj_devedor IS NOT NULL THEN 1 ELSE 0 END) com_cnpj FROM ofertas GROUP BY tipo ORDER BY n DESC LIMIT 12"):
    print(r)
print("### Maiores devedores de CRI/CRA (volume)")
for r in q("SELECT devedor_n, COUNT(*) n, ROUND(CAST(SUM(volume)/1e6 AS NUMERIC),0) vol_mi FROM ofertas WHERE tipo IN ('CRI','CRA') AND devedor_n IS NOT NULL GROUP BY devedor_n ORDER BY SUM(volume) DESC LIMIT 15"):
    print(r)
for nome in sys.argv[1:] or ["Iguatemi"]:
    if nome.startswith("--"): continue
    r = empresa(con, nome)
    print(f"### Consulta '{nome}': {len(r['ofertas_cvm'])} ofertas")
    for o in r["ofertas_cvm"][:12]:
        print({k: o[k] for k in ("tipo","emissor","emissao","serie","data","vencimento","volume","indexador","juros","devedor")})
