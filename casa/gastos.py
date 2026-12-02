import calendar
import math
import sqlite3
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import ordem
from .db import get_db
from .util import MESES_CURTOS, data_valida, deslocar_mes, existe, hoje_mes, mes_valido, nome_mes, num, parse_num

bp = Blueprint("gastos", __name__, url_prefix="/gastos")


TIPOS_RENDIMENTO = ["Salário", "Cartão refeição", "Extra"]  # ordem no resumo do mês
PESSOAS = ["Rodrigo", "Carina"]  # por esta ordem na janela
PRIMEIRO_MES = "2026-11"  # os gastos começam a ser registados neste mês


def mes_atual():
    """Mês a mostrar por defeito: o de hoje, mas nunca antes do primeiro mês."""
    return max(hoje_mes(), PRIMEIRO_MES)


def _mes_pedido(mes):
    return mes if mes_valido(mes) and mes >= PRIMEIRO_MES else mes_atual()


def total_mes(db, mes, tabela="gastos"):
    return db.execute(
        f"SELECT COALESCE(SUM(valor), 0) FROM {tabela} WHERE substr(data, 1, 7) = ?", (mes,)
    ).fetchone()[0]


# Valores pedidos por pessoa na janela "Rendimentos do mês": (campo do formulário, tipo, repete-se todos os meses).
CAMPOS_JANELA = [("salario", "Salário", True), ("cartao", "Cartão refeição", True), ("extra", "Extra", False)]


def _janela_rendimentos(db, mes):
    """Valores para preencher a janela: os deste mês ou, se ainda não houver, os mais recentes.

    O extra não se repete, por isso só aparece se já tiver sido posto neste mês.
    """
    blocos, do_mes_anterior = [], False
    for pessoa in PESSOAS:
        valores = {}
        for campo, tipo, mensal in CAMPOS_JANELA:
            linha = db.execute(
                f"""SELECT valor, substr(data, 1, 7) = ? AS deste_mes FROM rendimentos
                    WHERE pessoa = ? AND tipo = ? AND substr(data, 1, 7) {'<=' if mensal else '='} ?
                    ORDER BY data DESC, id DESC LIMIT 1""",
                (mes, pessoa, tipo, mes),
            ).fetchone()
            valores[campo] = linha["valor"] if linha else None
            do_mes_anterior |= bool(linha and not linha["deste_mes"])
        blocos.append({"pessoa": pessoa, **valores})
    return {"blocos": blocos, "do_mes_anterior": do_mes_anterior}


def _fixas_por_lancar(db, mes):
    """Despesas fixas ativas que ainda não têm gasto lançado neste mês."""
    return db.execute(
        """SELECT * FROM despesas_fixas f
           WHERE f.ativa = 1 AND NOT EXISTS (
               SELECT 1 FROM gastos g WHERE g.fixa_id = f.id AND substr(g.data, 1, 7) = ?
           ) ORDER BY f.dia, f.descricao COLLATE PT""",
        (mes,),
    ).fetchall()


def quem_padrao(db):
    """Quem pagou, já escrito no formulário de um gasto novo (definido nas Configurações; pode-se mudar)."""
    linha = db.execute("SELECT valor FROM definicoes WHERE chave = 'quem_padrao'").fetchone()
    return linha[0] if linha else ""


def guardar_quem_padrao(db, nome):
    nome = " ".join((nome or "").split())[:60]
    if nome:
        db.execute("INSERT OR REPLACE INTO definicoes (chave, valor) VALUES ('quem_padrao', ?)", (nome,))
    else:
        db.execute("DELETE FROM definicoes WHERE chave = 'quem_padrao'")
    db.commit()
    return nome


def pessoas_sugeridas(db):
    """Sugestões para o campo "Quem pagou": as pessoas da casa e os nomes já usados noutros gastos."""
    usados = [r[0] for r in db.execute(
        "SELECT quem FROM gastos WHERE quem != '' GROUP BY quem ORDER BY MAX(data) DESC LIMIT 20")]
    return PESSOAS + [n for n in usados if n.casefold() not in {p.casefold() for p in PESSOAS}]


