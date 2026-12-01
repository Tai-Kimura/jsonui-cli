/* ---------- proposals and reminders from the intake (design docs/plans/2026-12-01-viz-intake-proposals-design.md) ----------
   Requester 12-01: 「このやりとりとmuseのUIを元に提案機能を設計してほしい」, and 「slackの仕分けられないに分別されたような
   ケースをちゃんと拾う」. The header's chip (beside the waits) counts the proposals shown; it lights while one is new since
   the board was last opened. The board (a page-wide dialog) lists the cards by tab: 提案 (new), あとで (snoozed),
   済み・止めた, 記録 (what is planned, the audit, what was learned and forgetting it). A card shows what, why (the
   rule's name or the class's words, never the model's text), the mail it came from and when; its buttons only change the
   book, except 作業セッションに渡す (a preview first: the person's words over the proposal as wrapped data, sent on 送る)
   and タスクにする (a draft on the sorting factory's board). Every word from outside is escaped; only a permalink the
   server kept (the mail's own page) is a link. Live only (the demo has no intake). ---------- */
const pbEl = $('pb');
const PB = { open: false, opener: null, tab: 'open', data: null, fetchedAt: 0, loading: false, hand: null, sig: '' };
const PB_TABS = ['open', 'later', 'closed', 'log'];
const PB_POLL_MS = 3000;
const PB_KIND = { incident: 'pb.kind.incident', remind: 'pb.kind.remind', route: 'pb.kind.route' };
const PB_CAT = { security: 'pb.cat.security', account: 'pb.cat.account', deadline: 'pb.cat.deadline', other_action: 'pb.cat.other_action' };
const PB_REASON = { person: 'pb.reason.person', recovered: 'pb.reason.recovered', task: 'pb.reason.task', candidate: 'pb.reason.candidate',
  gone: 'pb.reason.gone', routed: 'pb.reason.routed' };
const PB_SCOPE = { one: 'pb.stop.one', sender: 'pb.stop.sender', category: 'pb.stop.category', rule: 'pb.stop.rule', kind: 'pb.stop.kind', maxOpen: 'pb.stop.maxOpen' };
const PB_EVENT = { made: 'pb.ev.made', bumped: 'pb.ev.bumped', judged: 'pb.ev.judged', skipped: 'pb.ev.skipped', candidate: 'pb.ev.candidate',
  orphanRecovery: 'pb.ev.orphanRecovery', pairedEarly: 'pb.ev.pairedEarly', reshown: 'pb.ev.reshown', woke: 'pb.ev.woke',
  noRecoverySeen: 'pb.ev.noRecoverySeen', snoozed: 'pb.ev.snoozed', done: 'pb.ev.done', stopped: 'pb.ev.stopped',
  restored: 'pb.ev.restored', handed: 'pb.ev.handed', tasked: 'pb.ev.tasked', routed: 'pb.ev.routed', ruleLearned: 'pb.ev.ruleLearned',
  forgot: 'pb.ev.forgot' };
const PB_SAID = { seen: 'pb.said.seen', snooze: 'pb.said.snooze', done: 'pb.said.done', stop: 'pb.said.stop', restore: 'pb.said.restore',
  learn: 'pb.said.learn', forget: 'pb.said.forget', route: 'pb.said.route', task: 'pb.said.taskDone' };
