# MercadoFlux Traffic Generator — módulo de APM

O gerador é um cliente HTTP executado no terminal do aluno. Ele acessa a API real do Web, sem instrumentar aplicações nem modificar código, Dockerfiles, manifestos ou o schema. O ambiente precisa estar em execução. Python 3.10+ e bibliotecas nativas; não é necessário instalar pacotes com pip para gerar tráfego.

## 1. Iniciar e parar

Na raiz do projeto, com Docker Compose em execução (`docker compose up -d`):

```bash
python3 scripts/traffic_generator.py --mode mixed --rate 10 --conversion 30 --parallel 3 --continuous --auto-restock --backend compose
```

Isso inicia até 10 jornadas por minuto, aproximadamente 30% com intenção de compra (3 por minuto ou 180 por hora em condições ideais), até 3 simultâneas. A reposição começa com uma checagem e continua a cada 30 segundos. `Ctrl+C` interrompe a admissão de jornadas e solicita a parada das ativas; requisições já enviadas podem terminar no servidor. O terminal mostra um resumo final. Não é preciso reiniciar a loja ou o Agent.

Para execução com tempo definido, troque `--continuous` por `--duration 300` (5 minutos), `--duration 900` (15 minutos) ou `--duration 1800` (30 minutos). A duração limita o início de novas jornadas; as que já começaram podem terminar depois do prazo. Sem indicar duração, o padrão é 5 minutos. O modo contínuo também respeita o limite de tentativas de checkout (padrão 1000); `--max-checkouts 0` remove esse limite explicitamente. Recomendamos manter um limite para evitar crescimento desnecessário dos bancos.

## 2. Kubernetes (kind)

Confira o contexto real (`kubectl config get-contexts`) e o namespace. Em um terminal, mantenha aberto o port-forward do mesmo cluster que contém o banco:

```bash
kubectl --context kind-kind-cluster -n mercadoflux port-forward svc/web 8080:8000
```

Em outro terminal:

```bash
python3 scripts/traffic_generator.py --mode mixed --rate 10 --conversion 30 --parallel 3 --continuous --auto-restock --backend k8s --context kind-kind-cluster
```

Se o cluster foi criado pelo `kind-up.sh` com o nome padrão, o contexto normalmente será `kind-mercadoflux-lab`. Substitua o nome conforme sua configuração. O argumento `--namespace` tem padrão `mercadoflux`. O port-forward e o contexto do estoque devem apontar para o MESMO ambiente; o script não consegue comprovar essa correspondência. Não use um port-forward para Kubernetes com `--backend compose`, nem execute duas instâncias de reposição no mesmo banco. O script requer permissão para `kubectl exec` no PostgreSQL quando a reposição está ativa; sem reposição, apenas o acesso HTTP local é necessário.

## 3. Modos e perfis

| Modo (`--mode`) | Comportamento |
|---|---|
| `browse` | Consulta `/api/products` sem compras, nem cotação. Não reduz estoque. |
| `full` | Todas as jornadas tentam comprar, se houver produtos e dependências funcionais. |
| `mixed` (padrão) | Usa `--conversion` para intenção de compra; entre as demais jornadas, cerca de 35% cotam frete e abandonam, as outras apenas navegam. |

Uma compra consulta o catálogo, seleciona de 1 a 3 SKUs distintos disponíveis, escolhe 1 ou 2 unidades por SKU (na maioria das vezes 1), simula CEP e entrega padrão/expressa, cota o frete, executa o checkout com UUID único e consulta o pedido até `fulfilled` com código de rastreio ou até o timeout. O checkout recalcula o frete como no fluxo existente. Não há retries automáticos de checkout, nem ativação de faults. A seleção usa o estoque observado no catálogo, que pode mudar antes da reserva.

| Perfil (`--profile`) | Jornadas/min | Intenção de compra (mixed) | Concorrência |
|---|---:|---:|---:|
| `low` (padrão) | 10 | 30% | 3 |
| `normal` | 60 | 30% | 5 |
| `high` | 120 | 50% | 10 |

Parâmetros explícitos sobrescrevem o perfil. A taxa é uma meta de início de jornadas, não RPS, TPS ou taxa de traces. Se os workers estiverem ocupados, o início programado é descartado, não enfileirado. Uma jornada gera várias requisições e pode resultar em diversos traces, dependendo da instrumentação e amostragem. A conversão é probabilística; não garante o número de compras nem seu sucesso.

Exemplos:

```bash
# Somente navegação, 5 minutos
python3 scripts/traffic_generator.py --mode browse --rate 60 --duration 300

# Fluxo completo com reposição, 15 minutos
python3 scripts/traffic_generator.py --mode full --rate 30 --parallel 5 --duration 900 --auto-restock --backend compose

# Perfil normal por 30 minutos (sem reposição)
python3 scripts/traffic_generator.py --profile normal --duration 1800
```

## 4. Estoque

O gerador não altera o estoque permanentemente no código nem cadastra produtos. Por padrão, a reposição está desligada. Com `--auto-restock`, o script usa o `psql` existente dentro do contêiner PostgreSQL. Lê os valores de origem no `infra/migrate.sql` e faz um UPDATE condicional apenas dos 12 SKUs originais abaixo de `--stock-min` (padrão 20); o alvo é o estoque original específico de cada SKU. Para limiares acima do estoque original do produto, usa o menor entre o limiar e o estoque original, evitando updates sem necessidade. Nunca diminui quantidades que já estão acima do original. Nenhuma tabela é criada, truncada ou apagada. Exemplo:

