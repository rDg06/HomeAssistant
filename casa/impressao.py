import json
import math
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import ordem
from .pedidos import desligar as desligar_pedido, ligar as ligar_pedido, obter as obter_pedido
from .db import get_db
from .util import data_valida, existe, hoje_mes, mes_valido, parse_num

bp = Blueprint("impressao", __name__, url_prefix="/impressao")

# (chave, rótulo, unidade, ajuda)
CONFIG_CAMPOS = [
    ("potencia_w", "Potência média", "W",
     "Consumo médio da A1 a imprimir, não o máximo (1300 W é só em picos de aquecimento). "
     "Com PLA ronda os 100 W; mede com um wattímetro para teres o teu valor."),
    ("preco_kwh", "Preço da eletricidade", "€/kWh", "Preço do kWh na tua fatura de eletricidade."),
    ("valor_hora_trabalho", "Mão de obra", "€/h", "Quanto vale a tua hora de trabalho manual (preparação e acabamentos)."),
    ("prep_min", "Preparação por impressão", "min",
     "Tempo fixo por impressão: preparar no Bambu Studio, arrancar e limpar a chapa. "
     "A A1 calibra-se sozinha, por isso costuma ser curto. Divide-se pelas peças que saem na mesma impressão."),
    ("custo_impressora", "Preço da impressora", "€", "Quanto pagaste pela A1 com o combo AMS lite."),
    ("vida_util_horas", "Vida útil da impressora", "h",
     "Horas de impressão até substituíres a A1. 5000 h é uma estimativa prudente (cerca de 3 anos a 5 h por dia)."),
    ("manutencao_hora", "Manutenção e peças", "€/h",
     "Custo por hora de bico, chapa PEI, hotend e correias. O bico da A1 é de troca rápida e barato."),
    ("taxa_falha_pct", "Falhas e desperdício", "%",
     "Reserva para impressões falhadas e desperdício. Normalmente 5 a 15%. "
     "Com o AMS lite, a purga nas trocas de cor pode pesar bastante."),
    ("margem_pct", "Margem de lucro", "%", "Lucro somado ao custo de produção. Normalmente 20 a 100%."),
    ("licenca_mes", "Licença do Claude", "€/mês",
     "O que pagas por mês pela subscrição do Claude, que usas para modificar peças. "
     "Divide-se pelas horas de impressão do mês. Deixa 0 se não quiseres contar."),
    ("horas_impressao_mes", "Horas de impressão por mês", "h",
     "Estimativa de quantas horas a A1 imprime por mês. A licença divide-se por elas: "
     "ex.: 20 €/mês em 100 h dá 0,20 € por hora de impressão."),
]


# Estados de uma venda, por ordem: (chave, nome, texto do botão que passa ao estado seguinte)
ESTADOS = [
    ("por_imprimir", "Por imprimir", "Marcar impressa"),
    ("impressa", "Impressa", "Marcar entregue"),
    ("entregue", "Entregue", "Marcar paga"),
    ("paga", "Paga", None),
]
NOMES_ESTADO = {chave: nome for chave, nome, _ in ESTADOS}
SEGUINTE_ESTADO = {ESTADOS[i][0]: (ESTADOS[i + 1][0], ESTADOS[i][2]) for i in range(len(ESTADOS) - 1)}


def ler_config(db):
    return {r["chave"]: r["valor"] for r in db.execute("SELECT chave, valor FROM config")}


def por_impressao(valor):
    """Peças por impressão: um número inteiro de 1 a 1000 (1 se não for válido)."""
    try:
        return min(max(1, int(float(str(valor).replace(",", ".")))), 1000)
    except (TypeError, ValueError, OverflowError):
        return 1


