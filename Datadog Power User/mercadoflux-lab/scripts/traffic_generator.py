#!/usr/bin/env python3
"""Gera jornadas HTTP contínuas exclusivamente no MercadoFlux local."""
import argparse
import collections
import concurrent.futures as futures
import json
import math
import random
import re
import signal
import threading
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from reset_stock import StockManager, add_backend_args

PROFILES = {'low': (10, 30, 3), 'normal': (60, 30, 5), 'high': (120, 50, 10)}
POSTAL_CODES = ('58000000', '58700000', '50000000', '01001000', '30140071', '70040010')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class RequestFailed(Exception):
    pass


class Stats:
    def __init__(self, cap):
        self.lock = threading.Lock()
        self.data = collections.Counter()
        self.codes = collections.Counter()
        self.cap = cap
        self.latency = 0.0
        self.last_error = ''

    def inc(self, key, amount=1):
        with self.lock:
            self.data[key] += amount

    def request(self, stage, status, elapsed):
        with self.lock:
            self.codes[f'{stage}:{status}'] += 1
            self.data['http_requests'] += 1
            self.latency += elapsed

    def error(self, message):
        with self.lock:
            self.last_error = message

    def claim_checkout(self):
        with self.lock:
            if self.cap and self.data['checkout_attempts'] >= self.cap:
                return False
            self.data['checkout_attempts'] += 1
            return True

    def capped(self):
        with self.lock:
            return bool(self.cap and self.data['checkout_attempts'] >= self.cap)

    def snapshot(self):
        with self.lock:
            return dict(self.data), dict(self.codes), round(self.latency / max(1, self.data['http_requests']), 3), self.last_error


class Client:
    def __init__(self, url, stats, stop):
        self.url = url
        self.stats = stats
        self.stop = stop
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def call(self, stage, path, payload=None, *, timeout=12):
        if self.stop.is_set():
            raise InterruptedError()
        body = None if payload is None else json.dumps(payload).encode()
        request = Request(self.url + path, data=body, headers={'Content-Type': 'application/json',
                          'User-Agent': 'MercadoFlux-TrafficGenerator/2.1', 'Accept': 'application/json'})
        start = time.monotonic()
        code = 0
        try:
            with self.opener.open(request, timeout=timeout) as res:
                code = res.status
                return json.load(res)
        except HTTPError as exc:
            code = exc.code
            with exc:
                detail = exc.read(240).decode(errors='replace')
            raise RequestFailed(f'{stage}: HTTP {code} {detail}') from exc
        except (URLError, OSError, ValueError) as exc:
            raise RequestFailed(f'{stage}: {exc}') from exc
        finally:
            self.stats.request(stage, code, time.monotonic() - start)


def validate_url(value):
    try:
        u = urlsplit(value)
        if (u.scheme != 'http' or u.hostname not in ('localhost', '127.0.0.1') or not u.port
                or u.username is not None or u.password is not None or u.path not in ('', '/')
                or u.query or u.fragment or u.netloc not in (f'localhost:{u.port}', f'127.0.0.1:{u.port}')):
            raise ValueError()
    except ValueError:
        raise argparse.ArgumentTypeError('Use http://localhost:PORTA ou http://127.0.0.1:PORTA') from None
    return value.rstrip('/')


def choose_products(products):
    eligible = [p for p in products if isinstance(p, dict) and isinstance(p.get('sku'), str)
                and re.fullmatch(r'[A-Z0-9-]{3,30}', p['sku']) and isinstance(p.get('stock'), int)
                and p['stock'] > 0 and isinstance(p.get('price_cents'), int) and p['price_cents'] > 0]
    unique = {p['sku']: p for p in eligible}
    eligible = list(unique.values())
    if not eligible:
        return [], 0
    selected = random.sample(eligible, min(len(eligible), random.choices([1, 2, 3], [80, 15, 5])[0]))
    items = [{'sku': p['sku'], 'quantity': random.randint(1, min(2, p['stock'])) if random.random() < .2 else 1}
             for p in selected]
    return items, sum(p['price_cents'] * i['quantity'] for p, i in zip(selected, items))


