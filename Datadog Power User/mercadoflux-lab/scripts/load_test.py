#!/usr/bin/env python3
"""Geração de carga didática. Somente para o laboratório local configurado."""
import argparse
import json
import random
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

p = argparse.ArgumentParser(description='Gera compras fictícias concorrentes no MercadoFlux')
p.add_argument('--url', default='http://127.0.0.1:8080')
p.add_argument('--total', type=int, default=20)
p.add_argument('--parallel', type=int, default=5)
p.add_argument('--sku', default='BOOK-001')
p.add_argument('--same-idempotency-key', action='store_true', help='Simula repetição da mesma requisição')
args = p.parse_args()
if not 1 <= args.total <= 1000 or not 1 <= args.parallel <= 50:
    p.error('Limites didáticos: total 1..1000, parallel 1..50')
if not (args.url.startswith('http://127.0.0.1:') or args.url.startswith('http://localhost:')):
    p.error('Por segurança, este script só gera carga no localhost. Faça port-forward para Kubernetes.')

shared_key = str(uuid.uuid4())
def one(index):
    payload = {'sku':args.sku,'quantity':1,'idempotency_key':shared_key if args.same_idempotency_key else str(uuid.uuid4())}
    request = Request(args.url.rstrip('/') + '/api/checkout', data=json.dumps(payload).encode(),
                      headers={'Content-Type':'application/json'}, method='POST')
    start = time.monotonic()
    try:
        with urlopen(request, timeout=10) as response:
            raw = json.load(response)
            return response.status, round(time.monotonic()-start,3), raw.get('order_id','')
    except HTTPError as e:
        return e.code, round(time.monotonic()-start,3), e.read(180).decode(errors='replace')
    except (URLError,TimeoutError) as e:
        return 0, round(time.monotonic()-start,3), str(e)

started = time.monotonic()
with ThreadPoolExecutor(max_workers=args.parallel) as ex:
    futures = [ex.submit(one, i) for i in range(args.total)]
    results = [x.result() for x in as_completed(futures)]
status_counts={}
for status,_,_ in results: status_counts[status]=status_counts.get(status,0)+1
print(json.dumps({'total':args.total,'parallel':args.parallel,'status_counts':status_counts,
                  'mean_seconds':round(sum(r[1] for r in results)/len(results),3),
                  'max_seconds':max(r[1] for r in results),
                  'wall_seconds':round(time.monotonic()-started,3)},indent=2))
print('Amostra:')
for status,seconds,msg in results[:min(10,len(results))]: print(f'{status:3} {seconds:6.2f}s {msg[:90]}')