def calcular(cfg, preco_kg, gramas, horas, horas_trabalho, extra, pecas_por_impressao=1):
    """Custo de uma unidade. Mesma fórmula que o JavaScript da calculadora.

    A margem aplica-se ao custo de produção; os extras (envio, embalagem) somam-se depois, sem margem.
    `horas_trabalho` é o pós-processamento; a preparação fixa por impressão vem da configuração e
    divide-se pelas peças que saem na mesma impressão.
    """
    material = gramas / 1000 * preco_kg
    energia = cfg["potencia_w"] / 1000 * horas * cfg["preco_kwh"]
    vida = max(1, cfg["vida_util_horas"])
    desgaste = (cfg["custo_impressora"] / vida + cfg["manutencao_hora"]) * horas
    # Licença do Claude: o custo do mês dividido pelas horas de impressão do mês
    licenca = cfg.get("licenca_mes", 0) / max(1, cfg.get("horas_impressao_mes", 100)) * horas
    mao_obra = (cfg["prep_min"] / por_impressao(pecas_por_impressao) / 60 + horas_trabalho) * cfg["valor_hora_trabalho"]
    base = material + energia + desgaste + licenca + mao_obra
    falhas = base * cfg["taxa_falha_pct"] / 100
    producao = base + falhas
    margem = producao * cfg["margem_pct"] / 100
    return {
        "material": material,
        "energia": energia,
        "desgaste": desgaste,
        "licenca": licenca,
        "mao_obra": mao_obra,
        "falhas": falhas,
        "producao": producao,
        "margem": margem,
        "extra": extra,
        "total": producao + extra,
        "preco_sugerido": producao + margem + extra,
    }


def pecas_com_custo(db, peca_id=None):
    cfg = ler_config(db)
    sql = """SELECT p.*, f.nome AS filamento, COALESCE(f.preco_kg, 0) AS preco_kg FROM pecas p
             LEFT JOIN filamentos f ON f.id = p.filamento_id"""
    if peca_id is not None:
        rows = db.execute(sql + " WHERE p.id = ?", (peca_id,)).fetchall()
    else:
        rows = db.execute(sql + " ORDER BY p.nome COLLATE PT").fetchall()
    pecas = []
    for r in rows:
        custo = calcular(cfg, r["preco_kg"], r["gramas"], r["horas"], r["horas_trabalho"], r["custos_extra"],
                         r["pecas_por_impressao"])
        preco = r["preco_venda"] if r["preco_venda"] is not None else custo["preco_sugerido"]
        lucro = preco - custo["total"]
        pecas.append(dict(r, custo=custo, preco=preco, lucro=lucro, lucro_mo=lucro + custo["mao_obra"]))
    return pecas


def resumo_vendas(db, prefixo):
    """Totais das vendas cuja data começa por `prefixo` ("2026" ou "2026-10")."""
    r = db.execute(
        """SELECT COUNT(*) AS n, COALESCE(SUM(quantidade), 0) AS unidades,
                  COALESCE(SUM(quantidade * preco_unit), 0) AS faturado,
                  COALESCE(SUM(quantidade * custo_unit + outros_custos), 0) AS custos,
                  COALESCE(SUM(quantidade * mao_obra_unit), 0) AS mao_obra
           FROM vendas WHERE data LIKE ?""",
        (prefixo + "%",),
    ).fetchone()
    lucro = r["faturado"] - r["custos"]
    return dict(r, lucro=lucro, lucro_mo=lucro + r["mao_obra"])


def _filamentos(db):
    return db.execute(f"SELECT * FROM filamentos ORDER BY {ordem.ordenar()}").fetchall()


# Dados da calculadora guardados com cada peça de uma venda, para se poderem editar mais tarde.
CAMPOS_CALC = ("gramas", "horas_h", "horas_m", "trabalho_min", "custos_extra")
# Campos de cada peça no formulário de editar uma venda
CAMPOS_EDITAR = ("filamento_id",) + CAMPOS_CALC + ("pecas_por_impressao",)


def _calc(campos):
    """Filamento, peso, tempo, pós-processamento e extras de uma peça, ou None se não houver peso nem tempo."""
    if not isinstance(campos, dict):
        return None
    calc = {}
    for c in CAMPOS_CALC:
        n = parse_num(str(campos.get(c) or ""))
        calc[c] = n if math.isfinite(n) and n > 0 else 0
    if calc["gramas"] <= 0 and calc["horas_h"] + calc["horas_m"] <= 0:
        return None
    try:
        calc["filamento_id"] = int(campos.get("filamento_id") or 0) or None
    except (TypeError, ValueError):
        calc["filamento_id"] = None
    calc["pecas_por_impressao"] = por_impressao(campos.get("pecas_por_impressao") or 1)
    return calc


