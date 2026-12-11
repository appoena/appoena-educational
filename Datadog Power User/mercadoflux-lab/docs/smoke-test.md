# MercadoFlux — Validação ponta a ponta (`smoke_test.py`)

Um smoke test é uma verificação rápida das funcionalidades essenciais de uma aplicação. No MercadoFlux, o script `scripts/smoke_test.py` executa uma jornada controlada, desde a consulta do catálogo até a confirmação da expedição de um pedido fictício.

Seu objetivo é verificar se o laboratório está operacional antes de iniciar as aulas de Datadog APM ou depois de mudanças no ambiente.

## 1. Quando utilizar

- Depois de subir a aplicação com Docker Compose.
- Depois de implantar a aplicação em Kubernetes (por exemplo, com [kind-up.sh](kind-up.md)).
- Depois de configurar ou alterar a instrumentação de APM.
- Antes de iniciar um teste de carga ou o gerador contínuo de tráfego.

O smoke test verifica o funcionamento da jornada da aplicação. Ele não comprova, sozinho, que o Agent ou os tracers estão enviando telemetria ao Datadog.

## 2. Pré-requisitos

- Python 3, sem necessidade de instalar bibliotecas externas.
- MercadoFlux em execução e migração do banco concluída.
- Produto `BOOK-001` com estoque disponível.
- Acesso HTTP local à aplicação. Mantenha os cenários de falhas desligados para uma validação normal.

### Docker Compose

```bash
docker compose up -d
```

### Kubernetes (kind)

Em um terminal, mantenha o port-forward aberto:

```bash
kubectl --context kind-mercadoflux-lab -n mercadoflux port-forward svc/web 8080:8000
```

Substitua o contexto pelo nome do seu ambiente. Em outro terminal, execute o script na raiz do projeto.

## 3. Como executar

```bash
python3 scripts/smoke_test.py
```

O endereço padrão é `http://127.0.0.1:8080`. Caso esteja utilizando outra porta, informe o endereço como argumento posicional:

```bash
python3 scripts/smoke_test.py http://127.0.0.1:8081
```

**Importante:** este script não utiliza `--url` nem possui uma interface `--help` implementada. Ele lê diretamente o primeiro argumento como endereço. Utilize somente contra o laboratório, pois cria um pedido real dentro do simulador.

## 4. O que o script valida?

| Etapa | Requisição | Validação |
| --- | --- | --- |
| 1. Health | `GET /health` | Obtém e exibe a resposta JSON do Web. |
| 2. Catálogo | `GET /api/products` | Confirma que há pelo menos 12 produtos; há também uma verificação inicial de pelo menos 4. |
| 3. Frete | `POST /api/shipping/quote` | Solicita uma cotação ao Shipping (.NET) e verifica que o valor retornado é maior ou igual a zero. |
| 4. Checkout | `POST /api/checkout` | Cria uma compra de uma unidade do `BOOK-001`, com uma chave de idempotência única, e obtém o ID do pedido. |
| 5. Expedição | `GET /api/orders/<order_id>` | Consulta o pedido até encontrar `fulfilled` e confirma a presença do código de rastreamento. |

A cotação de frete usa o produto `BOOK-001`, quantidade 1, valor de 8.900 centavos, CEP `58000000` e entrega `standard`. O checkout utiliza a API real, que recalcula os valores necessários à compra.

O endpoint `/health` do Web não é uma checagem completa de todas as dependências. As etapas posteriores exercitam o fluxo de negócio e ampliam a confiança no ambiente.

### Processamento assíncrono

A criação do pedido e sua expedição são etapas diferentes. Depois de receber a resposta do checkout, o script consulta o pedido até 20 vezes, com pausas de um segundo quando ainda não está concluído. Cada consulta GET possui timeout de 12 segundos; a cotação e o checkout usam, respectivamente, 15 e 20 segundos nas operações HTTP.

Portanto, não existe uma garantia de que o script inteiro termine em 20 segundos: o tempo das requisições também influencia a duração total.

## 5. Interpretando a saída

Exemplo ilustrativo de uma execução bem-sucedida (IDs e valores fictícios):