def _categorias(db):
    return db.execute(f"SELECT * FROM categorias ORDER BY {ordem.ordenar()}").fetchall()


def _ler_form():
    f = request.form
    dados = {
        "data": data_valida(f.get("data")),
        "descricao": f.get("descricao", "").strip(),
        "categoria_id": existe(get_db(), "categorias", f.get("categoria_id", type=int)),
        "valor": parse_num(f.get("valor"), None),
        "notas": f.get("notas", "").strip(),
        "quem": " ".join(f.get("quem", "").split())[:60],
    }
    erros = []
    if not dados["data"]:
        erros.append("Data inválida.")
    elif dados["data"][:7] < PRIMEIRO_MES:
        erros.append("Os gastos começam em Novembro de 2026.")
    if not dados["descricao"]:
        erros.append("Falta a descrição.")
    if dados["valor"] is None or dados["valor"] <= 0:
        erros.append("O valor tem de ser maior que zero.")
    return dados, erros


CORES = 13  # cores distintas no gráfico; ver .serie-N em style.css
RAIO = 70
PERIMETRO = 2 * math.pi * RAIO
ESPACO = 2  # separação entre fatias


def _fatias(db, por_categoria, total):
    """Fatias do gráfico circular, da maior para a menor.

    Cada categoria tem sempre a mesma cor (pela ordem em que foi criada), para não mudar de cor de mês
    para mês. "Sem categoria" fica a cinzento; a partir da 14.ª categoria as cores repetem-se.
    """
    ordem = {r[0]: i for i, r in enumerate(db.execute("SELECT id FROM categorias ORDER BY id"))}
    fatias, inicio = [], 0.0
    for c in por_categoria:
        posicao = ordem.get(c["id"])
        comprimento = c["total"] / total * PERIMETRO if total else 0
        visivel = comprimento if len(por_categoria) == 1 else max(comprimento - ESPACO, 0.5)
        fatias.append({
            "nome": c["nome"],
            "total": c["total"],
            "pct": c["total"] / total * 100 if total else 0,
            "serie": posicao % CORES + 1 if posicao is not None else 0,
            "traco": f"{visivel:.2f} {PERIMETRO:.2f}",
            "desvio": f"{-inicio:.2f}",
        })
        inicio += comprimento
    return fatias


