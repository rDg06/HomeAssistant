"""Testes das páginas da Papelaria com o cliente de testes do Flask (base de dados temporária).

Correr na pasta do projeto:  .venv\\Scripts\\python -m unittest discover testes
"""
import os
import shutil
import tempfile
import unittest

from casa import create_app
from casa.db import get_db


class Papelaria(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        self.app = create_app({"TESTING": True, "DATABASE": os.path.join(self.pasta, "teste.db"),
                               "PASTA_FOTOS": os.path.join(self.pasta, "fotos")})
        self.c = self.app.test_client()
        self.c.post("/entrar/definir", data={"passe": "teste-123", "confirmar": "teste-123"})

    def tearDown(self):
        shutil.rmtree(self.pasta, ignore_errors=True)

    def post(self, url, dados):
        r = self.c.post(url, data=dados)
        self.assertEqual(r.status_code, 302, url)
        return r

    def preencher(self):
        self.post("/papelaria/materiais", {"nome": "Papel A4", "categoria": "papel", "preco": "10", "quantidade": "50",
                                           "unidade": "folha"})
        self.post("/papelaria/materiais", {"nome": "Tinta preta", "categoria": "tinta", "preco": "10",
                                           "quantidade": "1000", "unidade": "página"})
        self.post("/papelaria/materiais", {"nome": "Tapete", "categoria": "desgaste", "preco": "10",
                                           "quantidade": "100", "unidade": "corte"})
        self.post("/papelaria/custos", {"nome": "Canva", "tipo": "mensal", "valor": "12"})
        self.post("/papelaria/custos", {"nome": "Cricut", "tipo": "equipamento", "valor": "360", "meses": "36"})
        self.post("/papelaria/definicoes", {"pap_valor_hora": "10", "pap_margem_pct": "50", "pap_iva_pct": "23",
                                            "pap_iva_isento": "1", "pap_taxa_plataforma_pct": "0", "pap_minimo": "0",
                                            "pap_pecas_mes": "50"})
        # A tinta não entra como material do produto (conta pelas páginas): a linha é ignorada.
        self.post("/papelaria/produtos/novo", {"nome": "Topo de bolo", "material_id": ["1", "2"],
                                               "quantidade": ["0,5", "3"], "paginas": "1", "cobertura": "2",
                                               "cortes": "2", "minutos": "6", "taxa_design": "5"})

    def test_paginas_abrem(self):
        self.preencher()
        for url in ("/papelaria/", "/papelaria/produtos", "/papelaria/produtos/novo", "/papelaria/produtos/1",
                    "/papelaria/materiais"):
            r = self.c.get(url, follow_redirects=True)
            self.assertEqual(r.status_code, 200, url)

    def test_preco_do_produto(self):
        self.preencher()
        html = self.c.get("/papelaria/produtos").get_data(as_text=True)
        # 0,10 papel + 0,02 tinta + 0,20 tapete (2 cortes) + 1,00 mão de obra + 0,44 fixos = 1,76 → +50% = 2,64
        self.assertIn("1,76\xa0€", html)
        self.assertIn("2,64\xa0€", html)
        with self.app.app_context():
            linhas = get_db().execute("SELECT material_id, quantidade FROM pap_produto_materiais").fetchall()
        self.assertEqual([tuple(l) for l in linhas], [(1, 0.5)])

    def test_mudar_preco_do_material_atualiza_o_produto(self):
        self.preencher()
        self.post("/papelaria/materiais", {"id": "1", "nome": "Papel A4", "categoria": "papel", "preco": "20",
                                           "quantidade": "50", "unidade": "folha"})
        html = self.c.get("/papelaria/produtos").get_data(as_text=True)
        self.assertIn("1,86\xa0€", html)  # o papel passou de 0,10 € para 0,20 € por peça

    def test_material_usado_nao_se_apaga(self):
        self.preencher()
        self.post("/papelaria/materiais/1/apagar", {})
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM pap_materiais").fetchone()[0], 3)
        self.post("/papelaria/produtos/1/apagar", {})
        self.post("/papelaria/materiais/1/apagar", {})
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM pap_materiais").fetchone()[0], 2)

    def test_iva_nas_definicoes(self):
        self.preencher()
        self.post("/papelaria/definicoes", {"pap_valor_hora": "10", "pap_margem_pct": "50", "pap_iva_pct": "23",
                                            "pap_taxa_plataforma_pct": "0", "pap_minimo": "0", "pap_pecas_mes": "50"})
        html = self.c.get("/papelaria/produtos").get_data(as_text=True)
        self.assertIn("3,25\xa0€", html)  # 2,64 × 1,23 = 3,2472

    def test_outras_paginas_continuam_a_abrir(self):
        for url in ("/", "/gastos/", "/gastos/ano", "/impressao/", "/impressao/calculadora", "/receitas/orcamentos",
                    "/receitas/ingredientes", "/pedidos/", "/resumo/", "/configuracoes/"):
            self.assertEqual(self.c.get(url).status_code, 200, url)


if __name__ == "__main__":
    unittest.main()