| SKU | Estoque antes | Estoque após (limiar 20) |
|---|---:|---:|
| BOOK-001 | 12 | 100 |
| KIT-002 | 7 | 45 |
| MON-004 | 19 | 20 |
| MOUSE-006 | 24 | 24 |

A frequência padrão é 30 segundos (`--restock-interval 30`). Uma carga muito alta pode consumir tudo entre checagens. O cache do catálogo expira em até 15 segundos em condições normais; a reposição não limpa nem desliga o Redis. A operação SQL utiliza limites de espera por locks e tempo de execução; se a reposição falhar, o gerador registra o erro e interrompe a geração. Não habilite reposição automática em investigações de estoque ou compensação de reservas. Ela pode alterar evidências ou acrescentar contenção SQL. O comando administrativo não percorre o tracer do Catálogo e não representa uma compra.

Para consultar e repor manualmente (ideal com o tráfego parado):

```bash
python3 scripts/reset_stock.py --backend compose
python3 scripts/reset_stock.py --backend compose --apply

python3 scripts/reset_stock.py --backend k8s --context kind-kind-cluster
python3 scripts/reset_stock.py --backend k8s --context kind-kind-cluster --apply
```

Sem `--apply` apenas consulta. Com `--apply` repõe os SKUs abaixo de seus estoques originais, preservando excedentes. Pedidos, pagamentos, cotações, filas e etiquetas não são removidos. Mesmo com reposição, os dados de pedidos e cotações crescem ao longo do tempo. Use limites ou pare o tráfego após a aula; não há limpeza automática. Quando quiser recriar um ambiente, avalie os dados que deseja preservar antes de apagar volumes ou pods de banco.

## 5. Parâmetros

| Opção | Padrão / limites |
|---|---|
| `--url` | `http://127.0.0.1:8080`; apenas localhost/127.0.0.1, sem proxy nem redirects |
| `--mode` | `mixed`; `browse`, `full`, `mixed` |
| `--profile` | `low`; `low`, `normal`, `high` |
| `--rate` | perfil; 1–300 jornadas/min |
| `--conversion` | perfil; 0–100% no mixed |
| `--parallel` | perfil; 1–10 jornadas concorrentes |
| `--duration` | 300 segundos; 1–86400 |
| `--continuous` | desativado; exclusivo com duração explícita |
| `--max-checkouts` | 1000 tentativas; 0 desativa o limite |
| `--poll-timeout` | 20 segundos para acompanhamento do pedido |
| `--report-interval` | 10 segundos |
| `--auto-restock` | desligado; indisponível no browse |
| `--stock-min` | 20 unidades; abaixo do limiar, repõe ao original |
| `--restock-interval` | 30 segundos; mínimo 5 |
| `--backend` | obrigatório para reposição: `compose` ou `k8s` |
| `--context` | obrigatório para reposição no k8s |
| `--namespace` | `mercadoflux` |

Para outras portas locais, use `--url http://127.0.0.1:8081` com o port-forward correspondente. O script verifica se `/health` identifica `mercadoflux-web` antes de começar, mas isso não prova que todas as dependências estão saudáveis.

## 6. Interpretar os resultados

- `started` e `finished`: jornadas iniciadas e encerradas (incluem falhas e abandonos).
- `checkout_attempts` e `checkout_ok`: POSTs tentados e aceitos com ID válido; não significam expedição concluída.
- `fulfilled`: pedidos confirmados com rastreio; `fulfillment_timeout`: não confirmados dentro do intervalo de observação, não necessariamente falha definitiva.
- `no_stock`: jornada não encontrou SKU elegível no catálogo; falhas concorrentes de reserva também podem aparecer como HTTP 409 no checkout.
- `capacity_skipped`: jornadas não iniciadas porque todos os slots estavam ocupados.
- `http_status_by_stage`: códigos por etapa; 0 indica falha sem resposta HTTP. Erros de formato de resposta são registrados separadamente por etapa.
- `restocked_skus`: quantidade de SKUs repostos acumulada (não quantidade de unidades).

O gerador simula usuários pela API, não por um navegador: não produz dados de RUM, cliques ou Session Replay. Use a interface real para essas aulas. Para obter traces e runtime metrics, instrumente os serviços conforme o módulo de APM; o gerador não inclui tracer ou Agent. Os scripts `load_test.py` e `smoke_test.py` permanecem disponíveis para os casos específicos.

## 7. Validação

```bash
python3 -m unittest discover -s scripts -p 'test_traffic_generator.py' -v
```

Os testes usam um servidor HTTP local fictício e mocks para o acesso administrativo ao banco, não necessitam de Docker ou Kubernetes. Para validar o ambiente real, execute `smoke_test.py` com a aplicação em execução, consulte o estoque, rode uma sessão curta do gerador e confira os pedidos, a expedição e a reposição. `smoke_test.py` realiza uma compra real de laboratório e requer estoque disponível.