@bp.route("/")
def lista():
    mes = _mes_pedido(request.args.get("mes", ""))
    db = get_db()

    gastos = db.execute(
        """SELECT g.*, c.nome AS categoria FROM gastos g
           LEFT JOIN categorias c ON c.id = g.categoria_id
           WHERE substr(g.data, 1, 7) = ? ORDER BY g.data DESC, g.id DESC""",
        (mes,),
    ).fetchall()
    por_categoria = db.execute(
        """SELECT c.id, COALESCE(c.nome, 'Sem categoria') AS nome, SUM(g.valor) AS total FROM gastos g
           LEFT JOIN categorias c ON c.id = g.categoria_id
           WHERE substr(g.data, 1, 7) = ? GROUP BY c.id ORDER BY total DESC""",
        (mes,),
    ).fetchall()
    total = total_mes(db, mes)
    # Quanto pagou cada pessoa neste mês (só os gastos em que se indicou quem pagou).
    por_quem = db.execute(
        """SELECT quem, SUM(valor) AS total FROM gastos
           WHERE substr(data, 1, 7) = ? AND quem != '' GROUP BY lower(quem) ORDER BY total DESC""",
        (mes,),
    ).fetchall()
    por_tipo = dict(db.execute(
        "SELECT tipo, SUM(valor) FROM rendimentos WHERE substr(data, 1, 7) = ? GROUP BY tipo", (mes,)
    ).fetchall())
    total_rendimentos = sum(por_tipo.values())

    anterior = deslocar_mes(mes, -1)
    if anterior < PRIMEIRO_MES:
        anterior = None
    historico = [
        (m, total_mes(db, m)) for m in (deslocar_mes(mes, -i) for i in range(5, -1, -1)) if m >= PRIMEIRO_MES
    ]
    por_lancar = _fixas_por_lancar(db, mes)

    return render_template(
        "gastos/lista.html",
        mes=mes,
        anterior=anterior,
        seguinte=deslocar_mes(mes, 1),
        gastos=gastos,
        fatias=_fatias(db, por_categoria, total),
        total=total,
        por_tipo=sorted(por_tipo.items(), key=lambda par: TIPOS_RENDIMENTO.index(par[0]) if par[0] in TIPOS_RENDIMENTO else 99),
        total_rendimentos=total_rendimentos,
        janela=_janela_rendimentos(db, mes),
        total_anterior=total_mes(db, anterior) if anterior else 0,
        primeiro_mes=PRIMEIRO_MES,
        historico=historico,
        max_hist=max(t for _, t in historico),
        por_lancar=por_lancar,
        total_por_lancar=sum(f["valor"] for f in por_lancar),
        categorias=_categorias(db),
        pessoas=pessoas_sugeridas(db),
        quem_padrao=quem_padrao(db),
        por_quem=por_quem,
        data_padrao=date.today().isoformat() if mes == hoje_mes() else f"{mes}-01",
    )


# Gráfico do ano (coordenadas do SVG em ano.html)
GRAF_LARGURA, GRAF_ALTURA = 720, 250
GRAF_ESQ, GRAF_DIR, GRAF_TOPO, GRAF_BASE = 58, 712, 14, 218
BARRA, ESPACO_BARRAS, RAIO_BARRA = 15, 2, 4


def _escala(maximo):
    """Topo "redondo" do eixo (1, 2, 2,5 ou 5 × 10^n) acima do valor máximo."""
    if maximo <= 0:
        return 100
    base = 10 ** math.floor(math.log10(maximo))
    for f in (1, 2, 2.5, 5, 10):
        if maximo <= f * base:
            return f * base
    return 10 * base


def _barra(x, valor, escala):
    """Caminho SVG de uma barra presa à base, com os cantos de cima arredondados (4 px)."""
    altura = valor / escala * (GRAF_BASE - GRAF_TOPO)
    if altura <= 0:
        return None
    topo = GRAF_BASE - altura
    r = min(RAIO_BARRA, altura, BARRA / 2)
    return (f"M{x:.1f},{GRAF_BASE} V{topo + r:.1f} Q{x:.1f},{topo:.1f} {x + r:.1f},{topo:.1f} "
            f"H{x + BARRA - r:.1f} Q{x + BARRA:.1f},{topo:.1f} {x + BARRA:.1f},{topo + r:.1f} V{GRAF_BASE} Z")


