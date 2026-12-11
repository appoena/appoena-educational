'use strict';
/* Storefront only: no tracing SDK, no preinstalled traces. All order data is fictitious. */
const $=(sel,root=document)=>root.querySelector(sel);
const $$=(sel,root=document)=>[...root.querySelectorAll(sel)];
const fmt=new Intl.NumberFormat('pt-BR',{style:'currency',currency:'BRL'});
const money=(cents)=>fmt.format((Number(cents)||0)/100);
const esc=(value)=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function loadJSON(key,fallback){try{return JSON.parse(localStorage.getItem(key))??fallback;}catch{return fallback;}}
const state={products:[],cart:loadJSON('mf-cart-v2',[]),favorites:loadJSON('mf-favorites-v2',[]),recent:loadJSON('mf-recent-v2',[]),category:'Todos',term:'',sort:'featured',onlyFavorites:false,quote:null,quoteSeq:0};
const image=(sku)=>'/static/assets/'+encodeURIComponent(sku)+'.svg';
function product(sku){return state.products.find(p=>p.sku===sku);}
function cartItems(){return state.cart.map(c=>({...c,product:product(c.sku)})).filter(c=>c.product);}
function subtotal(){return cartItems().reduce((n,c)=>n+c.product.price_cents*c.quantity,0);}
function totalQty(){return state.cart.reduce((n,c)=>n+c.quantity,0);}
function saveCart(){localStorage.setItem('mf-cart-v2',JSON.stringify(state.cart));renderCart();}
function toast(message,error=false){const el=document.createElement('div');el.className='toast'+(error?' error':'');el.textContent=message;$('#toastContainer').append(el);setTimeout(()=>el.remove(),4400);}
async function api(path,opts={}){
  let res;
  try{res=await fetch(path,opts);}catch{throw Error('Não foi possível acessar a loja. Verifique sua conexão.');}
  let data=await res.json().catch(()=>({}));
  if(!res.ok){let detail=data.detail||data.error||data.message||'Falha na operação';
    if(typeof detail==='object')detail=detail.error||detail.detail||JSON.stringify(detail);
    throw Error(`${detail} (HTTP ${res.status})`);}
  return data;
}
function jsonOpts(body){return {method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)};}
function openPanel(id){closeAll();$('#overlay').hidden=false;document.body.style.overflow='hidden';const el=$('#'+id);el.classList.add('open');el.setAttribute('aria-hidden','false');}
function closeAll(){['cartDrawer','checkoutModal','ordersModal','productModal'].forEach(id=>{const el=$('#'+id);el.classList.remove('open');el.setAttribute('aria-hidden','true');});$('#overlay').hidden=true;document.body.style.overflow='';}
function addItem(sku,quantity=1){
  const p=product(sku);if(!p||p.stock===0)return toast('Produto indisponível no momento.',true);
  const entry=state.cart.find(c=>c.sku===sku);if(!entry&&state.cart.length>=6)return toast('Até seis produtos diferentes por pedido neste laboratório.',true);
  const old=entry?.quantity||0;const next=old+quantity;
  if(next>Math.min(5,p.stock))return toast('Limite de cinco unidades ou estoque insuficiente.',true);
  if(entry)entry.quantity=next;else state.cart.push({sku,quantity:next});
  saveCart();toast('Produto adicionado ao carrinho!');
}
function changeQty(sku,delta){const item=state.cart.find(c=>c.sku===sku);if(!item)return;if(item.quantity+delta<1){state.cart=state.cart.filter(c=>c.sku!==sku);}else if(item.quantity+delta<=Math.min(5,product(sku)?.stock??0))item.quantity+=delta;else return toast('Estoque ou limite por item excedido.',true);saveCart();}
function renderCart(){
  $('#cartCount').textContent=totalQty();$('#cartTitleCount').textContent='('+totalQty()+')';$('#cartSubtotal').textContent=money(subtotal());
  const target=$('#cartItems');const lines=cartItems();$('#checkoutOpen').disabled=lines.length===0;
  if(!lines.length){target.innerHTML='<div class="cart-empty"><span>🛒</span><h3>Seu carrinho está vazio</h3><p>Encontre algo especial para começar.</p></div>';return;}
  target.innerHTML=lines.map(c=>`<div class="cart-line"><img src="${image(c.sku)}" alt=""><div class="cart-line-body"><h3>${esc(c.product.name)}</h3><p>${esc(c.sku)}</p><strong>${money(c.product.price_cents*c.quantity)}</strong><div class="cart-line-bottom"><div class="quantity-control"><button aria-label="Remover unidade" data-qty="-1" data-sku="${esc(c.sku)}"><svg class="ic"><use href="#i-minus"/></svg></button><span>${c.quantity}</span><button aria-label="Adicionar unidade" data-qty="1" data-sku="${esc(c.sku)}"><svg class="ic"><use href="#i-plus"/></svg></button></div><button class="remove-link" data-remove="${esc(c.sku)}">Remover</button></div></div></div>`).join('');
}
function card(p){const fav=state.favorites.includes(p.sku);return `<article class="product-card" data-sku="${esc(p.sku)}"><div class="product-image" data-detail="${esc(p.sku)}" role="button" tabindex="0" aria-label="Ver ${esc(p.name)}">${p.badge?`<span class="product-badge ${p.badge==='Oferta'?'sale':''}">${esc(p.badge)}</span>`:''}<button class="favorite ${fav?'liked':''}" data-fav="${esc(p.sku)}" aria-label="${fav?'Remover dos':'Adicionar aos'} favoritos"><svg class="ic"><use href="#i-heart"/></svg></button><img loading="lazy" src="${image(p.sku)}" alt="${esc(p.name)}"></div><div class="product-info"><div class="product-category">${esc(p.category)}</div><h3 class="product-title" data-detail="${esc(p.sku)}">${esc(p.name)}</h3><div class="rating">★ ${Number(p.rating||4.7).toFixed(1).replace('.',',')} <span>(${Number(p.review_count)||0} avaliações)</span></div><div class="price-row"><div><strong>${money(p.price_cents)}</strong><small>ou 6x de ${money(Math.round(p.price_cents/6))}*</small></div><span class="stock ${p.stock<1?'out':''}">${p.stock<1?'Esgotado':'Em estoque'}</span></div><button class="add-cart" data-add="${esc(p.sku)}" ${p.stock<1?'disabled':''}><svg class="ic"><use href="#i-cart"/></svg> Adicionar ao carrinho</button></div></article>`;}
function filterProducts(){
  let list=[...state.products];if(state.category!=='Todos')list=list.filter(p=>p.category===state.category);
  if(state.onlyFavorites)list=list.filter(p=>state.favorites.includes(p.sku));
  const q=state.term.toLocaleLowerCase('pt-BR').trim();if(q)list=list.filter(p=>[p.name,p.category,p.description,p.sku].some(v=>String(v).toLocaleLowerCase('pt-BR').includes(q)));
  if(state.sort==='lowest')list.sort((a,b)=>a.price_cents-b.price_cents);
  if(state.sort==='highest')list.sort((a,b)=>b.price_cents-a.price_cents);
  if(state.sort==='rating')list.sort((a,b)=>b.rating-a.rating);
  if(state.sort==='name')list.sort((a,b)=>a.name.localeCompare(b.name,'pt-BR'));
  $('#catalogTitle').textContent=state.onlyFavorites?'Meus favoritos':state.category==='Todos'?'Produtos para você':state.category;
  $('#productCount').textContent=`${list.length} produto${list.length!==1?'s':''} encontrado${list.length!==1?'s':''}`;
  $('#productGrid').innerHTML=list.map(card).join('');
  $('#emptyState').hidden=list.length>0;$('#clearFilters').hidden=state.category==='Todos'&&!state.term&&!state.onlyFavorites;
  $$('[data-category].nav-link').forEach(el=>el.classList.toggle('active',el.dataset.category===state.category&&!state.onlyFavorites));
}
function chooseCategory(category){state.category=category;state.onlyFavorites=false;filterProducts();$('#produtos').scrollIntoView({behavior:'smooth',block:'start'});}
function resetFilters(){state.category='Todos';state.term='';state.onlyFavorites=false;$('#searchInput').value='';filterProducts();}
function toggleFavorite(sku){state.favorites=state.favorites.includes(sku)?state.favorites.filter(x=>x!==sku):[...state.favorites,sku];localStorage.setItem('mf-favorites-v2',JSON.stringify(state.favorites));filterProducts();toast(state.favorites.includes(sku)?'Adicionado aos favoritos.':'Removido dos favoritos.');}
function openDetail(sku){const p=product(sku);if(!p)return;$('#productDetail').innerHTML=`<div class="product-details-top"><img src="${image(p.sku)}" alt="${esc(p.name)}"><div><span class="section-kicker">${esc(p.category)}</span><h3 class="detail-title">${esc(p.name)}</h3><div class="rating">★ ${Number(p.rating).toFixed(1).replace('.',',')} (${p.review_count} avaliações)</div><p class="detail-desc">${esc(p.description)}</p><div class="detail-price">${money(p.price_cents)}</div><p class="muted">${p.stock} unidade(s) disponíveis • SKU: ${esc(p.sku)}</p><button class="btn btn-primary" data-add="${esc(p.sku)}"><svg class="ic"><use href="#i-cart"/></svg> Adicionar ao carrinho</button></div></div>`;openPanel('productModal');}
function review(){const lines=cartItems();$('#checkoutReview').innerHTML=lines.map(c=>`<div class="review-line"><span>${c.quantity}× ${esc(c.product.name)}</span><b>${money(c.product.price_cents*c.quantity)}</b></div>`).join('')+`<div class="review-line"><span>Subtotal</span><b>${money(subtotal())}</b></div>`;
  $('#checkoutTotal').textContent=money(subtotal()+(state.quote?.shipping_cents||0));}
