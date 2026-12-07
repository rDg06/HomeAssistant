"""Resumo de todos os meses: gastos da casa, Impressão 3D e bolos lado a lado."""
from flask import Blueprint, render_template, request

from .db import get_db
from .gastos import PRIMEIRO_MES
from .util import hoje_mes

bp = Blueprint("resumo", __name__, url_prefix="/resumo")


def _por_mes(db, sql, ano):
    """{"MM": linha} de uma consulta agrupada por mês (a 1.ª coluna é o mês "YYYY-MM")."""
    return {r[0][5:7]: r for r in db.execute(sql, (str(ano),)).fetchall()}


@bp.route("/")
def pagina():
    db = get_db()
    atual = hoje_mes()
    # Anos com registos em qualquer área (os bolos contam no mês da entrega, ou no da criação sem data)
    anos = sorted({int(r[0]) for r in db.execute(
        """SELECT substr(data, 1, 4) FROM gastos UNION SELECT substr(data, 1, 4) FROM rendimentos
           UNION SELECT substr(data, 1, 4) FROM vendas
           UNION SELECT substr(COALESCE(data_entrega, criado_em), 1, 4) FROM orcamentos_bolo"""
    ) if r[0] and r[0].isdigit()} | {int(atual[:4])})
    ano = request.args.get("ano", type=int)
    if ano not in anos:
        ano = int(atual[:4])

    gastos = _por_mes(db, "SELECT substr(data, 1, 7), SUM(valor) FROM gastos WHERE substr(data, 1, 4) = ? GROUP BY 1", ano)
    rendimentos = _por_mes(
        db, "SELECT substr(data, 1, 7), SUM(valor) FROM rendimentos WHERE substr(data, 1, 4) = ? GROUP BY 1", ano)
    vendas = _por_mes(db, """SELECT substr(data, 1, 7), SUM(quantidade * preco_unit),
                                    SUM(quantidade * preco_unit - quantidade * custo_unit - outros_custos), COUNT(*)
                             FROM vendas WHERE substr(data, 1, 4) = ? GROUP BY 1""", ano)
    bolos = _por_mes(db, """SELECT substr(COALESCE(data_entrega, criado_em), 1, 7), SUM(preco), SUM(preco - custo), COUNT(*)
                            FROM orcamentos_bolo WHERE estado != 'por_confirmar'
                            AND substr(COALESCE(data_entrega, criado_em), 1, 4) = ?
                            GROUP BY 1""", ano)

    meses = []
    for m in range(1, 13):
        chave, mm = f"{ano}-{m:02d}", f"{m:02d}"
        if chave > atual and not any(mm in d for d in (gastos, rendimentos, vendas, bolos)):
            continue  # meses futuros sem nada registado
        v, b = vendas.get(mm), bolos.get(mm)
        linha = {
            "mes": chave,
            "gastos": gastos[mm][1] if mm in gastos else 0,
            "rendimentos": rendimentos[mm][1] if mm in rendimentos else 0,
            "vendas_faturado": v[1] if v else 0, "vendas_lucro": v[2] if v else 0, "vendas_n": v[3] if v else 0,
            "bolos_faturado": b[1] if b else 0, "bolos_lucro": b[2] if b else 0, "bolos_n": b[3] if b else 0,
        }
        linha["saldo"] = linha["rendimentos"] - linha["gastos"]
        linha["extras"] = linha["vendas_lucro"] + linha["bolos_lucro"]
        linha["vazio"] = not any((linha["gastos"], linha["rendimentos"], linha["vendas_n"], linha["bolos_n"]))
        meses.append(linha)

    # Os meses vazios antes do primeiro com registos não interessam (ex.: antes de começar a usar a app)
    while meses and meses[0]["vazio"]:
        meses.pop(0)

    total = {k: sum(l[k] for l in meses) for k in (
        "gastos", "rendimentos", "saldo", "vendas_faturado", "vendas_lucro", "vendas_n",
        "bolos_faturado", "bolos_lucro", "bolos_n", "extras")}
    i = anos.index(ano)
    return render_template(
        "resumo.html", ano=ano, meses=meses, total=total, primeiro_mes=PRIMEIRO_MES,
        anterior=anos[i - 1] if i > 0 else None, seguinte=anos[i + 1] if i + 1 < len(anos) else None,
    )
