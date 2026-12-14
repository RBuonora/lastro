"""Diagnóstico da base e dos arquivos da CVM (rodar pelo workflow 'diagnostico')."""
import io, zipfile, requests, pandas as pd
from lastro.cvm_ofertas import URL, ARQS
from lastro.util import ler_texto, sniff_sep
from lastro.db import conectar

z = zipfile.ZipFile(io.BytesIO(requests.get(URL, timeout=120).content))
for n in z.namelist():
    if n.lower() in ARQS:
        t = ler_texto(z.read(n)); df = pd.read_csv(io.StringIO(t), sep=sniff_sep(t), dtype=str, keep_default_na=False)
        print(f"\n### {n}: {len(df)} linhas\nCOLUNAS: {list(df.columns)}")
        for c in df.columns:
            if any(k in c.lower() for k in ("ativo", "valor_mobiliario", "devedor", "lastro", "serie", "codigo", "isin", "rating", "securit")):
                vc = df[c].replace("", pd.NA).dropna()
                print(f"\n-- {c}: {vc.size} preenchidos | exemplos: {vc.value_counts().head(8).to_dict()}"[:900])
con = conectar()
print("\n### Base: ofertas por tipo")
for r in con.execute("SELECT tipo, COUNT(*) n, SUM(CASE WHEN COALESCE(devedor,'')<>'' THEN 1 ELSE 0 END) com_dev FROM ofertas GROUP BY tipo ORDER BY n DESC LIMIT 15"):
    print(dict(r))
print("\n### Exemplos CRI/CRA com devedor")
for r in con.execute("SELECT tipo, emissor, data, volume, devedor FROM ofertas WHERE tipo IN ('CRI','CRA') AND COALESCE(devedor,'')<>'' ORDER BY data DESC LIMIT 12"):
    print({k: (str(v)[:160] if v else v) for k, v in dict(r).items()})