def journey(args, stats, stop):
    client = Client(args.url, stats, stop)
    stats.inc('started')
    stage = 'catalog'
    try:
        products = client.call(stage, '/api/products')
        if not isinstance(products, list):
            raise RequestFailed('Resposta do catálogo inválida')
        stats.inc('catalog_ok')
        buying = args.mode == 'full' or (args.mode == 'mixed' and random.random() < args.conversion / 100)
        quote_only = args.mode == 'mixed' and not buying and random.random() < .35
        if not (buying or quote_only):
            stats.inc('browse_only')
            return
        stats.inc('purchase_intent' if buying else 'quote_intent')
        items, amount = choose_products(products)
        if not items:
            stats.inc('no_stock')
            return
        if stop.wait(random.uniform(.1, .5)):
            return
        postal = random.choice(POSTAL_CODES)
        method = random.choices(['standard', 'express'], [75, 25])[0]
        stage = 'quote'
        client.call(stage, '/api/shipping/quote', {'sku': items[0]['sku'],
                    'quantity': sum(i['quantity'] for i in items), 'amount_cents': amount,
                    'postal_code': postal, 'shipping_method': method})
        stats.inc('quote_ok')
        if not buying:
            stats.inc('abandoned_after_quote')
            return
        if stop.wait(random.uniform(.1, .4)):
            return
        if not stats.claim_checkout():
            stats.inc('checkout_cap_skipped')
            return
        stage = 'checkout'
        order = client.call(stage, '/api/checkout', {'items': items, 'postal_code': postal,
                            'shipping_method': method, 'idempotency_key': str(uuid.uuid4())})
        if not isinstance(order, dict) or not re.fullmatch(r'[a-f0-9-]{36}', str(order.get('order_id', ''))):
            raise RequestFailed('Checkout sem order_id válido')
        stats.inc('checkout_ok')
        if order.get('status') == 'paid_not_queued':
            stats.inc('paid_not_queued')
            return
        stage = 'order'
        deadline = time.monotonic() + args.poll_timeout
        while not stop.is_set() and time.monotonic() < deadline:
            if stop.wait(min(1.5, max(0, deadline - time.monotonic()))):
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            result = client.call(stage, '/api/orders/' + order['order_id'], timeout=min(12, remaining))
            if not isinstance(result, dict):
                raise RequestFailed('Resposta do pedido inválida')
            if result.get('status') == 'fulfilled' and result.get('tracking_code'):
                stats.inc('fulfilled')
                return
            if result.get('status') in ('declined', 'payment_failed', 'paid_not_queued'):
                stats.inc('order_terminal_failure')
                return
        if not stop.is_set():
            stats.inc('fulfillment_timeout')
    except InterruptedError:
        pass
    except RequestFailed as exc:
        stats.inc(stage + '_errors')
        stats.error(str(exc))
    finally:
        stats.inc('finished')


def report(stats, start, *, final=False):
    data, codes, mean, error = stats.snapshot()
    elapsed = round(time.monotonic() - start, 1)
    if final:
        print('\nResumo final: ' + json.dumps({'elapsed_seconds': elapsed, 'mean_http_seconds': mean,
              'counts': data, 'http_status_by_stage': codes, 'last_error': error or None}, ensure_ascii=False, indent=2), flush=True)
    else:
        print(f'[{elapsed:7.1f}s] jornadas={data.get("started", 0)} | '
              f'checkout={data.get("checkout_ok", 0)}/{data.get("checkout_attempts", 0)} | '
              f'fulfilled={data.get("fulfilled", 0)} | sem estoque={data.get("no_stock", 0)} | '
              f'HTTP erros={sum(n for k,n in codes.items() if k.endswith(":0") or int(k.rsplit(":",1)[1]) >= 400)} | '
              f'puladas por concorrência={data.get("capacity_skipped", 0)} | reposições SKU={data.get("restocked_skus", 0)}', flush=True)
        if error:
            print(f'  Último erro: {error}', flush=True)


def restock_once(stock, args, stats):
    updated = stock.replenish(args.stock_min)
    stats.inc('restock_checks')
    stats.inc('restocked_skus', len(updated))
    if updated:
        print(f'[estoque] Reposto ao original: {updated}', flush=True)