```text
1. Health: {'status': 'ok', 'service': 'mercadoflux-web'}
2. Produtos: 12
3. Frete .NET: 1590 centavos
4. Pedido criado: 12345678-1234-4234-8234-123456789abc
5. Expedição .NET confirmada: MF-EXEMPLO
PASSOU: HTTP + PostgreSQL + Redis + Java + RabbitMQ + worker
```

A mensagem `PASSOU` é emitida depois que o pedido chega ao estado `fulfilled` e possui código de rastreamento. Isso indica que a jornada testada passou pelas etapas necessárias ao seu processamento. Não significa que todas as funcionalidades, dependências isoladas ou cenários de erro foram testados. Por exemplo, uma consulta ao catálogo pode ser atendida pelo cache.

Execute o Python normalmente, sem a opção `-O`, pois algumas validações do script utilizam `assert`.

## 6. Problemas comuns

| Sintoma | Possível causa ou ação |
| --- | --- |
| Conexão recusada ou timeout | Confirme se o Web está em execução e se o port-forward está ativo. |
| `Catálogo não inicializado` | Menos de quatro produtos; confira o banco e a inicialização. |
| `Novos produtos ausentes: confira db-migrate` | Catálogo com menos de 12 produtos; confira a migração. |
| HTTP 409 no checkout | Estoque insuficiente ou outra falha de reserva; consulte o estoque. |
| HTTP 5xx | Verifique logs e disponibilidade dos serviços envolvidos. |
| `Pedido não passou para fulfilled` | Consulte o status do pedido e verifique Worker, RabbitMQ, Shipping e as dependências. Um atraso não prova que a expedição nunca será concluída. |
| `A etiqueta deveria ter sido gerada pelo .NET` | O pedido está `fulfilled`, mas não apresenta código de rastreamento. |

Erros HTTP e de conexão não são tratados com mensagens personalizadas pelo script: o Python pode exibir um traceback e terminar com código de saída diferente de zero. O número da última etapa impressa ajuda a identificar onde a validação parou.

Exemplos de diagnóstico:

```bash
# Docker Compose
docker compose ps
docker compose logs --tail=50 worker shipping

# Kubernetes
kubectl --context kind-mercadoflux-lab -n mercadoflux get pods
kubectl --context kind-mercadoflux-lab -n mercadoflux logs job/db-migrate
kubectl --context kind-mercadoflux-lab -n mercadoflux logs deployment/worker --tail=50
```

## 7. O smoke test altera dados?

Sim. Quando o checkout é processado com sucesso, uma unidade do `BOOK-001` é reservada e a aplicação cria os registros de negócio correspondentes. Cada execução utiliza uma nova chave de idempotência. Mesmo que uma verificação posterior falhe, o pedido pode já ter sido criado. O script não desfaz automaticamente a compra nem repõe estoque.

Se for necessário consultar ou restaurar o estoque:

```bash
# Docker Compose
python3 scripts/reset_stock.py --backend compose
python3 scripts/reset_stock.py --backend compose --apply

# Kubernetes
python3 scripts/reset_stock.py --backend k8s --context kind-mercadoflux-lab
python3 scripts/reset_stock.py --backend k8s --context kind-mercadoflux-lab --apply
```

A reposição não exclui os pedidos já registrados. Use `--apply` somente quando quiser alterar o estoque.

## 8. Utilização com Datadog APM

Depois de instrumentar os serviços, execute o smoke test e confirme o resultado funcional. Em seguida, procure as requisições de checkout e consulta de pedido no Trace Explorer e examine a comunicação entre os serviços instrumentados. O ID impresso pode ajudar a localizar logs que incluam `order_id`, quando essa informação estiver disponível.

A ausência de um trace no Trace Explorer não implica necessariamente falha da aplicação: instrumentação, amostragem, filtros de retenção e intervalo de consulta devem ser considerados. O smoke test também não gera sessões de navegador/RUM.

Para produzir mais telemetria após a validação, utilize [load_test.py](load-test.md) para lotes de compras ou [traffic_generator.py](gerador-de-trafego.md) para tráfego contínuo e diversificado.
