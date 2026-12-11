const express = require('express');
const axios = require('axios');
const pg = require('pg');
const amqp = require('amqplib');
const crypto = require('node:crypto');
const prom = require('prom-client');
const pino = require('pino');
const logger = pino({
  base: { application: 'mercadoflux-orders' },
  timestamp: () => `,"timestamp":${JSON.stringify(new Date().toISOString())}`,
  messageKey: 'message',
  formatters: { level: label => ({ level: label }) }
});

const app = express();
app.use(express.json({ limit: '10kb' }));
const pool = new pg.Pool({
  host: process.env.PG_HOST || 'postgres', port: 5432,
  user: process.env.PG_USER || 'lab', password: process.env.PG_PASSWORD || 'labpass',
  database: 'ordersdb', max: 3, connectionTimeoutMillis: 2500
});
const catalog = process.env.CATALOG_URL || 'http://catalog:8001';
const payment = process.env.PAYMENT_URL || 'http://payment:8003';
const shipping = process.env.SHIPPING_URL || 'http://shipping:8006';
const token = process.env.LAB_TOKEN || 'local-lab-token';
const faults = { orders_slow_db:false, queue_publish_fail:false, skip_compensation:false };
const failureCounter = new prom.Counter({name:'mercadoflux_order_results_total',help:'Pedidos por resultado',labelNames:['result']});
const duration = new prom.Histogram({name:'mercadoflux_orders_http_seconds',help:'Latencia de HTTP',labelNames:['route','method','status']});
prom.collectDefaultMetrics({prefix:'mercadoflux_orders_runtime_'});
let channel = null;

function log(level, event, extra = {}) {
  logger[level]({ ...extra, event }, event);
}
function errorMsg(err) { return err.response ? `upstream HTTP ${err.response.status}` : err.code || err.message; }
function respondFailure(res, status, text, code = 'CHECKOUT_ERROR') { return res.status(status).json({error:text,code}); }

app.use((req,res,next) => {
  const start = process.hrtime.bigint();
  res.on('finish', () => duration.labels(req.route?.path || req.path,req.method,String(res.statusCode)).observe(Number(process.hrtime.bigint()-start)/1e9));
  next();
});

app.get('/health', async(req,res) => {
  try { await pool.query('SELECT 1'); return res.json({status:channel?'ok':'degraded',service:'mercadoflux-orders'}); }
  catch(e) {return res.status(503).json({error:e.message});}
});
app.get('/metrics', async(req,res) => {res.set('Content-Type', prom.register.contentType);res.send(await prom.register.metrics());});
app.post('/__lab/faults',(req,res) => {
  if(req.get('X-Lab-Token') !== token) return res.status(403).json({error:'Access denied'});
  const {name,enabled}=req.body||{};
  if(!Object.hasOwn(faults,name) || typeof enabled!=='boolean')return res.status(404).json({error:'Unknown scenario'});
  faults[name]=enabled;log('warn','fault_toggled',{fault:name,enabled});res.json({scenario:name,enabled});
});

