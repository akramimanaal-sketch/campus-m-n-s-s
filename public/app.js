// Tiny SPA: hash router + role-aware nav. All text is inserted with textContent (via h()) => no XSS.
const $ = s => document.querySelector(s);
const h = (tag, a = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(a)) { if (k.startsWith('on')) e[k] = v; else if (v !== false && v != null) e.setAttribute(k, v); }
  e.append(...kids.flat().filter(k => k != null)); return e;
};
const overlaps = (aS, aE, bS, bE) => aS < bE && aE > bS;      // mirrors server overlap.py (UI hint only)
const today = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };

let token = localStorage.getItem('token');
let user = JSON.parse(localStorage.getItem('user') || 'null');
let resources = [], unreadCount = 0;

function hideToast() { $('#toast').className = 'toast hidden'; clearTimeout(toast.t); }
function toast(msg, type = 'ok') {
  const t = $('#toast');
  t.replaceChildren(h('span', {}, msg), h('button', { type: 'button', 'aria-label': 'Dismiss notification', onclick: hideToast }, '×'));
  t.className = 'toast ' + type;
  clearTimeout(toast.t); toast.t = setTimeout(hideToast, 6000);
}
addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#toast').classList.contains('hidden')) hideToast(); });

async function api(method, path, body) {
  const r = await fetch('/api' + path, {
    method,
    headers: { 'Content-Type': 'application/json', ...(token && { Authorization: 'Bearer ' + token }) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { if (r.status === 401 && token) logout(true); const e = new Error(d.error || 'Something went wrong.'); e.status = r.status; throw e; }
  return d;
}
const run = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, e.status === 409 ? 'warn' : 'err'); } };

function setAuth(d) { token = d.token; user = d.user; localStorage.setItem('token', token); localStorage.setItem('user', JSON.stringify(user)); }
function logout(expired) { token = user = null; unreadCount = 0; localStorage.clear(); location.hash = '#/login'; if (expired === true) toast('Session expired. Please log in again.', 'warn'); }

async function refreshUnread() {
  if (!user) { unreadCount = 0; return; }
  try { const n = await api('GET', '/notifications'); unreadCount = n.unread_count || 0; } catch { unreadCount = 0; }
}

