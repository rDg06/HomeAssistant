"""Papelaria personalizada (topos de bolo, convites, etiquetas, lembranças) com a Epson ET-2850 e a Cricut.

Materiais e custos (materiais com preço, custos fixos e definições) e produtos com o preço calculado.
As contas estão em calculo_papelaria.py.
"""
import sqlite3

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import calculo_papelaria as calc, ordem
from .db import get_db
from .util import eur, parse_num

bp = Blueprint("papelaria", __name__, url_prefix="/papelaria")

UNIDADES = ["folha", "unidade", "metro", "página", "corte", "ml"]
# Unidade proposta ao escolher a categoria (a tinta mede-se em páginas de rendimento, o desgaste em cortes).
UNIDADE_DA_CATEGORIA = {"tinta": "página", "desgaste": "corte", "vinil": "folha", "embalagem": "unidade",
                        "acessório": "unidade"}

# (chave na tabela config, rótulo, unidade, ajuda)
DEFINICOES = [
    ("pap_valor_hora", "Valor por hora", "€/h", "Quanto vale a tua hora de trabalho (desenhar, imprimir, cortar, montar)."),
    ("pap_margem_pct", "Margem por defeito", "%", "Lucro somado ao custo. Cada produto pode ter uma margem própria."),
    ("pap_iva_pct", "IVA", "%", "Taxa de IVA a somar ao preço quando não estás isento."),
    ("pap_taxa_plataforma_pct", "Taxa da plataforma", "%",
     "Percentagem que a loja online (Etsy, Vinted...) fica de cada venda. O preço sobe para receberes na mesma "
     "o que querias. Deixa 0 se vendes em mão."),
    ("pap_minimo", "Valor mínimo por encomenda", "€", "Usado nos orçamentos: uma encomenda nunca fica abaixo deste valor."),
    ("pap_pecas_mes", "Peças vendidas por mês", "peças",
     "Estimativa. Os custos fixos do mês dividem-se por estas peças."),
]


def _cfg(db):
    return {r["chave"]: r["valor"] for r in db.execute("SELECT chave, valor FROM config WHERE chave LIKE 'pap_%'")}


def _materiais(db):
    return db.execute(
        f"""SELECT m.*, COUNT(DISTINCT pm.produto_id) AS n_produtos FROM pap_materiais m
            LEFT JOIN pap_produto_materiais pm ON pm.material_id = m.id
            GROUP BY m.id ORDER BY {ordem.ordenar('m')}"""
    ).fetchall()


def _custos(db):
    return db.execute("SELECT * FROM pap_custos_fixos ORDER BY tipo DESC, nome COLLATE PT").fetchall()


def _base(db):
    """O que todos os produtos usam: definições, custo de uma página, de um corte e custos fixos por peça."""
    materiais = _materiais(db)
    cfg = _cfg(db)
    return {
        "cfg": cfg,
        "materiais": materiais,
        "custo_pagina": calc.custo_da_categoria(materiais, "tinta"),
        "custo_corte": calc.custo_da_categoria(materiais, "desgaste"),
        "fixo_peca": calc.custo_fixo_peca(_custos(db), cfg["pap_pecas_mes"]),
    }


def _linhas(db, produto_id):
    return db.execute(
        """SELECT pm.material_id, pm.quantidade, m.nome, m.unidade, m.preco, m.quantidade AS qtd_compra
           FROM pap_produto_materiais pm JOIN pap_materiais m ON m.id = pm.material_id
           WHERE pm.produto_id = ? ORDER BY pm.id""",
        (produto_id,),
    ).fetchall()


def _calcular(db, produto, base):
    linhas = [(calc.custo_unitario(l["preco"], l["qtd_compra"]), l["quantidade"]) for l in _linhas(db, produto["id"])]
    return calc.calcular_produto(produto, linhas, base["custo_pagina"], base["custo_corte"], base["fixo_peca"], base["cfg"])


@bp.app_template_filter("eur_dec")
def _eur_dec(valor):
    """Euros a partir de um Decimal (o filtro eur usa float)."""
    return eur(float(valor or 0))


@bp.app_template_filter("eur_unit")
def _eur_unit(valor):
    """Custo de uma unidade pequena (uma página, um corte, uma folha): com 4 casas abaixo de 1 €, ex.: 0,0017 €."""
    valor = float(valor or 0)
    if valor == 0 or abs(valor) >= 1:
        return eur(valor)
    texto = f"{valor:.4f}".rstrip("0")
    texto = texto if len(texto.split(".")[1]) >= 2 else f"{valor:.2f}"
    return texto.replace(".", ",") + " €"


@bp.route("/")
def inicio():
    return redirect(url_for(".produtos"))


# ---------- Produtos ----------

@bp.route("/produtos")
def produtos():
    db = get_db()
    base = _base(db)
    lista = [dict(p, r=_calcular(db, p, base))
             for p in db.execute("SELECT * FROM pap_produtos ORDER BY nome COLLATE PT").fetchall()]
    return render_template("papelaria/produtos.html", produtos=lista, cfg=base["cfg"])


