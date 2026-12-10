import sqlite3
from pathlib import Path

from flask import current_app, g

from .util import comparar_pt

SCHEMA = Path(__file__).with_name("schema.sql")

# Alterações à base de dados depois da versão 1, aplicadas por ordem a bases de dados já existentes.
MIGRACOES = {
    2: """
        -- Valores da calculadora da Bambu Lab A1 (só muda os que ainda estão nos valores iniciais).
        INSERT OR IGNORE INTO config (chave, valor) VALUES ('prep_min', 10), ('manutencao_hora', 0.06);
        UPDATE config SET valor = 0.22 WHERE chave = 'preco_kwh' AND valor = 0.16;
        UPDATE config SET valor = 100 WHERE chave = 'potencia_w' AND valor = 150;
        UPDATE config SET valor = 420 WHERE chave = 'custo_impressora' AND valor = 350;
        UPDATE config SET valor = 10 WHERE chave = 'valor_hora_trabalho' AND valor = 5;
        UPDATE filamentos SET preco_kg = 15 WHERE nome = 'PLA genérico' AND preco_kg = 20;
    """,
    3: """
        -- Rendimentos mensais (salários, cartão refeição...) de cada pessoa da casa.
        CREATE TABLE rendimentos (
            id INTEGER PRIMARY KEY,
            data TEXT NOT NULL,
            pessoa TEXT NOT NULL,
            tipo TEXT NOT NULL DEFAULT 'Salário',
            valor REAL NOT NULL,
            fixo INTEGER NOT NULL DEFAULT 1,
            notas TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_rendimentos_data ON rendimentos(data);
    """,
    4: """
        -- Definições de texto da app (por agora, só o hash da palavra-passe).
        CREATE TABLE definicoes (
            chave TEXT PRIMARY KEY,
            valor TEXT NOT NULL
        );
    """,
    5: """
        -- Tabela de despesas fixas (Netflix, ginásio...), lançadas em cada mês com um botão.
        CREATE TABLE despesas_fixas (
            id INTEGER PRIMARY KEY,
            descricao TEXT NOT NULL,
            categoria_id INTEGER REFERENCES categorias(id) ON DELETE SET NULL,
            valor REAL NOT NULL,
            dia INTEGER NOT NULL DEFAULT 1,
            ativa INTEGER NOT NULL DEFAULT 1,
            notas TEXT NOT NULL DEFAULT ''
        );
        -- Liga cada gasto lançado à despesa fixa de onde veio (para não a lançar duas vezes no mesmo mês).
        ALTER TABLE gastos ADD COLUMN fixa_id INTEGER REFERENCES despesas_fixas(id) ON DELETE SET NULL;

        -- Passa os gastos que já estavam marcados como fixos para a tabela (com o valor mais recente).
        INSERT INTO despesas_fixas (descricao, categoria_id, valor, dia, notas)
        SELECT g.descricao, g.categoria_id, g.valor, CAST(substr(g.data, 9, 2) AS INTEGER), g.notas
        FROM gastos g
        WHERE g.fixo = 1 AND g.id = (
            SELECT g2.id FROM gastos g2 WHERE g2.fixo = 1 AND lower(g2.descricao) = lower(g.descricao)
            ORDER BY g2.data DESC, g2.id DESC LIMIT 1
        );
        UPDATE gastos SET fixa_id = (
            SELECT f.id FROM despesas_fixas f WHERE lower(f.descricao) = lower(gastos.descricao)
        ) WHERE fixo = 1;
    """,
    6: """
        -- Link do produto no Continente para atualizar o preço dos ingredientes automaticamente.
        ALTER TABLE ingredientes ADD COLUMN link TEXT NOT NULL DEFAULT '';
        ALTER TABLE ingredientes ADD COLUMN verificado_em TEXT;            -- última vez que se foi ver o preço
        ALTER TABLE ingredientes ADD COLUMN aviso_preco TEXT NOT NULL DEFAULT '';  -- problema na última verificação

        CREATE TABLE precos_historico (
            id INTEGER PRIMARY KEY,
            ingrediente_id INTEGER NOT NULL REFERENCES ingredientes(id) ON DELETE CASCADE,
            data TEXT NOT NULL,
            preco REAL NOT NULL
        );
        CREATE INDEX idx_precos_historico ON precos_historico(ingrediente_id, data);
    """,
    7: """
        -- Orçamentos de bolos (massa, recheio, caixa, luz do forno, mão de obra e margem).
        CREATE TABLE orcamentos_bolo (
            id INTEGER PRIMARY KEY,
            nome TEXT NOT NULL,
            cliente TEXT NOT NULL DEFAULT '',
            data_entrega TEXT,
            fatias INTEGER NOT NULL DEFAULT 0,
            dados TEXT NOT NULL,           -- JSON com as receitas, extras e valores usados no cálculo
            custo REAL NOT NULL,
            preco REAL NOT NULL,
            notas TEXT NOT NULL DEFAULT '',
            criado_em TEXT NOT NULL DEFAULT (date('now'))
        );
        -- Valores por defeito dos orçamentos (o preço do kWh é o mesmo da impressão 3D).
        INSERT OR IGNORE INTO config (chave, valor) VALUES
            ('bolo_forno_w', 2000), ('bolo_hora_trabalho', 8), ('bolo_margem_pct', 30);
    """,
    8: """
        -- Extras dos bolos com preço definido (caixa, velas...), para escolher nos orçamentos.
        CREATE TABLE extras_bolo (
            id INTEGER PRIMARY KEY,
            nome TEXT NOT NULL UNIQUE COLLATE NOCASE,
            preco REAL NOT NULL DEFAULT 0
        );
        INSERT INTO extras_bolo (nome, preco) VALUES
            ('Caixa', 0), ('Base de cartão', 0), ('Velas', 0), ('Topo de bolo', 0);
    """,
    9: """
        -- Vendas com várias peças (um orçamento registado de uma vez): a lista das peças em JSON
        -- [{nome, qtd, preco_unit, custo_unit}]. Nas vendas de uma só peça fica vazio.
        ALTER TABLE vendas ADD COLUMN itens TEXT;
    """,
    10: """
        -- Ordem escolhida à mão nas listas de configuração (vazia = ordem alfabética).
        ALTER TABLE categorias ADD COLUMN ordem INTEGER;
        ALTER TABLE filamentos ADD COLUMN ordem INTEGER;
        ALTER TABLE ingredientes ADD COLUMN ordem INTEGER;
        ALTER TABLE extras_bolo ADD COLUMN ordem INTEGER;
    """,
    11: """
        -- Mão de obra por unidade de cada venda 3D (preparação + acabamento), para mostrar o lucro
        -- com e sem ela. Nas vendas sem os dados da calculadora fica a 0.
        ALTER TABLE vendas ADD COLUMN mao_obra_unit REAL NOT NULL DEFAULT 0;
    """,
    12: """
        -- Quem pagou cada gasto (texto livre, ex.: Rodrigo, Carina; vazio = não indicado).
        ALTER TABLE gastos ADD COLUMN quem TEXT NOT NULL DEFAULT '';
    """,
    13: """
        -- Quantas peças iguais saem numa impressão: a preparação fixa divide-se por elas.
        ALTER TABLE pecas ADD COLUMN pecas_por_impressao INTEGER NOT NULL DEFAULT 1;
    """,
    14: """
        -- Estado de cada venda 3D (por_imprimir, impressa, entregue, paga). As vendas que já existiam
        -- ficam como pagas; as novas começam em "por imprimir".
        ALTER TABLE vendas ADD COLUMN estado TEXT NOT NULL DEFAULT 'paga';
    """,
    15: """
        -- Estado de cada orçamento de bolo (por_confirmar, confirmado, feito, entregue, pago).
        -- Os que já existiam ficam pagos, menos os que têm entrega a partir de hoje, que ficam confirmados.
        ALTER TABLE orcamentos_bolo ADD COLUMN estado TEXT NOT NULL DEFAULT 'pago';
        UPDATE orcamentos_bolo SET estado = 'confirmado' WHERE data_entrega >= date('now', 'localtime');
    """,
    16: """
        -- Packs do DeliciArt: produtos com preço fixo (ex.: Pack 12 brigadeiros, Caixa de bolachas). O custo
        -- vem das receitas, extras, luz e mão de obra (em "dados", como nos orçamentos) e é calculado na hora.
        CREATE TABLE IF NOT EXISTS packs (
            id INTEGER PRIMARY KEY,
            nome TEXT NOT NULL UNIQUE COLLATE NOCASE,
            preco REAL NOT NULL DEFAULT 0,
            dados TEXT NOT NULL DEFAULT '{}',
            notas TEXT NOT NULL DEFAULT ''
        );
    """,
    17: """
        -- Garante a tabela dos packs nas bases de dados que já tinham passado a versão 16 com outra alteração
        -- (um teste do campo "tipo" que foi desfeito). Nas outras não faz nada.
        CREATE TABLE IF NOT EXISTS packs (
            id INTEGER PRIMARY KEY,
            nome TEXT NOT NULL UNIQUE COLLATE NOCASE,
            preco REAL NOT NULL DEFAULT 0,
            dados TEXT NOT NULL DEFAULT '{}',
            notas TEXT NOT NULL DEFAULT ''
        );
    """,
    # 18 e 19 ficam reservados: foram usados por um teste (tempo de design e custo do software) que se desfez.
    # As bases de dados que os aplicaram ficam com uma coluna e duas definições a mais, sem efeito na app.
    18: "SELECT 1;",
    19: "SELECT 1;",
    20: """
        -- Licença do Claude (usado para modificar peças): custo por mês, dividido pelas horas de impressão do mês.
        INSERT OR IGNORE INTO config (chave, valor) VALUES ('licenca_mes', 0), ('horas_impressao_mes', 100);
    """,
    21: """
        -- Pedidos dos clientes (Impressão 3D ou DeliciArt), antes do orçamento. Ficam ligados ao orçamento de
        -- bolo ou à venda 3D que saiu deles.
        CREATE TABLE IF NOT EXISTS pedidos (
            id INTEGER PRIMARY KEY,
            criado_em TEXT NOT NULL DEFAULT (date('now', 'localtime')),
            cliente TEXT NOT NULL DEFAULT '',
            contacto TEXT NOT NULL DEFAULT '',
            area TEXT NOT NULL DEFAULT '3d',
            descricao TEXT NOT NULL,
            data_pretendida TEXT,
            notas TEXT NOT NULL DEFAULT '',
            estado TEXT NOT NULL DEFAULT 'novo',
            orcamento_id INTEGER REFERENCES orcamentos_bolo(id) ON DELETE SET NULL,
            venda_id INTEGER REFERENCES vendas(id) ON DELETE SET NULL
        );
    """,
    22: """
        -- Fotos dos pedidos (referências do cliente, esboços...). O ficheiro fica em instance/fotos_pedidos.
        CREATE TABLE IF NOT EXISTS pedido_fotos (
            id INTEGER PRIMARY KEY,
            pedido_id INTEGER NOT NULL REFERENCES pedidos(id) ON DELETE CASCADE,
            ficheiro TEXT NOT NULL UNIQUE,
            nome TEXT NOT NULL DEFAULT '',
            criado_em TEXT NOT NULL DEFAULT (date('now', 'localtime'))
        );
        CREATE INDEX IF NOT EXISTS idx_pedido_fotos ON pedido_fotos(pedido_id);
    """,
    23: """
        -- Papelaria personalizada (Epson ET-2850 + Cricut): materiais com preço, custos fixos e produtos.
        -- A tinta (rendimento em páginas) e o desgaste da Cricut (cortes que duram) são materiais como os outros.
        CREATE TABLE IF NOT EXISTS pap_materiais (
            id INTEGER PRIMARY KEY,
            nome TEXT NOT NULL UNIQUE COLLATE NOCASE,
            categoria TEXT NOT NULL DEFAULT 'papel',
            preco REAL NOT NULL DEFAULT 0,          -- preço de compra
            quantidade REAL NOT NULL CHECK (quantidade > 0),  -- quantidade comprada (folhas, páginas, cortes...)
            unidade TEXT NOT NULL DEFAULT 'folha',
            ordem INTEGER
        );
        -- Custos mensais (Canva, Cricut Access) e equipamentos a amortizar (preço ÷ meses).
        CREATE TABLE IF NOT EXISTS pap_custos_fixos (
            id INTEGER PRIMARY KEY,
            nome TEXT NOT NULL,
            tipo TEXT NOT NULL DEFAULT 'mensal',    -- 'mensal' ou 'equipamento'
            valor REAL NOT NULL DEFAULT 0,
            meses INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS pap_produtos (
            id INTEGER PRIMARY KEY,
            nome TEXT NOT NULL,
            paginas REAL NOT NULL DEFAULT 0,        -- páginas impressas por peça
            cobertura INTEGER NOT NULL DEFAULT 1,   -- 1 baixa, 2 média, 4 alta
            cortes REAL NOT NULL DEFAULT 0,         -- cortes da Cricut por peça
            minutos REAL NOT NULL DEFAULT 0,        -- tempo de trabalho por peça
            margem_pct REAL,                        -- vazio = margem das definições
            taxa_design REAL NOT NULL DEFAULT 0,    -- cobrada uma vez por encomenda
            preco_referencia REAL,                  -- preço no mercado (opcional)
            notas TEXT NOT NULL DEFAULT '',
            criado_em TEXT NOT NULL DEFAULT (date('now', 'localtime'))
        );
        CREATE TABLE IF NOT EXISTS pap_produto_materiais (
            id INTEGER PRIMARY KEY,
            produto_id INTEGER NOT NULL REFERENCES pap_produtos(id) ON DELETE CASCADE,
            material_id INTEGER NOT NULL REFERENCES pap_materiais(id) ON DELETE RESTRICT,
            quantidade REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_pap_produto_materiais ON pap_produto_materiais(produto_id);
        -- Definições (o valor mínimo por encomenda é usado nos orçamentos)
        INSERT OR IGNORE INTO config (chave, valor) VALUES
            ('pap_valor_hora', 10), ('pap_margem_pct', 50), ('pap_iva_pct', 23), ('pap_iva_isento', 1),
            ('pap_taxa_plataforma_pct', 0), ('pap_minimo', 0), ('pap_pecas_mes', 50);
    """,
}


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.create_collation("PT", comparar_pt)  # ordem alfabética sem distinguir maiúsculas nem acentos
    return g.db


def close_db(e=None):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def init_db(app):
    """Cria as tabelas quando a base de dados é nova e aplica as migrações que faltarem."""
    con = sqlite3.connect(app.config["DATABASE"])
    try:
        versao = con.execute("PRAGMA user_version").fetchone()[0]
        if versao < 1:
            con.executescript(SCHEMA.read_text(encoding="utf-8"))
            con.execute("PRAGMA user_version = 1")
            versao = 1
        for numero in sorted(MIGRACOES):
            if versao < numero:
                con.executescript(MIGRACOES[numero])
                con.execute(f"PRAGMA user_version = {numero}")
        con.commit()
    finally:
        con.close()


def init_app(app):
    init_db(app)
    app.teardown_appcontext(close_db)