let quoteTimer=null;
async function updateQuote(){
  const zip=$('#postalCode').value.replace(/\D/g,'').slice(0,8);$('#postalCode').value=zip;
  if(zip.length!==8||cartItems().length===0){state.quote=null;$('#shippingPreview').textContent='Digite os oito números do CEP para calcular o frete.';review();return;}
  const seq=++state.quoteSeq;const items=cartItems();const method=$('#shippingMethod').value;
  $('#shippingPreview').textContent='Calculando as opções de entrega...';$('#shippingPreview').classList.remove('error');
  try{const quote=await api('/api/shipping/quote',jsonOpts({sku:items[0].sku,quantity:totalQty(),amount_cents:subtotal(),postal_code:zip,shipping_method:method}));if(seq!==state.quoteSeq)return;
    state.quote=quote;$('#shippingPreview').innerHTML=`<svg class="ic"><use href="#i-truck"/></svg><span><strong>${quote.shipping_cents===0?'Frete grátis':money(quote.shipping_cents)}</strong> · estimativa de ${quote.estimated_days} dias úteis · ${esc(quote.provider)}</span>`;
  }catch(err){if(seq!==state.quoteSeq)return;state.quote=null;$('#shippingPreview').textContent=`Não foi possível calcular o frete: ${err.message}`;$('#shippingPreview').classList.add('error');}
  review();
}
function scheduleQuote(){clearTimeout(quoteTimer);quoteTimer=setTimeout(updateQuote,280);}
function openCheckout(){if(!cartItems().length)return toast('Adicione produtos antes de finalizar.',true);state.quote=null;review();openPanel('checkoutModal');updateQuote();}
async function placeOrder(event){event.preventDefault();if(!$('#checkoutForm').reportValidity())return;
  const button=$('#placeOrder');button.disabled=true;button.textContent='Processando seu pedido...';
  try{
    const body={items:cartItems().map(c=>({sku:c.sku,quantity:c.quantity})),postal_code:$('#postalCode').value,shipping_method:$('#shippingMethod').value,idempotency_key:(globalThis.crypto?.randomUUID?.()||('mf-'+Date.now().toString(36)+'-'+Math.random().toString(36).slice(2)))};
    const result=await api('/api/checkout',jsonOpts(body));
    if(!result.order_id)throw Error('Resposta sem identificação do pedido');
    state.recent=[result.order_id,...state.recent.filter(x=>x!==result.order_id)].slice(0,8);
    localStorage.setItem('mf-recent-v2',JSON.stringify(state.recent));
    state.cart=[];saveCart();await loadProducts(false);closeAll();openOrders(result.order_id);
    toast(result.status==='paid_not_queued'?'Pagamento registrado, mas a entrega precisa de investigação.':'Pedido criado! Acompanhe o status.');
  }catch(error){toast(error.message,true);button.disabled=false;button.textContent='Confirmar pedido fictício';}
  finally{button.disabled=false;button.innerHTML='Confirmar pedido fictício <svg class="ic"><use href="#i-arrow"/></svg>';}
}
function statusLabel(status){return {paid:'Pagamento aprovado',queued:'Pedido confirmado · preparando entrega',fulfilled:'Pedido despachado',declined:'Pagamento recusado',payment_failed:'Falha de pagamento',paid_not_queued:'Pagamento registrado · envio pendente'}[status]||status;}
function renderRecent(){const recent=$('#recentOrders');recent.innerHTML=state.recent.length?state.recent.map(id=>`<button class="recent-order" data-track="${esc(id)}"><strong>#${esc(id.slice(0,8).toUpperCase())}</strong><span>Consultar status →</span></button>`).join(''):'<p class="muted">Você ainda não fez pedidos neste navegador.</p>';}
function openOrders(orderId=''){renderRecent();$('#orderDetail').innerHTML='';$('#orderSearch').value=orderId;openPanel('ordersModal');if(orderId)trackOrder(orderId);}
async function trackOrder(id){id=id.trim();if(!id)return;const target=$('#orderDetail');target.innerHTML='<p class="muted">Consultando o pedido...</p>';
  try{const order=await api('/api/orders/'+encodeURIComponent(id));const stage=order.status==='fulfilled'?3:['queued','paid_not_queued'].includes(order.status)?2:1;
    target.innerHTML=`<div class="tracking-status"><small>PEDIDO #${esc(id.slice(0,8).toUpperCase())}</small><h3>${esc(statusLabel(order.status))}</h3><p class="muted">Total ${money(order.amount_cents)} · frete ${money(order.shipping_cents)} · ${order.shipping_method==='express'?'expresso':'padrão'}</p>${order.tracking_code?`<p><b>Código de rastreio:</b> ${esc(order.tracking_code)}</p>`:''}<div class="tracking-timeline"><div class="${stage>=1?'active':''}">Pedido recebido</div><div class="${stage>=2?'active':''}">Em preparação</div><div class="${stage>=3?'active':''}">Etiqueta gerada</div></div><p class="muted">O rastreamento representa o processamento interno do laboratório, não uma entrega física.</p></div>`;
  }catch(err){target.innerHTML=`<div class="shipping-preview error">${esc(err.message)}</div>`;}
}
async function loadProducts(showErrors=true){try{const list=await api('/api/products');if(!Array.isArray(list))throw Error('Catálogo inválido');state.products=list;filterProducts();renderCart();}catch(e){$('#productGrid').innerHTML='<div class="empty-state" style="display:block;grid-column:1/-1"><span>⚠️</span><h3>Estamos com instabilidade</h3><p>O catálogo não respondeu. Tente atualizar a página.</p></div>';$('#productCount').textContent='Indisponível';if(showErrors)toast(e.message,true);}}
// Global delegation keeps generated product cards functional after filtering.
document.addEventListener('click',event=>{
  const add=event.target.closest('[data-add]');if(add){addItem(add.dataset.add);return;}
  const favorite=event.target.closest('[data-fav]');if(favorite){event.stopPropagation();toggleFavorite(favorite.dataset.fav);return;}
  const detail=event.target.closest('[data-detail]');if(detail){openDetail(detail.dataset.detail);return;}
  const qty=event.target.closest('[data-qty]');if(qty){changeQty(qty.dataset.sku,Number(qty.dataset.qty));return;}
  const remove=event.target.closest('[data-remove]');if(remove){state.cart=state.cart.filter(c=>c.sku!==remove.dataset.remove);saveCart();return;}
  const cat=event.target.closest('[data-category]');if(cat){chooseCategory(cat.dataset.category);return;}
  const track=event.target.closest('[data-track]');if(track){trackOrder(track.dataset.track);$('#orderSearch').value=track.dataset.track;return;}
  if(event.target.closest('[data-close]'))closeAll();
});
document.addEventListener('keydown',event=>{if(event.key==='Escape')closeAll();if(event.key==='Enter'&&event.target.matches('[data-detail]'))openDetail(event.target.dataset.detail);});
$('#overlay').addEventListener('click',closeAll);
$('#cartOpen').addEventListener('click',()=>openPanel('cartDrawer'));
$('#trackOpen').addEventListener('click',()=>openOrders());
$('#footerOrders').addEventListener('click',()=>openOrders());
$('#favoritesOpen').addEventListener('click',()=>{state.onlyFavorites=true;state.category='Todos';filterProducts();$('#produtos').scrollIntoView({behavior:'smooth'});});
$('#checkoutOpen').addEventListener('click',openCheckout);
$('#checkoutForm').addEventListener('submit',placeOrder);
$('#postalCode').addEventListener('input',scheduleQuote);
$('#shippingMethod').addEventListener('change',updateQuote);
$('#trackForm').addEventListener('submit',e=>{e.preventDefault();trackOrder($('#orderSearch').value);});
$('#searchForm').addEventListener('submit',e=>{e.preventDefault();state.term=$('#searchInput').value.trim();state.onlyFavorites=false;filterProducts();$('#produtos').scrollIntoView({behavior:'smooth'});});
$('#searchInput').addEventListener('input',e=>{state.term=e.target.value;state.onlyFavorites=false;filterProducts();});
$('#sortSelect').addEventListener('change',e=>{state.sort=e.target.value;filterProducts();});
$('#resetSearch').addEventListener('click',resetFilters);
$('#clearFilters').addEventListener('click',resetFilters);
renderCart();loadProducts();