@bp.route("/ano")
def ano():
    """Evolução do ano: rendimentos, gastos e poupança de cada mês, e os totais."""
    db = get_db()
    primeiro = int(PRIMEIRO_MES[:4])
    atual = int(mes_atual()[:4])
    ano = min(max(request.args.get("ano", type=int) or atual, primeiro), atual + 1)
    somas = lambda tabela: dict(db.execute(
        f"SELECT substr(data, 6, 2), SUM(valor) FROM {tabela} WHERE substr(data, 1, 4) = ? GROUP BY 1", (str(ano),)
    ).fetchall())
    gastos_mes, rendimentos_mes = somas("gastos"), somas("rendimentos")

    meses = []
    for m in range(1, 13):
        chave = f"{ano}-{m:02d}"
        r, g = rendimentos_mes.get(f"{m:02d}", 0), gastos_mes.get(f"{m:02d}", 0)
        meses.append({
            "mes": chave, "curto": MESES_CURTOS[m - 1], "rendimentos": r, "gastos": g, "saldo": r - g,
            "pct": (r - g) / r * 100 if r else None, "com_dados": bool(r or g),
            "pode_abrir": PRIMEIRO_MES <= chave,
        })
    com_dados = [m for m in meses if m["com_dados"]]
    total_r = sum(m["rendimentos"] for m in meses)
    total_g = sum(m["gastos"] for m in meses)

    # Geometria do gráfico de barras: rendimentos e gastos lado a lado em cada mês
    escala = _escala(max([m["rendimentos"] for m in meses] + [m["gastos"] for m in meses]))
    faixa = (GRAF_DIR - GRAF_ESQ) / 12
    for i, m in enumerate(meses):
        inicio = GRAF_ESQ + i * faixa
        x = inicio + (faixa - 2 * BARRA - ESPACO_BARRAS) / 2
        m.update(faixa_x=round(inicio, 1), centro=round(inicio + faixa / 2, 1),
                 barra_r=_barra(x, m["rendimentos"], escala),
                 barra_g=_barra(x + BARRA + ESPACO_BARRAS, m["gastos"], escala))
    linhas = [{"y": round(GRAF_BASE - f * (GRAF_BASE - GRAF_TOPO), 1), "rotulo": num(escala * f, 0) + " €"}
              for f in (0, .25, .5, .75, 1)]

    return render_template(
        "gastos/ano.html", ano=ano, anterior=ano - 1 if ano > primeiro else None,
        seguinte=ano + 1 if ano <= atual else None, meses=meses, com_dados=com_dados,
        total_r=total_r, total_g=total_g, saldo=total_r - total_g,
        media_g=total_g / len(com_dados) if com_dados else 0,
        linhas=linhas, faixa=round(faixa, 1), primeiro_mes=PRIMEIRO_MES,
        graf={"largura": GRAF_LARGURA, "altura": GRAF_ALTURA, "esq": GRAF_ESQ, "dir": GRAF_DIR,
              "topo": GRAF_TOPO, "base": GRAF_BASE},
    )


@bp.post("/novo")
def novo():
    dados, erros = _ler_form()
    if erros:
        for erro in erros:
            flash(erro, "erro")
        return redirect(url_for(".lista", mes=request.form.get("mes")))
    db = get_db()
    db.execute(
        """INSERT INTO gastos (data, descricao, categoria_id, valor, notas, quem)
           VALUES (:data, :descricao, :categoria_id, :valor, :notas, :quem)""",
        dados,
    )
    db.commit()
    flash("Gasto registado.", "ok")
    return redirect(url_for(".lista", mes=dados["data"][:7]))


@bp.route("/<int:id>/editar", methods=["GET", "POST"])
def editar(id):
    db = get_db()
    gasto = db.execute("SELECT * FROM gastos WHERE id = ?", (id,)).fetchone()
    if gasto is None:
        abort(404)
    if request.method == "POST":
        dados, erros = _ler_form()
        if not erros:
            dados["id"] = id
            db.execute(
                """UPDATE gastos SET data = :data, descricao = :descricao, categoria_id = :categoria_id,
                   valor = :valor, notas = :notas, quem = :quem WHERE id = :id""",
                dados,
            )
            db.commit()
            flash("Gasto atualizado.", "ok")
            return redirect(url_for(".lista", mes=dados["data"][:7]))
        for erro in erros:
            flash(erro, "erro")
        # Mantém o que foi escrito nos campos válidos para não se perder.
        gasto = {**dict(gasto), **{k: v for k, v in dados.items() if v not in (None, "")}}
    return render_template("gastos/editar.html", gasto=gasto, categorias=_categorias(db), pessoas=pessoas_sugeridas(db),
                           primeiro_mes=PRIMEIRO_MES)


