'use strict';
// Change log: v3.1.0 (2027-01-01) Choose AND or OR in the rule editor.
// Change log: v3.0.1 (2026-12-31) Refresh monitoring uptime on Home without redrawing the page.
// Change log: v3.0.0 (2026-12-31) Show the sweep explanation below each remaining sender.
// Change log: v3.0.0 (2026-12-30) Open support drafts directly and offer a weekly usage switch.
// The control panel's page. Everything from mail or settings is put on the page
// as text, never as HTML, so nothing in a message can run here.
const FIELDS = [['from', 'From'], ['subject', 'Subject'], ['to', 'To'], ['body', 'Message text']];
const KINDS = [['contains', 'contains'], ['is', 'is exactly'], ['address', 'is the address'], ['regex', 'matches pattern']];
const SCREENS = [['home', 'Home'], ['rules', 'Rules'], ['settings', 'Settings']];
const PASSWORD = {
  gmail: ['https://myaccount.google.com/apppasswords', 'Sign in as this account, name it My Spam Sieve, and copy the 16 letters. Needs 2-Step Verification.'],
  icloud: ['https://account.apple.com/account/manage', 'Under Sign-In and Security, choose App-Specific Passwords, add one called My Spam Sieve, and copy it.'],
};
const words = (list, value) => (list.find(([v]) => v === value) || [0, value || '?'])[1];
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
let data = null, session = null, busy = '', timer = 0, polling = 0, seen = 0;
const ui = { screen: 'home', edit: null, tried: null, error: '', remove: -1, oldFile: false, open: {}, accounts: {}, recipient: null };

function h(tag, props, ...inside) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false || k === 'value') continue;
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? '' : v);
  }
  e.append(...inside.flat(3).filter((x) => x !== null && x !== undefined && x !== false && x !== ''));
  if (props && 'value' in props) e.value = props.value;
  return e;
}
const button = (id, text, go, kind, more) => h('button', { type: 'button', id, class: kind || null, disabled: Boolean(busy), onclick: go, ...more }, text);
const pick = (id, label, list, o, key) => h('select', { id, 'aria-label': label, value: o[key], onchange: (e) => { o[key] = e.target.value; ui.tried = null; draw(); } }, list.map(([v, t]) => h('option', { value: v }, t)));
const onOff = (id, on, label, go) => h('button', { type: 'button', id, class: 'switch', role: 'switch', 'aria-checked': String(on), 'aria-label': label, disabled: Boolean(busy), onclick: go }, h('span'));
const quiet = (...text) => h('p', { class: 'quiet' }, ...text);
const errorLine = () => (ui.error ? h('p', { class: 'problem', role: 'alert', id: 'error' }, ui.error) : null);

function toast(text) {
  clearTimeout(timer);
  const place = document.getElementById('toast');
  place.replaceChildren(text ? h('div', null, text) : '');
  if (text) timer = setTimeout(() => place.replaceChildren(), 8000);
}

function closed(why) {
  clearTimeout(polling); data = null;
  document.getElementById('side').replaceChildren();
  document.getElementById('main').replaceChildren(h('h1', null, why),
    h('p', null, 'Close this page, then open the control panel again with its Shortcut.'),
    quiet('Your settings are safe, and the daily run carries on without this page.'));
}

// The settings file can't be read. Nothing else can be shown until it can.
function unreadable(answer) {
  clearTimeout(polling); data = null;
  document.getElementById('side').replaceChildren();
  document.getElementById('main').replaceChildren(h('h1', null, 'Your settings can’t be read'),
    h('p', { class: 'problem', role: 'alert' }, answer.problem), h('p', null, 'No mail is deleted until this is put right.'),
    h('div', { class: 'buttons' }, answer.spare ? button('restore', 'Put back the last settings that worked', async () => { if (await act('restore')) poll(); }, 'main') : null,
      button('retry', 'Try again', () => location.reload())));
}

// ---- talking to the program