def _ler_produto(db):
    f = request.form
    nome = f.get("nome", "").strip()[:120]
    if not nome:
        flash("Dá um nome ao produto (ex.: Topo de bolo unicórnio).", "erro")
        return None
    positivo = lambda campo: max(0.0, parse_num(f.get(campo)))
    margem = parse_num(f.get("margem_pct"), None)
    referencia = parse_num(f.get("preco_referencia"), None)
    cobertura = f.get("cobertura", type=int)
    dados = {
        "nome": nome,
        "paginas": positivo("paginas"),
        "cobertura": cobertura if cobertura in calc.COBERTURAS else 1,
        "cortes": positivo("cortes"),
        "minutos": positivo("minutos"),
        "margem_pct": max(0.0, margem) if margem is not None else None,
        "taxa_design": positivo("taxa_design"),
        "preco_referencia": referencia if referencia and referencia > 0 else None,
        "notas": f.get("notas", "").strip(),
    }
    # Só os materiais que existem e que não são tinta nem desgaste (esses contam pelas páginas e pelos cortes).
    validos = {r[0] for r in db.execute(
        f"SELECT id FROM pap_materiais WHERE categoria NOT IN {calc.CATEGORIAS_POR_PECA}")}
    linhas = []
    for material, quantidade in zip(f.getlist("material_id"), f.getlist("quantidade")):
        q = parse_num(quantidade)
        if material.isdigit() and int(material) in validos and q > 0:
            linhas.append((int(material), q))
    return dados, linhas


@bp.route("/produtos/novo", methods=["GET", "POST"])
@bp.route("/produtos/<int:id>", methods=["GET", "POST"])
def produto(id=None):
    db = get_db()
    atual = None
    if id is not None:
        atual = db.execute("SELECT * FROM pap_produtos WHERE id = ?", (id,)).fetchone()
        if atual is None:
            abort(404)
    if request.method == "POST":
        lido = _ler_produto(db)
        if lido:
            dados, linhas = lido
            if atual is None:
                id = db.execute(
                    """INSERT INTO pap_produtos (nome, paginas, cobertura, cortes, minutos, margem_pct, taxa_design,
                                                preco_referencia, notas)
                       VALUES (:nome, :paginas, :cobertura, :cortes, :minutos, :margem_pct, :taxa_design,
                               :preco_referencia, :notas)""",
                    dados,
                ).lastrowid
            else:
                db.execute(
                    """UPDATE pap_produtos SET nome = :nome, paginas = :paginas, cobertura = :cobertura,
                       cortes = :cortes, minutos = :minutos, margem_pct = :margem_pct, taxa_design = :taxa_design,
                       preco_referencia = :preco_referencia, notas = :notas WHERE id = :id""",
                    dict(dados, id=id),
                )
                db.execute("DELETE FROM pap_produto_materiais WHERE produto_id = ?", (id,))
            db.executemany("INSERT INTO pap_produto_materiais (produto_id, material_id, quantidade) VALUES (?, ?, ?)",
                           [(id, m, q) for m, q in linhas])
            db.commit()
            produto_gravado = db.execute("SELECT * FROM pap_produtos WHERE id = ?", (id,)).fetchone()
            r = _calcular(db, produto_gravado, _base(db))
            flash(f"Produto \"{dados['nome']}\" guardado: {_eur_dec(r['final'])} por peça.", "ok")
            return redirect(url_for(".produtos"))

    base = _base(db)
    # Para o JavaScript: custo unitário de cada material que se escolhe no produto.
    escolha = [m for m in base["materiais"] if m["categoria"] not in calc.CATEGORIAS_POR_PECA]
    mat_js = {m["id"]: {"unidade": m["unidade"], "custo": float(calc.custo_unitario(m["preco"], m["quantidade"]))}
              for m in escolha}
    return render_template(
        "papelaria/produto.html", produto=atual, linhas=_linhas(db, id) if atual else [],
        materiais=escolha, mat_js=mat_js, coberturas=calc.COBERTURAS, cfg=base["cfg"],
        base_js={"custo_pagina": float(base["custo_pagina"]), "custo_corte": float(base["custo_corte"]),
                 "fixo_peca": float(base["fixo_peca"]), "aviso_pct": float(calc.AVISO_REFERENCIA_PCT)},
        tem_tinta=base["custo_pagina"] > 0, tem_desgaste=base["custo_corte"] > 0,
    )


@bp.post("/produtos/<int:id>/apagar")
def apagar_produto(id):
    db = get_db()
    db.execute("DELETE FROM pap_produtos WHERE id = ?", (id,))
    db.commit()
    flash("Produto apagado.", "ok")
    return redirect(url_for(".produtos"))


# ---------- Materiais e custos ----------

@bp.route("/materiais")
def materiais():
    db = get_db()
    base = _base(db)
    custos = _custos(db)
    return render_template(
        "papelaria/materiais.html", materiais=base["materiais"], custos=custos, cfg=base["cfg"],
        categorias=calc.CATEGORIAS, unidades=UNIDADES, unidade_da_categoria=UNIDADE_DA_CATEGORIA,
        definicoes=DEFINICOES, custo_unitario=calc.custo_unitario,
        custo_pagina=base["custo_pagina"], custo_corte=base["custo_corte"],
        fixo_mes=calc.custo_fixo_mensal(custos), fixo_peca=base["fixo_peca"],
    )


