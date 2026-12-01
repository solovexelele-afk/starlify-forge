'use strict';
const tg = window.Telegram?.WebApp;
const view = document.getElementById('view');
const S = { tab: 'shop', cat: 'all', product: null, data: null, code: '', percent: 0, method: 'stars', note: '' };

/* элементы строятся через textContent: чужой текст не станет разметкой */
function el(tag, props = {}, ...kids) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids.filter(Boolean));
  return node;
}
const btn = (text, onclick, cls = 'btn') => el('button', { className: cls, textContent: text, onclick, type: 'button' });
const text = (tag, value, cls = '') => el(tag, { className: cls, textContent: value });
function toast(message) {
  const t = document.getElementById('toast');
  t.textContent = message; t.classList.add('show');
  clearTimeout(t.timer); t.timer = setTimeout(() => t.classList.remove('show'), 3000);
}

async function api(action, body = {}) {
  const r = await fetch(`/api/${action}`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...body, init: tg?.initData || '' }) });
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || 'Не получилось');
  return j;
}
async function guard(button, work) {
  button.disabled = true;
  try { await work(); } catch (e) { toast(e.message); }
  button.disabled = false;
}
async function reload() { S.data = await api('state'); render(); }
const price = (stars, percent = 0) => `${Math.max(1, Math.round(stars * (100 - percent) / 100))} ★`;

function go(tab) { S.tab = tab; S.product = null; render(); window.scrollTo(0, 0); }

/* обложка товара — схема того, что получит клиент */
function cover(p) {
  const level = p.id.endsWith('pro') || p.id.endsWith('full') ? 3 : p.id.endsWith('mid') ? 2 : 1;
  const box = (cls, ...kids) => el('div', { className: cls }, ...kids);
  if (p.cat === 'tg') return box('cover tg', text('span', '/start', 'say me'), text('span', 'Выберите раздел', 'say'),
    box('keys', ...['Каталог', 'Заказы', 'Оплата'].slice(0, level).map(k => text('i', k))));
  if (p.cat === 'ds') return box('cover ds', text('b', '# ' + ['общий', 'тикеты', 'логи'][level - 1]),
    text('span', ['/role', '/ticket', '/shop'][level - 1], 'cmd'), ...Array.from({ length: level }, () => box('line')));
  return box('cover web', box('bar', el('i'), el('i'), el('i')), box('line wide'), box('line'),
    box('tiles', ...Array.from({ length: level + 1 }, () => el('i'))));
}

function openProduct(p) { S.product = p; S.code = ''; S.percent = 0; S.method = 'stars'; render(); window.scrollTo(0, 0); }

function head() {
  return el('header', {}, el('img', { src: 'https://starlify.xyz/emblem-96.png', alt: '', width: 36, height: 36 }),
    el('span', {}, text('b', 'Starlify Forge'), text('small', 'Боты и сайты на заказ')),
    btn(`${S.data.balance} ★`, () => go('balance'), 'wallet'));
}

function shopView() {
  const { categories, products } = S.data.catalog;
  const chips = el('div', { className: 'chips' }, ...[{ id: 'all', name: 'Все' }, ...categories].map(c =>
    btn(c.name, () => { S.cat = c.id; render(); }, c.id === S.cat ? 'on' : '')));
  const cards = el('div', { className: 'cards' }, ...products.filter(p => S.cat === 'all' || p.cat === S.cat).map(p =>
    el('button', { className: 'card', type: 'button', onclick: () => openProduct(p) }, cover(p),
      el('span', { className: 'info' }, text('b', p.name), text('small', `${categories.find(c => c.id === p.cat).name} · ${p.days}`),
        text('strong', price(p.stars))))));
  return [head(), chips, cards];
}

const METHODS = { stars: 'Звёзды Telegram', starlify: 'Starlify Pay', card: 'Карта в гривне', balance: 'Баланс' };
function amount(p, method) {
  const cut = v => Math.max(1, Math.round(v * (100 - S.percent) / 100));
  if (method === 'card') return `${cut(p.uah)} грн`;
  if (method === 'starlify') return `${(p.usdt * (100 - S.percent) / 100).toFixed(2).replace(/\.00$/, '')} USDT`;
  return price(p.stars, S.percent);
}