async function call(name, asked) {
  let reply;
  try {
    reply = await fetch('/api/' + name, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Session': session || '' }, body: JSON.stringify(asked || {}) });
  } catch { closed('The control panel has stopped'); return null; }
  if (reply.status === 401) { closed('This page needs opening again'); return null; }
  try { return await reply.json(); } catch { return { problem: 'The answer couldn’t be read. Reload the page and try again.' }; }
}

/** Ask for a change, then show what's now saved. Returns the answer if it worked. */
async function act(name, asked, doing) {
  if (busy) return null;
  busy = doing || name; ui.error = ''; toast('');
  if (data) draw();
  const answer = await call(name, asked);
  busy = '';
  if (!answer) return null;
  if (answer.unreadable) { unreadable(answer); return null; }
  if (answer.state) data = answer.state;
  if (answer.problem) {
    ui.error = answer.problem;
    if (data) { draw(); document.getElementById('error')?.scrollIntoView({ block: 'nearest' }); } else toast(answer.problem);
    return null;
  }
  if (answer.say) toast(answer.say);
  if (data) draw();
  return answer;
}

/** Keep up with what's going on. This also tells the program the page is still open. */
async function poll() {
  clearTimeout(polling);
  if (!busy) {
    const answer = await call('state');
    if (!answer) return;
    if (!answer.state) { if (answer.unreadable) { unreadable(answer); return; } } else if (!busy) {
      const changed = JSON.stringify(answer.state) !== JSON.stringify(data), first = !data;
      data = answer.state;
      if (first) seen = data.finished ? data.finished.n : 0;
      if (data.finished && data.finished.n !== seen) {
        seen = data.finished.n;
        if (data.finished.ok) toast(data.finished.text); else { ui.error = data.finished.text; if (!ui.edit && ui.screen !== 'support') ui.screen = 'home'; }
      }
      if (changed) draw();
      else {
        const clock = document.getElementById('monitor-uptime');
        if (clock) clock.textContent = uptime(data.auto);
      }
    }
  }
  clearTimeout(polling);
  polling = setTimeout(poll, data && (data.running || (data.auto.on && !data.auto.stopped && data.auto.watched.some((w) => !w.ready)) || data.settling || data.left.reading) ? 1000 : 20000);
}

// ---- Home

function trouble() {
  const bad = data.accounts.filter((a) => a.problem);
  const list = [...bad.map((a) => [`${a.folder} wasn’t fully cleaned`, a.problem]), ...data.wrong.map((w) => ['An account needs attention', w])];
  if (data.delivery) list.push(['Digest delivery needs attention', data.delivery]);
  if (data.missed) list.push(['The daily run was missed', `It last ran on ${data.missed}. The Mac was probably off, asleep or logged out. If it wasn’t, check the automation in the Shortcuts app.`]);
  if (data.auto.problem) list.push(['Automatic sweeping is off', data.auto.problem]);
  if (data.auto.stopped) list.push(['Automatic sweeping has stopped', `It last swept: ${data.auto.last || 'not yet'}. It can stop if the Mac restarts or you log out. Go to Settings and choose Start again.`]);
  return list.map(([title, text], n) => h('div', { class: 'problems', role: 'alert' }, h('h2', { class: 'problem' }, title), h('p', null, text),
    h('div', { class: 'buttons' },
      title.startsWith('The daily') ? null : button('fix' + n, 'Go to Settings', () => go('settings')),
      button('report-alert-' + n, 'Report it', () => report(title)))));
}

async function run(what) {
  ui.error = '';
  if (await act('run', { what })) poll();
}

function more(key, count, limit) {
  return count > limit ? button('more-' + key, ui.open[key] ? 'Show fewer' : `Show all ${count}`, () => { ui.open[key] = !ui.open[key]; draw(); }, 'link') : null;
}

function monitor(w) {
  const time = w.last ? new Date(w.last * 1000).toLocaleString() : 'not yet';
  const next = w.mode === '15-minute fallback' && w.due && !w.overdue ? 'Next check ' + new Date(w.due * 1000).toLocaleTimeString() : '';
  return h('div', { class: 'words' }, h('strong', null, w.folder + ' · ' + w.mode),
    quiet('Last successful check: ' + time, next ? ' · ' + next : ''),
    w.overdue ? h('p', { class: 'problem', role: 'alert' }, 'Check overdue. Verify the connection and automatic sweeping settings.') : null,
    w.problem ? h('p', { class: 'problem' }, w.problem) : null);
}

function monthly(s) {
  const number = (n, unit = '') => n == null ? '—' : n + unit;
  return h('section', { class: 'stack' }, h('h2', null, 'Monthly summary · ' + s.month),
    s.partial ? quiet('Incomplete history · ' + plural(s.days, 'day') + ' with checks') : null,
    h('div', { class: 'metrics' }, [
      ['New messages examined', s.examined], ['Handled on first check', s.handled + ' (' + number(s.percent, '%') + ')'],
      ['Needed review', s.review], ['Per day checked', number(s.average)],
      ['Domain removals', s.domain], ['Rule removals', s.rules],
      ['Manually trashed', s.manual], ['Monitoring interruptions', s.interruptions]
    ].map(([label, value]) => h('div', null, h('strong', null, String(value)), quiet(label)))));
}

function uptime(auto) {
  if (!auto.on) return 'Off';
  if (auto.stopped) return 'Stopped';
  const minutes = Math.floor((Date.now() / 1000 - auto.started) / 60);
  if (!auto.started || minutes < 0) return 'Unavailable';
  if (!minutes) return 'Less than a minute';
  const days = Math.floor(minutes / 1440), hours = Math.floor(minutes / 60) % 24;
  return [days && plural(days, 'day'), hours && plural(hours, 'hour'),
    minutes % 60 && plural(minutes % 60, 'minute')].filter(Boolean).join(', ');
}

function home() {
  const total = data.deleted.reduce((n, g) => n + g.count, 0), left = data.left, on = data.accounts.some((a) => a.on), nothing = !data.accounts.some((a) => a.set);
  const some = (key, list, limit) => (ui.open[key] ? list : list.slice(0, limit));
  const sweeping = data.running === 'sweep', waiting = sweeping || data.settling; // the messages stay hidden until the results are all in
  return [
    h('div', { class: 'top' }, h('div', null, h('h1', null, 'Home'),
      quiet('Monitoring uptime: ', h('span', { id: 'monitor-uptime' }, uptime(data.auto))),
      quiet(`Last sweep: ${data.swept || 'not yet'}. Last digest: ${data.sent || 'not yet'}.`)),
      h('div', { class: 'buttons' }, button('sweep', data.running === 'sweep' ? 'Sweeping…' : 'Sweep now', () => run('sweep'), 'main', { disabled: Boolean(busy || data.running || !on) }),
        button('digest', data.running === 'digest' ? 'Sending…' : 'Send digest now', () => run('digest'), null, { disabled: Boolean(busy || data.running || nothing) }))),
    errorLine(), ...trouble(),
    nothing ? null : h('section', { class: 'stack' }, h('h2', null, 'Monitoring'), data.auto.watched.map(monitor)),
    nothing ? h('section', { class: 'card' }, h('h2', null, 'Start here'), h('p', null, 'Add your Gmail or iCloud account in Settings. Nothing is cleaned until you do.'), h('div', { class: 'buttons' }, button('begin', 'Go to Settings', () => go('settings'), 'main'))) : null,
    waiting ? h('section', { class: 'stack' }, h('p', { role: 'status' }, sweeping ? 'Sweeping your Spam and Junk. The results will show here when it’s finished.' : 'Reading what’s left. This can take a minute.')) : null,
    waiting ? null : h('section', { class: 'stack' }, h('h2', null, `Deleted since the last digest: ${total}`),
      total ? data.deleted.map((g) => h('div', { class: 'line' }, h('div', { class: 'words' }, h('strong', null, g.why), h('span', { class: 'quiet' }, ` · ${g.note || g.count}`),
        some(g.why, g.mail, 5).map((m) => h('div', null, m.subject, h('span', { class: 'quiet' }, ` · ${m.from} · ${m.account}, ${m.forever ? 'deleted permanently' : 'in Trash'}`))), more(g.why, g.mail.length, 5))))
        : quiet('Nothing.')),
    waiting ? null : h('section', { class: 'stack' }, h('div', { class: 'top' }, h('h2', null, left.read ? `Still in Spam and Junk: ${left.folders.reduce((n, f) => n + f.total, 0)}` : 'Still in Spam and Junk'),
      nothing ? null : button('read', left.reading ? 'Reading…' : 'Check again', async () => { if (await act('read')) poll(); }, 'link', { disabled: Boolean(busy || left.reading) })),
    left.read ? quiet('If one is real, move it to your Inbox in your mail app.') : quiet(nothing ? 'No account is set up yet.' : 'Reading your Spam. This can take a minute.'),
    left.folders.map((f) => [f.problem && !data.accounts.some((a) => a.problem && a.folder === f.folder) ? h('p', { class: 'problem' }, `${f.folder}: ${f.problem}`) : null,
      some(f.folder, f.mail, 25).map((m) => h('div', { class: 'line' }, h('div', { class: 'words' }, h('strong', null, m.subject), h('div', { class: 'quiet' }, `${m.from} · ${f.label}`), h('div', null, m.reason)),
        h('div', { class: 'buttons' }, button('trash-' + m.id, busy === 'trash-' + m.id ? 'Moving…' : 'Trash it', () => act('trash', { id: m.id }, 'trash-' + m.id), null, { 'aria-label': `Trash “${m.subject}”`, disabled: Boolean(busy || data.running) }),
          button('make-' + m.id, 'Make a rule', () => makeRule(m), null, { 'aria-label': `Make a rule from “${m.subject}”` })))), more(f.folder, f.mail.length, 25)])),
    nothing ? null : monthly(data.month),
    data.problems.length ? h('section', { class: 'stack' }, h('h2', null, `Problems since the last digest: ${data.problems.length}`),
      some('problems', data.problems, 5).map((p, i) => h('div', { class: 'line' }, h('div', { class: 'words' }, p.text, p.at ? h('div', { class: 'quiet' }, p.at) : null), button('report-' + i, 'Report it', () => report(p.summary)))), more('problems', data.problems.length, 5)) : null,
  ];
}

// ---- Rules

const blank = () => ({ field: 'from', match: 'contains', pattern: '' });
const sentence = (r) => r.all.map(one).join(r.mode === 'any' ? ' or ' : ' and ') + (r.except.length ? ', except when ' + r.except.map(one).join(' or ') : '');
const one = (c) => `${words(FIELDS, c.field)} ${words(KINDS, c.match)} “${c.pattern}”`;

function edit(rule, index, from) {
  ui.edit = { rule: { mode: 'all', ...structuredClone(rule) }, index, from, name: rule.name, revision: data.revision };
  ui.tried = null; ui.error = ''; ui.remove = -1; ui.screen = 'rules';
  draw(); scrollTo(0, 0); document.getElementById('name')?.focus();
}
function makeRule(m) {
  const domain = m.address.includes('@') ? m.address.slice(m.address.lastIndexOf('@')) : '';
  edit({ name: domain ? `From ${domain.slice(1)}` : 'New rule', on: true, listed: false, all: [domain ? { field: 'from', match: 'contains', pattern: domain } : { field: 'subject', match: 'contains', pattern: m.subject }], except: [] }, null, `“${m.subject}” from ${m.from}`);
}
const asked = () => ({ rule: ui.edit.rule, index: ui.edit.index, revision: ui.edit.revision });
// After the rules changed elsewhere, find this one again, so that Save works the second time.
function refind() {
  if (!ui.edit || !data || ui.edit.revision === data.revision) return;
  const n = ui.edit.index === null ? -1 : data.rules.findIndex((r) => ui.edit.rule.id ? r.id === ui.edit.rule.id : r.name === ui.edit.name);
  ui.edit.index = n < 0 ? null : n; ui.edit.revision = data.revision;
}

function conditions(key, label) {
  const list = ui.edit.rule[key];
  return list.map((c, n) => h('div', { class: 'condition' }, pick(`${key}-field-${n}`, `${label} ${n + 1}: where to look`, FIELDS, c, 'field'), pick(`${key}-match-${n}`, `${label} ${n + 1}: how to match`, KINDS, c, 'match'),
    h('input', { id: `${key}-text-${n}`, 'aria-label': `${label} ${n + 1}: what to look for`, value: c.pattern, autocomplete: 'off', spellcheck: 'false', oninput: (e) => { c.pattern = e.target.value; untried(); } }),
    button(`${key}-remove-${n}`, 'Remove', () => { list.splice(n, 1); ui.tried = null; draw(); }, 'link', { 'aria-label': `Remove ${label.toLowerCase()} ${n + 1}` })));
}
function untried() { if (ui.tried) { ui.tried = null; document.getElementById('tried')?.remove(); } }

function editor() {
  const r = ui.edit.rule, t = ui.tried;
  return h('section', { class: 'card', 'aria-label': 'Rule' }, h('h2', null, ui.edit.index === null ? 'New rule' : 'Change rule'), ui.edit.from ? quiet(`Started from: ${ui.edit.from}`) : null,
    h('label', { class: 'field' }, 'Name', h('input', { id: 'name', value: r.name, autocomplete: 'off', maxlength: 100, oninput: (e) => { r.name = e.target.value; } })),
    h('div', { class: 'stack' }, h('label', { class: 'buttons' }, h('strong', { class: 'match-label' }, 'Move mail to Trash when'), pick('match-mode', 'Move mail to Trash when', [['all', 'All conditions match (AND)'], ['any', 'Any condition matches (OR)']], r, 'mode')),
      conditions('all', 'Condition'), h('div', null, button('add-all', 'Add a condition', () => { r.all.push(blank()); ui.tried = null; draw(); }, 'link'))),
    h('div', { class: 'stack' }, h('strong', null, 'Except when any of these is true'), r.except.length ? conditions('except', 'Exception') : quiet('No exceptions.'), h('div', null, button('add-except', 'Add an exception', () => { r.except.push(blank()); ui.tried = null; draw(); }, 'link'))),
    h('div', { class: 'line last' }, onOff('listed', r.listed, 'List each message', () => { r.listed = !r.listed; draw(); }), h('div', { class: 'words' }, h('strong', null, 'List each message'), h('div', { class: 'quiet' }, r.listed ? 'On: Home and the digest show the sender and subject of everything this rule catches.' : 'Off: Home and the digest show only how many it caught.'))),
    errorLine(),
    t ? h('div', { class: 'white', role: 'status', id: 'tried' }, h('strong', null, t.total ? 'Results for the messages tested' : 'No messages available to test'),
      quiet(t.total + ' tested · ' + t.caught.length + ' matched · ' + t.excluded + ' excluded by exceptions · ' + t.unknown + ' could not be evaluated'),
      t.coverage.map((f) => quiet(`${f.folder}: ${f.tested} tested · ${f.omitted} omitted`)),
      t.caught.length ? h('ul', null, t.caught.slice(0, 50).map((m) => h('li', null, m.subject, h('span', { class: 'quiet' }, ` · ${m.from}`)))) : null, t.caught.length > 50 ? quiet('The first 50 are shown.') : null,
      t.unread.length ? h('p', { class: 'problem' }, `${t.unread.join(' and ')} couldn’t be read, so it wasn’t tried there.`) : null, quiet('Nothing has been deleted.')) : null,
    h('div', { class: 'buttons' }, button('save', busy === 'rule/save' ? 'Saving…' : 'Save rule', async () => { const a = asked(); if (await act('rule/save', a)) { ui.edit = null; ui.tried = null; } else refind(); draw(); }, 'main'),
      button('try', busy === 'rule/try' ? 'Trying…' : 'Try it', async () => { ui.tried = null; const before = JSON.stringify(asked()); const a = await act('rule/try', asked()); if (a && ui.edit && before === JSON.stringify(asked())) { ui.tried = a.tried; draw(); document.getElementById('tried')?.scrollIntoView({ block: 'nearest' }); } }),
      button('cancel', 'Cancel', () => { ui.edit = null; ui.tried = null; ui.error = ''; draw(); })));
}

function rules() {
  const change = (name, index, rest) => act(name, { index, revision: data.revision, ...rest });
  const last = data.rules.length - 1;
  return [
    h('div', { class: 'top' }, h('div', null, h('h1', null, 'Rules'), quiet('Used in this order, on Gmail Spam and iCloud Junk. The first rule that matches moves the message to Trash.')),
      ui.edit ? null : button('add', 'Add a rule', () => edit({ name: '', on: true, listed: false, all: [blank()], except: [] }, null, ''), 'main')),
    ui.edit ? editor() : errorLine(),
    data.trackedDays < 30 ? quiet('Incomplete history · ' + data.trackedDays + ' of the last 30 days have recorded checks.') : null,
    h('section', null, h('div', { class: 'line' }, h('div', { class: 'words' }, h('strong', null, 'Sender’s domain doesn’t exist'), h('div', { class: 'quiet' }, `Built in, always checked before your rules. ${data.forever ? 'Deletes permanently' : 'Moves to Trash'}; change that in Settings.`))),
      ui.edit ? quiet('Save or cancel the rule above to see and change the others.') : data.rules.map((r, n) => h('div', { class: 'line' },
        r.broken ? null : onOff('on-' + n, r.on, `${r.name}: on`, () => change('rule/switch', n, { on: !r.on })),
        h('div', { class: 'words' }, h('strong', null, r.name), r.broken ? null : h('div', null, sentence(r)), r.problem ? h('div', { class: 'problem' }, r.problem) : null,
          r.broken ? null : h('div', { class: 'quiet' }, `${r.listed ? 'Lists each message' : 'Count only'} · Last 30 days: ${r.recent} · Total caught: ${r.total}, Last: ${r.hit ? r.hit.slice(2) : 'never'}`)),
        ui.remove === n ? h('div', { class: 'buttons' }, button('really-' + n, 'Delete this rule', async () => { ui.remove = -1; await change('rule/delete', n); }, 'danger'), button('keep-' + n, 'Keep it', () => { ui.remove = -1; draw(); }))
          : h('div', { class: 'buttons' }, button('up-' + n, '↑', () => change('rule/move', n, { to: n - 1 }), null, { 'aria-label': `Move ${r.name} up`, disabled: Boolean(busy) || n === 0 }), button('down-' + n, '↓', () => change('rule/move', n, { to: n + 1 }), null, { 'aria-label': `Move ${r.name} down`, disabled: Boolean(busy) || n === last }),
            r.broken ? null : button('edit-' + n, 'Edit', () => edit(r, n, ''), null, { 'aria-label': `Edit ${r.name}` }), button('delete-' + n, 'Delete', () => { ui.remove = n; draw(); document.getElementById('keep-' + n)?.focus(); }, null, { 'aria-label': `Delete ${r.name}` }))))),
  ];
}

// ---- Settings

function account(a) {
  const form = ui.accounts[a.kind] ||= { address: a.address, password: '' }, [page, how] = PASSWORD[a.kind], saving = busy === 'save-' + a.kind;
  const box = (key, label, more) => h('label', { class: 'field' }, label, h('input', { id: `${a.kind}-${key}`, value: form[key], autocomplete: 'off', spellcheck: 'false', oninput: (e) => { form[key] = e.target.value; }, ...more }));
  const save = async () => { ui.errorAt = a.kind; if (await act('account/save', { kind: a.kind, ...form }, 'save-' + a.kind)) { delete ui.accounts[a.kind]; draw(); poll(); } };
  return h('section', { class: 'card', 'aria-label': a.folder }, h('div', { class: 'top' }, h('h2', null, a.folder), a.set ? h('div', { class: 'state' }, h('span', null, a.on ? 'On' : 'Off'), onOff('on-' + a.kind, a.on, `Clean ${a.folder}`, () => { ui.errorAt = a.kind; act('account/switch', { kind: a.kind, on: !a.on }).then(poll); })) : null),
    h('div', { class: 'fields' }, box('address', `${a.label} address`, { type: 'email' }), box('password', 'App password', { type: 'password', placeholder: a.set ? 'Saved. Paste a new one to change it' : 'Paste it here' }), button('save-' + a.kind, saving ? 'Signing in…' : 'Save and test sign-in', save)),
    ui.errorAt === a.kind ? errorLine() : null, a.problem ? h('p', { class: 'problem' }, a.problem) : null,
    a.old ? quiet('The app password is still read from credentials.json. Choose Save and test sign-in to move it to the Keychain.') : a.set ? (a.on ? null : quiet(`Off: ${a.folder} is left alone.`)) : quiet('Not set up.'),
    h('p', null, h('a', { href: page, target: '_blank', rel: 'noopener noreferrer' }, `Make an app password for ${a.label}`), h('span', { class: 'quiet' }, ` ${how}`)));
}

function automatic() {
  const auto = data.auto, set = (on) => { ui.errorAt = 'auto'; act('auto', { on }).then((done) => { if (done) poll(); }); };
  return h('section', { class: 'card' }, h('h2', null, 'Automatic sweeping'),
    h('div', { class: 'line last' }, onOff('auto', auto.on, 'Sweep as soon as junk arrives', () => set(!auto.on)),
      h('div', { class: 'words' }, h('strong', null, 'Sweep as soon as junk arrives'), h('div', { class: 'quiet' }, auto.on ? 'On, while the Mac is on, awake and logged in.' : 'Off: mail is swept by the daily run, and when you open this panel or choose Sweep now.'))),
    auto.problem ? h('p', { class: 'problem' }, auto.problem) : null, ui.errorAt === 'auto' ? errorLine() : null,
    auto.stopped ? h('div', { class: 'stack' }, h('p', { class: 'problem' }, 'It has stopped. This can happen if the Mac restarts or you log out.'), h('div', { class: 'buttons' }, button('auto-start', 'Start again', () => set(true), 'main'))) : null,
    auto.on && !auto.stopped ? h('div', { class: 'stack' }, auto.watched.map(monitor)) : null,
    quiet(`Last automatic sweep: ${auto.last || 'not yet'}. It checks only new mail. The daily run and Sweep now check everything again.`));
}

// ---- Support. Drafts stay in this tab. Only fixed diagnostics come from the panel.
const contact = 'cyberadvisor@icloud.com';
const draft = { name: '', email: '', type: '', details: '', error: '' };

function report(summary) {
  if (draft.details.trim()) {
    if (!confirm('Replace your current details with this problem?')) return;
  }
  Object.assign(draft, { type: 'Problem', details: summary + '\n\nWhat I was doing: ', error: '' });
  go('support');
}

function createEmail() {
  const name = draft.name.trim(), email = draft.email.trim(), details = draft.details.trim();
  for (const [id, invalid, error] of [
    ['name', !name, 'Enter your name.'],
    ['email', !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email), 'Enter a valid contact email address.'],
    ['type', !draft.type, 'Choose Question, Problem or Suggestion.'],
    ['details', !details || details.length > 2000, 'Enter between 1 and 2,000 characters of details.'],
  ]) {
    if (invalid) {
      draft.error = error;
      draft.invalid = id;
      draw();
      document.getElementById('support-' + id).focus();
      return;
    }
  }
  const subject = 'My Spam Sieve ' + draft.type;
  const body = [details, '', 'Name: ' + name, 'Contact email: ' + email, 'Message Type: ' + draft.type,
    '', 'Diagnostics', data.support, '', 'Please attach any relevant screenshots or files before sending.'].join('\n');
  const encode = s => encodeURIComponent(s.replace(/\p{Surrogate}/gu, '�'));
  draft.error = '';
  location.href = 'mailto:' + contact + '?subject=' + encode(subject) + '&body=' + encode(body.replace(/\n/g, '\r\n'));
}

