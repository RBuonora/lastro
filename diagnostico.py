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

if "--perfis" in sys.argv:
    from lastro.perfis import concorrentes
    con = conectar(ddl=False)
    q = lambda sql, *a: [dict(r) for r in con.execute(sql, a)]
    print("### Totais:", q("""SELECT (SELECT COUNT(*) FROM cnpj_info) AS cnpj_info,
        (SELECT COUNT(*) FROM grupo_perfil WHERE cnae IS NOT NULL) AS grupos_com_setor,
        (SELECT COUNT(*) FROM grupo_perfil WHERE resumo IS NOT NULL) AS com_resumo,
        (SELECT COUNT(*) FROM grupo_perfil WHERE resumo_data IS NOT NULL) AS wiki_consultados,
        (SELECT COUNT(DISTINCT grupo) FROM entidades) AS grupos""")[0])
    print("### Últimos verbetes associados (grupo -> verbete)")
    for r in q("SELECT grupo, resumo_titulo, SUBSTR(resumo,1,90) AS ini FROM grupo_perfil WHERE resumo IS NOT NULL ORDER BY resumo_data DESC, grupo LIMIT 40"):
        print(f"   {r['grupo'][:34]:<36}-> {r['resumo_titulo'][:30]:<32}| {r['ini']}")
    print("### Cobertura por volume:", q("""SELECT ROUND(CAST(SUM(CASE WHEN p.cnae IS NOT NULL THEN e.vol ELSE 0 END)/SUM(e.vol)*100 AS NUMERIC),1) AS pct_vol_com_setor
        FROM entidades e LEFT JOIN grupo_perfil p ON p.grupo = e.grupo""")[0])
    for g in args:
        p = con.execute("SELECT * FROM grupo_perfil WHERE grupo = ?", (g,)).fetchone()
        p = dict(p) if p else {}
        print(f"\n### {g}: setor={p.get('cnae')} {p.get('cnae_desc')} | sede={p.get('municipio')}/{p.get('uf')} | desde={p.get('abertura')} | wiki={p.get('resumo_titulo')}")
        if p.get("resumo"):
            print("   resumo:", p["resumo"][:220].replace("\n", " "))
        print("   concorrentes:", ", ".join(f"{c['grupo']} ({c['nivel']})" for c in concorrentes(con, g)))
elif "--api" in sys.argv:
    import json, traceback
    from fastapi.encoders import jsonable_encoder
    from api.index import api_grupo, destaques
    con = conectar(ddl=False)
    for nome in args or ["LOCALIZA"]:
        try:
            r = api_grupo(nome, con)
            json.dumps(jsonable_encoder(r), allow_nan=False)
            print(f"API {nome}: OK ({len(r['ofertas_cvm'])} ofertas)")
        except Exception:
            print(f"API {nome}: FALHOU"); traceback.print_exc()
            con.raw.rollback()
            r = api_grupo.__wrapped__(nome, con) if hasattr(api_grupo, "__wrapped__") else None
    try:
        json.dumps(jsonable_encoder(destaques(con)), allow_nan=False); print("destaques OK")
    except Exception:
        traceback.print_exc()
elif "--csv" in sys.argv:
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