def restock_loop(stock, args, stats, stop, done):
    while not done.wait(args.restock_interval):
        if stop.is_set():
            return
        try:
            restock_once(stock, args, stats)
        except (RuntimeError, ValueError, OSError) as exc:
            stats.inc('restock_errors')
            stats.error(str(exc))
            print(f'[estoque] Erro: {exc}. Interrompendo a geração para evitar esgotamento.', flush=True)
            stop.set()
            return


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--url', type=validate_url, default='http://127.0.0.1:8080')
    p.add_argument('--mode', choices=('browse', 'full', 'mixed'), default='mixed')
    p.add_argument('--profile', choices=PROFILES, default='low')
    p.add_argument('--rate', type=int, help='Jornadas iniciadas/minuto (meta)')
    p.add_argument('--conversion', type=float, help='Percentual de intenção de compra no modo mixed')
    p.add_argument('--parallel', type=int, help='Máximo de jornadas simultâneas')
    duration = p.add_mutually_exclusive_group()
    duration.add_argument('--duration', type=float, help='Duração em segundos (padrão 300)')
    duration.add_argument('--continuous', action='store_true', help='Sem limite de tempo; Ctrl+C para parar')
    p.add_argument('--max-checkouts', type=int, default=1000, help='Limite de tentativas de checkout; 0 = ilimitado')
    p.add_argument('--poll-timeout', type=float, default=20, help='Segundos máximos de acompanhamento por pedido')
    p.add_argument('--auto-restock', action='store_true', help='Reposição periódica, desligada por padrão')
    p.add_argument('--stock-min', type=int, default=20, help='Repor abaixo deste estoque (padrão 20)')
    p.add_argument('--restock-interval', type=float, default=30, help='Intervalo da reposição em segundos (padrão 30)')
    p.add_argument('--report-interval', type=float, default=10, help='Intervalo dos relatórios em segundos')
    add_backend_args(p)
    args = p.parse_args(argv)
    defaults = PROFILES[args.profile]
    for name, default in zip(('rate', 'conversion', 'parallel'), defaults):
        if getattr(args, name) is None:
            setattr(args, name, default)
    if not 1 <= args.rate <= 300 or not 0 <= args.conversion <= 100 or not 1 <= args.parallel <= 10:
        p.error('Limites: rate 1..300, conversion 0..100, parallel 1..10')
    if not 0 <= args.max_checkouts <= 100000:
        p.error('max-checkouts deve estar entre 0 e 100000')
    if args.duration is None:
        args.duration = 300
    for name, lo, hi in [('duration', 1, 86400), ('poll_timeout', 1, 120), ('restock_interval', 5, 3600), ('report_interval', 1, 3600)]:
        value = getattr(args, name)
        if not math.isfinite(value) or not lo <= value <= hi:
            p.error(f'--{name.replace("_", "-")} deve estar entre {lo} e {hi}')
    if not 1 <= args.stock_min <= 10000:
        p.error('stock-min deve estar entre 1 e 10000')
    if args.auto_restock and (not args.backend or (args.backend == 'k8s' and not args.context)):
        p.error('--auto-restock exige --backend compose ou --backend k8s --context NOME')
    if args.auto_restock and args.mode == 'browse':
        p.error('O modo browse não consome estoque; remova --auto-restock')
    return args


def run(args):
    stats = Stats(args.max_checkouts)
    stop, done = threading.Event(), threading.Event()
    # Sinais apenas solicitam interrupção, sem abandonar futures ou operações em execução.
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    stock = None
    try:
        health = Client(args.url, Stats(0), stop).call('health', '/health')
        if not isinstance(health, dict) or health.get('service') != 'mercadoflux-web' or health.get('status') != 'ok':
            raise RuntimeError('O endpoint /health não identificou MercadoFlux Web')
        if args.auto_restock:
            stock = StockManager(args.backend, args.context, args.namespace)
            stock.status()  # valida migração e existência dos produtos originais
            if not stop.is_set():
                restock_once(stock, args, stats)
    except InterruptedError:
        return 130
    except (RequestFailed, RuntimeError, ValueError, OSError) as exc:
        print(f'Falha na inicialização: {exc}', flush=True)
        return 1
    if stop.is_set():
        return 130
    print(f'MercadoFlux | {args.mode} | meta={args.rate}/min | intenção de compra='
          f'{0 if args.mode == "browse" else 100 if args.mode == "full" else args.conversion}% | '
          f'concorrência={args.parallel} | duração={"contínua" if args.continuous else str(args.duration)+"s"} | '
          f'limite checkout={args.max_checkouts or "ilimitado"} | reposição={stock.target if stock else "off"}', flush=True)
    print('Ctrl+C para parar. Pedidos e cotações são gravados no laboratório.', flush=True)
    start = time.monotonic()
    deadline = float('inf') if args.continuous else start + args.duration
    period = 60 / args.rate
    next_start, next_report = start, start + args.report_interval
    thread = None
    if stock:
        thread = threading.Thread(target=restock_loop, args=(stock, args, stats, stop, done), daemon=True)
        thread.start()
    try:
        with futures.ThreadPoolExecutor(max_workers=args.parallel) as pool:
            active = set()
            while not stop.is_set() and not stats.capped() and time.monotonic() < deadline:
                now = time.monotonic()
                for completed in tuple(active):
                    if completed.done():
                        active.remove(completed)
                        completed.result()
                if now >= next_start:
                    # Sem fila de espera e sem rajadas para compensar atrasos.
                    if len(active) < args.parallel:
                        active.add(pool.submit(journey, args, stats, stop))
                    else:
                        stats.inc('capacity_skipped')
                    next_start = now + period
                if now >= next_report:
                    report(stats, start)
                    next_report = now + args.report_interval
                stop.wait(max(0, min(.1, next_start - time.monotonic(), deadline - time.monotonic())))
            reason = 'interrompido' if stop.is_set() else 'limite de checkouts' if stats.capped() else 'duração atingida'
            print(f'Encerrando novas jornadas: {reason}. Aguardando requisições ativas.', flush=True)
            # Em término normal, as jornadas ativas podem finalizar e acompanhar seus pedidos.
            for pending in futures.as_completed(active):
                pending.result()
    finally:
        done.set()
        if thread:
            thread.join()
        report(stats, start, final=True)
    return 1 if stats.snapshot()[0].get('restock_errors') else 0


if __name__ == '__main__':
    raise SystemExit(run(parse_args()))