function support() {
  function changed(key, value) {
    draft[key] = value;
    if (draft.invalid === key) {
      draft.error = '';
      document.getElementById('support-error')?.remove();
    }
  }
  const field = (key, label, kind = 'text') => h('label', { class: 'field' }, label,
    h(kind === 'textarea' ? 'textarea' : 'input', {
      id: 'support-' + key, required: true, autocomplete: 'off', value: draft[key],
      ...(kind === 'textarea' ? { rows: 6 } : { type: kind }),
      oninput: e => changed(key, e.target.value),
    }));
  return [
    h('h1', null, 'Questions, Problems, Suggestions?'),
    h('section', { class: 'card' },
      h('p', null, 'Fill this in and My Spam Sieve writes an email for you to send from your own mail app. All fields are required.'),
      h('div', { class: 'fields' }, field('name', 'Name'), field('email', 'Contact email', 'email')),
      h('label', { class: 'field' }, 'Message Type', h('select', { id: 'support-type', required: true,
        value: draft.type, onchange: e => changed('type', e.target.value) },
        h('option', { value: '' }, 'Choose a message type'),
        ['Question', 'Problem', 'Suggestion'].map(t => h('option', { value: t }, t)))),
      field('details', 'Details (up to 2,000 characters)', 'textarea'),
      quiet('Leave out passwords and private mail. The draft includes app and macOS versions, monitoring status, the last successful sweep and error summaries. Check it and send it in your mail app.'),
      draft.error && h('p', { id: 'support-error', role: 'alert', class: 'problem' }, draft.error),
      h('div', { class: 'buttons' }, button('create-email', 'Create Email', createEmail, 'main'))),
  ];
}

