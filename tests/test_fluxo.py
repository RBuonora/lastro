"""Teste ponta a ponta com arquivos sintéticos no layout CVM/B3 (empresas fictícias)."""
import io
import os
import zipfile

import pytest

from lastro import b3_negocios, consulta, cvm_ofertas, grupos, mapa_risco
from lastro.db import conectar

CVM = """Numero_Requerimento;Tipo_Oferta;Valor_Mobiliario;CNPJ_Emissor;Nome_Emissor;Serie;Data_Encerramento;Valor_Total;Status_Requerimento
1001;Primária;Debêntures;12.345.678/0001-90;CERRADO AGRO S.A.;1;2025-03-10;300.000.000,00;Encerrada
1002;Primária;Certificados de Recebíveis do Agronegócio;99.888.777/0001-66;HORIZONTE SECURITIZADORA S.A.;1;2026-10-15;400.000.000,00;Encerrada
1003;Primária;Debêntures;34.567.890/0001-12;ALVORADA ENERGIA S.A.;1;2026-09-15;1.200.000.000,00;Encerrada
1004;Primária;Debêntures;12.345.999/0001-10;CERRADO AGRO TRADING LTDA;1;2026-05-10;150.000.000,00;Encerrada
1005;Primária;Debêntures;55.555.555/0001-55;CERRADO AGRO-INSUMOS DO SUL LTDA;1;2026-05-10;50.000.000,00;Encerrada
"""

B3 = """Negócio a Negócio - Renda Fixa - 12/12/2026
Instrumento Financeiro;Emissor;Código IF;Quantidade Negociada;Preço Negócio;Volume Financeiro (R$);Taxa Negócio;Origem Negócio;Horário Negócio;Data Negócio;Cód. Identificador do Negócio;Código Isin;Data Liquidação;Situação do Negócio
DEB;CERRADO AGRO S.A.;CRAG13;100;998,70;99.870,00;2,15;Negociação - Tela;10:32:11;12/12/2026;N1;BRCRAGDBS001;12/12/2026;Confirmado
CRA;HORIZONTE SECURITIZADORA S.A.;CRA0260012K;250;1.012,44;253.110,00;7,70;Pré-Registro - Voice;14:05:40;12/12/2026;N2;BRHZSCCRA001;12/12/2026;Confirmado
CRA;HORIZONTE SECURITIZADORA S.A.;CRA0260012K;50;1.013,10;50.655,00;7,66;Pré-Registro - Voice;11:00:00;11/12/2026;N3;BRHZSCCRA001;11/12/2026;Confirmado
CRA;HORIZONTE SECURITIZADORA S.A.;CRA0260099Z;10;1.000,00;10.000,00;8,10;Registro;09:00:00;12/12/2026;N4;;12/12/2026;Confirmado
DEB;ALVORADA ENERGIA S.A.;ALVR18;30;968,30;29.049,00;6,45;Negociação - Tela;15:10:00;12/12/2026;N5;;12/12/2026;Cancelado
"""

CVM160 = """Numero_Requerimento;Data_Encerramento;Status_Requerimento;Valor_Mobiliario;CNPJ_Emissor;Nome_Emissor;Nome_Lider;Emissao;Valor_Total_Registrado;Descricao_lastro;Identificacao_devedores_coobrigados;Titulo_incentivado
2001;2026-11-20;Encerrado;Certificados de Recebíveis do Agronegócio;99.888.777/0001-66;HORIZONTE SECURITIZADORA S.A.;Banco X;12;250.000.000,00;CPR-F;Devedora: CERRADO AGRO S.A., inscrita no CNPJ sob o nº 12.345.678/0001-90. Avalista: Fulano;S
2002;2026-11-21;Encerrado;Certificados de Recebíveis Imobiliários;99.888.777/0001-66;HORIZONTE SECURITIZADORA S.A.;Banco X;13;80.000.000,00;CCI;Pulverizado;N
"""

MAPA = """codigo_if;tipo;veiculo;devedor;cnpj_devedor;grupo;lastro;fonte
CRA0260012K;CRA;Horizonte Securitizadora S.A.;Cerrado Agro S.A.;12.345.678/0001-90;Grupo Cerrado;CDCA;termo
"""


PG = os.environ.get("TEST_PG_URL")


@pytest.fixture(params=["sqlite"] + (["postgres"] if PG else []))
def con(request, tmp_path):
    if request.param == "sqlite":
        return conectar(tmp_path / "t.db")
    c = conectar(url=PG)
    for t in ("ofertas", "negocios", "mapa_risco", "empresas", "precos_anbima"):
        c.execute(f"DELETE FROM {t}")
    c.commit()
    return c