def _calc_da_peca(peca):
    """Os dados da calculadora de uma peça guardada, no formato das peças das vendas."""
    horas = peca["horas"] or 0
    return _calc({
        "filamento_id": peca["filamento_id"], "gramas": peca["gramas"], "horas_h": int(horas),
        "horas_m": round((horas - int(horas)) * 60), "trabalho_min": round((peca["horas_trabalho"] or 0) * 60),
        "custos_extra": peca["custos_extra"], "pecas_por_impressao": peca["pecas_por_impressao"],
    })


def _mao_obra(cfg, calc):
    """Mão de obra por unidade (preparação fixa + acabamento), igual à linha da mão de obra na calculadora."""
    if not calc:
        return 0.0
    prep = cfg["prep_min"] / por_impressao(calc.get("pecas_por_impressao", 1))
    return (prep + calc["trabalho_min"]) / 60 * cfg["valor_hora_trabalho"]


def _item(nome, qtd, preco_unit, custo_unit, calc=None, cfg=None):
    """Uma peça de uma venda, validada. Dá ValueError/TypeError/OverflowError se os valores não servirem.
    Com os dados da calculadora (`calc`) e a configuração (`cfg`), guarda também a mão de obra por unidade."""
    item = {
        "nome": str(nome or "").strip()[:200] or "Impressão 3D",
        "qtd": min(max(1, int(qtd or 1)), 100000),
        "preco_unit": float(preco_unit),
        "custo_unit": float(custo_unit or 0),
    }
    if not all(math.isfinite(item[k]) and item[k] >= 0 for k in ("preco_unit", "custo_unit")):
        raise ValueError("valor inválido")
    if calc:
        item["calc"] = calc
        if cfg:
            item["mao_obra_unit"] = _mao_obra(cfg, calc)
    return item


def _colunas_venda(itens):
    """Descrição, quantidade e valores por unidade de uma venda a partir das suas peças."""
    if len(itens) == 1:
        i = itens[0]
        # Uma peça só: a lista só se guarda se tiver os dados da calculadora.
        return {"descricao": i["nome"], "quantidade": i["qtd"], "preco_unit": i["preco_unit"],
                "custo_unit": i["custo_unit"], "mao_obra_unit": i.get("mao_obra_unit", 0.0),
                "itens": json.dumps(itens, ensure_ascii=False) if "calc" in i else None}
    unidades = sum(i["qtd"] for i in itens)
    return {
        "descricao": " + ".join(f"{i['qtd']}× {i['nome']}" for i in itens),
        "quantidade": unidades,
        # Médias por unidade: quantidade × preço continua a dar o total certo nos resumos.
        "preco_unit": sum(i["qtd"] * i["preco_unit"] for i in itens) / unidades,
        "custo_unit": sum(i["qtd"] * i["custo_unit"] for i in itens) / unidades,
        "mao_obra_unit": sum(i["qtd"] * i.get("mao_obra_unit", 0.0) for i in itens) / unidades,
        "itens": json.dumps(itens, ensure_ascii=False),
    }


def _itens(db, venda):
    """As peças de uma venda: a lista guardada ou, numa venda simples, a própria venda
    (com os dados da peça guardada a que está ligada, se ainda existir)."""
    if venda["itens"]:
        return json.loads(venda["itens"])
    item = {"nome": venda["descricao"], "qtd": venda["quantidade"],
            "preco_unit": venda["preco_unit"], "custo_unit": venda["custo_unit"]}
    peca = venda["peca_id"] and db.execute("SELECT * FROM pecas WHERE id = ?", (venda["peca_id"],)).fetchone()
    if peca and _calc_da_peca(peca):
        item["calc"] = _calc_da_peca(peca)
    return [item]


def _com_pecas(vendas):
    """Junta às vendas com várias peças a lista delas, com o total e o lucro de cada uma."""
    lista = []
    for v in vendas:
        pecas = json.loads(v["itens"]) if v["itens"] else None
        if pecas is not None and len(pecas) < 2:
            pecas = None  # venda de uma peça só (a lista existe só para guardar os dados da calculadora)
        for p in pecas or []:
            p["total"] = p["qtd"] * p["preco_unit"]
            p["lucro"] = p["qtd"] * (p["preco_unit"] - p["custo_unit"])
            p["lucro_mo"] = p["lucro"] + p["qtd"] * p.get("mao_obra_unit", 0.0)
        lista.append(dict(v, pecas=pecas))
    return lista


