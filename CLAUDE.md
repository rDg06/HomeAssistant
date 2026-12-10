# Casa — notas do projeto

Resumo de tudo o que foi decidido nas conversas com o Claude, para não depender do histórico do chat.
O Claude lê este ficheiro sozinho no início de cada conversa nesta pasta. O `README.md` tem as instruções
de uso (arrancar, palavra-passe, cópias de segurança).

## Como trabalhar neste projeto

- **Língua:** tudo em português de Portugal (textos da app, comentários do código, mensagens de commit e
  respostas ao Rodrigo).
- **Commit e push só quando o Rodrigo pede** ("commit e push"). As mensagens de commit são em português e
  explicam o que mudou para quem usa a app.
- Depois de cada push, lembrar como atualizar o servidor (ver "Onde corre a app").
- **Antes de mudar alguma coisa grande, perguntar como deve ficar.** O Rodrigo prefere coisas simples e já
  pediu para desfazer várias ideias demasiado elaboradas (ver "Ideias que foram desfeitas").
- Testar sempre antes de dizer que está feito: testes com o cliente de testes do Flask e verificação no
  browser, também em largura de telemóvel (375 px) e nos temas claro e escuro.
- Nunca escrever a palavra-passe da app em lado nenhum. Nunca mexer diretamente na firewall ou nas definições
  de segurança do Windows: os comandos vão num ficheiro para o Rodrigo correr.
- `instance/` (base de dados, `chave_secreta`, cópias, `pastas_backup.txt`, fotos dos pedidos) nunca vai para
  o GitHub.

## Onde corre a app

- **Servidor:** portátil Lenovo Legion com Windows 11, sempre ligado em casa. A app corre lá com Waitress na
  porta 5000 e abre-se no PC principal e no telemóvel por `http://<ip-do-lenovo>:5000`.
- **Atualizar o Lenovo** depois de um push: fechar a janela da app, depois
  `cd %USERPROFILE%\Documents\HomeAssistant`, `git pull` e abrir outra vez o `iniciar.bat`. A base de dados
  atualiza-se sozinha.
- **Arranque com o Windows:** `arrancar-com-o-windows.bat` (cria o atalho no Arranque).
- **Acesso remoto:** RustDesk (serviço sempre ativo, palavra-passe permanente, ligação direta por IP na rede
  de casa). Não usar ficha HDMI falsa: a porta HDMI do Legion acorda a placa NVIDIA.
- **Configuração do servidor:** houve um `configurar-servidor.bat` (só para descarregar, **não** está no
  repositório) com energia sem suspensão, tampa fechada sem fazer nada, rede privada, regras de firewall só
  para a rede local (porta 5000 da app e 21118 do RustDesk), horas ativas do Windows Update e lembretes:
  modo de conservação da bateria no Vantage, GPU em "Hybrid / iGPU only", IP fixo no router.
- **Este PC** (o principal) serve para desenvolver: o código está em
  `C:\Users\Rodrigo Costa\Documents\GitHub\HomeAssistant`.

## Estrutura do código

Flask + SQLite, sem bibliotecas além de Flask, Waitress e truststore.

| Ficheiro | O que tem |
|---|---|
| `run.py` | Arranque (Waitress na porta 5000); `--debug`, `--backup`, `--repor-passe` |
| `casa/__init__.py` | Cria a app, regista os blueprints, página inicial e páginas de erro |
| `casa/db.py` | Ligação à base de dados e migrações (`MIGRACOES`, `PRAGMA user_version`) |
| `casa/auth.py` | Palavra-passe única da casa, sessão de 30 dias, bloqueio após 5 tentativas |
| `casa/gastos.py` | Gastos, rendimentos, despesas fixas, categorias, tab Ano |
| `casa/impressao.py` | Calculadora 3D, peças guardadas, vendas, estado das encomendas, configuração |
| `casa/receitas.py` | DeliciArt: receitas, ingredientes, orçamentos, packs, extras |
| `casa/precos.py` | Preços dos ingredientes a partir das páginas do Continente |
| `casa/pedidos.py` | Pedidos dos clientes antes do orçamento |
| `casa/papelaria.py` | Papelaria: materiais e custos, produtos |
| `casa/calculo_papelaria.py` | Contas da papelaria (Decimal, sem Flask); igual ao JavaScript de `papelaria/produto.html` |
| `casa/resumo.py` | Página Resumo (todos os meses das três áreas) |
| `casa/ordem.py` | Ordem alfabética e ordem à mão (arrastar) das listas de configuração |
| `casa/backup.py` | Cópias de segurança semanais em uma ou mais pastas |
| `casa/configuracoes.py` | Página ⚙ Configurações (cópias, palavra-passe, quem pagou por defeito) |
| `casa/templates/impressao/_formula.html` | Fórmula do custo 3D em JavaScript (igual a `calcular()` em Python) |
| `testes/` | Testes com `unittest`: `.venv\Scripts\python -m unittest discover testes` |

**Atenção:** o Waitress guarda os templates em memória. Depois de mudar um template é preciso reiniciar a app.