def test_fluxo(con, tmp_path, monkeypatch):
    monkeypatch.setattr(mapa_risco, "PEND", tmp_path / "pend.csv")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("oferta_distribuicao.csv", CVM.encode("latin-1"))
        z.writestr("oferta_resolucao_160.csv", CVM160.encode("latin-1"))
    for nome, df in cvm_ofertas.ler_zip(buf.getvalue()).items():
        cvm_ofertas.gravar(con, cvm_ofertas.padronizar(df, nome)[0], nome)
    for nome, df in cvm_ofertas.ler_zip(buf.getvalue()).items():   # 2ª carga não duplica
        cvm_ofertas.gravar(con, cvm_ofertas.padronizar(df, nome)[0], nome)
    total = con.execute("SELECT COUNT(*) AS n FROM ofertas").fetchone()
    assert (total["n"] if con.pg else total[0]) == 7

    (tmp_path / "b3").mkdir()
    (tmp_path / "b3" / "negocios_20261212.csv").write_text(B3, encoding="latin-1")
    assert b3_negocios.importar_pasta(tmp_path / "b3", con) == 5

    (tmp_path / "mapa.csv").write_text(MAPA, encoding="utf-8")
    assert mapa_risco.importar(con, tmp_path / "mapa.csv") == 1

    regras = tmp_path / "grupos.csv"
    regras.write_text("grupo;contem\nCERRADO SUL;CERRADO AGRO INSUMOS DO SUL\n", encoding="utf-8")
    grupos.reconstruir(con, regras)

    r = consulta.empresa(con, "Cerrado")
    assert r["grupo"] == "CERRADO"
    nomes = {e["nome"] for e in r["entidades"]}
    assert nomes == {"CERRADO AGRO S.A.", "CERRADO AGRO TRADING LTDA", "Cerrado Agro S.A."} or len(nomes) == 2  # S.A. + Trading
    assert not any("SUL" in n for n in nomes)                    # regra manual separou o homônimo
    cods = {p["codigo_if"]: p for p in r["papeis"]}
    assert set(cods) == {"CRAG13", "CRA0260012K"}                # debênture + CRA pelo devedor
    assert cods["CRA0260012K"]["veiculo"].startswith("Horizonte")
    assert cods["CRA0260012K"]["ultimo_negocio"]["taxa"] == 7.70
    assert all(o["situacao"] in ("vigente", "a_confirmar") for o in r["ofertas_cvm"])   # recentes, sem vencimento na CVM
    from lastro.consulta import situacao
    assert situacao({"vencimento": "2020-01-01"}, "2026-12-14") == "vencida"
    assert situacao({"vencimento": "2030-01-01"}, "2026-12-14") == "vigente"
    assert situacao({"data": "2010-01-01"}, "2026-12-14") == "antiga"
    assert situacao({"status": "Registro Caducado", "vencimento": "2030-01-01"}, "2026-12-14") == "nao_ocorreu"
    tipos = sorted(o["tipo"] for o in r["ofertas_cvm"])
    assert tipos == ["CRA", "DEB", "DEB"]                        # 2 debêntures (S.A. + Trading) + CRA via securitizadora
    cra = next(o for o in r["ofertas_cvm"] if o["tipo"] == "CRA")
    assert cra["lei_12431"] is True                                # Titulo_incentivado = S
    assert cra["cnpj_devedor"] == "12345678000190" and cra["emissor"].startswith("HORIZONTE")

    assert consulta.empresa(con, "Cerrado Agro Trading")["grupo"] == "CERRADO"   # qualquer razão social leva ao grupo
    assert consulta.empresa(con, "12.345.999/0001-10")["grupo"] == "CERRADO"     # CNPJ também
    assert consulta.empresa(con, "Cerrado Sul")["grupo"] == "CERRADO SUL"

    s = consulta.empresa(con, "Horizonte Securitizadora")
    assert s["aviso"] and s["aviso"]["grupos_devedores"][0]["grupo"] == "CERRADO"
    assert s["papeis"] == []

    alv = consulta.empresa(con, "Alvorada")
    assert alv["papeis"][0]["ultimo_negocio"] is None           # negócio cancelado não conta

    pend = mapa_risco.pendentes(con)
    assert list(pend.codigo_if) == ["CRA0260099Z"]

    b = consulta.buscar(con, "cerr")
    assert b[0]["tipo"] == "grupo" and b[0]["grupo"] == "CERRADO"
    assert any(x["tipo"] == "securitizadora" for x in consulta.buscar(con, "horizonte"))
