"""Testes das contas da papelaria (casa/calculo_papelaria.py).

Correr na pasta do projeto:  .venv\\Scripts\\python -m unittest discover testes
"""
import unittest
from decimal import Decimal

from casa import calculo_papelaria as calc

# Tinta: 10 € para 1000 páginas = 0,01 € por página. Desgaste: tapete 10 €/100 cortes + lâmina 20 €/1000 cortes.
MATERIAIS = [
    {"categoria": "tinta", "preco": 10, "quantidade": 1000},
    {"categoria": "desgaste", "preco": 10, "quantidade": 100},
    {"categoria": "desgaste", "preco": 20, "quantidade": 1000},
    {"categoria": "papel", "preco": 10, "quantidade": 50},
]
# 12 €/mês + uma Cricut de 360 € em 36 meses = 22 €/mês; a dividir por 50 peças = 0,44 € por peça.
CUSTOS = [
    {"tipo": "mensal", "valor": 12, "meses": 1},
    {"tipo": "equipamento", "valor": 360, "meses": 36},
]
CFG = {"pap_valor_hora": 10, "pap_margem_pct": 50, "pap_iva_pct": 23, "pap_iva_isento": 1,
       "pap_taxa_plataforma_pct": 0, "pap_minimo": 0, "pap_pecas_mes": 50}
# Meia folha de papel (0,20 €/folha), 1 página com cobertura média, 2 cortes, 6 minutos.
PRODUTO = {"paginas": 1, "cobertura": 2, "cortes": 2, "minutos": 6, "margem_pct": None, "taxa_design": 5,
           "preco_referencia": None}
LINHAS = [(calc.custo_unitario(10, 50), 0.5)]


def calcular(produto=None, cfg=None):
    produto = {**PRODUTO, **(produto or {})}
    cfg = {**CFG, **(cfg or {})}
    return calc.calcular_produto(
        produto, LINHAS, calc.custo_da_categoria(MATERIAIS, "tinta"), calc.custo_da_categoria(MATERIAIS, "desgaste"),
        calc.custo_fixo_peca(CUSTOS, cfg["pap_pecas_mes"]), cfg)


def d(texto):
    return Decimal(texto)


class Custos(unittest.TestCase):
    def test_custo_unitario(self):
        self.assertEqual(calc.custo_unitario(10, 50), d("0.2"))
        self.assertEqual(calc.custo_unitario(10, 0), 0)  # quantidade inválida não rebenta

    def test_tinta_e_desgaste_somam_a_categoria(self):
        self.assertEqual(calc.custo_da_categoria(MATERIAIS, "tinta"), d("0.01"))
        self.assertEqual(calc.custo_da_categoria(MATERIAIS, "desgaste"), d("0.12"))

    def test_custos_fixos_por_peca(self):
        self.assertEqual(calc.custo_fixo_mensal(CUSTOS), d("22"))
        self.assertEqual(calc.custo_fixo_peca(CUSTOS, 50), d("0.44"))
        self.assertEqual(calc.custo_fixo_peca(CUSTOS, 0), 0)


class Formula(unittest.TestCase):
    def test_formula_isento(self):
        r = calcular()
        self.assertEqual(r["materiais"], d("0.10"))
        self.assertEqual(r["tinta"], d("0.02"))       # 0,01 × 1 página × cobertura 2
        self.assertEqual(r["desgaste"], d("0.24"))    # 0,12 × 2 cortes
        self.assertEqual(r["mao_obra"], d("1.00"))    # 6 min a 10 €/h
        self.assertEqual(r["fixos"], d("0.44"))
        self.assertEqual(r["custo"], d("1.80"))
        self.assertEqual(r["margem"], d("0.90"))      # 50%
        self.assertEqual(r["sem_iva"], d("2.70"))
        self.assertEqual(r["iva"], d("0.00"))
        self.assertEqual(r["final"], d("2.70"))
        self.assertEqual(r["lucro"], d("0.90"))
        self.assertEqual(r["lucro_hora"], d("19.00"))  # (0,90 + 1,00) ÷ 0,1 h
        self.assertTrue(r["isento"])

    def test_com_iva(self):
        r = calcular(cfg={"pap_iva_isento": 0})
        self.assertEqual(r["sem_iva"], d("2.70"))
        self.assertEqual(r["iva"], d("0.62"))         # 2,70 × 23% = 0,621
        self.assertEqual(r["final"], d("3.32"))       # 3,321 arredondado só no fim
        self.assertEqual(r["lucro"], d("0.90"))       # o IVA não é lucro

    def test_margem_propria(self):
        r = calcular({"margem_pct": 100})
        self.assertEqual(r["margem"], d("1.80"))
        self.assertEqual(r["final"], d("3.60"))

    def test_taxa_da_plataforma_mantem_o_lucro(self):
        r = calcular(cfg={"pap_taxa_plataforma_pct": 10})
        self.assertEqual(r["sem_iva"], d("3.00"))     # 2,70 ÷ 0,9
        self.assertEqual(r["taxa"], d("0.30"))
        self.assertEqual(r["lucro"], d("0.90"))

    def test_taxa_da_plataforma_invalida_e_ignorada(self):
        self.assertEqual(calcular(cfg={"pap_taxa_plataforma_pct": 100})["sem_iva"], d("2.70"))

    def test_taxa_de_design_fica_fora_do_preco_por_peca(self):
        r = calcular()
        self.assertEqual(r["taxa_design"], d("5.00"))
        self.assertEqual(r["final"], d("2.70"))

    def test_sem_tempo_nao_ha_lucro_por_hora(self):
        self.assertIsNone(calcular({"minutos": 0})["lucro_hora"])

    def test_aviso_do_preco_de_referencia(self):
        longe = calcular({"preco_referencia": 2})      # 2,70 é 35% acima
        self.assertTrue(longe["aviso_referencia"])
        self.assertEqual(longe["diferenca_pct"], 35)
        perto = calcular({"preco_referencia": 2.5})    # 8% acima
        self.assertFalse(perto["aviso_referencia"])
        self.assertFalse(calcular()["aviso_referencia"])

    def test_arredonda_meio_centimo_para_cima(self):
        self.assertEqual(calc.euros(d("0.125")), d("0.13"))
        self.assertEqual(calc.euros(0.1 + 0.2), d("0.30"))


if __name__ == "__main__":
    unittest.main()
