"""Consulta principal: dado um nome/CNPJ/código, devolve tudo que é risco daquela empresa.

Regra do ponto 2: CRI/CRA entram pela tabela mapa_risco (devedor), nunca pelo nome do
emissor legal (securitizadora). Se a busca bater numa securitizadora, a resposta avisa e
lista os devedores dela.

    python -m lastro.consulta "Cerrado Agro"
"""
import argparse
import json

from .db import conectar
from .util import norm_nome, so_digitos

SECURIT = ("CRI", "CRA")


def _ultimos(con, codigo, n=10):
    return [dict(r) for r in con.execute(
        """SELECT data, hora, quantidade, pu, taxa, volume, origem, situacao FROM negocios
           WHERE codigo_if=? AND COALESCE(situacao,'') NOT LIKE 'Cancelado%'
           ORDER BY data DESC, hora DESC LIMIT ?""", (codigo, n))]


def buscar(con, q, limite=10):
    """Autocomplete: empresas (devedores/emissores), papéis e securitizadoras."""
    qn, qd, qu = norm_nome(q), so_digitos(q), q.strip().upper()
    out, vistos = [], set()
    qn = qn or "§"

    def add(item):
        k = (item["tipo"], item["chave"])
        if k not in vistos:
            vistos.add(k)
            out.append(item)

    like = f"% {qn}%"   # autocomplete: palavra que começa com o termo
    for r in con.execute("SELECT DISTINCT devedor, cnpj_devedor FROM mapa_risco WHERE (' '||COALESCE(devedor_n,'')||' ') LIKE ? OR (CAST(? AS TEXT)<>'' AND cnpj_devedor=?)", (like, qd, qd)):
        add(dict(tipo="empresa", chave=r["devedor"], cnpj=r["cnpj_devedor"]))
    for r in con.execute("SELECT DISTINCT devedor, cnpj_devedor FROM ofertas WHERE tipo IN ('CRI','CRA') AND ((' '||COALESCE(devedor_n,'')||' ') LIKE ? OR (CAST(? AS TEXT)<>'' AND cnpj_devedor=?)) LIMIT 20", (like, qd, qd)):
        add(dict(tipo="empresa", chave=r["devedor"], cnpj=r["cnpj_devedor"], via="devedor CRI/CRA"))
    for r in con.execute("SELECT DISTINCT emissor, cnpj_emissor FROM ofertas WHERE tipo NOT IN ('CRI','CRA') AND ((' '||COALESCE(emissor_n,'')||' ') LIKE ? OR (CAST(? AS TEXT)<>'' AND cnpj_emissor=?)) LIMIT 20", (like, qd, qd)):
        add(dict(tipo="empresa", chave=r["emissor"], cnpj=r["cnpj_emissor"]))
    for r in con.execute("SELECT DISTINCT emissor FROM negocios WHERE tipo NOT IN ('CRI','CRA') AND (' '||COALESCE(emissor_n,'')||' ') LIKE ? LIMIT 20", (like,)):
        add(dict(tipo="empresa", chave=r["emissor"], cnpj=None))
    for r in con.execute("SELECT DISTINCT codigo_if, tipo FROM negocios WHERE codigo_if LIKE ? LIMIT 10", (f"{qu}%",)):
        add(dict(tipo="papel", chave=r["codigo_if"], instrumento=r["tipo"]))
    for r in con.execute("SELECT DISTINCT emissor FROM negocios WHERE tipo IN ('CRI','CRA') AND (' '||COALESCE(emissor_n,'')||' ') LIKE ? LIMIT 5", (like,)):
        add(dict(tipo="securitizadora", chave=r["emissor"]))
    return out[:limite]


