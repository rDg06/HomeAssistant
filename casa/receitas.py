import json
import sqlite3
from datetime import date, datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import ordem, precos
from .pedidos import desligar as desligar_pedido, ligar as ligar_pedido, obter as obter_pedido
from .db import get_db
from .util import data_valida, eur, mes_valido, parse_num, sem_acentos

bp = Blueprint("receitas", __name__, url_prefix="/receitas")
# Ao abrir qualquer página das Receitas, os preços com mais de 30 dias são atualizados em segundo plano.
bp.before_request(precos.verificar_em_segundo_plano)

TIPOS = ["Base", "Recheio", "Cobertura", "Outro"]

# Estados de um orçamento de bolo, por ordem: (chave, nome, texto do botão que passa ao estado seguinte).
# Os que estão "por confirmar" não contam nos totais (faturado, lucro) até serem confirmados.
ESTADOS_BOLO = [
    ("por_confirmar", "Por confirmar", "Confirmar"),
    ("confirmado", "Confirmado", "Marcar feito"),
    ("feito", "Feito", "Marcar entregue"),
    ("entregue", "Entregue", "Marcar pago"),
    ("pago", "Pago", None),
]
NOMES_ESTADO_BOLO = {chave: nome for chave, nome, _ in ESTADOS_BOLO}
SEGUINTE_ESTADO_BOLO = {ESTADOS_BOLO[i][0]: (ESTADOS_BOLO[i + 1][0], ESTADOS_BOLO[i][2])
                        for i in range(len(ESTADOS_BOLO) - 1)}
CONTA = "estado != 'por_confirmar'"  # condição SQL dos orçamentos que contam nos totais


@bp.app_template_filter("estado_bolo")
def _nome_estado_bolo(chave):
    return NOMES_ESTADO_BOLO.get(chave, chave)


def quando(data_iso):
    """"hoje", "amanhã", "daqui a 3 dias", "há 2 dias" a partir de uma data (ou "" sem data)."""
    if not data_iso:
        return ""
    dias = (date.fromisoformat(data_iso) - date.today()).days
    if dias == 0:
        return "hoje"
    if dias == 1:
        return "amanhã"
    if dias > 1:
        return f"daqui a {dias} dias"
    return "ontem" if dias == -1 else f"há {-dias} dias"


def proximas_entregas(db):
    """Orçamentos ainda não pagos: primeiro os que têm data (do mais próximo), depois os sem data."""
    lista = []
    for o in db.execute(
        """SELECT * FROM orcamentos_bolo WHERE estado != 'pago'
           ORDER BY data_entrega IS NULL, data_entrega, id"""
    ).fetchall():
        atrasado = bool(o["data_entrega"] and o["data_entrega"] < date.today().isoformat()
                        and o["estado"] in ("por_confirmar", "confirmado", "feito"))
        lista.append(dict(o, quando=quando(o["data_entrega"]), atrasado=atrasado,
                          seguinte=SEGUINTE_ESTADO_BOLO.get(o["estado"])))
    return lista
UNIDADES = {"g": "€/kg", "ml": "€/L", "un": "€/un"}


def _custos(db):
    """Custo total de cada receita, com os preços atuais dos ingredientes."""
    return {
        r[0]: r[1]
        for r in db.execute(
            """SELECT ri.receita_id, SUM(ri.quantidade * i.preco_embalagem / i.qtd_embalagem)
               FROM receita_ingredientes ri JOIN ingredientes i ON i.id = ri.ingrediente_id
               GROUP BY ri.receita_id"""
        )
    }


def _ingredientes(db):
    return db.execute(f"SELECT * FROM ingredientes ORDER BY {ordem.ordenar()}").fetchall()


def _obter(db, id):
    receita = db.execute("SELECT * FROM receitas WHERE id = ?", (id,)).fetchone()
    if receita is None:
        abort(404)
    return receita


@bp.route("/")
def lista():
    db = get_db()
    tipo = request.args.get("tipo", "")
    pesquisa = request.args.get("q", "").strip()
    sql, params = "SELECT * FROM receitas WHERE 1 = 1", []
    if tipo in TIPOS:
        sql += " AND tipo = ?"
        params.append(tipo)
    custos = _custos(db)
    # A pesquisa é feita aqui (e não com LIKE) para ignorar maiúsculas e acentos: "lo" encontra "Pão de Ló".
    procura = sem_acentos(pesquisa)
    receitas = [
        dict(r, custo=custos.get(r["id"], 0))
        for r in db.execute(sql + " ORDER BY tipo, nome COLLATE PT", params).fetchall()
        if procura in sem_acentos(r["nome"])
    ]
    return render_template("receitas/lista.html", receitas=receitas, tipos=TIPOS, tipo=tipo, q=pesquisa)