function contrastInk(hex) {
  const m = /^#([0-9a-f]{6})$/i.exec(hex || '');
  if (!m) return '#FFFFFF';
  const n = parseInt(m[1], 16);
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map(v => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return (0.2126 * r + 0.7152 * g + 0.0722 * b) > 0.35 ? '#1F1A1C' : '#FFFFFF';
}

const routes = {
  home: { render: home },
  events: { render: events },
  reservations: { render: reservations, roles: ['Student', 'Organizer'] },
  manage: { render: manageBookings, roles: ['Organizer'] },
  resources: { render: manageResources, roles: ['Organizer'] },
  designer: { render: designer, roles: ['Student'] },
  notifications: { render: notificationsView, roles: ['Student', 'Organizer'] },
  login: { render: login },
};

function nav() {
  const links = [['home', 'Home'], ['events', 'Events']];
  if (user) links.push(['reservations', 'Reservations']);
  if (user?.role === 'Organizer') links.push(['manage', 'Manage Bookings'], ['resources', 'Resources']);
  if (user?.role === 'Student') links.push(['designer', 'Booth Designer']);
  const cur = location.hash.slice(2) || 'home';
  $('#nav').replaceChildren(
    ...links.map(([r, t]) => h('a', { href: '#/' + r, 'aria-current': cur === r ? 'page' : null }, t)),
    user ? h('a', { href: '#/notifications', 'aria-current': cur === 'notifications' ? 'page' : null },
      'Notifications', unreadCount > 0 ? h('span', { class: 'badge' }, String(unreadCount)) : null) : null,
    user ? h('button', { onclick: () => logout() }, `Log out (${user.name.split(' ')[0]} · ${user.role})`) : h('a', { href: '#/login' }, 'Log in'),
  );
}

async function router() {
  await refreshUnread();
  const r = routes[location.hash.slice(2) || 'home'] || routes.home;
  nav(); $('#nav').classList.remove('open');
  if (r.roles && !r.roles.includes(user?.role)) {
    toast(user ? 'Your role cannot open that page.' : 'Please log in first.', 'warn');
    location.hash = user ? '#/home' : '#/login';
    return;
  }
  try { resources = await api('GET', '/resources'); await r.render(); }
  catch (e) { toast(e.message, 'err'); }
  $('#view').focus();
}
addEventListener('hashchange', router); addEventListener('load', router);
$('#menu').onclick = e => { const o = $('#nav').classList.toggle('open'); e.target.setAttribute('aria-expanded', o); };

// ---------- shared: resource + date/time picker with availability check ----------
function slotFields(types, init = {}) {
  init = init || {};
  const rs = resources.filter(r => types.includes(r.type));
  const sel = h('select', { required: true }, ...rs.map(r => h('option', { value: r.id, selected: r.id == init.resource_id },
    `${r.name} (${r.type}${r.parent_name ? ' in ' + r.parent_name : ''}${r.location ? ' · ' + r.location : ''})`)));
  const date = h('input', { type: 'date', required: true, min: today(), value: init.date || '' });
  const st = h('input', { type: 'time', required: true, value: init.start || '' }), en = h('input', { type: 'time', required: true, value: init.end || '' });
  const out = h('div', { class: 'avail', 'aria-live': 'polite' });
  const vals = () => ({ resource_id: +sel.value, date: date.value, start: st.value, end: en.value });
  const setSlot = (d, s, e) => { date.value = d || ''; st.value = s || ''; en.value = e || ''; };
  const selectedResource = () => rs.find(r => r.id === +sel.value);
  const check = run(async () => {
    const v = vals(); if (!v.date) { out.className = 'avail bad'; out.textContent = 'Pick a date first.'; return; }
    const busy = await api('GET', `/availability?resource_id=${v.resource_id}&date=${v.date}`);
    const hit = v.start && v.end && busy.find(b => overlaps(v.start, v.end, b.start_time, b.end_time));
    out.className = 'avail ' + (hit ? 'bad' : 'good');
    out.textContent = (hit ? `Conflict with ${hit.start_time}-${hit.end_time}. ` : v.start && v.end ? 'This slot looks free. ' : '')
      + (busy.length ? 'Booked that day: ' + busy.map(b => `${b.start_time}-${b.end_time}`).join(', ') : 'No bookings that day.');
  });
  const f = (l, i) => h('label', {}, l, i);
  return { sel, vals, setSlot, selectedResource, node: h('div', { class: 'grid' }, f('Location', sel), f('Date', date), f('Start time', st), f('End time', en),
    h('button', { type: 'button', class: 'btn secondary', onclick: check }, 'Check availability'), out) };
}
function clientCheck(v) {
  if (!v.date || !v.start || !v.end) return 'Please fill in date, start and end time.';
  if (v.end <= v.start) return 'End time must be after start time.';
  if (new Date(`${v.date}T${v.start}`) <= new Date()) return 'The start must be in the future.';
}

// ---------- Home / Role Dashboard ----------
async function home() {
  const ev = await api('GET', '/events');
  const tile = (t, d, href) => h('a', { class: 'card', href, style: 'text-decoration:none;color:inherit' }, h('h2', {}, t), h('p', { class: 'muted' }, d));
  let dashCards = [];
  if (user) {
    const myResv = await api('GET', '/reservations');
    const activeCount = myResv.filter(r => r.status === 'active').length;
    if (user.role === 'Student') {
      const designs = await api('GET', '/designs');
      dashCards = [
        tile('Upcoming Events', `${ev.length} campus events open`, '#/events'),
        tile('My Reservations', `${activeCount} active booking(s)`, '#/reservations'),
        tile('Booth Designer', `${designs.length} saved design(s)`, '#/designer'),
        tile('Notifications', `${unreadCount} unread update(s)`, '#/notifications'),
      ];
    } else {
      const [myEv, stuResv] = await Promise.all([api('GET', '/my-events'), api('GET', '/manage/reservations')]);
      const activeStu = stuResv.filter(r => r.status === 'active').length;
      dashCards = [
        tile('My Events', `${myEv.length} organized event(s)`, '#/events'),
        tile('Student Bookings', `${activeStu} active student booking(s)`, '#/manage'),
        tile('Campus Resources', `${resources.length} active table(s)/hall(s)`, '#/resources'),
        tile('Notifications', `${unreadCount} unread update(s)`, '#/notifications'),
      ];
    }
  } else {
    dashCards = [
      tile('Browse events', 'See what is coming up on campus.', '#/events'),
      tile('Log in / Register', 'Students and Organizers.', '#/login'),
    ];
  }
  $('#view').replaceChildren(
    h('h1', {}, user ? `${user.role} Dashboard` : 'Plan, book and design campus events'),
    h('p', {}, user ? `Welcome, ${user.name} (${user.role}).` : 'Log in with your university email to book resources and design booths.'),
    h('div', { class: 'cards' }, ...dashCards),
    h('h2', {}, 'Next events'),
    ...(ev.length ? ev.slice(0, 3).map(e => eventCard(e, false)) : [h('p', { class: 'muted' }, 'No upcoming events yet.')]),
  );
}

// ---------- Events ----------
let editing = null;
const eventCard = (e, mine) => h('article', { class: 'card' },
  h('h3', {}, e.title),
  h('p', {}, `${e.event_date} · ${e.start_time}-${e.end_time} (${e.duration} min) · `, h('span', { class: 'tag' }, e.resource_name),
    e.resource_location ? h('span', { class: 'muted' }, ` · ${e.resource_location}`) : null),
  e.description ? h('p', {}, e.description) : null,
  h('p', { class: 'muted' }, 'Organizer: ' + e.organizer_name),
  mine ? h('div', { class: 'row' },
    h('button', { class: 'btn small secondary', onclick: () => { editing = e; events(); scrollTo(0, 0); } }, 'Edit'),
    h('button', { class: 'btn small danger', onclick: run(async () => { if (!confirm('Delete this event and free its slot?')) return; await api('DELETE', '/events/' + e.id); toast('Event deleted.'); events(); }) }, 'Delete')) : null);

async function events() {
  const v = $('#view'); v.replaceChildren(h('h1', {}, 'Upcoming events'));
  if (user?.role === 'Organizer') v.append(eventForm());
  const list = await api('GET', user?.role === 'Organizer' ? '/my-events' : '/events');
  if (user?.role === 'Organizer') v.append(h('h2', {}, 'Your events'));
  v.append(...(list.length ? list.map(e => eventCard(e, user?.role === 'Organizer')) : [h('p', { class: 'muted' }, 'No events to show.')]));
}
function eventForm() {
  const e = editing, slot = slotFields(['Hall', 'Auditorium'], e ? { resource_id: e.resource_id, date: e.event_date, start: e.start_time, end: e.end_time } : {});
  const title = h('input', { required: true, minlength: 3, maxlength: 100, value: e?.title || '' }), desc = h('textarea', { maxlength: 1000, rows: 3 }, e?.description || '');
  return h('form', { class: 'card', onsubmit: run(async ev => {
    ev.preventDefault(); const v = slot.vals(), err = clientCheck(v); if (err) return toast(err, 'err');
    const body = { ...v, title: title.value, description: desc.value };
    if (e) await api('PUT', '/events/' + e.id, body); else await api('POST', '/events', body);
    toast(e ? 'Event updated.' : 'Event created and location reserved.'); editing = null; events();
  }) }, h('h2', {}, e ? 'Edit event' : 'Add event'),
    h('label', {}, 'Title', title), h('label', {}, 'Description', desc), slot.node,
    h('div', { class: 'row' }, h('button', { class: 'btn' }, e ? 'Save changes' : 'Create event'),
      e ? h('button', { type: 'button', class: 'btn secondary', onclick: () => { editing = null; events(); } }, 'Cancel') : null));
}

// ---------- Reservations ----------
async function reservations() {
  const isStudent = user.role === 'Student';
  const [mine, upcoming] = await Promise.all([api('GET', '/reservations'), isStudent ? api('GET', '/events') : Promise.resolve([])]);
  const slot = slotFields(isStudent ? ['Table', 'Hall'] : ['Hall', 'Auditorium']);

  const fDate = h('input', { type: 'date', min: today(), value: today() });
  const fStart = h('input', { type: 'time', value: '09:00' });
  const fEnd = h('input', { type: 'time', value: '10:00' });
  const fOut = h('div', { class: 'row' });
  const findFree = run(async () => {
    const err = clientCheck({ date: fDate.value, start: fStart.value, end: fEnd.value });
    if (err) return toast(err, 'err');
    const free = await api('GET', `/resources/available?date=${fDate.value}&start=${fStart.value}&end=${fEnd.value}`);
    const allowed = free.filter(r => (isStudent ? ['Table', 'Hall'] : ['Hall', 'Auditorium']).includes(r.type));
    fOut.replaceChildren(...(allowed.length ? allowed.map(r =>
      h('button', { type: 'button', class: 'btn small secondary', onclick: () => { slot.sel.value = r.id; slot.setSlot(fDate.value, fStart.value, fEnd.value); slot.sel.dispatchEvent(new Event('change')); } },
        `${r.name} (${r.type})`)
    ) : [h('span', { class: 'muted' }, 'No free resources in that window.')]));
  });
  const finderCard = h('div', { class: 'card' },
    h('h2', {}, 'Find available tables & halls'),
    h('div', { class: 'grid' }, h('label', {}, 'Date', fDate), h('label', {}, 'Start', fStart), h('label', {}, 'End', fEnd),
      h('button', { type: 'button', class: 'btn secondary', onclick: findFree }, 'Find available')),
    fOut);

  let evSel = null, evSelLbl = null, evName = null, evNameLbl = null;
  if (isStudent) {
    evSel = h('select', {},
      h('option', { value: '' }, upcoming.length ? 'Select an event...' : 'No upcoming events available'),
      ...upcoming.map(ev => h('option', { value: ev.id }, `${ev.title} (${ev.resource_name} · ${ev.event_date} ${ev.start_time}-${ev.end_time})`)));
    evSelLbl = h('label', { style: 'margin-bottom:.6rem' }, 'Event', evSel);

    evName = h('input', { maxlength: 100, placeholder: 'Enter your event name' });
    evNameLbl = h('label', { style: 'margin-bottom:.6rem' }, 'Event name', evName);

    evSel.onchange = () => {
      const ev = upcoming.find(x => x.id === +evSel.value);
      slot.setSlot(ev?.event_date, ev?.start_time, ev?.end_time);
    };

    const syncEventField = () => {
      const isHall = slot.selectedResource()?.type === 'Hall';
      evSelLbl.hidden = isHall;
      evSel.required = !isHall;
      evNameLbl.hidden = !isHall;
      evName.required = isHall;
    };
    slot.sel.onchange = syncEventField;
    syncEventField();
  }

  $('#view').replaceChildren(h('h1', {}, 'Reservations'), finderCard,
    h('form', { class: 'card', onsubmit: run(async ev => {
      ev.preventDefault();
      const v = slot.vals(), err = clientCheck(v); if (err) return toast(err, 'err');
      if (isStudent) {
        const isHall = slot.selectedResource()?.type === 'Hall';
        if (isHall) {
          const name = evName.value.trim();
          if (name.length < 3) return toast('Please enter an event name (at least 3 characters).', 'err');
          await api('POST', '/reservations', { ...v, event_name: name });
        } else {
          if (!evSel.value) return toast('Please choose an event first.', 'err');
          await api('POST', '/reservations', { ...v, event_id: +evSel.value });
        }
      } else {
        await api('POST', '/reservations', v);
      }
      toast('Reservation confirmed.'); reservations();
    }) }, h('h2', {}, isStudent ? 'Reserve a table or hall' : 'Reserve a hall / auditorium'),
      evSelLbl, evNameLbl, slot.node,
      h('div', { class: 'row' }, h('button', { class: 'btn' }, 'Reserve'))),
    h('h2', {}, 'My reservations'),
    ...(mine.length ? mine.map(r => {
      const canCancel = r.status === 'active' && (isStudent || !r.event_id);
      return h('div', { class: 'card' },
        h('strong', {}, r.resource_name), r.parent_name ? ` (${r.parent_name})` : '', ` · ${r.date} · ${r.start_time}-${r.end_time} (${r.duration} min) `,
        h('span', { class: 'tag ' + r.status }, r.status), ' ',
        r.event_title ? h('span', { class: 'tag' }, r.event_title) : (r.event_id ? h('span', { class: 'tag' }, 'event') : null),
        canCancel ? h('div', { class: 'row' }, h('button', { class: 'btn small danger', onclick: run(async () => { await api('DELETE', '/reservations/' + r.id); toast('Reservation cancelled.'); reservations(); }) }, 'Cancel')) : null);
    }) : [h('p', { class: 'muted' }, 'No reservations yet.')]));
}

// ---------- Organizer: Manage Student Bookings (FR-8) ----------
async function manageBookings() {
  const list = await api('GET', '/manage/reservations');
  $('#view').replaceChildren(
    h('h1', {}, 'Manage student bookings'),
    ...(list.length ? list.map(r => h('div', { class: 'card' },
      h('strong', {}, r.student_name), ` (${r.student_email}) · `,
      h('strong', {}, r.resource_name), r.parent_name ? ` (${r.parent_name})` : '',
      ` · ${r.date} · ${r.start_time}-${r.end_time} `,
      h('span', { class: 'tag ' + r.status }, r.status), ' ',
      h('span', { class: 'tag' }, r.event_title),
      r.status === 'active' ? h('div', { class: 'row' },
        h('button', { class: 'btn small danger', onclick: run(async () => {
          if (!confirm(`Cancel ${r.student_name}'s booking?`)) return;
          await api('DELETE', '/manage/reservations/' + r.id);
          toast('Student booking cancelled.'); manageBookings();
        }) }, 'Cancel booking')) : null))
      : [h('p', { class: 'muted' }, 'No student reservations for your events yet.')]),
  );
}

// ---------- Organizer: Manage Resources (FR-11) ----------
async function manageResources() {
  const allRes = await api('GET', '/resources?include_inactive=1');
  const venues = allRes.filter(r => r.type === 'Auditorium' || r.type === 'Hall');

  const name = h('input', { required: true, minlength: 2, maxlength: 80, placeholder: 'e.g. Table 7 or Hall C' });
  const rtype = h('select', {}, h('option', { value: 'Table' }, 'Table'), h('option', { value: 'Hall' }, 'Hall'), h('option', { value: 'Auditorium' }, 'Auditorium'));
  const cap = h('input', { type: 'number', min: 1, max: 10000, value: 4 });
  const loc = h('input', { maxlength: 120, placeholder: 'e.g. Building A - East Wing' });
  const parentSel = h('select', {}, h('option', { value: '' }, 'None'), ...venues.map(v => h('option', { value: v.id }, v.name)));

  const countVenue = h('select', {}, ...venues.map(v => h('option', { value: v.id }, v.name)));
  const countNum = h('input', { type: 'number', min: 0, max: 200, value: 6 });

  $('#view').replaceChildren(
    h('h1', {}, 'Manage tables and halls'),
    h('form', { class: 'card', onsubmit: run(async ev => {
      ev.preventDefault();
      await api('POST', '/resources', {
        name: name.value, type: rtype.value, capacity: +cap.value, location: loc.value,
        parent_id: parentSel.value ? +parentSel.value : null,
      });
      toast('Resource added.'); manageResources();
    }) }, h('h2', {}, 'Add resource'),
      h('div', { class: 'grid' }, h('label', {}, 'Name', name), h('label', {}, 'Type', rtype), h('label', {}, 'Capacity', cap),
        h('label', {}, 'Location', loc), h('label', {}, 'Parent venue (for Tables)', parentSel)),
      h('div', { class: 'row' }, h('button', { class: 'btn' }, 'Add resource'))),
    h('form', { class: 'card', onsubmit: run(async ev => {
      ev.preventDefault();
      await api('POST', '/resources/tables/count', { parent_id: +countVenue.value, count: +countNum.value });
      toast('Table count updated.'); manageResources();
    }) }, h('h2', {}, 'Set number of tables in venue'),
      h('div', { class: 'grid' }, h('label', {}, 'Venue', countVenue), h('label', {}, 'Active tables count', countNum)),
      h('div', { class: 'row' }, h('button', { class: 'btn secondary' }, 'Update table count'))),
    h('h2', {}, 'Existing resources'),
    ...allRes.map(r => {
      const lIn = h('input', { value: r.location || '', maxlength: 120, 'aria-label': `Location for ${r.name}` });
      const cIn = h('input', { type: 'number', min: 1, value: r.capacity || 4, 'aria-label': `Capacity for ${r.name}` });
      return h('div', { class: 'card' },
        h('strong', {}, r.name), ` (${r.type}${r.parent_name ? ' in ' + r.parent_name : ''}) `,
        h('span', { class: 'tag ' + (r.is_active ? 'active' : 'cancelled') }, r.is_active ? 'Active' : 'Inactive'),
        h('div', { class: 'grid', style: 'margin-top:.5rem' }, h('label', {}, 'Location', lIn), h('label', {}, 'Capacity', cIn)),
        h('div', { class: 'row' },
          h('button', { class: 'btn small', onclick: run(async () => { await api('PUT', '/resources/' + r.id, { location: lIn.value, capacity: +cIn.value }); toast('Resource updated.'); manageResources(); }) }, 'Save'),
          h('button', { class: 'btn small secondary', onclick: run(async () => { await api('PUT', '/resources/' + r.id, { is_active: !r.is_active }); toast(r.is_active ? 'Resource deactivated.' : 'Resource reactivated.'); manageResources(); }) }, r.is_active ? 'Deactivate' : 'Activate')));
    }),
  );
}

// ---------- Notifications (FR-12) ----------
async function notificationsView() {
  const data = await api('GET', '/notifications');
  unreadCount = data.unread_count || 0; nav();
  $('#view').replaceChildren(
    h('h1', {}, 'Notifications'),
    data.items.length ? h('div', { class: 'row', style: 'margin-bottom:.8rem' },
      h('button', { class: 'btn small secondary', onclick: run(async () => { await api('POST', '/notifications/read-all'); notificationsView(); }) }, 'Mark all as read')) : null,
    ...(data.items.length ? data.items.map(n => h('div', { class: 'card' },
      h('span', { class: 'tag ' + (n.is_read ? '' : 'unread') }, n.is_read ? n.type : 'NEW · ' + n.type), ' ',
      h('span', {}, n.message),
      h('p', { class: 'muted', style: 'margin:.3rem 0 0;font-size:.85rem' }, n.created_at),
      !n.is_read ? h('div', { class: 'row' }, h('button', { class: 'btn small secondary', onclick: run(async () => { await api('POST', `/notifications/${n.id}/read`); notificationsView(); }) }, 'Mark read')) : null))
      : [h('p', { class: 'muted' }, 'No notifications yet.')]),
  );
}

// ---------- Booth designer ----------
const W = 800, H = 500, clamp = (n, a, b) => Math.max(a, Math.min(b, n));
const DEFAULTS = { table: { w: 100, h: 60, color: '#8A5A2B' }, chair: { w: 30, h: 30, color: '#4A4A4A' }, poster: { w: 60, h: 80, color: '#7A1F3D' }, banner: { w: 200, h: 30, color: '#1F5F8B' } };
async function designer() {
  let d = { id: null, name: 'My booth', reservation_id: null, elements: [] }, sel = -1;
  const [designs, resv] = await Promise.all([api('GET', '/designs'), api('GET', '/reservations')]);
  const canvas = h('div', { class: 'canvas', 'aria-label': 'Booth canvas' });
  const name = h('input', { maxlength: 60, value: d.name, 'aria-label': 'Design name' }); name.oninput = () => d.name = name.value;
  const link = h('select', { 'aria-label': 'Linked reservation' }, h('option', { value: '' }, 'No reservation'),
    ...resv.filter(r => r.status === 'active').map(r => h('option', { value: r.id }, `${r.resource_name} · ${r.date} ${r.start_time}`)));
  link.onchange = () => d.reservation_id = link.value ? +link.value : null;
  const label = h('input', { maxlength: 40, placeholder: 'Label', 'aria-label': 'Element label' }), color = h('input', { type: 'color', 'aria-label': 'Element color' });
  const props = h('div', { class: 'row' }, label, color, h('button', { class: 'btn small danger', onclick: () => remove() }, 'Delete element'));
  props.hidden = true;
  const place = (n, el) => {
    const ink = contrastInk(el.color);
    Object.assign(n.style, {
      left: el.x + 'px', top: el.y + 'px', width: el.w + 'px', height: el.h + 'px',
      background: el.color, color: ink, textShadow: ink === '#FFFFFF' ? '0 0 3px #000' : 'none',
    });
  };
  function select(i) {
    sel = i; [...canvas.children].forEach((c, j) => c.classList.toggle('sel', j === i)); props.hidden = i < 0;
    if (i >= 0) { label.value = d.elements[i].label; color.value = d.elements[i].color; }
  }
  function remove() { if (sel < 0) return; d.elements.splice(sel, 1); sel = -1; paint(); }
  label.oninput = () => { if (sel >= 0) { d.elements[sel].label = label.value; canvas.children[sel].firstChild.textContent = label.value || d.elements[sel].type; } };
  color.oninput = () => { if (sel >= 0) { d.elements[sel].color = color.value; place(canvas.children[sel], d.elements[sel]); } };
  function paint() { canvas.replaceChildren(...d.elements.map(mk)); select(sel >= d.elements.length ? -1 : sel); }
  function mk(el, i) {
    const hd = h('i', { class: 'handle', 'aria-hidden': 'true' }), n = h('div', { class: 'el', tabindex: 0, 'data-type': el.type, role: 'button', 'aria-label': `${el.type} ${el.label}` }, h('span', {}, el.label || el.type), hd);
    place(n, el);
    n.onpointerdown = e => {
      select(i); const resize = e.target === hd, dx = e.clientX - el.x, dy = e.clientY - el.y, x0 = e.clientX, y0 = e.clientY, w0 = el.w, h0 = el.h;
      n.setPointerCapture(e.pointerId);
      n.onpointermove = ev => {
        if (resize) { el.w = clamp(w0 + ev.clientX - x0, 20, W - el.x); el.h = clamp(h0 + ev.clientY - y0, 20, H - el.y); }
        else { el.x = clamp(ev.clientX - dx, 0, W - el.w); el.y = clamp(ev.clientY - dy, 0, H - el.h); }
        place(n, el);
      };
      n.onpointerup = () => { n.onpointermove = null; }; e.preventDefault();
    };
    n.onkeydown = e => {
      const m = { ArrowLeft: [-10, 0], ArrowRight: [10, 0], ArrowUp: [0, -10], ArrowDown: [0, 10] }[e.key];
      if (m) {
        if (e.shiftKey) {
          el.w = clamp(el.w + m[0], 20, W - el.x); el.h = clamp(el.h + m[1], 20, H - el.y);
        } else {
          el.x = clamp(el.x + m[0], 0, W - el.w); el.y = clamp(el.y + m[1], 0, H - el.h);
        }
        place(n, el); e.preventDefault();
      }
      if (e.key === 'Delete') remove();
    };
    return n;
  }
  const add = t => { d.elements.push({ type: t, label: '', x: 20, y: 20, ...DEFAULTS[t] }); sel = d.elements.length - 1; paint(); };
  const load = run(async id => { d = await api('GET', '/designs/' + id); name.value = d.name; link.value = d.reservation_id || ''; sel = -1; paint(); toast('Design loaded.'); });
  const save = run(async () => {
    const saved = await api(d.id ? 'PUT' : 'POST', '/designs' + (d.id ? '/' + d.id : ''), d);
    d.id = saved.id; toast('Design saved.'); designer();
  });
  const list = h('div', {}, h('h2', {}, 'Saved designs'), ...(designs.length ? designs.map(x => h('div', { class: 'card' },
    h('strong', {}, x.name), h('span', { class: 'muted' }, ` (${x.element_count || 0} items)`),
    h('div', { class: 'row' },
      h('button', { class: 'btn small secondary', onclick: () => load(x.id) }, 'Open'),
      h('button', { class: 'btn small danger', onclick: run(async () => { if (!confirm('Delete this design?')) return; await api('DELETE', '/designs/' + x.id); toast('Design deleted.'); designer(); }) }, 'Delete'))))
    : [h('p', { class: 'muted' }, 'Nothing saved yet.')]));
  $('#view').replaceChildren(h('h1', {}, 'Booth Designer'), h('div', { class: 'designer' }, list, h('div', {},
    h('div', { class: 'grid' }, h('label', {}, 'Design name', name), h('label', {}, 'Link to reservation (optional)', link)),
    h('div', { class: 'row' }, ...['table', 'chair', 'poster', 'banner'].map(t => h('button', { class: 'btn secondary small', onclick: () => add(t) }, '+ ' + t)),
      h('button', { class: 'btn small', onclick: save }, 'Save design'),
      h('button', { class: 'btn small secondary', onclick: () => { d = { id: null, name: 'My booth', reservation_id: null, elements: [] }; name.value = d.name; link.value = ''; sel = -1; paint(); } }, 'New')),
    props, h('div', { class: 'canvas-wrap' }, canvas), h('p', { class: 'muted' }, 'Drag to move, drag the corner square to resize. Keyboard: focus an item, arrows move, Shift+arrows resize, Delete removes.'))));
  paint();
}

// ---------- Login / Register ----------
function login() {
  let mode = 'login'; const box = h('div');
  const draw = () => {
    const f = {}, field = (k, l, a = {}) => (f[k] = h('input', { required: true, ...a }), h('label', {}, l, f[k]));
    const role = h('select', {}, h('option', { value: 'Student' }, 'Student'), h('option', { value: 'Organizer' }, 'Organizer'));
    const codeLbl = h('label', {}, 'Organizer code', f.code = h('input', { type: 'password' })); codeLbl.hidden = true;
    role.onchange = () => codeLbl.hidden = role.value !== 'Organizer';
    box.replaceChildren(h('form', { class: 'card', onsubmit: run(async ev => {
      ev.preventDefault();
      if (mode === 'register') {
        const pw = f.password.value;
        if (pw.length < 8 || !/[A-Za-z]/.test(pw) || !/\d/.test(pw)) {
          return toast('Password needs 8+ characters with letters and numbers.', 'err');
        }
      }
      const d = await api('POST', '/auth/' + mode, mode === 'login' ? { email: f.email.value, password: f.password.value }
        : { name: f.name.value, email: f.email.value, password: f.password.value, role: role.value, organizer_code: f.code.value });
      setAuth(d); toast(mode === 'login' ? 'Welcome back!' : 'Account created.'); location.hash = '#/home';
    }) }, h('h2', {}, mode === 'login' ? 'Log in' : 'Create account'),
      mode === 'register' ? field('name', 'Full name', { maxlength: 80 }) : null,
      field('email', 'University email', { type: 'email', autocomplete: 'email' }),
      field('password', 'Password', { type: 'password', autocomplete: mode === 'login' ? 'current-password' : 'new-password' }),
      mode === 'register' ? [h('label', {}, 'I am a', role), codeLbl] : null,
      h('div', { class: 'row' }, h('button', { class: 'btn' }, mode === 'login' ? 'Log in' : 'Register'),
        h('button', { type: 'button', class: 'btn secondary', onclick: () => { mode = mode === 'login' ? 'register' : 'login'; draw(); } }, mode === 'login' ? 'Need an account?' : 'Have an account?'))));
  };
  draw(); $('#view').replaceChildren(h('h1', {}, 'Welcome'), box);
}