def empresa(con, q):
    qn, qd = norm_nome(q), so_digitos(q)
    like = f"% {qn} %"
    papeis = {}

    # 1) CRI/CRA (e qualquer papel mapeado) pelo DEVEDOR
    for m in con.execute("""SELECT * FROM mapa_risco WHERE (' '||COALESCE(devedor_n,'')||' ') LIKE ? OR (CAST(? AS TEXT)<>'' AND cnpj_devedor=?)
                            OR (grupo<>'' AND grupo LIKE ?)""", (like, qd, qd, f"%{q.strip()}%")):
        papeis[m["codigo_if"]] = dict(codigo_if=m["codigo_if"], tipo=m["tipo"], veiculo=m["veiculo"],
                                     devedor=m["devedor"], cnpj_devedor=m["cnpj_devedor"],
                                     grupo=m["grupo"], lastro=m["lastro"], fonte_risco=m["fonte"] or "mapa")

    # 2) Debêntures/NC negociadas na B3: aqui o emissor legal É o devedor
    for r in con.execute("""SELECT DISTINCT codigo_if, tipo, emissor FROM negocios
                            WHERE tipo NOT IN ('CRI','CRA') AND (' '||COALESCE(emissor_n,'')||' ') LIKE ?""", (like,)):
        papeis.setdefault(r["codigo_if"], dict(codigo_if=r["codigo_if"], tipo=r["tipo"], veiculo=None,
                                               devedor=r["emissor"], cnpj_devedor=None, grupo=None,
                                               lastro=None, fonte_risco="emissor B3"))

    for p in papeis.values():
        neg = _ultimos(con, p["codigo_if"])
        p["ultimo_negocio"] = neg[0] if neg else None
        p["negocios"] = neg

    # 3) Ofertas na CVM (emissor direto, ou devedor quando a CVM informa)
    ofertas = [dict(r) for r in con.execute(
        """SELECT tipo, emissor, cnpj_emissor, emissao, serie, data, vencimento, volume, indexador, juros,
                  especie, incentivada, lider, devedor, cnpj_devedor, lastro, status FROM ofertas
           WHERE tipo IN ('DEB','NC','CRI','CRA','NOTAS PROMISSORIAS','OUTROS TITULOS DE SECURITIZACA')
             AND ((tipo NOT IN ('CRI','CRA','OUTROS TITULOS DE SECURITIZACA') AND ((' '||COALESCE(emissor_n,'')||' ') LIKE ? OR (CAST(? AS TEXT)<>'' AND cnpj_emissor=?)))
              OR (tipo IN ('CRI','CRA','OUTROS TITULOS DE SECURITIZACA') AND ((' '||COALESCE(devedor_n,'')||' ') LIKE ? OR (CAST(? AS TEXT)<>'' AND cnpj_devedor=?))))
           ORDER BY data DESC""", (like, qd, qd, like, qd, qd))]

    # 4) Busca caiu numa securitizadora?
    aviso = None
    sec = con.execute("SELECT DISTINCT emissor FROM negocios WHERE tipo IN ('CRI','CRA') AND (' '||COALESCE(emissor_n,'')||' ') LIKE ? LIMIT 1", (like,)).fetchone()
    if sec and not any(p["tipo"] not in SECURIT for p in papeis.values()):
        alvo = norm_nome(sec["emissor"])
        cont = {}
        for r in con.execute("SELECT devedor, cnpj_devedor, veiculo FROM mapa_risco"):
            v = norm_nome(r["veiculo"])
            if v and (v in alvo or alvo in v):
                k = (r["devedor"], r["cnpj_devedor"])
                cont[k] = cont.get(k, 0) + 1
        devs = [dict(devedor=d, cnpj_devedor=c, papeis=n) for (d, c), n in sorted(cont.items(), key=lambda x: -x[1])]
        aviso = dict(msg=f"'{sec['emissor']}' é securitizadora: o risco está nos devedores dos papéis.", devedores=devs)

    perfil = con.execute("SELECT * FROM empresas WHERE nome_n LIKE ? OR (CAST(? AS TEXT)<>'' AND cnpj=?) LIMIT 1", (like, qd, qd)).fetchone()
    ordem = {"DEB": 0, "NC": 1, "CRI": 2, "CRA": 3}
    return dict(consulta=q, perfil=dict(perfil) if perfil else None,
                papeis=sorted(papeis.values(), key=lambda p: (ordem.get(p["tipo"], 9), p["codigo_if"])),
                ofertas_cvm=ofertas, aviso=aviso)


def _imprimir(res):
    if res["aviso"]:
        print("⚠", res["aviso"]["msg"])
        for d in res["aviso"]["devedores"]:
            print(f"   - {d['devedor']} ({d['papeis']} papéis)")
    print(f"\nPapéis com risco de '{res['consulta']}': {len(res['papeis'])}")
    print(f"{'Código':<14}{'Tipo':<6}{'Devedor':<30}{'Via':<26}{'Último':<12}{'Taxa':>8}")
    for p in res["papeis"]:
        u = p["ultimo_negocio"] or {}
        taxa = f"{u['taxa']:.2f}%" if u.get("taxa") is not None else "—"
        print(f"{p['codigo_if']:<14}{p['tipo']:<6}{(p['devedor'] or '')[:29]:<30}{(p['veiculo'] or '')[:25]:<26}{u.get('data') or 'sem negócio':<12}{taxa:>8}")
    print(f"\nOfertas na CVM: {len(res['ofertas_cvm'])}")
    for o in res["ofertas_cvm"][:15]:
        vol = f"R$ {o['volume']/1e6:,.0f} mi" if o["volume"] else ""
        print(f"  {o['data'] or '':<12}{o['tipo'] or '':<6}{(o['emissor'] or '')[:40]:<42}{vol}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("q")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = empresa(conectar(), a.q)
    print(json.dumps(r, ensure_ascii=False, indent=2, default=str)) if a.json else _imprimir(r)
