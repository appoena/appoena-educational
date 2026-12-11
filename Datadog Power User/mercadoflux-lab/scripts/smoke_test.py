#!/usr/bin/env python3
"""Valida o fluxo ponta-a-ponta depois de Docker/K8s estarem ativos."""
import json
import sys
import time
import uuid
from urllib.request import urlopen, Request

root = (sys.argv[1] if len(sys.argv)>1 else 'http://127.0.0.1:8080').rstrip('/')
def get(path):
    with urlopen(root+path,timeout=12) as response: return json.load(response)
print('1. Health:',get('/health'))
products = get('/api/products')
assert len(products) >= 4, 'Catálogo não inicializado'
assert len(products) >= 12, 'Novos produtos ausentes: confira db-migrate'
print('2. Produtos:', len(products))
shipping_payload={'sku':'BOOK-001','quantity':1,'amount_cents':8900,'postal_code':'58000000','shipping_method':'standard'}
shipping_req=Request(root+'/api/shipping/quote',data=json.dumps(shipping_payload).encode(),headers={'Content-Type':'application/json'},method='POST')
with urlopen(shipping_req,timeout=15) as response: quote=json.load(response)
assert quote['shipping_cents']>=0
print('3. Frete .NET:',quote['shipping_cents'],'centavos')
payload = {'sku':'BOOK-001','quantity':1,'idempotency_key':str(uuid.uuid4())}
req=Request(root+'/api/checkout',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'},method='POST')
with urlopen(req,timeout=20) as response: purchase=json.load(response)
order_id=purchase['order_id']
print('4. Pedido criado:',order_id)
for i in range(20):
    order=get('/api/orders/'+order_id)
    if order['status']=='fulfilled':
        assert order['tracking_code'], 'A etiqueta deveria ter sido gerada pelo .NET'
        print('5. Expedição .NET confirmada:',order['tracking_code'])
        print('PASSOU: HTTP + PostgreSQL + Redis + Java + RabbitMQ + worker')
        break
    time.sleep(1)
else:
    raise AssertionError('Pedido não passou para fulfilled. Status atual: '+order['status'])
