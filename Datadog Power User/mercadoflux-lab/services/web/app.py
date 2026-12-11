import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from logging_setup import event_logger

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import Counter, Histogram, make_asgi_app
from pydantic import BaseModel, Field

CATALOG = os.getenv('CATALOG_URL', 'http://catalog:8001')
ORDERS = os.getenv('ORDERS_URL', 'http://orders:8002')
PAYMENT = os.getenv('PAYMENT_URL', 'http://payment:8003')
WORKER = os.getenv('WORKER_URL', 'http://worker:8005')
SHIPPING = os.getenv('SHIPPING_URL', 'http://shipping:8006')
ROOT = Path(__file__).resolve().parent
TOKEN = os.getenv('LAB_TOKEN', 'local-lab-token')
requests_total = Counter('mercadoflux_web_http_requests_total', 'Requisicoes HTTP', ['method', 'path', 'status'])
requests_duration = Histogram('mercadoflux_web_http_duration_seconds', 'Latencia HTTP', ['path'])
checkout_total = Counter('mercadoflux_checkout_total', 'Resultados de checkout', ['result'])
faults = {'frontend_error': False}


log = event_logger('mercadoflux-web')


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.client = httpx.AsyncClient(timeout=httpx.Timeout(4.0, connect=2.0))
    yield
    await app.state.client.aclose()


app = FastAPI(title='MercadoFlux Lab', lifespan=lifespan)
app.mount('/metrics', make_asgi_app())
app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')


@app.middleware('http')
async def monitor(req: Request, call_next):
    start = time.monotonic()
    try:
        res = await call_next(req)
        status = res.status_code
        return res
    except Exception:
        status = 500
        raise
    finally:
        path = req.url.path if not req.url.path.startswith('/api/orders/') else '/api/orders/{id}'
        if not path.startswith('/metrics'):
            requests_total.labels(req.method, path, str(status)).inc()
            requests_duration.labels(path).observe(time.monotonic() - start)


async def call(req, method, base, path, **kwargs):
    try:
        response = await req.app.state.client.request(method, base + path, **kwargs)
        if response.status_code >= 400:
            detail = response.text[:500]
            try:
                detail = response.json()
            except ValueError:
                pass
            raise HTTPException(response.status_code, detail=detail)
        return response.json()
    except httpx.TimeoutException:
        log('error', 'dependency_timeout', upstream=base, path=path)
        raise HTTPException(504, 'Tempo limite na dependência')
    except httpx.RequestError as err:
        log('error', 'dependency_unavailable', upstream=base, error=type(err).__name__)
        raise HTTPException(502, 'Dependência indisponível')


@app.get('/health')
async def health():
    return {'status': 'ok', 'service': 'mercadoflux-web'}


@app.get('/api/products')
async def products(req: Request):
    if faults['frontend_error']:
        log('error', 'frontend_config_error', reason='Injected failure')
        raise HTTPException(500, 'Erro de configuração do BFF (laboratório)')
    return await call(req, 'GET', CATALOG, '/products')


class CheckoutItem(BaseModel):
    sku: str = Field(pattern=r'^[A-Z0-9-]+$', max_length=30)
    quantity: int = Field(ge=1, le=5)

class Checkout(BaseModel):
    sku: str | None = Field(default=None, max_length=30)
    quantity: int | None = Field(default=None, ge=1, le=5)
    items: list[CheckoutItem] | None = None
    postal_code: str = Field(default='58000000', pattern=r'^[0-9]{8}$')
    shipping_method: str = Field(default='standard', pattern=r'^(standard|express)$')
    idempotency_key: str = Field(min_length=8, max_length=100)

class ShippingQuote(BaseModel):
    sku: str = Field(pattern=r'^[A-Z0-9-]+$', max_length=30)
    quantity: int = Field(ge=1, le=30)
    amount_cents: int = Field(gt=0)
    postal_code: str = Field(pattern=r'^[0-9]{8}$')
    shipping_method: str = Field(pattern=r'^(standard|express)$')

@app.post('/api/shipping/quote')
async def shipping_quote(req: Request, body: ShippingQuote):
    # Preview only; checkout recalculates the definitive amount from the catalog.
    return await call(req, 'POST', SHIPPING, '/quotes', json=body.model_dump())



@app.post('/api/checkout')
async def checkout(req: Request, body: Checkout):
    log('info', 'checkout_started', item_count=len(body.items or []) or 1)
    try:
        output = await call(req, 'POST', ORDERS, '/checkout', json=body.model_dump())
        checkout_total.labels('success').inc()
        log('info', 'checkout_completed', order_id=output.get('order_id'), status=output.get('status'))
        return output
    except HTTPException as err:
        checkout_total.labels('failed').inc()
        log('error', 'checkout_failed', http_status=err.status_code)
        raise