function productView(p) {
  const note = el('textarea', { rows: 3, placeholder: 'Что должен уметь? Можно написать позже', maxLength: 1500, value: S.note || '' });
  note.oninput = () => { S.note = note.value; };
  const code = el('input', { placeholder: 'Промокод', value: S.code, maxLength: 20 });
  const apply = btn('Применить', () => guard(apply, async () => {
    const value = code.value.trim();
    const r = await api('promo', { code: value });
    S.code = value; S.percent = r.percent; toast(`Скидка ${r.percent}%`); render();
  }), 'apply');
  const methods = el('div', { className: 'list' }, ...Object.entries(METHODS).map(([id, name]) => {
    const on = S.data.methods[id];
    return el('button', { className: 'row' + (S.method === id ? ' picked' : ''), type: 'button', disabled: !on,
      onclick: () => { S.method = id; render(); } },
      el('span', {}, text('b', name), !on && text('small', 'Пока не подключено'),
        id === 'balance' && text('small', `на счету ${S.data.balance} ★`)),
      text('span', amount(p, id), 'price'));
  }));
  const order = btn(`Оплатить ${amount(p, S.method)}`, () => guard(order, async () => {
    const method = S.method;
    const { order: o } = await api('buy', { product: p.id, note: note.value, code: S.code });
    S.tab = 'orders'; S.product = null; S.note = ''; await reload();
    await pay(o, method);
  }), 'btn');
  return [btn('‹ Назад', () => go('shop'), 'back'), cover(p), text('h1', p.name), text('p', p.text, 'muted'),
    el('ul', { className: 'block' }, ...p.items.map(i => text('li', i))), text('p', `Срок: ${p.days}`, 'muted'),
    text('h2', 'Оплата'), methods, note, el('div', { className: 'promo' }, code, apply), order];
}

async function pay(o, method) {
  const r = await api('pay', { order: o.id, method });
  if (r.invoice) return tg.openInvoice(r.invoice, status => { if (status === 'paid') { toast('Оплачено'); setTimeout(reload, 1500); } });
  if (r.telegram) return tg.openTelegramLink(r.telegram);
  if (r.chat) { toast('Реквизиты отправлены в чат'); return setTimeout(() => tg.close(), 900); }
  toast('Оплачено'); await reload();
}

function payButton(o, method, label, cls) {
  const b = btn(label, () => guard(b, () => pay(o, method)), cls);
  return b;
}

function ordersView() {
  const list = S.data.orders.map(o => {
    const cancel = o.cancel && btn('Отменить', () => guard(cancel, async () => { await api('cancel', { order: o.id }); await reload(); }), 'back');
    return el('div', { className: 'order' }, text('b', `№${o.id} · ${o.title}`),
      text('p', `${o.status}${o.paid ? ', оплачен' : ''}${o.uah ? ` · ${o.stars ? o.stars + ' ★ / ' : ''}${o.uah} грн` : ''}`, 'muted'),
      o.pay.stars && payButton(o, 'stars', 'Оплатить звёздами', 'btn'),
      o.pay.balance && payButton(o, 'balance', 'С баланса', 'btn second'),
      o.pay.starlify && payButton(o, 'starlify', 'Starlify Pay', 'btn second'),
      o.pay.card && payButton(o, 'card', 'Картой в гривне', 'btn second'),
      cancel && el('div', { className: 'block' }, cancel));
  });
  return [text('h1', 'Заказы'), el('div', { className: 'block' }, ...(list.length ? list : [text('p', 'Пока пусто.', 'muted')]))];
}

function balanceView() {
  const topup = (stars, b) => guard(b, async () => {
    const r = await api('topup', { stars });
    tg.openInvoice(r.link, status => { if (status === 'paid') { toast('Баланс пополнен'); setTimeout(reload, 1500); } });
  });
  const grid = el('div', { className: 'grid' }, ...[50, 150, 500, 1000, 2500, 5000].map(n => {
    const b = btn(`+${n}`, () => topup(n, b), 'btn second'); return b;
  }));
  return [text('h1', 'Баланс'), text('div', `${S.data.balance} ★`, 'big'), text('p', 'Пополнение звёздами Telegram.', 'muted'),
    el('div', { className: 'block' }, grid)];
}

function profileView() {
  const link = (label, url) => url && el('a', { className: 'row', href: url, onclick: e => { e.preventDefault(); tg.openTelegramLink(url); } },
    text('b', label), text('span', '›', 'muted'));
  return [text('h1', S.data.user.name || 'Профиль'), text('p', `ID ${S.data.user.id}`, 'muted'),
    el('div', { className: 'list block' }, link('Отзывы', S.data.links.reviews), link('Чат отзывов', S.data.links.chat))];
}

function render() {
  const screen = S.product ? productView(S.product)
    : { shop: shopView, orders: ordersView, balance: balanceView, profile: profileView }[S.tab]();
  view.replaceChildren(...screen);
  document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === S.tab));
  if (S.product) tg?.BackButton?.show(); else tg?.BackButton?.hide();
}

document.querySelectorAll('#tabs button').forEach(b => b.onclick = () => { if (S.data) go(b.dataset.tab); });
tg?.ready(); tg?.expand();
tg?.BackButton?.onClick(() => go('shop'));
document.documentElement.classList.toggle('light', tg?.colorScheme === 'light');
tg?.onEvent?.('themeChanged', () => document.documentElement.classList.toggle('light', tg.colorScheme === 'light'));
document.addEventListener('visibilitychange', () => { if (!document.hidden && S.data && !S.product) reload().catch(() => {}); });
reload().catch(e => view.replaceChildren(text('p', e.message, 'muted center')));