### Migrações da base de dados

Numeradas em `MIGRACOES` (`casa/db.py`); cada base de dados guarda a última que aplicou.

- **Nunca reutilizar um número.** Já aconteceu: o número 16 foi usado num teste que se desfez e depois
  reutilizado para os packs, e a base de dados deste PC (que já estava na 16) nunca criou a tabela. A 17
  corrige isso com `CREATE TABLE IF NOT EXISTS`.
- **18 e 19 estão reservadas** (`SELECT 1;`): foram usadas por um teste desfeito (campo de design e custo do
  software). A base de dados deste PC ficou com a coluna `pecas.design_min` e as definições `software_mes` e
  `design_horas_mes`, que não têm efeito.
- Última migração: **23** (papelaria). A próxima é a **24**.

Resumo: 2 valores da A1 · 3 rendimentos · 4 definições · 5 despesas fixas · 6 link do Continente ·
7 orçamentos de bolos · 8 extras dos bolos · 9 vendas com várias peças · 10 ordem das listas ·
11 mão de obra por venda · 12 quem pagou · 13 peças por impressão · 14 estado das vendas 3D ·
15 estado dos orçamentos · 16/17 packs · 18/19 reservadas · 20 licença do Claude · 21 pedidos ·
22 fotos dos pedidos · 23 papelaria.

## Regras e decisões por área

### Gastos
- Os registos começam em **novembro de 2026** (`PRIMEIRO_MES`).
- Rendimentos por pessoa (Rodrigo e Carina): salário, cartão refeição e extra, numa janela por mês.
- **Quem pagou:** campo de texto livre com sugestões (lista do browser). Há uma pessoa por defeito em
  ⚙ Configurações → Gastos, que também se aplica às despesas fixas lançadas. O cartão Gastos mostra quanto
  pagou cada pessoa.
- Tab **Ano**: totais do ano, gráfico de barras rendimentos/gastos por mês e tabela.
- Gráfico por categoria: 13 cores (cada categoria mantém sempre a sua cor), "Sem categoria" a cinzento.

### Impressão 3D
- Tabs: **Painel** (mês, números, encomendas em curso, vendas do mês), **Calculadora**, **Peças**
  (peças guardadas), **Configuração** (filamentos e valores fixos).
- **Fórmula por unidade:** material + eletricidade + desgaste (impressora ÷ vida útil + manutenção por hora)
  + licença do Claude (€/mês ÷ horas de impressão por mês × horas) + mão de obra
  ((preparação ÷ peças por impressão + pós-processamento) em minutos × €/h), depois + falhas (% sobre tudo),
  + margem (% sobre o custo de produção) + extras (envio/embalagem, sem margem).
- **Peças por impressão:** a preparação divide-se pelas peças que saem na mesma chapa.
- **Lucro "com mão de obra"** = lucro + valor da mão de obra (é o que fica de facto com o Rodrigo).
  Só aparece quando há mão de obra. O quadro do preço tem "?" a explicar cada valor.
- **Orçamento na calculadora:** fica guardado no browser (`localStorage`). Os totais somam valores já
  arredondados ao cêntimo (antes dava 8,49 € em vez de 8,50 €).
- **Vender peças guardadas:** caixa no fim do formulário (sempre fechada ao abrir) para marcar várias peças
  com quantidade. "Vender" na tab Peças abre a calculadora com a peça marcada.
- **Registar como venda:** todas as peças do orçamento ficam numa só venda (lista em JSON na coluna `itens`).
  **Texto para o cliente** abre uma janela com o orçamento para copiar ou abrir no WhatsApp.
- **Estado das vendas:** Por imprimir → Impressa → Entregue → Paga. As vendas antigas ficaram como Paga.
- **Editar venda:** cada peça aparece em resumo com Editar e Eliminar (com confirmação).
- Valores fixos usados pelo Rodrigo: 100 W, 0,22 €/kWh, 10 €/h, preparação 10 min, impressora 420 €,
  vida útil 5000 h, manutenção 0,06 €/h, falhas 12 %, margem 80 %. Faz sobretudo peças personalizadas.

### DeliciArt
- Tabs: **Orçamentos**, **Receitas**, **Packs**, **Ingredientes e preços**.
- Os orçamentos servem para **qualquer coisa** (bolo, caixa de brigadeiros, bolachas...): os textos dizem
  "encomenda", "Receitas", "Unidades" (fatias ou peças) e "Preço". **Não há campo de tipo de produto.**
- **Packs:** produtos com preço fixo (ex.: Pack 12 brigadeiros). O custo vem das receitas, extras e trabalho
  e acompanha os preços dos ingredientes. Usam o mesmo formulário dos orçamentos.
- Uma encomenda tem uma parte feita por medida (com margem e preço próprio) **mais** packs (preço fixo, sem
  margem). O total soma as duas.