def _ir_para_vendas(mes=None):
    """As vendas estão no painel, por baixo das peças guardadas."""
    return url_for(".painel", mes=mes, _anchor="vendas")


@bp.app_template_filter("estado")
def _nome_estado(chave):
    return NOMES_ESTADO.get(chave, chave)


@bp.route("/")
def painel():
    """Painel da impressão 3D: resumo do mês, peças guardadas, vendas do mês e registar venda."""
    db = get_db()
    mes = request.args.get("mes", "")
    if not mes_valido(mes):
        mes = hoje_mes()
    vendas_mes = db.execute(
        """SELECT *, quantidade * (preco_unit - custo_unit) - outros_custos AS lucro,
                  quantidade * (preco_unit - custo_unit + mao_obra_unit) - outros_custos AS lucro_mo
           FROM vendas WHERE substr(data, 1, 7) = ? ORDER BY data DESC, id DESC""",
        (mes,),
    ).fetchall()
    em_curso = db.execute(
        """SELECT *, quantidade * preco_unit AS total FROM vendas WHERE estado != 'paga'
           ORDER BY CASE estado WHEN 'por_imprimir' THEN 0 WHEN 'impressa' THEN 1 ELSE 2 END, data, id"""
    ).fetchall()
    return render_template(
        "impressao/painel.html",
        em_curso=_com_pecas(em_curso),
        mes=mes,
        resumo_mes=resumo_vendas(db, mes),
        resumo_ano=resumo_vendas(db, mes[:4]),
        vendas=_com_pecas(vendas_mes),
        seguinte_estado=SEGUINTE_ESTADO,
    )


@bp.route("/calculadora", methods=["GET", "POST"])
def calculadora():
    db = get_db()
    if request.method == "POST":
        f = request.form
        positivo = lambda campo: max(0.0, parse_num(f.get(campo)))
        preco_venda = parse_num(f.get("preco_venda"), None)
        dados = {
            "nome": f.get("nome", "").strip() or "Peça sem nome",
            "filamento_id": existe(db, "filamentos", f.get("filamento_id", type=int)),
            "gramas": positivo("gramas"),
            "horas": positivo("horas_h") + positivo("horas_m") / 60,
            "horas_trabalho": positivo("trabalho_min") / 60,
            "custos_extra": positivo("custos_extra"),
            "pecas_por_impressao": por_impressao(f.get("pecas_por_impressao") or 1),
            "preco_venda": max(0.0, preco_venda) if preco_venda is not None else None,
            "notas": f.get("notas", "").strip(),
        }
        peca_id = f.get("id", type=int)
        if peca_id:
            dados["id"] = peca_id
            alterados = db.execute(
                """UPDATE pecas SET nome = :nome, filamento_id = :filamento_id, gramas = :gramas,
                   horas = :horas, horas_trabalho = :horas_trabalho, custos_extra = :custos_extra,
                   pecas_por_impressao = :pecas_por_impressao,
                   preco_venda = :preco_venda, notas = :notas WHERE id = :id""",
                dados,
            ).rowcount
            if alterados:
                flash(f"Peça \"{dados['nome']}\" atualizada.", "ok")
            else:
                flash("Essa peça já não existe (foi apagada entretanto).", "erro")
        else:
            db.execute(
                """INSERT INTO pecas (nome, filamento_id, gramas, horas, horas_trabalho, custos_extra,
                                     pecas_por_impressao, preco_venda, notas)
                   VALUES (:nome, :filamento_id, :gramas, :horas, :horas_trabalho, :custos_extra,
                           :pecas_por_impressao, :preco_venda, :notas)""",
                dados,
            )
            flash(f"Peça \"{dados['nome']}\" guardada.", "ok")
        db.commit()
        return redirect(url_for(".pecas"))

    peca = None
    peca_id = request.args.get("id", type=int)
    if peca_id:
        peca = db.execute("SELECT * FROM pecas WHERE id = ?", (peca_id,)).fetchone()
        if peca is None:
            abort(404)
    # Peças guardadas, para escolher uma e a pôr na calculadora (e daí no orçamento) sem a editar.
    guardadas = []
    for p in db.execute("SELECT * FROM pecas ORDER BY nome COLLATE PT"):
        horas = p["horas"] or 0
        guardadas.append({
            "id": p["id"], "nome": p["nome"], "filamento_id": p["filamento_id"], "gramas": p["gramas"],
            "horas_h": int(horas), "horas_m": round((horas - int(horas)) * 60),
            "trabalho_min": round((p["horas_trabalho"] or 0) * 60), "custos_extra": p["custos_extra"] or "",
            "pecas_por_impressao": p["pecas_por_impressao"],
            "preco_venda": p["preco_venda"] if p["preco_venda"] is not None else "",
        })
    return render_template(
        "impressao/calculadora.html", peca=peca, filamentos=_filamentos(db), cfg=ler_config(db),
        guardadas=guardadas, usar=request.args.getlist("usar", type=int),
        pedido=obter_pedido(db, request.args.get("pedido", type=int)),
    )