@bp.post("/<int:id>/apagar")
def apagar(id):
    db = get_db()
    gasto = db.execute("SELECT data FROM gastos WHERE id = ?", (id,)).fetchone()
    db.execute("DELETE FROM gastos WHERE id = ?", (id,))
    db.commit()
    flash("Gasto apagado.", "ok")
    return redirect(url_for(".lista", mes=gasto["data"][:7] if gasto else None))


@bp.post("/fixas/lancar")
def lancar_fixas():
    """Lança no mês as despesas fixas ativas que ainda lá não estão."""
    mes = request.form.get("mes", "")
    if not mes_valido(mes) or mes < PRIMEIRO_MES:
        abort(400)
    db = get_db()
    ano, m = map(int, mes.split("-"))
    ultimo_dia = calendar.monthrange(ano, m)[1]
    por_lancar = _fixas_por_lancar(db, mes)
    quem = quem_padrao(db)
    for fixa in por_lancar:
        dia = min(max(fixa["dia"], 1), ultimo_dia)  # dia 31 em Fevereiro fica no último dia
        db.execute(
            """INSERT INTO gastos (data, descricao, categoria_id, valor, fixo, fixa_id, notas, quem)
               VALUES (?, ?, ?, ?, 1, ?, ?, ?)""",
            (f"{mes}-{dia:02d}", fixa["descricao"], fixa["categoria_id"], fixa["valor"], fixa["id"], fixa["notas"], quem),
        )
    db.commit()
    if por_lancar:
        flash(f"Lançadas {len(por_lancar)} despesa(s) fixa(s) em {nome_mes(mes)}.", "ok")
    else:
        flash("As despesas fixas já estavam todas lançadas neste mês.", "ok")
    return redirect(url_for(".lista", mes=mes))


@bp.route("/fixas", methods=["GET", "POST"])
def fixas():
    db = get_db()
    if request.method == "POST":
        f = request.form
        dados = {
            "descricao": f.get("descricao", "").strip(),
            "categoria_id": existe(db, "categorias", f.get("categoria_id", type=int)),
            "valor": parse_num(f.get("valor"), None),
            "dia": min(max(f.get("dia", type=int) or 1, 1), 31),
            "ativa": 1 if f.get("ativa") else 0,
            "id": f.get("id", type=int),
        }
        if not dados["descricao"] or dados["valor"] is None or dados["valor"] <= 0:
            flash("Indica o nome e um valor maior que zero.", "erro")
        elif dados["id"]:
            alterados = db.execute(
                """UPDATE despesas_fixas SET descricao = :descricao, categoria_id = :categoria_id, valor = :valor,
                   dia = :dia, ativa = :ativa WHERE id = :id""",
                dados,
            ).rowcount
            db.commit()
            if alterados:
                flash(f"\"{dados['descricao']}\" atualizada. Vale para os meses que ainda não foram lançados.", "ok")
            else:
                flash("Essa despesa fixa já não existe (foi apagada entretanto).", "erro")
        else:
            db.execute(
                """INSERT INTO despesas_fixas (descricao, categoria_id, valor, dia, ativa)
                   VALUES (:descricao, :categoria_id, :valor, :dia, 1)""",
                dados,
            )
            db.commit()
            flash(f"\"{dados['descricao']}\" adicionada às despesas fixas.", "ok")
        return redirect(url_for(".fixas"))

    lista_fixas = db.execute(
        """SELECT f.*, c.nome AS categoria FROM despesas_fixas f
           LEFT JOIN categorias c ON c.id = f.categoria_id
           ORDER BY f.ativa DESC, f.dia, f.descricao COLLATE PT"""
    ).fetchall()
    return render_template(
        "gastos/fixas.html",
        fixas=lista_fixas,
        total=sum(f["valor"] for f in lista_fixas if f["ativa"]),
        categorias=_categorias(db),
    )


