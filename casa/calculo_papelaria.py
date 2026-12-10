"""Contas da papelaria personalizada (Epson ET-2850 + Cricut), sem nada da interface.

Usa Decimal em todas as contas e só arredonda no fim, ao cêntimo. O JavaScript do formulário dos produtos
(templates/papelaria/_calculo.html) faz as mesmas contas para o detalhe em tempo real.

Custo por peça = materiais + tinta + desgaste da Cricut + mão de obra + custos fixos por peça
Preço sem IVA  = custo × (1 + margem), subido para compensar a taxa da plataforma
Preço final    = preço sem IVA + IVA (0 se isento pelo art. 53.º do CIVA)
"""
from decimal import ROUND_HALF_UP, Decimal

CENTIMO = Decimal("0.01")
ZERO = Decimal(0)

CATEGORIAS = ["papel", "cartolina", "vinil", "tinta", "embalagem", "acessório", "desgaste"]
# A tinta é usada pelas páginas impressas e o desgaste pelos cortes, não como material do produto.
CATEGORIAS_POR_PECA = ("tinta", "desgaste")
# O rendimento anunciado da tinta assume cerca de 5% de cobertura: cobertura média gasta o dobro, alta o quádruplo.
COBERTURAS = {1: "Baixa (×1)", 2: "Média (×2)", 4: "Alta (×4)"}
# Diferença para o preço de referência no mercado a partir da qual aparece um aviso.
AVISO_REFERENCIA_PCT = Decimal(30)


def dec(valor):
    """Número para as contas (os valores vêm da base de dados como float ou vazios)."""
    if valor is None or valor == "":
        return ZERO
    return Decimal(str(valor))


def euros(valor):
    """Arredonda ao cêntimo (meio cêntimo arredonda para cima)."""
    return dec(valor).quantize(CENTIMO, rounding=ROUND_HALF_UP)


def custo_unitario(preco, quantidade):
    """Custo de uma unidade (folha, página, corte...) a partir do preço e da quantidade comprada."""
    quantidade = dec(quantidade)
    return dec(preco) / quantidade if quantidade > 0 else ZERO


def custo_da_categoria(materiais, categoria):
    """Soma do custo unitário dos materiais de uma categoria. Ex.: as 4 garrafas de tinta dão o custo de
    uma página a cores; o tapete e a lâmina dão o custo de um corte."""
    return sum((custo_unitario(m["preco"], m["quantidade"]) for m in materiais if m["categoria"] == categoria), ZERO)


def custo_fixo_mensal(custos):
    """Custos mensais mais a amortização dos equipamentos (preço ÷ meses)."""
    total = ZERO
    for c in custos:
        if c["tipo"] == "equipamento":
            total += dec(c["valor"]) / max(1, int(c["meses"] or 1))
        else:
            total += dec(c["valor"])
    return total


def custo_fixo_peca(custos, pecas_mes):
    """Custos fixos do mês divididos pelas peças vendidas por mês (estimativa)."""
    pecas = dec(pecas_mes)
    return custo_fixo_mensal(custos) / pecas if pecas > 0 else ZERO


def calcular_produto(produto, linhas, custo_pagina, custo_corte, fixo_peca, cfg):
    """Custos e preço de uma peça.

    produto: paginas, cobertura, cortes, minutos, margem_pct (None = a das definições), taxa_design,
             preco_referencia (None = sem referência)
    linhas:  [(custo unitário do material, quantidade por peça)]
    cfg:     definições pap_* da tabela config
    Devolve os valores em euros já arredondados ao cêntimo (e alguns valores auxiliares).
    """
    materiais = sum((dec(c) * dec(q) for c, q in linhas), ZERO)
    tinta = dec(custo_pagina) * dec(produto["paginas"]) * dec(produto["cobertura"] or 1)
    desgaste = dec(custo_corte) * dec(produto["cortes"])
    mao_obra = dec(produto["minutos"]) / 60 * dec(cfg["pap_valor_hora"])
    fixos = dec(fixo_peca)
    custo = materiais + tinta + desgaste + mao_obra + fixos

    margem_pct = dec(produto["margem_pct"] if produto["margem_pct"] is not None else cfg["pap_margem_pct"])
    margem = custo * margem_pct / 100
    base = custo + margem
    # Taxa da plataforma: o preço sobe para que, depois de a plataforma ficar com a percentagem, fique a base.
    taxa_pct = dec(cfg["pap_taxa_plataforma_pct"])
    if not ZERO <= taxa_pct < 100:
        taxa_pct = ZERO
    sem_iva = base / (1 - taxa_pct / 100)
    taxa = sem_iva - base
    isento = bool(dec(cfg["pap_iva_isento"]))
    iva = ZERO if isento else sem_iva * dec(cfg["pap_iva_pct"]) / 100
    final = sem_iva + iva
    lucro = sem_iva - taxa - custo
    horas = dec(produto["minutos"]) / 60
    # O que ganhas por hora de trabalho: o lucro mais a tua mão de obra, a dividir pelo tempo.
    lucro_hora = (lucro + mao_obra) / horas if horas > 0 else None

    referencia = dec(produto["preco_referencia"]) if produto["preco_referencia"] else None
    diferenca = (final - referencia) / referencia * 100 if referencia else None

    r = {chave: euros(valor) for chave, valor in {
        "materiais": materiais, "tinta": tinta, "desgaste": desgaste, "mao_obra": mao_obra, "fixos": fixos,
        "custo": custo, "margem": margem, "taxa": taxa, "sem_iva": sem_iva, "iva": iva, "final": final,
        "lucro": lucro, "taxa_design": dec(produto["taxa_design"]),
    }.items()}
    r.update(
        margem_pct=margem_pct, isento=isento, iva_pct=dec(cfg["pap_iva_pct"]), taxa_pct=taxa_pct,
        lucro_hora=euros(lucro_hora) if lucro_hora is not None else None,
        referencia=euros(referencia) if referencia else None,
        diferenca_pct=diferenca.quantize(Decimal(1), rounding=ROUND_HALF_UP) if diferenca is not None else None,
        aviso_referencia=diferenca is not None and abs(diferenca) > AVISO_REFERENCIA_PCT,
    )
    return r