@bp.route("/pecas")
def pecas():
    """As peças guardadas na calculadora, com o custo, o preço e o lucro de cada uma."""
    return render_template("impressao/pecas.html", pecas=pecas_com_custo(get_db()))


@bp.post("/pecas/<int:id>/apagar")
def apagar_peca(id):
    db = get_db()
    db.execute("DELETE FROM pecas WHERE id = ?", (id,))
    db.commit()
    flash("Peça apagada. As vendas já registadas mantêm-se.", "ok")
    return redirect(url_for(".pecas"))


@bp.route("/vendas")
def vendas():
    """Endereço antigo da página das vendas (agora no painel; vender uma peça faz-se na calculadora)."""
    peca = request.args.get("peca", type=int)
    if peca:
        return redirect(url_for(".calculadora", usar=peca))
    mes = request.args.get("mes") if mes_valido(request.args.get("mes", "")) else None
    return redirect(_ir_para_vendas(mes))


@bp.post("/vendas/nova")
def nova_venda():
    db = get_db()
    f = request.form
    data_venda = data_valida(f.get("data")) or date.today().isoformat()
    peca_id = f.get("peca_id", type=int)
    encontradas = pecas_com_custo(db, peca_id) if peca_id else []
    peca = encontradas[0] if encontradas else None
    if peca is None:
        peca_id = None  # a peça pode ter sido apagada entretanto

    descricao = f.get("descricao", "").strip() or (peca["nome"] if peca else "")
    preco_unit = parse_num(f.get("preco_unit"), None)
    if preco_unit is None and peca:
        preco_unit = round(peca["preco"], 2)
    custo_unit = parse_num(f.get("custo_unit"), None)
    if custo_unit is None:
        custo_unit = round(peca["custo"]["total"], 2) if peca else 0
    custo_unit = max(0.0, custo_unit)

    if not descricao or preco_unit is None or preco_unit < 0:
        flash("Indica o que vendeste e o preço.", "erro")
        return redirect(_ir_para_vendas(data_venda[:7]))

    quantidade = min(max(1, f.get("quantidade", type=int) or 1), 100000)
    calc = _calc_da_peca(peca) if peca else None
    cfg = ler_config(db)
    db.execute(
        """INSERT INTO vendas (data, peca_id, descricao, quantidade, preco_unit, custo_unit, mao_obra_unit, itens,
                               outros_custos, cliente, notas, estado)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'por_imprimir')""",
        (
            data_venda,
            peca_id,
            descricao,
            quantidade,
            preco_unit,
            custo_unit,
            _mao_obra(cfg, calc),
            # Os dados da peça ficam com a venda, para se poder editar mesmo que a peça mude ou seja apagada.
            json.dumps([_item(descricao, quantidade, preco_unit, custo_unit, calc, cfg)], ensure_ascii=False) if calc else None,
            max(0.0, parse_num(f.get("outros_custos"))),
            f.get("cliente", "").strip(),
            f.get("notas", "").strip(),
        ),
    )
    db.commit()
    flash("Venda registada.", "ok")
    return redirect(_ir_para_vendas(data_venda[:7]))