- **Estado dos orçamentos:** Por confirmar → Confirmado → Feito → Entregue → Pago. Os "Por confirmar" **não
  contam** nos totais (por mês, página inicial, Resumo). "Próximas entregas" no topo dos Orçamentos e a
  próxima entrega na página inicial.
- Preços dos ingredientes com link do Continente atualizados sozinhos (no máximo uma ronda a cada 12 h,
  cada ingrediente de 30 em 30 dias).

### Pedidos
- Página **Pedidos** (menu de cima, com o número em aberto): cliente, contacto, área (3D ou DeliciArt),
  para quando, o que foi pedido, notas.
- **Fazer orçamento** abre o orçamento do DeliciArt já preenchido ou a calculadora 3D com o pedido.
- Estados: Novo → Orçamentado → Aceite, ou Recusado. O pedido acompanha o orçamento (confirmado = aceite)
  ou a venda 3D (registada = aceite). Se o orçamento ou a venda forem apagados, o pedido volta a Novo.
- **Fotos:** várias por pedido, ao criar e ao editar (campo de ficheiros, também com a câmara do telemóvel).
  Guardam-se as **originais** (o Rodrigo não quis reduzir) em `instance/fotos_pedidos` (config `PASTA_FOTOS`),
  com nome ao acaso; só se aceitam JPG, PNG, WebP, GIF e HEIC (confirmado pelos primeiros bytes), até 200 MB
  por envio. Miniaturas na lista; tocar abre a foto; apagar faz-se em Editar. As cópias de segurança copiam
  as fotos novas para `<pasta>/fotos_pedidos` (as apagadas na app ficam na cópia).

### Papelaria
- Papelaria personalizada (topos de bolo, convites, etiquetas, lembranças) com a **Epson ET-2850** e a **Cricut**.
  Menu de cima entre DeliciArt e Pedidos. Tabs: **Produtos** e **Materiais e custos** (materiais, custos fixos,
  definições).
- Feito em duas partes, como o Rodrigo preferiu experimentar primeiro. **1.ª parte (feita):** materiais, custos
  fixos, definições e produtos com o detalhe do preço. **2.ª parte (por fazer, só se ele quiser):** orçamentos
  com vários produtos (taxa de design, portes, desconto, valor mínimo), kits, versão para o cliente com o botão
  "Guardar PDF" do browser (sem bibliotecas), área "Papelaria" nos Pedidos, cartão na página inicial e coluna no
  Resumo. Estados iguais aos do DeliciArt. Na taxa de design do orçamento: cada produto conta uma vez; num kit
  conta só a mais alta.
- **Fórmula por peça:** materiais + tinta (custo de uma página × páginas × cobertura 1/2/4) + desgaste
  (custo de um corte × cortes) + mão de obra (minutos × €/h) + custos fixos por peça
  ((mensais + equipamentos ÷ meses) ÷ peças por mês). Preço sem IVA = custo × (1 + margem), subido para
  compensar a taxa da plataforma (÷ (1 − taxa)). IVA 23% ou isento (art. 53.º CIVA, ligado por defeito).
  Lucro por hora = (lucro + mão de obra) ÷ horas. Aviso se o preço ficar a mais de 30% do preço no mercado.
- **Tinta e desgaste são materiais** (categorias "tinta" e "desgaste"): a quantidade é o rendimento em páginas ou
  os cortes que duram. O custo de uma página é a soma das 4 garrafas; o de um corte, tapete + lâmina. Não se
  escolhem como materiais do produto.
- Contas com `Decimal`, arredondadas só no fim. O JavaScript do formulário usa números normais (pode diferir
  1 cêntimo em casos raros; o valor que conta é o do Python). Definições na tabela `config` (chaves `pap_*`).

### Resumo e geral
- **Resumo:** totais do ano e tabela mês a mês com Casa, Impressão 3D e DeliciArt.
- Listas de configuração (categorias, filamentos, ingredientes, extras) por ordem alfabética sem acentos;
  dá para arrastar e "Repor A–Z".
- A página de entrada não mostra o menu; quem já tem sessão vai direto para a app.

## Ideias que foram desfeitas (não voltar a propor da mesma forma)

- **Tab Vendas separada** no 3D: as vendas estão no Painel.
- **Formulário "Registar venda"** no Painel: regista-se pela calculadora.
- **Botões para "Quem pagou"** (Rodrigo | Carina | Outra): o Rodrigo preferiu o campo de texto.
- **Campo "Tipo de produto"** nos orçamentos do DeliciArt: preferiu orçamentos gerais + packs.
- **Campo "Design / personalização (min)"** e o custo do software por minuto de design: a licença do
  Claude ficou nos valores fixos, dividida pelas horas de impressão.

## Pendentes e coisas a saber

- Há uma pasta vazia **`C:\RODRIG~1`** criada por engano; pode ser apagada no Explorador de Ficheiros.
- Os testes da papelaria estão em `testes/`. O teste de fumo das outras áreas e a app de demonstração (porta 5001,
  sem palavra-passe) ficaram em pastas temporárias do Claude e podem perder-se; se fizer falta, passá-los para
  `testes/`.