@bp.route("/<int:id>")
def ver(id):
    db = get_db()
    receita = _obter(db, id)
    fator = parse_num(request.args.get("x"), 1)
    if fator <= 0:
        fator = 1
    linhas = db.execute(
        """SELECT ri.quantidade * ? AS quantidade, i.nome, i.unidade,
                  ri.quantidade * ? * i.preco_embalagem / i.qtd_embalagem AS custo
           FROM receita_ingredientes ri JOIN ingredientes i ON i.id = ri.ingrediente_id
           WHERE ri.receita_id = ? ORDER BY ri.id""",
        (fator, fator, id),
    ).fetchall()
    total = sum(l["custo"] for l in linhas)
    return render_template("receitas/ver.html", receita=receita, linhas=linhas, total=total, fator=fator)


def _guardar(receita_id=None):
    f = request.form
    nome = f.get("nome", "").strip()
    if not nome:
        flash("A receita precisa de um nome.", "erro")
        return None
    dados = {
        "nome": nome,
        "tipo": f.get("tipo") if f.get("tipo") in TIPOS else "Outro",
        "porcoes": min(max(1, f.get("porcoes", type=int) or 1), 10000),
        "tamanho": f.get("tamanho", "").strip(),
        "preparo": f.get("preparo", "").strip(),
        "notas": f.get("notas", "").strip(),
    }
    db = get_db()
    # Ignora linhas vazias e ingredientes que entretanto tenham sido apagados.
    validos = {r[0] for r in db.execute("SELECT id FROM ingredientes")}
    linhas = []
    for ingrediente, quantidade in zip(f.getlist("ingrediente_id"), f.getlist("quantidade")):
        q = parse_num(quantidade)
        if ingrediente.isdigit() and int(ingrediente) in validos and q > 0:
            linhas.append((int(ingrediente), q))

    if receita_id is None:
        receita_id = db.execute(
            """INSERT INTO receitas (nome, tipo, porcoes, tamanho, preparo, notas)
               VALUES (:nome, :tipo, :porcoes, :tamanho, :preparo, :notas)""",
            dados,
        ).lastrowid
    else:
        dados["id"] = receita_id
        db.execute(
            """UPDATE receitas SET nome = :nome, tipo = :tipo, porcoes = :porcoes, tamanho = :tamanho,
               preparo = :preparo, notas = :notas WHERE id = :id""",
            dados,
        )
        db.execute("DELETE FROM receita_ingredientes WHERE receita_id = ?", (receita_id,))
    db.executemany(
        "INSERT INTO receita_ingredientes (receita_id, ingrediente_id, quantidade) VALUES (?, ?, ?)",
        [(receita_id, ing, q) for ing, q in linhas],
    )
    db.commit()
    flash(f"Receita \"{nome}\" guardada.", "ok")
    return receita_id


def _form(receita, linhas):
    db = get_db()
    ingredientes = _ingredientes(db)
    ing_js = {
        i["id"]: {"unidade": i["unidade"], "preco": i["preco_embalagem"] / i["qtd_embalagem"]}
        for i in ingredientes
    }
    return render_template(
        "receitas/form.html", receita=receita, linhas=linhas, ingredientes=ingredientes, ing_js=ing_js, tipos=TIPOS
    )


@bp.route("/nova", methods=["GET", "POST"])
def nova():
    if request.method == "POST":
        receita_id = _guardar()
        if receita_id:
            return redirect(url_for(".ver", id=receita_id))
    return _form(None, [])


@bp.route("/<int:id>/editar", methods=["GET", "POST"])
def editar(id):
    db = get_db()
    receita = _obter(db, id)
    if request.method == "POST" and _guardar(id):
        return redirect(url_for(".ver", id=id))
    linhas = db.execute(
        "SELECT ingrediente_id, quantidade FROM receita_ingredientes WHERE receita_id = ? ORDER BY id", (id,)
    ).fetchall()
    return _form(receita, linhas)


@bp.post("/<int:id>/duplicar")
def duplicar(id):
    db = get_db()
    _obter(db, id)
    novo_id = db.execute(
        """INSERT INTO receitas (nome, tipo, porcoes, tamanho, preparo, notas)
           SELECT nome || ' (cópia)', tipo, porcoes, tamanho, preparo, notas FROM receitas WHERE id = ?""",
        (id,),
    ).lastrowid
    db.execute(
        """INSERT INTO receita_ingredientes (receita_id, ingrediente_id, quantidade)
           SELECT ?, ingrediente_id, quantidade FROM receita_ingredientes WHERE receita_id = ? ORDER BY id""",
        (novo_id, id),
    )
    db.commit()
    flash("Receita duplicada. Ajusta o que for diferente.", "ok")
    return redirect(url_for(".editar", id=novo_id))