@bp.post("/vendas/orcamento")
def registar_orcamento():
    """Regista os pedidos do orçamento da calculadora (enviados em JSON) como uma só venda."""
    pedidos = request.get_json(silent=True)
    if not isinstance(pedidos, list) or not pedidos or not all(isinstance(p, dict) for p in pedidos):
        abort(400)
    db = get_db()
    cfg = ler_config(db)
    try:
        itens = [_item(p.get("nome"), p.get("qtd"), p["preco_unit"], p.get("custo_unit"), _calc(p.get("campos")), cfg)
                 for p in pedidos]
    except (KeyError, TypeError, ValueError, OverflowError):
        abort(400)
    venda_id = db.execute(
        """INSERT INTO vendas (data, descricao, quantidade, preco_unit, custo_unit, mao_obra_unit, itens, cliente, estado)
           VALUES (:data, :descricao, :quantidade, :preco_unit, :custo_unit, :mao_obra_unit, :itens, :cliente,
                   'por_imprimir')""",
        dict(_colunas_venda(itens), data=date.today().isoformat(),
             cliente=str(pedidos[0].get("cliente") or "").strip()[:200]),
    ).lastrowid
    # Venda feita a partir de um pedido (calculadora aberta em "Fazer orçamento"): o pedido fica aceite
    ligar_pedido(db, request.args.get("pedido", type=int), "aceite", venda_id=venda_id)
    db.commit()
    flash("Orçamento registado como venda." if len(itens) == 1
          else f"Orçamento registado como uma venda com {len(itens)} peças.", "ok")
    return {"ok": True, "url": _ir_para_vendas()}


@bp.route("/vendas/<int:id>/editar", methods=["GET", "POST"])
def editar_venda(id):
    db = get_db()
    venda = db.execute("SELECT * FROM vendas WHERE id = ?", (id,)).fetchone()
    if venda is None:
        abort(404)
    if request.method == "POST":
        f = request.form
        cfg = ler_config(db)
        itens = []
        nomes = f.getlist("nome")
        coluna = lambda campo: f.getlist(campo) + [""] * (len(nomes) - len(f.getlist(campo)))
        linhas = zip(nomes, coluna("qtd"), coluna("preco_unit"), coluna("custo_unit"),
                     *(coluna(c) for c in CAMPOS_EDITAR))
        try:
            for nome, qtd, preco, custo, *dados in linhas:
                if not nome.strip() and not preco.strip():
                    continue  # linha deixada em branco
                calc = _calc(dict(zip(CAMPOS_EDITAR, dados)))
                itens.append(_item(nome, parse_num(qtd, 1), parse_num(preco, None), parse_num(custo), calc, cfg))
        except (TypeError, ValueError, OverflowError):
            itens = None
        if not itens:
            flash("Cada peça precisa de nome e de um preço válido.", "erro")
            return redirect(url_for(".editar_venda", id=id))
        data_venda = data_valida(f.get("data")) or venda["data"]
        db.execute(
            """UPDATE vendas SET data = :data, peca_id = :peca_id, descricao = :descricao, quantidade = :quantidade,
                   preco_unit = :preco_unit, custo_unit = :custo_unit, mao_obra_unit = :mao_obra_unit, itens = :itens,
                   outros_custos = :outros_custos, cliente = :cliente, notas = :notas, estado = :estado
               WHERE id = :id""",
            dict(
                _colunas_venda(itens),
                id=id,
                data=data_venda,
                # A ligação à peça guardada só faz sentido numa venda de uma peça.
                peca_id=venda["peca_id"] if len(itens) == 1 else None,
                outros_custos=max(0.0, parse_num(f.get("outros_custos"))),
                estado=f.get("estado") if f.get("estado") in NOMES_ESTADO else venda["estado"],
                cliente=f.get("cliente", "").strip()[:200],
                notas=f.get("notas", "").strip(),
            ),
        )
        db.commit()
        flash("Venda atualizada.", "ok")
        return redirect(_ir_para_vendas(data_venda[:7]))
    return render_template("impressao/venda.html", venda=venda, itens=_itens(db, venda), estados=ESTADOS,
                           filamentos=_filamentos(db), cfg=ler_config(db))