@bp.post("/fixas/<int:id>/apagar")
def apagar_fixa(id):
    db = get_db()
    db.execute("DELETE FROM despesas_fixas WHERE id = ?", (id,))
    db.commit()
    flash("Despesa fixa apagada. Os gastos já lançados nos meses anteriores mantêm-se.", "ok")
    return redirect(url_for(".fixas"))


@bp.post("/rendimentos/mes")
def rendimentos_mes():
    """Grava de uma vez o salário e o cartão refeição de cada pessoa (janela "Rendimentos do mês").

    Atualiza o valor se já existir neste mês, cria-o se não existir e apaga-o se o campo ficar vazio.
    """
    f = request.form
    mes = f.get("mes", "")
    if not mes_valido(mes) or mes < PRIMEIRO_MES:
        abort(400)
    db = get_db()
    data_nova = date.today().isoformat() if mes == hoje_mes() else f"{mes}-01"
    alterados = 0
    for i, pessoa in enumerate(PESSOAS, start=1):
        for campo, tipo, mensal in CAMPOS_JANELA:
            valor = parse_num(f.get(f"{campo}_{i}"), None)
            existente = db.execute(
                "SELECT id FROM rendimentos WHERE substr(data, 1, 7) = ? AND pessoa = ? AND tipo = ? ORDER BY id",
                (mes, pessoa, tipo),
            ).fetchone()
            if valor is None or valor <= 0:
                if existente:
                    db.execute("DELETE FROM rendimentos WHERE id = ?", (existente["id"],))
                    alterados += 1
            elif existente:
                db.execute("UPDATE rendimentos SET valor = ? WHERE id = ?", (valor, existente["id"]))
                alterados += 1
            else:
                db.execute(
                    "INSERT INTO rendimentos (data, pessoa, tipo, valor, fixo) VALUES (?, ?, ?, ?, ?)",
                    (data_nova, pessoa, tipo, valor, int(mensal)),
                )
                alterados += 1
    db.commit()
    flash("Rendimentos do mês guardados." if alterados else "Não havia valores para guardar.", "ok")
    return redirect(url_for(".lista", mes=mes))


@bp.route("/categorias", methods=["GET", "POST"])
def categorias():
    db = get_db()
    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        categoria_id = request.form.get("id", type=int)
        if not nome:
            flash("A categoria precisa de um nome.", "erro")
            return redirect(url_for(".categorias"))
        try:
            if categoria_id:
                # Os gastos guardam o id da categoria, por isso o nome novo aparece logo em todos os meses.
                alterados = db.execute("UPDATE categorias SET nome = ? WHERE id = ?", (nome, categoria_id)).rowcount
                if alterados:
                    flash(f"Categoria renomeada para \"{nome}\".", "ok")
                else:
                    flash("Essa categoria já não existe (foi apagada entretanto).", "erro")
            else:
                db.execute("INSERT INTO categorias (nome, ordem) VALUES (?, ?)", (nome, ordem.proxima(db, "categorias")))
                flash(f"Categoria \"{nome}\" criada.", "ok")
            db.commit()
        except sqlite3.IntegrityError:
            flash(f"Já existe uma categoria chamada \"{nome}\".", "erro")
        return redirect(url_for(".categorias"))
    lista_categorias = db.execute(
        f"""SELECT c.*, COUNT(g.id) AS n, COALESCE(SUM(g.valor), 0) AS total FROM categorias c
            LEFT JOIN gastos g ON g.categoria_id = c.id GROUP BY c.id ORDER BY {ordem.ordenar('c')}"""
    ).fetchall()
    return render_template("gastos/categorias.html", categorias=lista_categorias)


@bp.post("/categorias/<int:id>/apagar")
def apagar_categoria(id):
    db = get_db()
    db.execute("DELETE FROM categorias WHERE id = ?", (id,))
    db.commit()
    flash("Categoria apagada. Os gastos dessa categoria ficaram sem categoria.", "ok")
    return redirect(url_for(".categorias"))
