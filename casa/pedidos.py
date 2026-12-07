"""Pedidos dos clientes (Impressão 3D ou DeliciArt), registados antes de fazer o orçamento.

Do pedido passa-se ao orçamento: um orçamento de bolo (DeliciArt) ou a calculadora (Impressão 3D), já com o
cliente e o que foi pedido. O pedido fica ligado ao orçamento ou à venda que dele saiu.
"""
import sqlite3

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import get_db
from .util import data_valida

bp = Blueprint("pedidos", __name__, url_prefix="/pedidos")

AREAS = {"3d": "Impressão 3D", "deliciart": "DeliciArt"}
# (chave, nome). Os em aberto são os novos e os orçamentados.
ESTADOS = [("novo", "Novo"), ("orcamentado", "Orçamentado"), ("aceite", "Aceite"), ("recusado", "Recusado")]
NOMES_ESTADO = dict(ESTADOS)
EM_ABERTO = ("novo", "orcamentado")


def em_aberto(db):
    """Quantos pedidos estão por tratar (novos ou orçamentados)."""
    return db.execute("SELECT COUNT(*) FROM pedidos WHERE estado IN ('novo', 'orcamentado')").fetchone()[0]


def obter(db, id):
    """Um pedido (ou None)."""
    if not id:
        return None
    return db.execute("SELECT * FROM pedidos WHERE id = ?", (id,)).fetchone()


def ligar(db, pedido_id, estado, orcamento_id=None, venda_id=None):
    """Liga o pedido ao orçamento (bolo) ou à venda (3D) que saiu dele e muda-lhe o estado."""
    if not pedido_id:
        return
    db.execute(
        """UPDATE pedidos SET estado = ?, orcamento_id = COALESCE(?, orcamento_id), venda_id = COALESCE(?, venda_id)
           WHERE id = ?""",
        (estado, orcamento_id, venda_id, pedido_id),
    )


def desligar(db, orcamento_id=None, venda_id=None):
    """Antes de apagar um orçamento ou uma venda: o pedido de onde saiu volta a "novo" (já não tem orçamento).
    Um pedido recusado não muda."""
    db.execute(
        """UPDATE pedidos SET estado = 'novo' WHERE estado != 'recusado'
           AND ((? IS NOT NULL AND orcamento_id = ?) OR (? IS NOT NULL AND venda_id = ?))""",
        (orcamento_id, orcamento_id, venda_id, venda_id),
    )


def _ler():
    f = request.form
    return {
        "cliente": f.get("cliente", "").strip()[:120],
        "contacto": f.get("contacto", "").strip()[:120],
        "area": f.get("area") if f.get("area") in AREAS else "3d",
        "descricao": f.get("descricao", "").strip(),
        "data_pretendida": data_valida(f.get("data_pretendida")),
        "notas": f.get("notas", "").strip(),
    }


@bp.app_context_processor
def _contexto():
    # Número de pedidos em aberto, para o menu de cima
    try:
        return {"n_pedidos": em_aberto(get_db())}
    except sqlite3.Error:
        return {"n_pedidos": 0}


@bp.app_template_filter("estado_pedido")
def _nome_estado(chave):
    return NOMES_ESTADO.get(chave, chave)


@bp.route("/", methods=["GET", "POST"])
def lista():
    db = get_db()
    if request.method == "POST":
        dados = _ler()
        if not dados["descricao"]:
            flash("Escreve o que foi pedido.", "erro")
        else:
            db.execute(
                """INSERT INTO pedidos (cliente, contacto, area, descricao, data_pretendida, notas)
                   VALUES (:cliente, :contacto, :area, :descricao, :data_pretendida, :notas)""",
                dados,
            )
            db.commit()
            flash(f"Pedido registado{' de ' + dados['cliente'] if dados['cliente'] else ''}.", "ok")
        return redirect(url_for(".lista"))

    ver = request.args.get("ver", "abertos")
    sql = """SELECT p.*, o.nome AS orcamento_nome, o.estado AS orcamento_estado, o.preco AS orcamento_preco,
                    v.estado AS venda_estado, v.quantidade * v.preco_unit AS venda_total
             FROM pedidos p
             LEFT JOIN orcamentos_bolo o ON o.id = p.orcamento_id
             LEFT JOIN vendas v ON v.id = p.venda_id"""
    if ver != "todos":
        sql += " WHERE p.estado IN ('novo', 'orcamentado')"
    # Primeiro os que têm data pretendida mais próxima, depois os sem data; os mais recentes primeiro
    sql += " ORDER BY p.data_pretendida IS NULL, p.data_pretendida, p.id DESC"
    return render_template("pedidos.html", pedidos=db.execute(sql).fetchall(), ver=ver, areas=AREAS,
                           estados=ESTADOS, atual=None, n_todos=db.execute("SELECT COUNT(*) FROM pedidos").fetchone()[0])


@bp.route("/<int:id>/editar", methods=["GET", "POST"])
def editar(id):
    db = get_db()
    atual = obter(db, id)
    if atual is None:
        abort(404)
    if request.method == "POST":
        dados = _ler()
        if not dados["descricao"]:
            flash("Escreve o que foi pedido.", "erro")
            return redirect(url_for(".editar", id=id))
        estado = request.form.get("estado")
        dados.update(id=id, estado=estado if estado in NOMES_ESTADO else atual["estado"])
        db.execute(
            """UPDATE pedidos SET cliente = :cliente, contacto = :contacto, area = :area, descricao = :descricao,
                   data_pretendida = :data_pretendida, notas = :notas, estado = :estado WHERE id = :id""",
            dados,
        )
        db.commit()
        flash("Pedido atualizado.", "ok")
        return redirect(url_for(".lista"))
    return render_template("pedidos.html", pedidos=[], ver="", areas=AREAS, estados=ESTADOS, atual=atual, n_todos=0)


@bp.post("/<int:id>/estado")
def mudar_estado(id):
    estado = request.form.get("estado")
    if estado not in NOMES_ESTADO:
        abort(400)
    db = get_db()
    if obter(db, id) is None:
        abort(404)
    db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (estado, id))
    db.commit()
    flash(f"Pedido marcado como {NOMES_ESTADO[estado].lower()}.", "ok")
    return redirect(url_for(".lista", ver=request.form.get("ver") or None))


@bp.post("/<int:id>/apagar")
def apagar(id):
    db = get_db()
    db.execute("DELETE FROM pedidos WHERE id = ?", (id,))
    db.commit()
    flash("Pedido apagado. Os orçamentos e vendas que saíram dele mantêm-se.", "ok")
    return redirect(url_for(".lista"))


@bp.route("/<int:id>/orcamento")
def fazer_orcamento(id):
    """Abre o orçamento certo para o pedido: o de bolos (DeliciArt) ou a calculadora (Impressão 3D)."""
    pedido = obter(get_db(), id)
    if pedido is None:
        abort(404)
    if pedido["area"] == "deliciart":
        if pedido["orcamento_id"]:
            return redirect(url_for("receitas.orcamento", id=pedido["orcamento_id"]))
        return redirect(url_for("receitas.orcamento", pedido=id))
    return redirect(url_for("impressao.calculadora", pedido=id))
