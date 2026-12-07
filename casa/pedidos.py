"""Pedidos dos clientes (Impressão 3D ou DeliciArt), registados antes de fazer o orçamento.

Do pedido passa-se ao orçamento: um orçamento de bolo (DeliciArt) ou a calculadora (Impressão 3D), já com o
cliente e o que foi pedido. O pedido fica ligado ao orçamento ou à venda que dele saiu.
"""
import os
import sqlite3
import uuid

from flask import (Blueprint, abort, current_app, flash, redirect, render_template, request, send_from_directory,
                   url_for)

from .db import get_db
from .util import data_valida

bp = Blueprint("pedidos", __name__, url_prefix="/pedidos")

# Fotos dos pedidos: guardadas tal como vêm (originais) em instance/fotos_pedidos (config PASTA_FOTOS),
# com um nome novo ao acaso.
EXTENSOES_FOTOS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif"}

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


def pasta_fotos():
    return current_app.config["PASTA_FOTOS"]


def _e_imagem(inicio):
    """Confirma pelos primeiros bytes que o ficheiro é mesmo uma imagem (JPEG, PNG, GIF, WebP ou HEIC)."""
    return (inicio.startswith((b"\xff\xd8\xff", b"\x89PNG", b"GIF8"))
            or (inicio[:4] == b"RIFF" and inicio[8:12] == b"WEBP")
            or inicio[4:8] == b"ftyp")


def _guardar_fotos(db, pedido_id):
    """Guarda as fotos enviadas no formulário (campo "fotos"). Devolve os nomes das que não eram imagens."""
    recusadas = []
    for ficheiro in request.files.getlist("fotos"):
        if not ficheiro or not ficheiro.filename:
            continue
        nome = os.path.basename(ficheiro.filename)[:200]
        extensao = os.path.splitext(nome)[1].lower()
        if extensao not in EXTENSOES_FOTOS or not _e_imagem(ficheiro.stream.read(16)):
            recusadas.append(nome)
            continue
        ficheiro.stream.seek(0)
        os.makedirs(pasta_fotos(), exist_ok=True)
        guardado = uuid.uuid4().hex + (".jpg" if extensao == ".jpeg" else extensao)
        ficheiro.save(os.path.join(pasta_fotos(), guardado))
        db.execute("INSERT INTO pedido_fotos (pedido_id, ficheiro, nome) VALUES (?, ?, ?)", (pedido_id, guardado, nome))
    if recusadas:
        flash("Não são fotos (JPG, PNG, WebP, GIF ou HEIC), não foram guardadas: " + ", ".join(recusadas[:5]), "erro")


def _apagar_ficheiros(fotos):
    for foto in fotos:
        try:
            os.remove(os.path.join(pasta_fotos(), foto["ficheiro"]))
        except OSError:
            pass  # já não existia


def _fotos_por_pedido(db, ids):
    """{id do pedido: [fotos]} para os pedidos indicados."""
    fotos = {}
    if ids:
        marcas = ",".join("?" * len(ids))
        for f in db.execute(f"SELECT * FROM pedido_fotos WHERE pedido_id IN ({marcas}) ORDER BY id", list(ids)):
            fotos.setdefault(f["pedido_id"], []).append(f)
    return fotos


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
            pedido_id = db.execute(
                """INSERT INTO pedidos (cliente, contacto, area, descricao, data_pretendida, notas)
                   VALUES (:cliente, :contacto, :area, :descricao, :data_pretendida, :notas)""",
                dados,
            ).lastrowid
            _guardar_fotos(db, pedido_id)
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
    pedidos = db.execute(sql).fetchall()
    return render_template("pedidos.html", pedidos=pedidos, ver=ver, areas=AREAS, estados=ESTADOS, atual=None,
                           fotos=_fotos_por_pedido(db, [p["id"] for p in pedidos]),
                           n_todos=db.execute("SELECT COUNT(*) FROM pedidos").fetchone()[0])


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
        _guardar_fotos(db, id)
        db.commit()
        flash("Pedido atualizado.", "ok")
        return redirect(url_for(".lista"))
    return render_template("pedidos.html", pedidos=[], ver="", areas=AREAS, estados=ESTADOS, atual=atual, n_todos=0,
                           fotos=_fotos_por_pedido(db, [id]))


@bp.route("/fotos/<int:id>")
def foto(id):
    linha = get_db().execute("SELECT ficheiro FROM pedido_fotos WHERE id = ?", (id,)).fetchone()
    if linha is None:
        abort(404)
    resposta = send_from_directory(pasta_fotos(), linha["ficheiro"], max_age=30 * 24 * 3600)
    resposta.headers["X-Content-Type-Options"] = "nosniff"
    return resposta


@bp.post("/fotos/<int:id>/apagar")
def apagar_foto(id):
    db = get_db()
    linha = db.execute("SELECT * FROM pedido_fotos WHERE id = ?", (id,)).fetchone()
    if linha is None:
        return redirect(url_for(".lista"))
    db.execute("DELETE FROM pedido_fotos WHERE id = ?", (id,))
    db.commit()
    _apagar_ficheiros([linha])
    flash("Foto apagada.", "ok")
    return redirect(url_for(".editar", id=linha["pedido_id"], _anchor="fotos"))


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
    fotos = db.execute("SELECT ficheiro FROM pedido_fotos WHERE pedido_id = ?", (id,)).fetchall()
    db.execute("DELETE FROM pedidos WHERE id = ?", (id,))  # as linhas das fotos saem com ele (ON DELETE CASCADE)
    db.commit()
    _apagar_ficheiros(fotos)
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