function settings() {
  if (ui.recipient === null) ui.recipient = data.recipient;
  return [
    h('h1', null, 'Settings'), data.wrong.map((w) => h('p', { class: 'problem' }, w)), data.accounts.map(account),
    data.oldFile ? h('section', { class: 'card' }, h('h2', null, 'Old password file'), h('p', null, 'Gmail’s app password is in the Keychain now, so credentials.json isn’t needed. It holds the password as plain text.'), ui.errorAt === 'old' ? errorLine() : null,
      h('div', { class: 'buttons' }, ui.oldFile ? [button('old-yes', 'Delete it for good', () => { ui.errorAt = 'old'; ui.oldFile = false; act('old-file', { confirm: true }); }, 'danger'), button('old-no', 'Keep it', () => { ui.oldFile = false; draw(); })] : button('old', 'Delete credentials.json', () => { ui.oldFile = true; draw(); }))) : null,
    h('section', { class: 'card' }, h('h2', null, 'Deleting'), h('div', { class: 'line last' }, onOff('forever', data.forever, 'Delete permanently when the sender’s domain doesn’t exist', () => { ui.errorAt = 'forever'; act('forever', { on: !data.forever }); }),
      h('div', { class: 'words' }, h('strong', null, 'Delete permanently when the sender’s domain doesn’t exist'), h('div', { class: 'quiet' }, `${data.forever ? 'On: this mail can’t be recovered.' : 'Off: this mail goes to Trash.'} Mail caught by rules or a domain without a dot always goes to Trash.`))), ui.errorAt === 'forever' ? errorLine() : null),
    h('section', { class: 'card' }, h('h2', null, 'Digest'), h('div', { class: 'fields' }, h('label', { class: 'field' }, 'Send it to', h('input', { id: 'recipient', type: 'email', value: ui.recipient, autocomplete: 'off', oninput: (e) => { ui.recipient = e.target.value; } })),
      button('save-recipient', 'Save', async () => { ui.errorAt = 'digest'; if (await act('recipient', { address: ui.recipient })) { ui.recipient = null; draw(); } })), ui.errorAt === 'digest' ? errorLine() : null,
    h('div', { class: 'line' }, onOff('attention-only', data.attentionOnly, 'Only when attention is required', () => { ui.errorAt = 'digest'; act('delivery', { on: !data.attentionOnly }); }),
      h('div', { class: 'words' }, h('strong', null, 'Only when attention is required'),
        quiet(data.attentionOnly ? 'New messages, problems and a weekly confirmation during quiet periods. Daily sweeping continues.' : 'Off. You receive a digest every day.'))),
    quiet('It shows a count for each rule. To list a rule’s messages too in the digest and on Home, edit the rule. Mail from domains that don’t exist is only ever counted.')),
    automatic(),
    h('section', { class: 'card', id: 'usage-card' }, h('h2', null, 'Usage reporting'),
      h('div', { class: 'line last' }, onOff('usage', data.usage, 'Share a weekly usage count', () => { ui.errorAt = 'usage'; act('usage', { on: !data.usage }); }),
        h('div', { class: 'words' }, h('strong', null, 'Share a weekly usage count'),
          quiet(data.usage ? 'On. The first count waits at least 24 hours.' : 'Off. No usage counts are sent.'))),
      quiet('This helps estimate how many copies of My Spam Sieve are in use. After a successful sweep, the app sends its name and version to GoatCounter at most once a week. No mail, account details or device identifiers are included.'),
      quiet('GoatCounter sees your IP address when the request arrives. ', h('a', { href: 'https://www.goatcounter.com/help/privacy', target: '_blank', rel: 'noopener noreferrer' }, 'GoatCounter privacy policy')),
      ui.errorAt === 'usage' ? errorLine() : null),
    h('section', { class: 'card' }, h('h2', null, 'Questions, Problems, Suggestions?'),
      quiet('Prepare a support email to review and send from your mail app.'),
      h('div', { class: 'buttons' }, button('contact', 'Contact support', () => go('support')))),
    h('section', { class: 'card' }, h('h2', null, 'Daily run'), h('p', null, 'The time is set in the Shortcuts app: open Automation and choose the Spam Sieve one. It sweeps, checks whether a digest is due, then starts automatic sweeping again if it’s on and had stopped.'), quiet(`Last daily run: ${data.daily || 'not yet'}.`)),
  ];
}