@app.get('/api/orders/{order_id}')
async def get_order(req: Request, order_id: str):
    if len(order_id) > 80:
        raise HTTPException(400, 'ID invalido')
    return await call(req, 'GET', ORDERS, '/orders/' + order_id)


SCENARIOS = {
    'frontend_error': ('web', 'Falha HTTP 500 no BFF'),
    'catalog_latency': ('catalog', 'Consulta SQL lenta na vitrine'),
    'cache_bypass': ('catalog', 'Redis ignorado; carga no banco'),
    'redis_failure': ('catalog', 'Redis indisponível simulado por falha real de conexão'),
    'inventory_lock': ('catalog', 'Contenção de lock no estoque'),
    'inventory_error': ('catalog', 'Falha HTTP na reserva de estoque'),
    'orders_slow_db': ('orders', 'Pool PostgreSQL saturado por pg_sleep'),
    'queue_publish_fail': ('orders', 'Evento de entrega não publicado'),
    'skip_compensation': ('orders', 'Falha na compensação de estoque'),
    'payment_latency': ('payment', 'Latência elevada do processador de pagamentos'),
    'payment_error': ('payment', 'Processador retorna HTTP 503'),
    'payment_decline': ('payment', 'Processador recusa pagamentos'),
    'worker_paused': ('worker', 'Consumidor parado e fila acumulando'),
    'worker_poison': ('worker', 'Mensagem enviada para Dead Letter Queue'),
    'shipping_latency': ('shipping', 'Transportadora lenta: timeout no checkout'),
    'shipping_error': ('shipping', 'Gateway de frete retorna HTTP 503'),
    'shipping_db_slow': ('shipping', 'Query lenta no PostgreSQL do .NET'),
    'shipping_rate_limit': ('shipping', 'Transportadora devolve HTTP 429'),
    'shipping_label_error': ('shipping', 'Etiqueta indisponível: mensagem vai para DLQ'),
}
TARGETS = {'catalog': CATALOG, 'orders': ORDERS, 'payment': PAYMENT, 'worker': WORKER, 'shipping': SHIPPING}


@app.get('/api/labs')
async def lab_scenarios():
    return [{'id': key, 'service': target, 'title': title} for key, (target, title) in SCENARIOS.items()]


@app.post('/api/labs/{name}/{state}')
async def set_fault(req: Request, name: str, state: str, x_lab_token: str = Header(default='')):
    if x_lab_token != TOKEN:
        raise HTTPException(403, 'X-Lab-Token incorreto')
    if name not in SCENARIOS or state not in ('on', 'off'):
        raise HTTPException(404, 'Cenário desconhecido')
    target, _ = SCENARIOS[name]
    enabled = state == 'on'
    if target == 'web':
        faults[name] = enabled
        return {'scenario': name, 'enabled': enabled}
    result = await call(req, 'POST', TARGETS[target], '/__lab/faults',
                        json={'name': name, 'enabled': enabled}, headers={'X-Lab-Token': TOKEN})
    log('warn', 'chaos_toggled', scenario=name, enabled=enabled)
    return result


@app.get('/', response_class=HTMLResponse)
async def index():
    template = (ROOT / 'templates' / 'store.html').read_text(encoding='utf-8')
    rum_token = os.getenv('RUM_CLIENT_TOKEN', '')
    rum_id = os.getenv('RUM_APPLICATION_ID', '')
    if rum_token and rum_id:
        # Optional native Datadog Browser SDK, intentionally OFF at startup.
        options = json.dumps({'clientToken': rum_token, 'applicationId': rum_id,
                              'site': os.getenv('RUM_SITE', 'datadoghq.com')})
        rum = """<script src="https://www.datadoghq-browser-agent.com/us1/v6/datadog-rum.js"></script>
<script>if(window.DD_RUM){const c=RUM_CONFIG;window.DD_RUM.init({...c,
service:'mercadoflux-browser',env:'lab',version:'2.0.0',
allowedTracingUrls:[{match:window.location.origin,propagatorTypes:['datadog']}],
sessionSampleRate:100,sessionReplaySampleRate:100,trackResources:true,
trackUserInteractions:true,defaultPrivacyLevel:'mask-user-input'});}</script>""".replace('RUM_CONFIG', options)
        return template.replace('<!-- RUM OPTIONAL -->', rum)
    return template


@app.get('/laboratorio', response_class=HTMLResponse)
async def lab_page():
    return (ROOT / 'templates' / 'lab.html').read_text(encoding='utf-8')