async function saveOrder(order,status) {
  if(faults.orders_slow_db) await pool.query('SELECT pg_sleep(3)');
  const conn = await pool.connect();
  try {
    await conn.query('BEGIN');
    await conn.query(`INSERT INTO orders(id,idempotency_key,sku,quantity,amount_cents,status,shipping_cents,shipping_method,postal_code)
       VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT(idempotency_key) DO NOTHING`,
      [order.id,order.idempotency_key,order.sku,order.quantity,order.amount_cents,status,
       order.shipping_cents,order.shipping_method,order.postal_code]);
    for(const item of order.items) {
      await conn.query('INSERT INTO order_items(order_id,sku,quantity,unit_price_cents) VALUES($1,$2,$3,$4) ON CONFLICT(order_id,sku) DO NOTHING',
        [order.id,item.sku,item.quantity,item.unit_price_cents]);
    }
    await conn.query('COMMIT');
  } catch(e) { await conn.query('ROLLBACK'); throw e; }
  finally {conn.release();}
}
async function updateStatus(id,status){await pool.query("UPDATE orders SET status=$2,updated_at=now() WHERE id=$1 AND status='paid'",[id,status]);}
async function compensate(sku,quantity){
  if(faults.skip_compensation){log('error','stock_compensation_skipped',{sku});return;}
  try{await axios.post(`${catalog}/inventory/release`,{sku,quantity},{timeout:2000});log('info','stock_released',{sku,quantity});}
  catch(e){log('error','stock_compensation_failed',{reason:errorMsg(e),sku});}
}
app.get('/orders/:id',async(req,res)=>{
  if(!/^[a-f0-9-]{36}$/.test(req.params.id)) return res.status(400).json({error:'Invalid ID'});
  try {
    const {rows}=await pool.query('SELECT id,sku,quantity,amount_cents,shipping_cents,shipping_method,postal_code,tracking_code,status,created_at,updated_at FROM orders WHERE id=$1',[req.params.id]);
    if(!rows[0]) return res.status(404).json({error:'Order not found'});
    const items=await pool.query('SELECT sku,quantity,unit_price_cents FROM order_items WHERE order_id=$1 ORDER BY sku',[req.params.id]);
    return res.json({...rows[0],items:items.rows});
  } catch(e) {log('error','order_lookup_failed',{reason:errorMsg(e)});return res.status(503).json({error:'Database unavailable'});}
});
app.post('/checkout', async(req,res)=>{
  const input=req.body||{};
  const {idempotency_key,postal_code='58000000',shipping_method='standard'}=input;
  const rawItems=Array.isArray(input.items)?input.items:[{sku:input.sku,quantity:input.quantity}];
  if(!Array.isArray(rawItems)||rawItems.length<1||rawItems.length>6||
      rawItems.some(i=>!i || !/^[A-Z0-9-]{3,30}$/.test(i.sku||'') || !Number.isInteger(i.quantity)||i.quantity<1||i.quantity>5) ||
      new Set(rawItems.map(i=>i.sku)).size!==rawItems.length ||
      typeof idempotency_key!=='string' || idempotency_key.length<8 || idempotency_key.length>100 ||
      !/^[0-9]{8}$/.test(postal_code) || !['standard','express'].includes(shipping_method)) {
    return respondFailure(res,400,'Invalid checkout input','INVALID_INPUT');
  }
  const items=rawItems.map(i=>({sku:i.sku,quantity:i.quantity}));
  const order={id:crypto.randomUUID(),idempotency_key,sku:items[0].sku,quantity:items.reduce((n,i)=>n+i.quantity,0),
    amount_cents:0,shipping_cents:0,shipping_method,postal_code,items};
  const reserved=[];
  async function compensateReserved() {
    for(const i of [...reserved].reverse()) await compensate(i.sku,i.quantity);
    reserved.length=0;
  }
  try {
    const existing=await pool.query('SELECT id,status FROM orders WHERE idempotency_key=$1',[idempotency_key]);
    if(existing.rows.length){log('info','idempotent_replay',{order_id:existing.rows[0].id});
      return res.json({order_id:existing.rows[0].id,status:existing.rows[0].status,replayed:true});}
    log('info','order_reservation_started',{order_id:order.id,items:items.length});
    for(const item of items){
      let reservation;
      try {reservation=await axios.post(`${catalog}/inventory/reserve`,item,{timeout:2500});}
      catch(e){await compensateReserved();failureCounter.labels('inventory').inc();
        log('error','reserve_failed',{order_id:order.id,reason:errorMsg(e)});
        return respondFailure(res,e.response?.status===409?409:503,'Falha ao reservar estoque','INVENTORY_FAILURE');}
      reserved.push(item);
      item.unit_price_cents=reservation.data.price_cents;
      order.amount_cents+=reservation.data.amount_cents;
    }
    try {
      const quote=await axios.post(`${shipping}/quotes`,{
        sku:items[0].sku,quantity:order.quantity,amount_cents:order.amount_cents,postal_code,shipping_method
      },{timeout:1800});
      order.shipping_cents=quote.data.shipping_cents;
      order.amount_cents+=order.shipping_cents;
      log('info','shipping_quote_received',{order_id:order.id,shipping_cents:order.shipping_cents,shipping_method});
    } catch(e) {
      await compensateReserved();failureCounter.labels('shipping').inc();
      log('error','shipping_quote_failed',{order_id:order.id,reason:errorMsg(e)});
      return respondFailure(res,e.code==='ECONNABORTED'?504:502,'Cotação de frete indisponível','SHIPPING_FAILURE');
    }
    let charge;
    try {charge=await axios.post(`${payment}/charge`,{order_id:order.id,amount_cents:order.amount_cents},{timeout:2200});}
    catch(e){
      await compensateReserved();
      try{await saveOrder(order,e.response?.status===402?'declined':'payment_failed');}
      catch(dbErr){log('error','failed_order_not_saved',{error:errorMsg(dbErr)});}
      failureCounter.labels('payment').inc();log('error','payment_failed',{order_id:order.id,reason:errorMsg(e)});
      return respondFailure(res,e.code==='ECONNABORTED'?504:e.response?.status===402?402:502,'Pagamento falhou','PAYMENT_FAILURE');
    }
    await saveOrder(order,'paid');
    if(faults.queue_publish_fail){
      log('error','fulfillment_event_not_published',{order_id:order.id});
      await updateStatus(order.id,'paid_not_queued');
      failureCounter.labels('queue').inc();
      return res.status(202).json({order_id:order.id,status:'paid_not_queued',notice:'Evento não publicado (laboratório)'});
    }
    if(!channel) await connectMQ();
    channel.sendToQueue('fulfillment',Buffer.from(JSON.stringify({order_id:order.id,items})),
      {persistent:true,contentType:'application/json',messageId:order.id});
    await channel.waitForConfirms();
    await updateStatus(order.id,'queued');
    log('info','fulfillment_enqueued',{order_id:order.id,charge_id:charge.data.charge_id});
    failureCounter.labels('success').inc();
    return res.status(201).json({order_id:order.id,status:'queued',amount_cents:order.amount_cents,
      shipping_cents:order.shipping_cents,shipping_method:order.shipping_method,items:order.items});
  } catch(e) {
    if(!res.headersSent) {
      if(reserved.length)log('error','manual_reconciliation_required',{order_id:order.id,reason:errorMsg(e)});
      failureCounter.labels('unexpected').inc();log('error','checkout_unexpected',{order_id:order.id,reason:errorMsg(e)});
      return respondFailure(res,503,'Checkout requires investigation','ORDER_UNAVAILABLE');
    }
  }
});

async function connectMQ(){
  const connection=await amqp.connect(process.env.RABBITMQ_URL||'amqp://lab:labpass@rabbitmq:5672/');
  connection.on('error',err=>log('error','amqp_connection_error',{error:err.message}));
  connection.on('close',()=>{channel=null;log('warn','amqp_connection_closed');});
  channel=await connection.createConfirmChannel();
  await channel.assertQueue('fulfillment.dead',{durable:true});
  await channel.assertQueue('fulfillment',{durable:true,arguments:{'x-dead-letter-exchange':'','x-dead-letter-routing-key':'fulfillment.dead'}});
  log('info','amqp_connected');
}
(async()=>{
  for(let i=0;i<30&&!channel;i++){
    try{await connectMQ();}catch(e){log('warn','amqp_retry',{attempt:i+1,reason:e.message});await new Promise(r=>setTimeout(r,1500));}
  }
  app.listen(8002,'0.0.0.0',()=>log('info','orders_started'));
})();