// ---- drawing

function go(screen) {
  Object.assign(ui, { screen, edit: null, tried: null, error: '', errorAt: '', remove: -1, oldFile: false, accounts: {}, recipient: null });
  draw(); scrollTo(0, 0); document.getElementById('main').focus({ preventScroll: true });
}

function draw() {
  if (!data) return;
  const had = document.activeElement, id = had && had.id, main = document.getElementById('main');
  let spot = null;
  try { spot = had && ['INPUT', 'TEXTAREA'].includes(had.tagName) ? [had.selectionStart, had.selectionEnd] : null; } catch { /* not every box has one */ }
  document.getElementById('side').replaceChildren(...SCREENS.map(([s, t]) => h('button', { type: 'button', id: 'go-' + s, 'aria-current': (ui.screen === 'support' ? 'settings' : ui.screen) === s ? 'page' : null, onclick: () => go(s) }, t)));
  main.replaceChildren(...{ home, rules, settings, support }[ui.screen]().flat(3).filter(Boolean));
  main.setAttribute('aria-busy', String(Boolean(busy)));
  const again = id && document.getElementById(id);
  if (again && again !== document.activeElement) {
    again.focus({ preventScroll: true });
    if (spot && spot[0] !== null) try { again.setSelectionRange(...spot); } catch { /* as above */ }
  }
}

// ---- starting

(async () => {
  const key = location.hash.slice(1);
  if (key) {
    history.replaceState(null, '', '/');
    const reply = await call('open', { key, sweep: true });
    if (!reply || !reply.session) return;
    session = reply.session;
    try { sessionStorage.setItem('session', session); } catch { /* it lasts until the page is reloaded */ }
  } else {
    try { session = sessionStorage.getItem('session'); } catch { session = null; }
  }
  if (!session) { closed('This page needs opening again'); return; }
  await poll();
  if (!data && !document.querySelector('#main h1')) document.getElementById('main').replaceChildren(h('p', { class: 'problem', role: 'alert' }, 'Something unexpected went wrong. Close this page and open the control panel again.'));
  document.addEventListener('visibilitychange', () => { if (!document.hidden && data) poll(); });
})();