const PB_EMPTY = { open: 'pb.empty.open', later: 'pb.empty.later', closed: 'pb.empty.closed' };
const PB_UPCOMING = { woke: 'pb.up.woke', reshown: 'pb.up.reshown', shown: 'pb.up.shown' };
const PB_SNOOZE = [['1h', 'pb.snooze.1h'], ['evening', 'pb.snooze.evening'], ['morning', 'pb.snooze.morning'], ['monday', 'pb.snooze.monday']];
const pbLive = () => SOURCE.mode === 'live' && typeof LIVE !== 'undefined';
function pbSlice() {
  if (!pbLive()) return null;
  const s = LIVE.slices.slack;
  return s && typeof s === 'object' && s.proposals && typeof s.proposals === 'object' ? s.proposals : null;
}
const pbTime = (ms) => {
  if (!ms) return '';
  const d = new Date(Number(ms));
  const pad = (x) => String(x).padStart(2, '0');
  return `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
const pbTsTime = (ts) => pbTime(Math.round(Number(ts) * 1000));

/* ---------- the chip ---------- */
function pbChip() {
  const s = pbSlice(), chip = $('chip-prop');
  const n = s ? Number(s.new) || 0 : 0;
  chip.hidden = !s || (!n && !PB.open);
  if (chip.hidden) return;
  setText(chip, tl('pb.chip', { n }));
  chip.classList.toggle('pb-hot', !!s && Number(s.hot) > 0);
  const aria = tl('pb.chip.aria', { n, hot: s ? Number(s.hot) || 0 : 0 });
  if (chip.getAttribute('aria-label') !== aria) chip.setAttribute('aria-label', aria);
}
$('chip-prop').addEventListener('click', (e) => pbOpen(e.currentTarget));

/* ---------- the server ---------- */
async function pbPost(body) {
  if (typeof NET === 'undefined') return { ok: false, status: 0, error: tl('live.offline') };
  try {
    const res = await fetch('/api/slack/proposals', {
      method: 'POST', cache: 'no-store', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-Jui-Viz-Token': NET.token },
      body: JSON.stringify(body),
    });
    let got = null;
    try { got = await res.json(); } catch (err) { got = null; }
    if (res.ok) return { ok: true, status: res.status, body: got || {} };
    return { ok: false, status: res.status, error: (got && got.error) || String(res.status) };
  } catch (err) { return { ok: false, status: 0, error: tl('live.offline') }; }
}
async function pbLoad() {
  if (PB.loading) return;
  PB.loading = true;
  const got = await pbPost({ op: 'list', audit: PB.tab === 'log' });
  PB.loading = false;
  PB.fetchedAt = Date.now();
  if (got.ok) { PB.data = got.body; PB.error = null; } else PB.error = got.error;
  pbRender();
}
async function pbAct(body, btn) {
  const card = btn && btn.closest('.pb-card');
  const buttons = card ? card.querySelectorAll('button, select, input') : [];
  for (const b of buttons) b.disabled = true;
  const got = await pbPost(body);
  for (const b of buttons) b.disabled = false;
  pbSay(got.ok ? tl(PB_SAID[body.op] || 'pb.said.done') : tl('pb.said.failed', { why: got.error || '' }), !got.ok);
  if (got.ok && body.op === 'task') pbSay(got.body.existing ? tl('pb.said.taskExisting', { id: String(got.body.existing) }) : tl('pb.said.task', { id: String(got.body.task || '') }));
  await pbLoad();
  return got;
}
function pbSay(text, bad = false) {
  const el = $('pb-said');
  setText(el, text);
  el.classList.toggle('pb-bad', !!bad);
}

/* ---------- the board ---------- */
function pbOpen(opener) {
  if (!pbLive()) return;
  PB.open = true; PB.opener = opener || null; PB.sig = '';
  showOverlay(pbEl);
  $('chip-prop').setAttribute('aria-expanded', 'true');
  pbTabs();
  pbLoad();
  pbPost({ op: 'seen' });
  $('pb-close').focus({ preventScroll: true });
}
function pbClose(back = true) {
  if (!PB.open) return;
  pbHandClose(false);
  PB.open = false;
  hideOverlay(pbEl);
  $('chip-prop').setAttribute('aria-expanded', 'false');
  const to = PB.opener; PB.opener = null;
  if (back && to && document.contains(to)) to.focus({ preventScroll: true });
}
function pbTabs() {
  for (const b of pbEl.querySelectorAll('[data-pb-tab]')) {
    const on = b.dataset.pbTab === PB.tab;
    b.setAttribute('aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
  }
}
function pbOfTab(tab) {
  const rows = (PB.data && Array.isArray(PB.data.proposals)) ? PB.data.proposals : [];
  if (tab === 'open') return rows.filter((p) => p.state === 'new' && p.shown);
  if (tab === 'later') return rows.filter((p) => p.state === 'snoozed' || (p.state === 'new' && !p.shown));
  if (tab === 'closed') return rows.filter((p) => p.state === 'done' || p.state === 'stopped');
  return [];
}
function pbRender() {
  if (!PB.open) return;
  const d = PB.data;
  for (const t of PB_TABS.slice(0, 3)) {
    const b = pbEl.querySelector(`[data-pb-tab="${CSS.escape(t)}"] .pb-tab-n`);
    if (b) setText(b, String(pbOfTab(t).length));
  }
  setText($('pb-note'), PB.error ? tl('pb.error', { why: PB.error }) : (d && !d.enabled ? tl('pb.off') : ''));
  const sig = JSON.stringify([PB.tab, d, PB.error]);
  if (sig === PB.sig) return;
  // a menu or a field the person is in keeps its place: the list is drawn again when they leave it
  const body = $('pb-body'), fo = document.activeElement;
  if (fo && body.contains(fo) && (fo.matches('input, select, textarea') || fo.closest('details[open]'))) return;
  PB.sig = sig;
  setHTML(body, PB.tab === 'log' ? pbLogHTML(d) : pbListHTML(pbOfTab(PB.tab), d));
}
function pbListHTML(rows, d) {
  if (!rows.length) return `<p class="dev-note pb-empty">${esc(tl(PB_EMPTY[PB.tab] || 'pb.empty.open'))}</p>`;
  return `<ol class="pb-cards">${rows.map((p) => pbCardHTML(p, d)).join('')}</ol>`;
}
function pbTitle(p) {
  const m = (p.mails || [])[p.mails.length - 1] || {};
  if (p.kind === 'incident') return tl('pb.title.incident', { rule: String(p.rule || ''), key: String(p.key || '') });
  if (p.kind === 'route') return tl('pb.title.route', { where: m.source === 'gmail' ? tl('pb.src.mail') : tl('pb.src.chat') });
  return String(m.subject || '') || tl('pb.title.remind');
}
function pbWhy(p) {
  if (p.kind === 'incident') {
    const why = p.by === 'llm' ? tl('pb.why.incident.llm') : tl('pb.why.incident.rule', { rule: String(p.rule || '') });
    return `${why} · ${tl('pb.why.incident.count', { n: Number(p.count) || 1, last: pbTime(p.lastAt) })}`;
  }
  if (p.kind === 'route') {
    const g = p.guess || {};
    if (g.followed) return tl('pb.why.route.followed', { guess: String(g.choice || '?') });
    return tl('pb.why.route', { guess: String(g.choice || '?'), sure: typeof g.confidence === 'number' ? `${Math.round(g.confidence * 100)}%` : '?' });
  }
  const cat = PB_CAT[p.category] ? tl(PB_CAT[p.category]) : '';
  return p.by === 'rule' ? tl('pb.why.remind.rule', { rule: String(p.rule || ''), cat }) : tl('pb.why.remind.llm', { cat });
}
function pbMailHTML(m, more) {
  const who = String(m.user || ''), subj = String(m.subject || '');
  const linkHTML = m.permalink ? `<a class="pb-link" href="${esc(m.permalink)}" target="_blank" rel="noopener noreferrer">${esc(tl('pb.mail.open'))}</a>` : '';
  const headHTML = m.head ? `<span class="pb-head">${esc(String(m.head))}</span>` : '';
  const whereHTML = m.channel && m.source !== 'gmail' ? `<span class="pb-where">${esc(String(m.channel))}</span>` : '';
  return `<p class="pb-mail"><span class="pb-from">${esc(who)}</span>${whereHTML}${subj ? `<span class="pb-subject">${esc(subj)}</span>` : ''}`
    + `<span class="pb-when">${esc(pbTsTime(m.ts))}</span>${linkHTML}${more ? `<span class="pb-more">${esc(tl('pb.mail.more', { n: more }))}</span>` : ''}</p>${headHTML}`;
}
function pbMarksHTML(p) {
  const marksHTML = [], mk = p.marks || {};
  if (mk.spam) marksHTML.push(`<span class="pb-badge pb-spam">${esc(tl('pb.mark.spam'))}</span>`);
  for (const h of (mk.handed || []).slice(-1)) marksHTML.push(`<span class="pb-badge">${esc(tl('pb.mark.handed', { who: String(h.session || ''), at: pbTime(h.at) }))}</span>`);
  if (mk.tasked) marksHTML.push(`<span class="pb-badge">${esc(tl('pb.mark.tasked', { id: String(mk.tasked) }))}</span>`);
  if (mk.noRecoverySeen) marksHTML.push(`<span class="pb-badge pb-warn">${esc(tl('pb.mark.noRecovery'))}</span>`);
  return marksHTML.join('');
}
function pbWhenHTML(p) {
  const out = [];
  if (p.kind === 'incident') out.push(tl('pb.when.since', { at: pbTime(p.firstAt) }));
  if (p.due) out.push(tl('pb.when.due', { day: String(p.due) }));
  if (p.state === 'new' && p.kind === 'remind' && p.nextAt) out.push(tl('pb.when.next', { at: pbTime(p.nextAt) }));
  if (p.state === 'snoozed') out.push(tl('pb.when.until', { at: pbTime(p.until) }));
  if (p.state === 'new' && !p.shown) out.push(tl('pb.when.shownAt', { at: pbTime(p.visibleAt) }));
  if (p.state === 'done') out.push(tl(PB_REASON[p.doneReason] || 'pb.reason.person', { at: pbTime(p.doneAt), to: String(p.routedTo || '') }));
  if (p.state === 'stopped') out.push(tl('pb.when.stopped', { at: pbTime(p.stoppedAt), how: tl(PB_SCOPE[p.stopScope] || 'pb.stop.one') }));
  return out.length ? `<p class="pb-time">${out.map((x) => esc(x)).join(' · ')}</p>` : '';
}
function pbCardHTML(p, d) {
  const mails = p.mails || [], last = mails[mails.length - 1] || {};
  const cand = (p.marks || {}).recoveryCandidate;
  const closedHTML = p.closedBy ? `<p class="pb-closed">${esc(tl('pb.closedBy', { subject: String(p.closedBy.subject || ''), who: String(p.closedBy.user || '') }))}</p>` : '';
  const candHTML = cand && (p.state === 'new' || p.state === 'snoozed')
    ? `<p class="pb-cand">${esc(tl(cand.spam ? 'pb.cand.spam' : 'pb.cand', { subject: String(cand.subject || '') }))}</p>` : '';
  return `<li class="pb-card" data-pb-id="${esc(p.id)}" data-pb-kind="${esc(p.kind)}" tabindex="-1">`
    + `<div class="pb-top"><span class="pb-badge pb-kind" data-kind="${esc(p.kind)}">${esc(tl(PB_KIND[p.kind] || 'pb.kind.remind'))}</span>`
    + (PB_CAT[p.category] ? `<span class="pb-badge">${esc(tl(PB_CAT[p.category]))}</span>` : '')
    + pbMarksHTML(p) + `<span class="pb-id">${esc(p.id)}</span></div>`
    + `<h3 class="pb-title">${esc(pbTitle(p))}</h3>`
    + `<p class="pb-why">${esc(tl('pb.why.label'))} ${esc(pbWhy(p))}</p>`
    + pbWhenHTML(p) + pbMailHTML(last, Math.max(0, (Number(p.count) || mails.length) - 1)) + candHTML + closedHTML
    + pbActsHTML(p, d) + '</li>';
}
function pbActsHTML(p, d) {
  if (p.state === 'done' || p.state === 'stopped') {
    return `<div class="pb-acts"><button type="button" class="wb-btn" data-pb-act="restore">${esc(tl('pb.act.restore'))}</button>`
      + (p.learnable ? `<button type="button" class="wb-btn" data-pb-act="learn">${esc(tl('pb.act.learn', { rule: String(p.rule || '') }))}</button>` : '') + '</div>';
  }
  const cand = (p.marks || {}).recoveryCandidate;
  const snoozeHTML = `<details class="pb-menu"><summary class="wb-btn">${esc(tl('pb.act.snooze'))}</summary><div class="pb-pop" role="group">`
    + PB_SNOOZE.map(([k, key]) => `<button type="button" class="wb-btn" data-pb-act="snooze" data-pb-until="${esc(k)}">${esc(tl(key))}</button>`).join('')
    + `<label class="pb-field">${esc(tl('pb.snooze.at'))}<input type="datetime-local" data-pb-until-at></label>`
    + `<button type="button" class="wb-btn" data-pb-act="snooze" data-pb-until="at">${esc(tl('pb.snooze.go'))}</button></div></details>`;
  const doneHTML = cand
    ? `<details class="pb-menu"><summary class="wb-btn">${esc(tl('pb.act.done'))}</summary><div class="pb-pop" role="group">`
      + `<button type="button" class="wb-btn" data-pb-act="done">${esc(tl('pb.act.done.plain'))}</button>`
      + `<button type="button" class="wb-btn" data-pb-act="done" data-pb-cand="1">${esc(tl('pb.act.done.cand'))}</button></div></details>`
    : `<button type="button" class="wb-btn" data-pb-act="done">${esc(tl(p.kind === 'route' ? 'pb.act.done.keep' : 'pb.act.done'))}</button>`;
  const scopes = ['one', 'sender'].concat(p.category ? ['category'] : [], p.rule ? ['rule'] : [], ['kind']);
  const stopHTML = `<details class="pb-menu"><summary class="wb-btn">${esc(tl('pb.act.stop'))}</summary><div class="pb-pop" role="group">`
    + scopes.map((s) => `<button type="button" class="wb-btn" data-pb-act="stop" data-pb-scope="${esc(s)}">${esc(tl(PB_SCOPE[s], { kind: tl(PB_KIND[p.kind] || 'pb.kind.remind') }))}</button>`).join('')
    + '</div></details>';
  if (p.kind === 'route') {
    const projects = (d && Array.isArray(d.projects)) ? d.projects : [];
    const pickHTML = `<label class="pb-field pb-route">${esc(tl('pb.route.to'))}<select data-pb-project>`
      + `<option value="">${esc(tl('pb.route.choose'))}</option>`
      + projects.map((x) => `<option value="${esc(String(x.id))}"${(p.guess || {}).choice === x.id ? ' selected' : ''}>${esc(String(x.id))}</option>`).join('')
      + `</select></label><button type="button" class="wb-btn sf-go" data-pb-act="route">${esc(tl('pb.act.route'))}</button>`;
    return `<div class="pb-acts">${pickHTML}${snoozeHTML}${doneHTML}${stopHTML}</div>`;
  }
  return `<div class="pb-acts"><button type="button" class="wb-btn sf-go" data-pb-act="handoff">${esc(tl('pb.act.handoff'))}</button>`
    + `<button type="button" class="wb-btn" data-pb-act="task">${esc(tl('pb.act.task'))}</button>${snoozeHTML}${doneHTML}${stopHTML}</div>`;
}
function pbLogHTML(d) {
  if (!d) return `<p class="dev-note">${esc(tl('pb.loading'))}</p>`;
  const up = Array.isArray(d.upcoming) ? d.upcoming : [];
  const upHTML = up.length
    ? `<ol class="pb-up">${up.map((u) => `<li><span class="pb-when">${esc(pbTime(u.at))}</span> ${esc(tl(PB_UPCOMING[u.what] || 'pb.up.shown', { id: String(u.proposal || '') }))}</li>`).join('')}</ol>`
    : `<p class="dev-note">${esc(tl('pb.up.none'))}</p>`;
  const rows = Array.isArray(d.audit) ? d.audit : [];
  const rowsHTML = rows.map((r) => `<tr><td>${esc(pbTime(r.at))}</td><td>${esc(tl(PB_EVENT[r.event] || 'pb.ev.other', { event: String(r.event || '') }))}</td>`
    + `<td>${esc(String(r.proposal || ''))}</td><td>${esc(pbAuditWhat(r))}</td></tr>`).join('');
  const L = d.learned || {};
  const incHTML = (L.incidents || []).map((x) => `<li><span>${esc(String(x.ikey || '').replace('|', ' · '))}</span>`
    + `<button type="button" class="wb-btn" data-pb-forget="incident" data-pb-ikey="${esc(String(x.ikey || ''))}">${esc(tl('pb.forget.one'))}</button></li>`).join('');
  const muteHTML = (d.mute || []).map((m) => `<li>${esc(Object.entries(m).map(([k, v]) => `${k}: ${v}`).join(''))}</li>`).join('');
  return `<section class="pb-sec"><h3>${esc(tl('pb.log.upcoming'))}</h3>${upHTML}</section>`
    + `<section class="pb-sec"><h3>${esc(tl('pb.log.learned'))}</h3>`
    + `<p class="dev-note">${esc(tl('pb.log.learned.note'))}</p>`
    + `<ul class="pb-learned">${incHTML || `<li class="dev-note">${esc(tl('pb.log.noIncidents'))}</li>`}</ul>`
    + `<p class="pb-forgets"><button type="button" class="wb-btn" data-pb-forget="orphans">${esc(tl('pb.forget.orphans', { n: Number((L.orphans || []).length) }))}</button>`
    + `<button type="button" class="wb-btn" data-pb-forget="learned">${esc(tl('pb.forget.learned', { n: Number((L.rules || []).length) }))}</button>`
    + `<button type="button" class="wb-btn" data-pb-forget="mails">${esc(tl('pb.forget.mails', { n: Number(L.mails) || 0 }))}</button></p>`
    + `<p class="pb-forgets"><label class="pb-field"><input type="checkbox" data-pb-forget-sure> ${esc(tl('pb.forget.sure'))}</label>`
    + `<label class="pb-field"><input type="checkbox" data-pb-forget-audit> ${esc(tl('pb.forget.audit'))}</label>`
    + `<button type="button" class="wb-btn pb-danger" data-pb-forget="all" disabled>${esc(tl('pb.forget.all'))}</button></p>`
    + (muteHTML ? `<h4>${esc(tl('pb.log.mute'))}</h4><ul class="pb-learned">${muteHTML}</ul><p class="dev-note">${esc(tl('pb.log.mute.note'))}</p>` : '')
    + '</section>'
    + `<section class="pb-sec"><h3>${esc(tl('pb.log.audit'))}</h3>`
    + (rows.length ? `<div class="pb-tablewrap"><table class="pb-audit"><thead><tr><th>${esc(tl('pb.log.at'))}</th><th>${esc(tl('pb.log.event'))}</th>`
      + `<th>${esc(tl('pb.log.proposal'))}</th><th>${esc(tl('pb.log.what'))}</th></tr></thead><tbody>${rowsHTML}</tbody></table></div>`
      : `<p class="dev-note">${esc(tl('pb.log.none'))}</p>`) + '</section>';
}
function pbAuditWhat(r) {
  const bits = [];
  if (r.by) bits.push(String(r.by));
  for (const k of ['kind', 'rule', 'category', 'key', 'reason', 'scope', 'session', 'task', 'to', 'why', 'what']) if (r[k]) bits.push(`${k}=${r[k]}`);
  if (r.subject) bits.push(String(r.subject));
  if (r.sender) bits.push(String(r.sender));
  return bits.join(' · ').slice(0, 300);
}

/* ---------- 作業セッションに渡す: the preview, then 送る ---------- */
async function pbHandOpen(id, opener, withBody = false) {
  const got = await pbPost({ op: 'preview', id, withBody });
  if (!got.ok) { pbSay(tl('pb.said.failed', { why: got.error || '' }), true); return; }
  const b = got.body;
  const keepNote = PB.hand && PB.hand.id === id ? $('pb-hand-note').value : null;
  PB.hand = { id, rev: b.rev, opener: PB.hand && PB.hand.id === id ? PB.hand.opener : opener };
  setText($('pb-hand-h'), tl('pb.hand.title', { id: String(b.id) }));
  const sel = $('pb-hand-to'), targets = Array.isArray(b.targets) ? b.targets : [];
  const was = sel.value;
  setHTML(sel, `<option value="">${esc(tl('pb.hand.choose'))}</option>` + targets.map((t) => `<option value="${esc(String(t.sessionId))}"${t.canPrompt ? '' : ' disabled'}>`
    + `${esc(String(t.title || t.label || t.sessionId))}${t.project ? ` (${esc(String(t.project))})` : ''}${t.canPrompt ? '' : ` — ${esc(String(t.why || ''))}`}</option>`).join(''));
  if (was) sel.value = was;
  $('pb-hand-note').value = keepNote != null ? keepNote : String(b.note || '');
  $('pb-hand-body').checked = !!withBody;
  setText($('pb-hand-lead'), String(b.lead || ''));
  setText($('pb-hand-block'), String(b.block || ''));
  setText($('pb-hand-said'), '');
  $('pb-hand').hidden = false;
  $('pb-hand-note').focus({ preventScroll: true });
}
function pbHandClose(back = true) {
  if ($('pb-hand').hidden) return false;
  $('pb-hand').hidden = true;
  const to = PB.hand && PB.hand.opener; PB.hand = null;
  if (back && to && document.contains(to)) to.focus({ preventScroll: true });
  return true;
}
$('pb-hand-body').addEventListener('change', (e) => { if (PB.hand) pbHandOpen(PB.hand.id, null, e.target.checked); });
$('pb-hand-close').addEventListener('click', () => pbHandClose());
$('pb-hand-send').addEventListener('click', async (e) => {
  if (!PB.hand) return;
  const sid = $('pb-hand-to').value;
  if (!sid) { setText($('pb-hand-said'), tl('pb.hand.needTo')); return; }
  e.currentTarget.disabled = true;
  const got = await pbPost({ op: 'handoff', id: PB.hand.id, rev: PB.hand.rev, sessionId: sid, note: $('pb-hand-note').value, withBody: $('pb-hand-body').checked });
  e.currentTarget.disabled = false;
  if (!got.ok) { setText($('pb-hand-said'), tl('pb.said.failed', { why: got.error || '' })); if (got.status === 409) pbHandOpen(PB.hand.id, null, $('pb-hand-body').checked); return; }
  pbHandClose();
  pbSay(tl('pb.said.handoff'));
  pbLoad();
});

/* ---------- presses ---------- */
pbEl.addEventListener('click', async (e) => {
  const tab = e.target.closest('[data-pb-tab]');
  if (tab) { PB.tab = tab.dataset.pbTab; PB.sig = ''; pbTabs(); pbLoad(); return; }
  if (e.target.closest('#pb-close')) { pbClose(); return; }
  const forget = e.target.closest('[data-pb-forget]');
  if (forget) {
    const body = { op: 'forget', what: forget.dataset.pbForget };
    if (body.what === 'incident') body.ikey = forget.dataset.pbIkey;
    if (body.what === 'all') body.keepAudit = !pbEl.querySelector('[data-pb-forget-audit]').checked;
    await pbAct(body, forget);
    return;
  }
  const b = e.target.closest('[data-pb-act]');
  if (!b) return;
  const card = b.closest('.pb-card'), id = card && card.dataset.pbId, act = b.dataset.pbAct;
  if (!id) return;
  if (act === 'handoff') { pbHandOpen(id, b); return; }
  if (act === 'task') { const p = pbFind(id); await pbAct({ op: 'task', id, title: p ? pbTitle(p) : '' }, b); return; }
  if (act === 'snooze') {
    let until = b.dataset.pbUntil;
    if (until === 'at') {
      const v = card.querySelector('[data-pb-until-at]').value;
      const t = v ? new Date(v).getTime() : NaN;
      if (!Number.isFinite(t)) { pbSay(tl('pb.snooze.need'), true); return; }
      until = t;
    }
    await pbAct({ op: 'snooze', id, until }, b);
    return;
  }
  if (act === 'done') { await pbAct({ op: 'done', id, withCandidate: b.dataset.pbCand === '1' }, b); return; }
  if (act === 'stop') { await pbAct({ op: 'stop', id, scope: b.dataset.pbScope }, b); return; }
  if (act === 'route') {
    const project = card.querySelector('[data-pb-project]').value;
    if (!project) { pbSay(tl('pb.route.need'), true); return; }
    await pbAct({ op: 'route', id, project }, b);
    return;
  }
  if (act === 'restore' || act === 'learn') await pbAct({ op: act, id }, b);
});
pbEl.addEventListener('change', (e) => {
  if (e.target.matches('[data-pb-forget-sure]')) pbEl.querySelector('[data-pb-forget="all"]').disabled = !e.target.checked;
});
pbEl.addEventListener('focusout', () => { setTimeout(() => { if (PB.open) pbRender(); }, 0); });
const pbFind = (id) => ((PB.data && PB.data.proposals) || []).find((p) => p.id === id) || null;
pbEl.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    e.preventDefault(); e.stopPropagation();
    const menu = pbEl.querySelector('details.pb-menu[open]');
    if (pbHandClose()) return;
    if (menu) { menu.open = false; menu.querySelector('summary').focus({ preventScroll: true }); return; }
    pbClose();
    return;
  }
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    const t = e.target.closest('[data-pb-tab]');
    if (!t) return;
    e.preventDefault();
    const i = (PB_TABS.indexOf(t.dataset.pbTab) + (e.key === 'ArrowRight' ? 1 : PB_TABS.length - 1)) % PB_TABS.length;
    PB.tab = PB_TABS[i]; PB.sig = ''; pbTabs(); pbLoad();
    pbEl.querySelector(`[data-pb-tab="${CSS.escape(PB.tab)}"]`).focus();
    return;
  }
  // in a card (not in a field): S puts it off an hour, D is done
  const card = e.target.closest && e.target.closest('.pb-card');
  if (!card || e.altKey || e.ctrlKey || e.metaKey || e.target.matches('input, select, textarea')) return;
  const k = e.key.toLowerCase();
  if (k === 's' && card.querySelector('[data-pb-until="1h"]')) { e.preventDefault(); pbAct({ op: 'snooze', id: card.dataset.pbId, until: '1h' }, card.querySelector('[data-pb-until="1h"]')); }
  if (k === 'd' && card.querySelector('[data-pb-act="done"]')) { e.preventDefault(); pbAct({ op: 'done', id: card.dataset.pbId }, card.querySelector('[data-pb-act="done"]')); }
});
setInterval(() => {
  pbChip();
  if (PB.open && Date.now() - PB.fetchedAt > PB_POLL_MS) pbLoad();
}, 1000);