@bp.post("/vendas/<int:id>/estado")
def mudar_estado(id):
    """Passa a venda para outro estado (ex.: botão "Marcar impressa" nas encomendas em curso)."""
    estado = request.form.get("estado")
    if estado not in NOMES_ESTADO:
        abort(400)
    db = get_db()
    venda = db.execute("SELECT descricao, cliente FROM vendas WHERE id = ?", (id,)).fetchone()
    if venda is None:
        abort(404)
    db.execute("UPDATE vendas SET estado = ? WHERE id = ?", (estado, id))
    db.commit()
    quem = venda["cliente"] or venda["descricao"]
    flash(f"{quem}: {NOMES_ESTADO[estado].lower()}.", "ok")
    mes = request.form.get("mes", "")
    return redirect(url_for(".painel", mes=mes if mes_valido(mes) else None))


@bp.post("/vendas/<int:id>/apagar")
def apagar_venda(id):
    db = get_db()
    venda = db.execute("SELECT data FROM vendas WHERE id = ?", (id,)).fetchone()
    desligar_pedido(db, venda_id=id)
    db.execute("DELETE FROM vendas WHERE id = ?", (id,))
    db.commit()
    mes = request.form.get("mes", "")
    if mes_valido(mes):
        # Apagada nas encomendas em curso: volta ao mesmo sítio do painel.
        flash("Encomenda apagada.", "ok")
        return redirect(url_for(".painel", mes=mes, _anchor="encomendas"))
    flash("Venda apagada.", "ok")
    return redirect(_ir_para_vendas(venda["data"][:7] if venda else None))


def _ir_para_filamentos():
    return redirect(url_for(".configuracao", _anchor="filamentos"))


@bp.route("/filamentos", methods=["GET", "POST"])
def filamentos():
    """Os filamentos são geridos na página de configuração; aqui só se gravam."""
    if request.method == "GET":
        return _ir_para_filamentos()
    db = get_db()
    f = request.form
    nome = f.get("nome", "").strip()
    material = f.get("material", "").strip() or "PLA"
    preco_kg = parse_num(f.get("preco_kg"), None)
    filamento_id = f.get("id", type=int)
    if not nome or preco_kg is None or preco_kg < 0:
        flash("Indica o nome e o preço por kg do filamento.", "erro")
    elif filamento_id:
        alterados = db.execute(
            "UPDATE filamentos SET nome = ?, material = ?, preco_kg = ? WHERE id = ?",
            (nome, material, preco_kg, filamento_id),
        ).rowcount
        db.commit()
        if alterados:
            flash(f"Filamento \"{nome}\" atualizado.", "ok")
        else:
            flash("Esse filamento já não existe (foi apagado entretanto).", "erro")
    else:
        db.execute(
            "INSERT INTO filamentos (nome, material, preco_kg, ordem) VALUES (?, ?, ?, ?)",
            (nome, material, preco_kg, ordem.proxima(db, "filamentos")),
        )
        db.commit()
        flash(f"Filamento \"{nome}\" adicionado.", "ok")
    return _ir_para_filamentos()


@bp.post("/filamentos/<int:id>/apagar")
def apagar_filamento(id):
    db = get_db()
    db.execute("DELETE FROM filamentos WHERE id = ?", (id,))
    db.commit()
    flash("Filamento apagado.", "ok")
    return _ir_para_filamentos()


@bp.route("/configuracao", methods=["GET", "POST"])
def configuracao():
    db = get_db()
    if request.method == "POST":
        for chave, *_ in CONFIG_CAMPOS:
            valor = parse_num(request.form.get(chave), None)
            minimo = 1 if chave in ("vida_util_horas", "horas_impressao_mes") else 0
            if valor is not None and valor >= minimo:
                db.execute("UPDATE config SET valor = ? WHERE chave = ?", (valor, chave))
        db.commit()
        flash("Configuração guardada. Os custos das peças foram recalculados.", "ok")
        return redirect(url_for(".configuracao"))
    filamentos = db.execute(
        f"""SELECT f.*, COUNT(p.id) AS n_pecas FROM filamentos f
            LEFT JOIN pecas p ON p.filamento_id = f.id GROUP BY f.id ORDER BY {ordem.ordenar('f')}"""
    ).fetchall()
    return render_template(
        "impressao/configuracao.html", campos=CONFIG_CAMPOS, cfg=ler_config(db), filamentos=filamentos
    )