def _voltar(ancora):
    return redirect(url_for(".materiais", _anchor=ancora))


@bp.post("/materiais")
def guardar_material():
    db = get_db()
    f = request.form
    nome = f.get("nome", "").strip()[:120]
    categoria = f.get("categoria") if f.get("categoria") in calc.CATEGORIAS else "papel"
    unidade = f.get("unidade") if f.get("unidade") in UNIDADES else "unidade"
    preco = parse_num(f.get("preco"), None)
    quantidade = parse_num(f.get("quantidade"), None)
    material_id = f.get("id", type=int)
    if not nome or preco is None or preco < 0 or not quantidade or quantidade <= 0:
        flash("Indica o nome, o preço e a quantidade comprada (maior que zero).", "erro")
        return _voltar("materiais")
    try:
        if material_id:
            alterados = db.execute(
                "UPDATE pap_materiais SET nome = ?, categoria = ?, preco = ?, quantidade = ?, unidade = ? WHERE id = ?",
                (nome, categoria, preco, quantidade, unidade, material_id),
            ).rowcount
            if alterados:
                flash(f"\"{nome}\" atualizado. Os produtos que o usam já têm o novo custo.", "ok")
            else:
                flash("Esse material já não existe (foi apagado entretanto).", "erro")
        else:
            db.execute(
                "INSERT INTO pap_materiais (nome, categoria, preco, quantidade, unidade, ordem) VALUES (?, ?, ?, ?, ?, ?)",
                (nome, categoria, preco, quantidade, unidade, ordem.proxima(db, "pap_materiais")),
            )
            flash(f"\"{nome}\" adicionado: {eur(preco / quantidade)} por {unidade}.", "ok")
        db.commit()
    except sqlite3.IntegrityError:
        flash(f"Já existe um material chamado \"{nome}\".", "erro")
    return _voltar("materiais")


@bp.post("/materiais/<int:id>/apagar")
def apagar_material(id):
    db = get_db()
    usado_em = [r[0] for r in db.execute(
        """SELECT DISTINCT p.nome FROM pap_produto_materiais pm JOIN pap_produtos p ON p.id = pm.produto_id
           WHERE pm.material_id = ?""", (id,))]
    if usado_em:
        flash("Não dá para apagar: é usado em " + ", ".join(usado_em) + ".", "erro")
    else:
        db.execute("DELETE FROM pap_materiais WHERE id = ?", (id,))
        db.commit()
        flash("Material apagado.", "ok")
    return _voltar("materiais")


@bp.post("/custos")
def guardar_custo():
    db = get_db()
    f = request.form
    nome = f.get("nome", "").strip()[:120]
    tipo = "equipamento" if f.get("tipo") == "equipamento" else "mensal"
    valor = parse_num(f.get("valor"), None)
    meses = min(max(1, f.get("meses", type=int) or 1), 600) if tipo == "equipamento" else 1
    custo_id = f.get("id", type=int)
    if not nome or valor is None or valor < 0:
        flash("Indica o nome e o valor.", "erro")
        return _voltar("custos")
    if custo_id:
        alterados = db.execute("UPDATE pap_custos_fixos SET nome = ?, tipo = ?, valor = ?, meses = ? WHERE id = ?",
                               (nome, tipo, valor, meses, custo_id)).rowcount
        flash(f"\"{nome}\" atualizado." if alterados else "Esse custo já não existe (foi apagado entretanto).",
              "ok" if alterados else "erro")
    else:
        db.execute("INSERT INTO pap_custos_fixos (nome, tipo, valor, meses) VALUES (?, ?, ?, ?)",
                   (nome, tipo, valor, meses))
        flash(f"\"{nome}\" adicionado aos custos fixos.", "ok")
    db.commit()
    return _voltar("custos")


@bp.post("/custos/<int:id>/apagar")
def apagar_custo(id):
    db = get_db()
    db.execute("DELETE FROM pap_custos_fixos WHERE id = ?", (id,))
    db.commit()
    flash("Custo fixo apagado.", "ok")
    return _voltar("custos")


@bp.post("/definicoes")
def guardar_definicoes():
    db = get_db()
    for chave, *_ in DEFINICOES:
        valor = parse_num(request.form.get(chave), None)
        if valor is None or valor < 0 or (chave == "pap_taxa_plataforma_pct" and valor >= 100):
            continue
        db.execute("INSERT OR REPLACE INTO config (chave, valor) VALUES (?, ?)", (chave, valor))
    db.execute("INSERT OR REPLACE INTO config (chave, valor) VALUES ('pap_iva_isento', ?)",
               (1 if request.form.get("pap_iva_isento") else 0,))
    db.commit()
    flash("Definições guardadas. Os preços dos produtos foram recalculados.", "ok")
    return _voltar("definicoes")