@bp.post("/<int:id>/apagar")
def apagar(id):
    db = get_db()
    db.execute("DELETE FROM receitas WHERE id = ?", (id,))
    db.commit()
    flash("Receita apagada.", "ok")
    return redirect(url_for(".lista"))


@bp.route("/ingredientes", methods=["GET", "POST"])
def ingredientes():
    db = get_db()
    if request.method == "POST":
        f = request.form
        nome = f.get("nome", "").strip()
        unidade = f.get("unidade") if f.get("unidade") in UNIDADES else "g"
        qtd = parse_num(f.get("qtd_embalagem"), None)
        preco = parse_num(f.get("preco_embalagem"), None)
        link = f.get("link", "").strip()
        ingrediente_id = f.get("id", type=int)

        if link and not precos.link_valido(link):
            flash("O link tem de ser de uma página de produto do Continente (https://www.continente.pt/...).", "erro")
            return redirect(url_for(".ingredientes"))

        # Ingrediente novo só com o link: o nome, o preço e a embalagem vêm do Continente.
        if not ingrediente_id and link:
            try:
                produto = precos.ler_produto(link)
            except precos.ErroPreco as erro:
                if not (nome and qtd and preco is not None):
                    flash(f"{erro} Preenche os campos à mão.", "erro")
                    return redirect(url_for(".ingredientes"))
                produto = None
            if produto:
                nome = nome or produto["nome"]
                preco = produto["preco"]
                if produto["quantidade"]:
                    qtd, unidade = produto["quantidade"], produto["unidade"]

        if not nome or not qtd or qtd <= 0 or preco is None or preco < 0:
            flash("Indica o nome, a quantidade da embalagem e o preço (ou só o link do Continente).", "erro")
            return redirect(url_for(".ingredientes"))
        hoje = date.today().isoformat()
        try:
            if ingrediente_id:
                anterior = db.execute("SELECT * FROM ingredientes WHERE id = ?", (ingrediente_id,)).fetchone()
                if anterior is None:
                    flash("Esse ingrediente já não existe (foi apagado entretanto).", "erro")
                    return redirect(url_for(".ingredientes"))
                db.execute(
                    """UPDATE ingredientes SET nome = ?, unidade = ?, qtd_embalagem = ?, preco_embalagem = ?,
                       atualizado_em = ?, link = ?, aviso_preco = '' WHERE id = ?""",
                    (nome, unidade, qtd, preco, hoje, link, ingrediente_id),
                )
                if preco != anterior["preco_embalagem"]:
                    db.execute("INSERT INTO precos_historico (ingrediente_id, data, preco) VALUES (?, ?, ?)",
                               (ingrediente_id, hoje, preco))
                db.commit()
                mensagem = f"\"{nome}\" atualizado. As receitas que o usam já têm o novo custo."
                # Link novo: vai já ver o preço ao Continente.
                if link and link != anterior["link"]:
                    linha = db.execute("SELECT * FROM ingredientes WHERE id = ?", (ingrediente_id,)).fetchone()
                    mensagem += " " + precos.atualizar_ingrediente(db, linha)[1]
                flash(mensagem, "ok")
            else:
                novo_id = db.execute(
                    """INSERT INTO ingredientes (nome, unidade, qtd_embalagem, preco_embalagem, atualizado_em, link,
                                                verificado_em, ordem)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (nome, unidade, qtd, preco, hoje, link,
                     datetime.now().isoformat(timespec="seconds") if link else None,
                     ordem.proxima(db, "ingredientes")),
                ).lastrowid
                db.execute("INSERT INTO precos_historico (ingrediente_id, data, preco) VALUES (?, ?, ?)",
                           (novo_id, hoje, preco))
                db.commit()
                origem = " com os dados do Continente" if link else ""
                flash(f"\"{nome}\" adicionado{origem}: {qtd:g} {unidade} a {eur(preco)}.", "ok")
        except sqlite3.IntegrityError:
            flash(f"Já existe um ingrediente chamado \"{nome}\".", "erro")
        return redirect(url_for(".ingredientes"))

    lista_ing = db.execute(
        f"""SELECT i.*, i.preco_embalagem / i.qtd_embalagem AS preco_unit, COUNT(DISTINCT ri.receita_id) AS n_receitas,
                  (SELECT h.preco FROM precos_historico h WHERE h.ingrediente_id = i.id
                   ORDER BY h.data DESC, h.id DESC LIMIT 1 OFFSET 1) AS preco_anterior
           FROM ingredientes i LEFT JOIN receita_ingredientes ri ON ri.ingrediente_id = i.id
           GROUP BY i.id ORDER BY {ordem.ordenar('i')}"""
    ).fetchall()
    return render_template(
        "receitas/ingredientes.html",
        ingredientes=lista_ing,
        unidades=UNIDADES,
        n_com_link=sum(1 for i in lista_ing if i["link"]),
        aviso_embalagem=precos.AVISO_EMBALAGEM,
        extras=_extras(db),
    )


@bp.post("/ingredientes/<int:id>/atualizar-preco")
def atualizar_preco(id):
    db = get_db()
    ingrediente = db.execute("SELECT * FROM ingredientes WHERE id = ? AND link != ''", (id,)).fetchone()
    if ingrediente is None:
        flash("Esse ingrediente não tem link do Continente.", "erro")
    else:
        resultado, mensagem = precos.atualizar_ingrediente(db, ingrediente)
        flash(mensagem, "erro" if resultado == "aviso" else "ok")
    return redirect(url_for(".ingredientes"))


@bp.post("/ingredientes/<int:id>/usar-site")
def usar_embalagem_do_site(id):
    db = get_db()
    ingrediente = db.execute("SELECT * FROM ingredientes WHERE id = ? AND link != ''", (id,)).fetchone()
    if ingrediente is None:
        flash("Esse ingrediente não tem link do Continente.", "erro")
    else:
        try:
            flash(precos.usar_embalagem_do_site(db, ingrediente), "ok")
        except precos.ErroPreco as erro:
            flash(f"{ingrediente['nome']}: {erro}", "erro")
    return redirect(url_for(".ingredientes"))


@bp.post("/ingredientes/<int:id>/tirar-link")
def tirar_link(id):
    db = get_db()
    ingrediente = db.execute("SELECT nome FROM ingredientes WHERE id = ?", (id,)).fetchone()
    if ingrediente is not None:
        db.execute("UPDATE ingredientes SET link = '', verificado_em = NULL, aviso_preco = '' WHERE id = ?", (id,))
        db.commit()
        flash(f"Tirei o link de \"{ingrediente['nome']}\". O preço passa a ser posto à mão.", "ok")
    return redirect(url_for(".ingredientes"))


@bp.post("/ingredientes/atualizar-precos")
def atualizar_precos():
    resultados = precos.atualizar_todos(get_db(), so_desatualizados=False)
    if not resultados:
        flash("Nenhum ingrediente tem link do Continente.", "erro")
        return redirect(url_for(".ingredientes"))
    # Resumo curto: as mensagens ficam no cookie da sessão, que tem tamanho limitado.
    mudaram = [m for r, m in resultados if r == "mudou"]
    avisos = sum(1 for r, _ in resultados if r == "aviso")
    resumo = f"{len(resultados)} preço(s) verificado(s) no Continente: {len(mudaram)} mudaram"
    if mudaram:
        resumo += " (" + "; ".join(mudaram[:5]) + ("; …" if len(mudaram) > 5 else "") + ")"
    if avisos:
        resumo += f". {avisos} com aviso — vê a tabela."
    flash(resumo, "ok")
    return redirect(url_for(".ingredientes"))


@bp.post("/ingredientes/<int:id>/apagar")
def apagar_ingrediente(id):
    db = get_db()
    usado_em = [
        r[0]
        for r in db.execute(
            """SELECT DISTINCT r.nome FROM receita_ingredientes ri JOIN receitas r ON r.id = ri.receita_id
               WHERE ri.ingrediente_id = ?""",
            (id,),
        )
    ]
    if usado_em:
        flash("Não dá para apagar: é usado em " + ", ".join(usado_em) + ".", "erro")
    else:
        db.execute("DELETE FROM ingredientes WHERE id = ?", (id,))
        db.commit()
        flash("Ingrediente apagado.", "ok")
    return redirect(url_for(".ingredientes"))


# ---------- Orçamentos do DeliciArt (bolos, brigadeiros, bolachas...) ----------

# Valores do orçamento que vêm da configuração: campo do formulário -> chave na tabela config.
PREDEFINICOES_BOLO = {
    "forno_w": "bolo_forno_w",
    "preco_kwh": "preco_kwh",
    "valor_hora": "bolo_hora_trabalho",
    "margem_pct": "bolo_margem_pct",
}


def calcular_bolo(dados, custos):
    """Custos e preço de um orçamento (ou de um pack). `custos` é o custo atual de cada receita (de _custos).
    Tem de dar o mesmo que calcular() em orcamento_bolo.html.

    A parte feita por medida (receitas, extras, luz, mão de obra) leva a margem e pode ter um preço final;
    os packs juntam-se com o preço e o custo deles, sem margem."""
    r = {
        "ingredientes": sum(custos.get(l["id"], 0) * l["vezes"] for l in dados["receitas"]),
        "extras": sum(e["qtd"] * e["preco"] for e in dados["extras"]),
        "energia": dados["forno_min"] / 60 * dados["forno_w"] / 1000 * dados["preco_kwh"],
        "mao_obra": dados["horas"] * dados["valor_hora"],
    }
    r["custo_medida"] = sum(r.values())
    r["margem"] = r["custo_medida"] * dados["margem_pct"] / 100
    r["preco_medida"] = (dados["preco_final"] if dados["preco_final"] is not None
                         else r["custo_medida"] + r["margem"])
    packs = dados.get("packs", [])
    r["packs_preco"] = sum(p["qtd"] * p["preco"] for p in packs)
    r["packs_custo"] = sum(p["qtd"] * p["custo"] for p in packs)
    r["custo"] = r["custo_medida"] + r["packs_custo"]
    r["preco_sugerido"] = r["custo_medida"] + r["margem"] + r["packs_preco"]
    r["preco"] = r["preco_medida"] + r["packs_preco"]
    r["lucro"] = r["preco"] - r["custo"]
    return r


def _packs(db, custos):
    """Os packs com o custo atual (das receitas, extras, luz e mão de obra de cada um)."""
    lista = []
    for p in db.execute("SELECT * FROM packs ORDER BY nome COLLATE PT").fetchall():
        dados = _dados_completos(json.loads(p["dados"] or "{}"))
        custo = calcular_bolo(dict(dados, packs=[]), custos)["custo_medida"]
        lista.append(dict(p, custo=custo, lucro=p["preco"] - custo, dados=dados))
    return lista


def _dados_completos(dados):
    """Dados de um orçamento/pack com todas as chaves (os antigos ou vazios não têm algumas)."""
    base = {"receitas": [], "extras": [], "forno_min": 0, "horas": 0, "preco_final": None, "packs": [],
            **{campo: 0 for campo in PREDEFINICOES_BOLO}}
    return {**base, **dados}


def _ler_orcamento(db, sem_nome="Dá um nome ao orçamento (ex.: Bolo de anos da Maria ou Caixa de 24 brigadeiros)."):
    """Lê o formulário do orçamento (ou do pack). Devolve (colunas, dados) ou None se faltar o nome."""
    f = request.form
    nome = f.get("nome", "").strip()
    if not nome:
        flash(sem_nome, "erro")
        return None
    validas = {r[0]: r[1] for r in db.execute("SELECT id, nome FROM receitas")}
    receitas = []
    for receita, vezes in zip(f.getlist("receita_id"), f.getlist("vezes")):
        v = parse_num(vezes)
        if receita.isdigit() and int(receita) in validas and v > 0:
            receitas.append({"id": int(receita), "nome": validas[int(receita)], "vezes": v})
    extras = []
    for nome_extra, qtd, preco in zip(f.getlist("extra_nome"), f.getlist("extra_qtd"), f.getlist("extra_preco")):
        q, p = max(0, parse_num(qtd, 1)), max(0, parse_num(preco))
        if nome_extra.strip() and q > 0 and p > 0:
            extras.append({"nome": nome_extra.strip()[:80], "qtd": q, "preco": p})
    # Packs (preço por unidade escolhido no orçamento; o custo é o atual de cada pack)
    info = {p["id"]: p for p in _packs(db, _custos(db))}
    packs = []
    for pack, qtd, preco in zip(f.getlist("pack_id"), f.getlist("pack_qtd"), f.getlist("pack_preco")):
        q = max(0, parse_num(qtd, 1))
        if pack.isdigit() and int(pack) in info and q > 0:
            p = info[int(pack)]
            packs.append({"id": p["id"], "nome": p["nome"], "qtd": q,
                          "preco": max(0, parse_num(preco, p["preco"])), "custo": round(p["custo"], 4)})
    preco_final = parse_num(f.get("preco_final"), None)
    dados = {
        "receitas": receitas,
        "extras": extras,
        "packs": packs,
        "forno_min": max(0, parse_num(f.get("forno_min"))),
        "horas": max(0, parse_num(f.get("horas"))),
        "preco_final": preco_final if preco_final is not None and preco_final >= 0 else None,
        **{campo: max(0, parse_num(f.get(campo))) for campo in PREDEFINICOES_BOLO},
    }
    colunas = {
        "nome": nome[:120],
        "cliente": f.get("cliente", "").strip()[:120],
        "data_entrega": data_valida(f.get("data_entrega")),
        "fatias": min(max(0, f.get("fatias", type=int) or 0), 10000),
        "notas": f.get("notas", "").strip(),
        "estado": f.get("estado") if f.get("estado") in NOMES_ESTADO_BOLO else "por_confirmar",
    }
    return colunas, dados


def _extras(db):
    return db.execute(f"SELECT * FROM extras_bolo ORDER BY {ordem.ordenar()}").fetchall()


def _receitas_por_tipo(db, custos):
    """Receitas agrupadas por tipo (Base, Recheio, Cobertura, Outro), para o menu de escolha."""
    receitas = [dict(r, custo=custos.get(r["id"], 0))
                for r in db.execute("SELECT id, nome, tipo, tamanho FROM receitas ORDER BY nome COLLATE PT")]
    grupos = {t: [r for r in receitas if r["tipo"] == t] for t in TIPOS}
    return {t: rs for t, rs in grupos.items() if rs}


@bp.route("/orcamentos")
def orcamentos():
    db = get_db()
    lista_orc = db.execute(
        "SELECT * FROM orcamentos_bolo ORDER BY COALESCE(data_entrega, criado_em) DESC, id DESC"
    ).fetchall()
    # Cada bolo conta no mês da entrega (ou no mês em que foi feito o orçamento, se não tiver data);
    # os orçamentos ainda por confirmar não contam.
    por_mes = db.execute(
        f"""SELECT substr(COALESCE(data_entrega, criado_em), 1, 7) AS mes, COUNT(*) AS n,
                   SUM(preco) AS faturado, SUM(custo) AS despesas, SUM(preco - custo) AS lucro
            FROM orcamentos_bolo WHERE {CONTA} GROUP BY 1 ORDER BY 1 DESC"""
    ).fetchall()
    return render_template("receitas/orcamentos.html", orcamentos=lista_orc, entregas=proximas_entregas(db),
                           por_mes=[m for m in por_mes if mes_valido(m["mes"])])


@bp.post("/orcamentos/<int:id>/estado")
def estado_orcamento(id):
    """Passa o orçamento para outro estado (ex.: botão "Marcar feito" nas próximas entregas)."""
    estado = request.form.get("estado")
    if estado not in NOMES_ESTADO_BOLO:
        abort(400)
    db = get_db()
    orc = db.execute("SELECT nome FROM orcamentos_bolo WHERE id = ?", (id,)).fetchone()
    if orc is None:
        abort(404)
    db.execute("UPDATE orcamentos_bolo SET estado = ? WHERE id = ?", (estado, id))
    _acompanhar_pedido(db, id, estado)
    db.commit()
    flash(f"{orc['nome']}: {NOMES_ESTADO_BOLO[estado].lower()}.", "ok")
    return redirect(url_for(".orcamentos", _anchor="entregas"))


def _acompanhar_pedido(db, orcamento_id, estado):
    """O pedido de onde saiu o orçamento fica "aceite" quando o orçamento é confirmado (ou volta a
    "orçamentado" se o orçamento voltar a "por confirmar"). Um pedido recusado não muda."""
    db.execute(
        """UPDATE pedidos SET estado = ? WHERE orcamento_id = ? AND estado != 'recusado'""",
        ("orcamentado" if estado == "por_confirmar" else "aceite", orcamento_id),
    )


@bp.route("/orcamentos/novo", methods=["GET", "POST"])
@bp.route("/orcamentos/<int:id>", methods=["GET", "POST"])
def orcamento(id=None):
    db = get_db()
    atual = None
    if id is not None:
        atual = db.execute("SELECT * FROM orcamentos_bolo WHERE id = ?", (id,)).fetchone()
        if atual is None:
            abort(404)
    custos = _custos(db)

    if request.method == "POST":
        lido = _ler_orcamento(db)
        if lido:
            colunas, dados = lido
            if request.form.get("predefinicoes"):
                db.executemany("UPDATE config SET valor = ? WHERE chave = ?",
                               [(dados[campo], chave) for campo, chave in PREDEFINICOES_BOLO.items()])
            r = calcular_bolo(dados, custos)
            colunas.update(dados=json.dumps(dados, ensure_ascii=False), custo=round(r["custo"], 2),
                           preco=round(r["preco"], 2))
            if atual is None:
                id = db.execute(
                    """INSERT INTO orcamentos_bolo (nome, cliente, data_entrega, fatias, notas, dados, custo, preco, estado,
                                                   criado_em)
                       VALUES (:nome, :cliente, :data_entrega, :fatias, :notas, :dados, :custo, :preco, :estado,
                               :criado_em)""",
                    # A data de hoje em Portugal (a do SQLite é em UTC e, de madrugada, ainda pode ser ontem).
                    dict(colunas, criado_em=date.today().isoformat()),
                ).lastrowid
                # Orçamento feito a partir de um pedido: ficam ligados
                ligar_pedido(db, request.form.get("pedido_id", type=int), "orcamentado", orcamento_id=id)
            else:
                db.execute(
                    """UPDATE orcamentos_bolo SET nome = :nome, cliente = :cliente, data_entrega = :data_entrega,
                       fatias = :fatias, notas = :notas, dados = :dados, custo = :custo, preco = :preco,
                       estado = :estado
                       WHERE id = :id""",
                    dict(colunas, id=id),
                )
            _acompanhar_pedido(db, id, colunas["estado"])
            db.commit()
            flash(f"Orçamento \"{colunas['nome']}\" guardado: {eur(r['preco'])}.", "ok")
            return redirect(url_for(".orcamento", id=id))

    if atual is not None:
        dados = json.loads(atual["dados"])
        # (custos só tem as receitas com ingredientes, por isso confirma-se na tabela das receitas.)
        existentes = {r[0] for r in db.execute("SELECT id FROM receitas")}
        apagadas = [l["nome"] for l in dados["receitas"] if l["id"] not in existentes]
        if apagadas:
            flash("Já não existe(m): " + ", ".join(apagadas) + ". Escolhe outra receita e guarda.", "erro")
        dados["receitas"] = [l for l in dados["receitas"] if l["id"] in existentes]
        dados = _dados_completos(dados)
        packs_existentes = {r[0] for r in db.execute("SELECT id FROM packs")}
        sem_pack = [p["nome"] for p in dados["packs"] if p["id"] not in packs_existentes]
        if sem_pack:
            flash("Pack(s) apagado(s): " + ", ".join(sem_pack) + ". Ao guardar, saem do orçamento.", "erro")
    else:
        # Orçamento novo: valores por defeito e os mesmos extras do último orçamento (caixa, velas...),
        # com o preço atual da lista de extras. No primeiro orçamento, os extras da lista que têm preço.
        cfg = {r["chave"]: r["valor"] for r in db.execute("SELECT chave, valor FROM config")}
        precos_extras = {e["nome"].casefold(): e["preco"] for e in _extras(db) if e["preco"] > 0}
        ultimo = db.execute("SELECT dados FROM orcamentos_bolo ORDER BY id DESC LIMIT 1").fetchone()
        if ultimo:
            extras = [dict(e, preco=precos_extras.get(e["nome"].casefold(), e["preco"]))
                      for e in json.loads(ultimo["dados"])["extras"]]
        else:
            extras = [{"nome": e["nome"], "qtd": 1, "preco": e["preco"]} for e in _extras(db) if e["preco"] > 0]
        dados = {
            "receitas": [],
            "extras": extras or [{"nome": "", "qtd": 1, "preco": ""}],
            "forno_min": "",
            "horas": "",
            "preco_final": None,
            "packs": [],
            **{campo: cfg.get(chave, 0) for campo, chave in PREDEFINICOES_BOLO.items()},
        }
    # Orçamento novo a partir de um pedido: já vem com o cliente, a data e o que foi pedido
    pedido = obter_pedido(db, request.args.get("pedido", type=int)) if atual is None else None
    pre = None
    if pedido:
        primeira = pedido["descricao"].strip().splitlines()[0] if pedido["descricao"].strip() else ""
        pre = {"nome": primeira[:120], "cliente": pedido["cliente"], "data_entrega": pedido["data_pretendida"] or "",
               "notas": "\n".join(t for t in (pedido["descricao"], pedido["notas"]) if t)}
    return _formulario(db, custos, orc=atual, dados=dados, pedido=pedido, pre=pre)


def _formulario(db, custos, orc=None, dados=None, pack=None, pedido=None, pre=None):
    """O formulário de um orçamento (orc) ou de um pack (pack): os dois usam orcamento_bolo.html.
    `pedido` e `pre`: orçamento novo feito a partir de um pedido (e os valores que vêm dele)."""
    return render_template(
        "receitas/orcamento_bolo.html", orc=orc, pack=pack, modo_pack=pack is not None, pedido=pedido, pre=pre or {},
        dados=dados, grupos=_receitas_por_tipo(db, custos), estados=ESTADOS_BOLO,
        custos=custos, extras=_extras(db), packs=_packs(db, custos),
        precos_extras={e["nome"].casefold(): e["preco"] for e in _extras(db) if e["preco"] > 0},
    )


# ---------- Packs (produtos com preço fixo) ----------

@bp.route("/packs")
def packs():
    db = get_db()
    return render_template("receitas/packs.html", packs=_packs(db, _custos(db)))


@bp.route("/packs/novo", methods=["GET", "POST"])
@bp.route("/packs/<int:id>", methods=["GET", "POST"])
def pack(id=None):
    db = get_db()
    atual = None
    if id is not None:
        atual = db.execute("SELECT * FROM packs WHERE id = ?", (id,)).fetchone()
        if atual is None:
            abort(404)
    custos = _custos(db)
    if request.method == "POST":
        lido = _ler_orcamento(db, "Dá um nome ao pack (ex.: Pack 12 brigadeiros).")
        if lido:
            colunas, dados = lido
            dados["packs"] = []  # um pack não leva outros packs
            r = calcular_bolo(dados, custos)
            valores = {"nome": colunas["nome"], "notas": colunas["notas"], "preco": round(r["preco"], 2),
                       "dados": json.dumps(dados, ensure_ascii=False)}
            try:
                if atual is None:
                    id = db.execute("INSERT INTO packs (nome, preco, dados, notas) VALUES (:nome, :preco, :dados, :notas)",
                                    valores).lastrowid
                else:
                    db.execute("UPDATE packs SET nome = :nome, preco = :preco, dados = :dados, notas = :notas WHERE id = :id",
                               dict(valores, id=id))
                db.commit()
            except sqlite3.IntegrityError:
                flash(f"Já existe um pack chamado \"{colunas['nome']}\".", "erro")
                return redirect(url_for(".pack", id=id) if id else url_for(".pack"))
            flash(f"Pack \"{colunas['nome']}\" guardado: {eur(r['preco'])} (custo {eur(r['custo'])}).", "ok")
            return redirect(url_for(".packs"))
    if atual is not None:
        dados = _dados_completos(json.loads(atual["dados"] or "{}"))
        dados["preco_final"] = atual["preco"]
    else:
        cfg = {r["chave"]: r["valor"] for r in db.execute("SELECT chave, valor FROM config")}
        dados = _dados_completos({"forno_min": "", "horas": "", "extras": [{"nome": "", "qtd": 1, "preco": ""}],
                                  **{campo: cfg.get(chave, 0) for campo, chave in PREDEFINICOES_BOLO.items()}})
    return _formulario(db, custos, dados=dados, pack=atual or {})


@bp.post("/packs/<int:id>/apagar")
def apagar_pack(id):
    db = get_db()
    db.execute("DELETE FROM packs WHERE id = ?", (id,))
    db.commit()
    flash("Pack apagado. As encomendas já feitas mantêm-se.", "ok")
    return redirect(url_for(".packs"))


@bp.post("/orcamentos/<int:id>/duplicar")
def duplicar_orcamento(id):
    db = get_db()
    if db.execute("SELECT 1 FROM orcamentos_bolo WHERE id = ?", (id,)).fetchone() is None:
        abort(404)
    novo = db.execute(
        """INSERT INTO orcamentos_bolo (nome, cliente, data_entrega, fatias, notas, dados, custo, preco, estado, criado_em)
           SELECT nome || ' (cópia)', '', NULL, fatias, notas, dados, custo, preco, 'por_confirmar', ?
           FROM orcamentos_bolo WHERE id = ?""",
        (date.today().isoformat(), id),
    ).lastrowid
    db.commit()
    flash("Orçamento duplicado. Muda o cliente e o que for diferente.", "ok")
    return redirect(url_for(".orcamento", id=novo))


@bp.post("/orcamentos/<int:id>/apagar")
def apagar_orcamento(id):
    db = get_db()
    desligar_pedido(db, orcamento_id=id)
    db.execute("DELETE FROM orcamentos_bolo WHERE id = ?", (id,))
    db.commit()
    flash("Orçamento apagado.", "ok")
    return redirect(url_for(".orcamentos"))


@bp.post("/extras")
def guardar_extra():
    """Extras dos bolos com preço (caixa, velas...): geridos na página dos ingredientes e preços."""
    db = get_db()
    nome = request.form.get("nome", "").strip()[:80]
    preco = parse_num(request.form.get("preco"), None)
    extra_id = request.form.get("id", type=int)
    if not nome or preco is None or preco < 0:
        flash("Indica o nome do extra e o preço.", "erro")
        return redirect(url_for(".ingredientes", _anchor="extras"))
    try:
        if extra_id:
            alterados = db.execute("UPDATE extras_bolo SET nome = ?, preco = ? WHERE id = ?",
                                   (nome, preco, extra_id)).rowcount
            if alterados:
                flash(f"\"{nome}\" atualizado: {eur(preco)}. Os próximos orçamentos usam este preço.", "ok")
            else:
                flash("Esse extra já não existe (foi apagado entretanto).", "erro")
        else:
            db.execute("INSERT INTO extras_bolo (nome, preco, ordem) VALUES (?, ?, ?)",
                       (nome, preco, ordem.proxima(db, "extras_bolo")))
            flash(f"\"{nome}\" adicionado aos extras: {eur(preco)}.", "ok")
        db.commit()
    except sqlite3.IntegrityError:
        flash(f"Já existe um extra chamado \"{nome}\".", "erro")
    return redirect(url_for(".ingredientes", _anchor="extras"))


@bp.post("/extras/<int:id>/apagar")
def apagar_extra(id):
    db = get_db()
    db.execute("DELETE FROM extras_bolo WHERE id = ?", (id,))
    db.commit()
    flash("Extra apagado. Os orçamentos já feitos mantêm-se.", "ok")
    return redirect(url_for(".ingredientes", _anchor="extras"))
