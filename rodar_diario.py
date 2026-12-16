"""Job diário: CVM ofertas + arquivos B3 em dados/b3 + mapa de risco.

Com DATABASE_URL definida grava no Postgres (Supabase); sem ela, no SQLite local.
No GitHub Actions roda sozinho às 19h30 (dias úteis): .github/workflows/diario.yml
"""
import sys

from lastro import b3_negocios, cvm_ofertas, grupos, mapa_risco, perfis
from lastro.db import conectar

if __name__ == "__main__":
    con = conectar()
    print("Banco:", "Postgres" if con.pg else "SQLite local")
    falhas = []
    try:
        cvm_ofertas.rodar()
    except Exception as e:  # CVM fora do ar não pode travar o resto
        falhas.append(f"CVM: {e}")
        print("CVM: falhou —", e)
    b3_negocios.importar_pasta(con=con)
    if mapa_risco.CSV.exists():
        print("mapa_risco:", mapa_risco.importar(con), "papéis")
    ent = grupos.reconstruir(con)
    print(f"grupos: {len(ent)} razões sociais em {ent.grupo.nunique()} grupos ({(ent.origem == 'manual').sum()} por regra manual)")
    try:
        perfis.rodar(con, limite_wiki=0)   # só setores; Wikipédia roda no workflow próprio (wikipedia.yml)
    except Exception as e:  # Wikipédia fora do ar não derruba a carga
        falhas.append(f"perfis: {e}")
        print("perfis: falhou —", e)
    p = mapa_risco.pendentes(con)
    print(f"{len(p)} CRI/CRA negociados sem devedor mapeado → {mapa_risco.PEND}")
    for t in ("ofertas", "negocios", "mapa_risco", "entidades"):
        print(t, list(con.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone().values() if con.pg else con.execute(f"SELECT COUNT(*) FROM {t}").fetchone())[0])
    if falhas:
        sys.exit("Falhas: " + " | ".join(falhas))  # job fica vermelho e o GitHub te avisa por e-mail
