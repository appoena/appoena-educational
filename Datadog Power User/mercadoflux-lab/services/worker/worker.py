"""Consumidor assíncrono. Instrumentação APM será adicionada nas aulas."""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging_setup import configure_logging, event_logger

import pika
import requests
import psycopg2
from prometheus_client import Counter, Gauge, start_http_server

SERVICE = 'mercadoflux-worker'
TOKEN = os.getenv('LAB_TOKEN', 'local-lab-token')
FAULTS = {'worker_paused': False, 'worker_poison': False}
LOCK = threading.Lock()
processed = Counter('mercadoflux_worker_processed_total', 'Mensagens processadas', ['result'])
backlog = Gauge('mercadoflux_worker_queue_messages', 'Mensagens na fila (amostra)')

configure_logging()
log = event_logger(SERVICE)


def fault(name):
    with LOCK:
        return FAULTS.get(name, False)


class Handler(BaseHTTPRequestHandler):
    def send(self, status, data):
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == '/health':
            self.send(200, {'status': 'ok', 'service': SERVICE})
        else:
            self.send(404, {'error': 'Not found'})

    def do_POST(self):
        if self.path != '/__lab/faults':
            return self.send(404, {'error': 'Not found'})
        if self.headers.get('X-Lab-Token') != TOKEN:
            return self.send(403, {'error': 'Access denied'})
        try:
            size = min(int(self.headers.get('Content-Length', '0')), 2000)
            data = json.loads(self.rfile.read(size))
            name, enabled = data.get('name'), data.get('enabled')
            if name not in FAULTS or not isinstance(enabled, bool):
                return self.send(404, {'error': 'Unknown scenario'})
            with LOCK:
                FAULTS[name] = enabled
            log('warn', 'fault_toggled', fault=name, enabled=enabled)
            self.send(200, {'scenario': name, 'enabled': enabled})
        except (ValueError, TypeError):
            self.send(400, {'error': 'Bad JSON'})

    def log_message(self, *args):
        pass


def connect_db():
    return psycopg2.connect(host=os.getenv('PG_HOST', 'postgres'), port=5432,
                            user=os.getenv('PG_USER', 'lab'), password=os.getenv('PG_PASSWORD', 'labpass'),
                            dbname='ordersdb', connect_timeout=3)


def handle_message(body, headers):
    # O aluno instrumentará o consumidor e a propagação AMQP durante o curso.
    # Headers ainda são recebidos, mas o baseline não usa nenhum tracer.
    order_id = None
    try:
        data = json.loads(body)
        order_id = data['order_id']
        log('info', 'fulfillment_received', order_id=order_id)
        if fault('worker_poison'):
            raise RuntimeError('Falha de parsing de etiqueta de envio (cenário de laboratório)')
        conn = connect_db()
        try:
            with conn.cursor() as cursor:
                cursor.execute('SELECT sku,postal_code,shipping_method FROM orders WHERE id=%s', (order_id,))
                record=cursor.fetchone()
                if record is None:
                    raise RuntimeError('Pedido não encontrado')
                sku,postal_code,shipping_method=record
                response = requests.post(os.getenv('SHIPPING_URL','http://shipping:8006')+'/shipments',
                    json={'order_id':order_id,'sku':sku,'postal_code':postal_code,'shipping_method':shipping_method},timeout=2.0)
                response.raise_for_status()
                tracking=response.json()['tracking_code']
                cursor.execute("UPDATE orders SET status='fulfilled',tracking_code=%s,updated_at=now() WHERE id=%s",(tracking,order_id))
            conn.commit()
            log('info','shipping_label_registered',order_id=order_id,tracking_code=tracking)
        finally:
            conn.close()
        processed.labels('success').inc()
        log('info', 'order_fulfilled', order_id=order_id)
        return True
    except Exception as exc:
        processed.labels('dead_letter').inc()
        log('error', 'fulfillment_failed_to_dlq', order_id=order_id, reason=str(exc))
        return False


def main():
    start_http_server(9091)
    threading.Thread(target=lambda: ThreadingHTTPServer(('0.0.0.0', 8005), Handler).serve_forever(), daemon=True).start()
    while True:
        try:
            parameters = pika.URLParameters(os.getenv('RABBITMQ_URL', 'amqp://lab:labpass@rabbitmq:5672/'))
            conn = pika.BlockingConnection(parameters)
            channel = conn.channel()
            channel.queue_declare(queue='fulfillment.dead', durable=True)
            channel.queue_declare(queue='fulfillment', durable=True, arguments={
                'x-dead-letter-exchange': '', 'x-dead-letter-routing-key': 'fulfillment.dead'})
            channel.basic_qos(prefetch_count=1)
            log('info', 'worker_connected')
            while conn.is_open:
                if fault('worker_paused'):
                    time.sleep(1)
                    conn.process_data_events(time_limit=0)
                    continue
                method, properties, body = channel.basic_get('fulfillment', auto_ack=False)
                if method is None:
                    time.sleep(0.35)
                    conn.process_data_events(time_limit=0)
                    continue
                backlog.set(method.message_count)
                success = handle_message(body, properties.headers or {})
                if success:
                    channel.basic_ack(delivery_tag=method.delivery_tag)
                else:
                    channel.basic_reject(delivery_tag=method.delivery_tag, requeue=False)
        except Exception as exc:
            log('error', 'worker_connection_failed', reason=str(exc))
            time.sleep(2)


if __name__ == '__main__':
    main()
