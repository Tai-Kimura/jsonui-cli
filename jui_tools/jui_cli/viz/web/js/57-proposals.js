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
const PB = { open: false, opener: null, tab: 'open', data: null, fetchedAt: 0, loading: false, hand: null, sig: '',
  detailId: null, detail: null, detailOpener: null, detailSig: '' };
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
const PB_NOUN = { security: 'pb.say.noun.security', account: 'pb.say.noun.account', deadline: 'pb.say.noun.deadline', other_action: 'pb.say.noun.other_action' };
const PB_ADVICE = { security: 'pb.say.advice.security', account: 'pb.say.advice.account', deadline: 'pb.say.advice.deadline', other_action: 'pb.say.advice.other_action' };
const PB_ROLE = { incident: { first: 'pb.role.alert', again: 'pb.role.alertAgain', candidate: 'pb.role.candidate', recovery: 'pb.role.recovery' },
  remind: { first: 'pb.role.first', again: 'pb.role.thread' }, route: { message: 'pb.role.message' } };
const PB_BY = { rule: 'pb.by.rule', llm: 'pb.by.llm', intake: 'pb.by.intake' };
const PB_LLM_KIND = { alert: 'pb.llmKind.alert', recovery: 'pb.llmKind.recovery', remind: 'pb.llmKind.remind', none: 'pb.llmKind.none' };
/* where a proposal came from (requester 12-02: 「提案のもとがslackでもメールでもメールを開くになってるからわかりづらい」):
   Slack, Gmail, or Gmail's spam; a mail without a source is Gmail's (the server says so too). Each has its badge (its
   colour and its mark, design §4.6) and its words: a Slack message is a message, opened in Slack. */
const PB_FROM = { slack: 'pb.from.slack', gmail: 'pb.from.gmail', spam: 'pb.from.spam' };
const PB_FROM_WORDS = {
  slack: { body: 'pb.d.body.msg', group: 'pb.d.group.msg', open: 'pb.open.slack', title: 'pb.src.slack', where: 'pb.say.src.slack', lead: 'pb.say.from.slack' },
  gmail: { body: 'pb.d.body', group: 'pb.d.group', open: 'pb.mail.open', title: 'pb.src.mail', where: 'pb.say.src.mail', lead: 'pb.say.from.gmail' },
  spam: { body: 'pb.d.body', group: 'pb.d.group', open: 'pb.mail.open', title: 'pb.src.mail', where: 'pb.say.src.spam', lead: 'pb.say.from.spam' },
  other: { body: 'pb.d.body.msg', group: 'pb.d.group.msg', open: 'pb.open.msg', title: 'pb.src.chat', where: 'pb.say.src.chat', lead: 'pb.say.from.other' },
};
function pbFromOf(m, spam = false) {
  const src = String((m || {}).source || 'gmail');
  if (src === 'gmail') return spam || (m || {}).spam ? 'spam' : 'gmail';
  return PB_FROM[src] ? src : 'other';
}
const pbMainMail = (p) => { const mails = p.mails || []; return mails[mails.length - 1] || {}; };
const pbFromOfProp = (p) => pbFromOf(pbMainMail(p), !!(p.marks || {}).spam);
const pbFromWords = (f) => PB_FROM_WORDS[f] || PB_FROM_WORDS.other;
function pbFromHTML(m, spam = false) {
  const f = pbFromOf(m, spam);
  const label = PB_FROM[f] ? tl(PB_FROM[f]) : String((m || {}).source || '');
  return `<span class="pb-badge pb-src" data-src="${esc(f)}">${esc(label)}</span>`;
}
function pbOpenHTML(m) {
  return m.permalink ? `<a class="pb-link" href="${esc(m.permalink)}" target="_blank" rel="noopener noreferrer">${esc(tl(pbFromWords(pbFromOf(m)).open))}</a>` : '';
}
function pbWhereHTML(m) {
  return m.channel && m.source && m.source !== 'gmail' ? `<span class="pb-where">${esc(String(m.channel))}</span>` : '';
}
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
/* the header's chip, and the same chip on the sorting factory's task board (requester 12-02: 「仕分け工場からも提案への
   動線つけて」): one count, shown and hidden alike; the board's 閉じる / Esc gives the focus back to the one pressed */
const PB_CHIPS = ['chip-prop', 'sf-prop'];
function pbChip() {
  const s = pbSlice();
  const n = s ? Number(s.new) || 0 : 0;
  for (const id of PB_CHIPS) {
    const chip = $(id);
    if (!chip) continue;
    chip.hidden = !s || (!n && !PB.open);
    if (chip.hidden) continue;
    setText(chip, tl('pb.chip', { n }));
    chip.classList.toggle('pb-hot', !!s && Number(s.hot) > 0);
    const aria = tl('pb.chip.aria', { n, hot: s ? Number(s.hot) || 0 : 0 });
    if (chip.getAttribute('aria-label') !== aria) chip.setAttribute('aria-label', aria);
  }
}
for (const id of PB_CHIPS) if ($(id)) $(id).addEventListener('click', (e) => pbOpen(e.currentTarget));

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
  if (PB.detailId) pbDetailLoad();
}
async function pbAct(body, btn) {
  const card = btn && btn.closest('[data-pb-id]');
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
  for (const id of PB_CHIPS) if ($(id)) $(id).setAttribute('aria-expanded', String(!!opener && opener.id === id));
  pbTabs();
  pbLoad();
  pbPost({ op: 'seen' });
  $('pb-close').focus({ preventScroll: true });
}
function pbClose(back = true) {
  if (!PB.open) return;
  pbHandClose(false);
  pbDetailClose(false);
  PB.open = false;
  hideOverlay(pbEl);
  for (const id of PB_CHIPS) if ($(id)) $(id).setAttribute('aria-expanded', 'false');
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
  if (p.kind === 'route') return tl('pb.title.route', { where: tl(pbFromWords(pbFromOf(m)).title) });
  return String(m.subject || '') || tl('pb.title.remind');
}
function pbMailHTML(m, more) {
  const who = String(m.user || ''), subj = String(m.subject || '');
  const linkHTML = pbOpenHTML(m);
  const headHTML = m.head ? `<span class="pb-head">${esc(String(m.head))}</span>` : '';
  const whereHTML = pbWhereHTML(m);
  return `<p class="pb-mail"><span class="pb-from">${esc(who)}</span>${whereHTML}${subj ? `<span class="pb-subject">${esc(subj)}</span>` : ''}`
    + `<span class="pb-when">${esc(pbTsTime(m.ts))}</span>${linkHTML}${more ? `<span class="pb-more">${esc(tl('pb.mail.more', { n: more }))}</span>` : ''}</p>${headHTML}`;
}
function pbMarksHTML(p) {
  const marksHTML = [], mk = p.marks || {};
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
function pbTopHTML(p) {
  return `<div class="pb-top">${pbFromHTML(pbMainMail(p), !!(p.marks || {}).spam)}<span class="pb-badge pb-kind" data-kind="${esc(p.kind)}">${esc(tl(PB_KIND[p.kind] || 'pb.kind.remind'))}</span>`
    + (PB_CAT[p.category] ? `<span class="pb-badge">${esc(tl(PB_CAT[p.category]))}</span>` : '')
    + pbMarksHTML(p) + `<span class="pb-id">${esc(p.id)}</span></div>`;
}
function pbCardHTML(p, d) {
  const mails = p.mails || [], last = mails[mails.length - 1] || {};
  const cand = (p.marks || {}).recoveryCandidate;
  const closedHTML = p.closedBy ? `<p class="pb-closed">${esc(tl('pb.closedBy', { subject: String(p.closedBy.subject || ''), who: String(p.closedBy.user || '') }))}</p>` : '';
  const candHTML = cand && (p.state === 'new' || p.state === 'snoozed')
    ? `<p class="pb-cand">${esc(tl(cand.spam ? 'pb.cand.spam' : 'pb.cand', { subject: String(cand.subject || '') }))}</p>` : '';
  const picked = p.id === PB.detailId;
  return `<li class="pb-card" data-pb-id="${esc(p.id)}" data-pb-kind="${esc(p.kind)}" tabindex="0"`
    + ` aria-label="${esc(tl('pb.card.aria', { id: String(p.id), title: pbTitle(p) }))}"${picked ? ' aria-current="true"' : ''}>`
    + pbTopHTML(p)
    + `<h3 class="pb-title">${esc(pbTitle(p))}</h3>`
    + `<p class="pb-say">${esc(pbSayText(p))}</p>`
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

/* ---------- 「何を・なぜ」: one to three plain sentences from fixed patterns (design §4.5). Only the rule's name, a
   subject, a time, the key, the class and a confidence go in; a subject is quoted, and the whole is escaped where it is
   drawn. The model writes none of it. ---------- */
function pbDur(ms) {
  const min = Math.max(0, Math.round(Number(ms) / 60000) || 0);
  if (min < 60) return tl('pb.dur.min', { n: min });
  if (min < 48 * 60) return tl('pb.dur.hour', { n: Math.round(min / 60) });
  return tl('pb.dur.day', { n: Math.round(min / 1440) });
}
const pbSure = (c) => (typeof c === 'number' ? `${Math.round(c * 100)}%` : '?');
const pbQuote = (text) => tl('pb.say.q', { text: String(text || '') });
/* the sentences one after another as the language writes them (pb.say.join: none between in Japanese, a space in English) */
function pbSayJoin(out) {
  return out.length ? out.reduce((a, b) => tl('pb.say.join', { a, b })) : '';
}
/* 「何を・なぜ」: an incident or a reminder starts with where it came from (pb.say.from.*); a route card names it in
   its first sentence (pb.say.src.*). Fixed templates only, as before (design §4.5). */
function pbSayText(p) {
  const f = pbFromOfProp(p), rest = pbSayRest(p, f);
  return p.kind === 'route' ? rest : pbSayJoin([tl(pbFromWords(f).lead), rest]);
}
function pbSayRest(p, f) {
  const mails = p.mails || [], first = mails[0] || {};
  const open = p.state === 'new' || p.state === 'snoozed';
  const out = [];
  if (p.kind === 'incident') {
    const base = { rule: String(p.rule || ''), key: String(p.key || ''), at: pbTime(p.firstAt), subject: pbQuote(first.subject),
      dur: pbDur(Date.now() - Number(p.firstAt || Date.now())), sure: pbSure((p.llm || {}).confidence) };
    const cand = (p.marks || {}).recoveryCandidate;
    if (p.state === 'done' && p.doneReason === 'recovered' && p.closedBy) {
      return tl('pb.say.incident.recovered', { ...base, rec: pbQuote(p.closedBy.subject), recAt: pbTsTime(p.closedBy.ts) });
    }
    if (!open || cand) {
      out.push(tl('pb.say.incident.plain', { ...base }));
      if (open) out.push(tl(cand.by === 'llm' ? 'pb.say.incident.cand.llm' : 'pb.say.incident.cand',
        { subject: pbQuote(cand.subject), at: pbTsTime(cand.ts), sure: pbSure(cand.confidence) }));
      return pbSayJoin(out);
    }
    out.push(tl(p.by === 'llm' ? 'pb.say.incident.llm' : 'pb.say.incident', base));
    if (p.by !== 'llm' && Number(p.count) > 1) out.push(tl('pb.say.incident.count', { n: Number(p.count), last: pbTime(p.lastAt) }));
    out.push(tl('pb.say.incident.ask'));
    return pbSayJoin(out);
  }
  if (p.kind === 'remind') {
    const vals = { at: pbTsTime(first.ts), noun: tl(PB_NOUN[p.category] || 'pb.say.noun.other_action'), subject: pbQuote(first.subject),
      rule: String(p.rule || ''), sure: pbSure((p.llm || {}).confidence), due: String(p.due || '') };
    if (!open) return tl('pb.say.remind.closed', { ...vals });
    out.push(tl(p.by === 'llm' ? 'pb.say.remind.llm' : 'pb.say.remind', vals));
    out.push(tl(p.category === 'deadline' && p.due ? 'pb.say.advice.deadline.due' : (PB_ADVICE[p.category] || 'pb.say.advice.other_action'), vals));
    if (p.state === 'snoozed') out.push(tl('pb.say.until', { at: pbTime(p.until) }));
    else if (p.nextAt) out.push(tl('pb.say.next', { at: pbTime(p.nextAt) }));
    return pbSayJoin(out);
  }
  const where = tl(pbFromWords(f).where);
  const g = p.guess || {};
  if (p.state === 'done' && p.doneReason === 'routed') return tl('pb.say.route.done', { where, to: String(p.routedTo || ''), at: pbTime(p.doneAt) });
  if (g.followed) out.push(tl('pb.say.route.followed', { where, guess: String(g.choice || '?') }));
  else if (g.choice) out.push(tl('pb.say.route', { where, guess: String(g.choice), sure: pbSure(g.confidence) }));
  else out.push(tl('pb.say.route.none', { where }));
  if (open) out.push(tl('pb.say.route.ask'));
  return pbSayJoin(out);
}

/* ---------- the side panel: one proposal in full (design §4.4). A card's press opens it on the board's right; on a
   phone it covers the board. The bodies are text only (escaped, no link made of a URL); its buttons are the card's. ---------- */
async function pbDetailOpen(id, opener) {
  if (!id) return;
  PB.detailId = id; PB.detailOpener = opener || null; PB.detail = null; PB.detailSig = '';
  $('pb-detail').hidden = false;
  pbEl.classList.add('pb-with-detail');
  setHTML($('pb-detail-body'), `<p class="dev-note">${esc(tl('pb.loading'))}</p>`);
  PB.sig = ''; pbRender();
  $('pb-detail-close').focus({ preventScroll: true });
  await pbDetailLoad();
}
function pbDetailClose(back = true) {
  if (!PB.detailId) return false;
  PB.detailId = null; PB.detail = null;
  $('pb-detail').hidden = true;
  pbEl.classList.remove('pb-with-detail');
  const to = PB.detailOpener; PB.detailOpener = null;
  PB.sig = ''; pbRender();
  const again = to && to.dataset && to.dataset.pbId ? pbEl.querySelector(`.pb-card[data-pb-id="${CSS.escape(to.dataset.pbId)}"]`) : null;
  if (back && again) again.focus({ preventScroll: true });
  return true;
}
async function pbDetailLoad() {
  const id = PB.detailId;
  if (!id) return;
  const got = await pbPost({ op: 'detail', id });
  if (id !== PB.detailId) return;
  if (!got.ok) {
    if (got.status === 404) { pbDetailClose(false); return; }
    setHTML($('pb-detail-body'), `<p class="dev-note pb-bad">${esc(tl('pb.said.failed', { why: got.error || '' }))}</p>`);
    return;
  }
  PB.detail = got.body;
  const sig = JSON.stringify(got.body);
  if (sig === PB.detailSig) return;
  const box = $('pb-detail-body'), fo = document.activeElement;
  if (fo && box.contains(fo) && (fo.matches('input, select, textarea') || fo.closest('details[open]'))) return;
  PB.detailSig = sig;
  setHTML(box, pbDetailHTML(got.body, PB.data));
}
function pbDetailHTML(x, d) {
  const p = x.proposal || {}, mails = Array.isArray(x.mails) ? x.mails : [];
  const main = [...mails].reverse().find((m) => m.role !== 'candidate' && m.role !== 'recovery') || mails[mails.length - 1];
  const words = pbFromWords(main ? pbFromOf(main, !!(p.marks || {}).spam) : pbFromOfProp(p));
  return `<div class="pb-detail-in" data-pb-id="${esc(String(p.id || ''))}" data-pb-kind="${esc(String(p.kind || ''))}">`
    + pbTopHTML(p) + `<h4 class="pb-title">${esc(pbTitle(p))}</h4>`
    + `<p class="pb-say">${esc(pbSayText(p))}</p>` + pbWhenHTML(p) + pbActsHTML(p, d)
    + `<section class="pb-dsec" data-pb-sec="body"><h5>${esc(tl(words.body))}</h5>${main ? pbBodyHTML(main) : `<p class="dev-note">${esc(tl('pb.d.noMail'))}</p>`}</section>`
    + `<section class="pb-dsec" data-pb-sec="group"><h5>${esc(tl(words.group))}</h5>${pbGroupHTML(p, mails, main)}</section>`
    + `<section class="pb-dsec" data-pb-sec="reason"><h5>${esc(tl('pb.d.reason'))}</h5>${pbReasonHTML(p, x.reason || {})}</section>`
    + `<section class="pb-dsec" data-pb-sec="history"><h5>${esc(tl('pb.d.history'))}</h5>${pbHistoryHTML(x.history)}</section></div>`;
}
function pbBodyHTML(m) {
  if (m.gone) return `<p class="dev-note">${esc(tl('pb.d.gone'))}</p>`;
  const cutHTML = m.cut ? `<p class="dev-note pb-cut">${esc(tl('pb.d.cut', { n: String((m.body || '').length) }))}</p>` : '';
  return `<p class="pb-mail">${pbFromHTML(m)}<span class="pb-from">${esc(String(m.user || ''))}</span>${pbWhereHTML(m)}`
    + (m.subject ? `<span class="pb-subject">${esc(String(m.subject))}</span>` : '') + `<span class="pb-when">${esc(pbTsTime(m.ts))}</span></p>`
    + `<pre class="pb-text">${esc(String(m.body || ''))}</pre>${cutHTML}`;
}
function pbGroupHTML(p, mails, main) {
  if (!mails.length) return `<p class="dev-note">${esc(tl('pb.d.noMail'))}</p>`;
  const roles = PB_ROLE[p.kind] || PB_ROLE.remind;
  return `<ol class="pb-group">${mails.map((m) => {
    const linkHTML = pbOpenHTML(m);
    const roleHTML = `<span class="pb-badge pb-role" data-role="${esc(String(m.role || ''))}">${esc(tl(roles[m.role] || 'pb.role.message'))}</span>`;
    const byHTML = m.role === 'candidate' ? `<span class="pb-why">${esc(tl(m.by === 'llm' ? 'pb.d.cand.llm' : 'pb.d.cand.spam', { sure: pbSure(m.confidence) }))}</span>` : '';
    const bodyHTML = m === main ? '' : `<details class="pb-more-body"><summary>${esc(tl('pb.d.showBody'))}</summary>${pbBodyHTML(m)}</details>`;
    return `<li class="pb-gmail"><p class="pb-mail"><span class="pb-when">${esc(pbTsTime(m.ts))}</span>${pbFromHTML(m)}${roleHTML}`
      + `<span class="pb-from">${esc(String(m.user || ''))}</span>${pbWhereHTML(m)}${m.subject ? `<span class="pb-subject">${esc(String(m.subject))}</span>` : ''}${linkHTML}</p>`
      + `${byHTML}${bodyHTML}</li>`;
  }).join('')}</ol>`;
}
function pbReasonHTML(p, r) {
  // [label key, plain text] or [label key, [patterns shown as code]]: every value escaped where it is drawn
  const rows = [['pb.d.r.by', tl(PB_BY[r.by] || 'pb.by.rule')]];
  if (r.rule) rows.push(['pb.d.r.rule', String(r.rule)]);
  const pt = r.patterns || {};
  if (Array.isArray(pt.from) && pt.from.length) rows.push(['pb.d.r.from', pt.from.map(String)]);
  if (pt.alert) rows.push(['pb.d.r.alert', [String(pt.alert)]]);
  if (pt.recovery) rows.push(['pb.d.r.recovery', [String(pt.recovery)]]);
  if (pt.key) rows.push(['pb.d.r.keyPattern', [String(pt.key)]]);
  if (pt.subject) rows.push(['pb.d.r.subject', [String(pt.subject)]]);
  if (r.key) rows.push(['pb.d.r.key', [String(r.key)]]);
  if (p.kind === 'incident') {
    rows.push(['pb.d.r.grace', tl(Number(r.graceLeftMs) > 0 ? 'pb.d.r.grace.left' : 'pb.d.r.grace.over',
      { n: Number(r.graceMinutes) || 0, left: pbDur(r.graceLeftMs) })]);
    rows.push(['pb.d.r.noRecovery', tl('pb.d.r.noRecovery.v', { n: Number(r.noRecoveryHours) || 24 })]);
  }
  if (p.kind === 'remind') {
    if (PB_CAT[r.category]) rows.push(['pb.d.r.category', tl(PB_CAT[r.category])]);
    rows.push(['pb.d.r.every', tl('pb.d.r.every.v', { n: Number(r.everyHours) || 24 })]);
    if (r.nextAt && p.state === 'new') rows.push(['pb.d.r.next', pbTime(r.nextAt)]);
    if (r.due) rows.push(['pb.d.r.due', String(r.due)]);
  }
  if (r.llm) {
    rows.push(['pb.d.r.llm', tl('pb.d.r.llm.v', { kind: tl(PB_LLM_KIND[r.llm.kind] || 'pb.llmKind.none'),
      cat: PB_CAT[r.llm.category] ? tl(PB_CAT[r.llm.category]) : '—', sure: pbSure(r.llm.confidence) })]);
  }
  if (p.kind === 'route') {
    const g = r.guess || {};
    rows.push(['pb.d.r.guess', String(g.choice || '—')], ['pb.d.r.sure', pbSure(g.confidence)]);
    if (g.followed) rows.push(['pb.d.r.followed', tl('pb.d.r.followed.v')]);
  }
  const rowsHTML = rows.map(([key, v]) => `<dt>${esc(tl(key))}</dt><dd>${Array.isArray(v)
    ? v.map((c) => `<code>${esc(c)}</code>`).join(' ') : esc(v)}</dd>`).join('');
  return `<dl class="pb-reason">${rowsHTML}</dl>`;
}
function pbHistoryHTML(rows) {
  if (!Array.isArray(rows) || !rows.length) return `<p class="dev-note">${esc(tl('pb.log.none'))}</p>`;
  return `<ol class="pb-history">${rows.map((r) => `<li><span class="pb-when">${esc(pbTime(r.at))}</span>`
    + `<span class="pb-hev">${esc(tl(PB_EVENT[r.event] || 'pb.ev.other', { event: String(r.event || '') }))}</span>`
    + `<span class="pb-hwhat">${esc(pbAuditWhat(r))}</span></li>`).join('')}</ol>`;
}
$('pb-detail-close').addEventListener('click', () => pbDetailClose());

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
  if (!b) {
    const c = e.target.closest('.pb-card');
    if (c && !e.target.closest('a, button, select, input, label, summary, details')) pbDetailOpen(c.dataset.pbId, c);
    return;
  }
  const card = b.closest('[data-pb-id]'), id = card && card.dataset.pbId, act = b.dataset.pbAct;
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
    if (pbDetailClose()) return;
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
  const card = e.target.closest && e.target.closest('[data-pb-id]');
  if (!card || e.altKey || e.ctrlKey || e.metaKey || e.target.matches('input, select, textarea')) return;
  if (e.key === 'Enter' && e.target === card && card.matches('.pb-card')) { e.preventDefault(); pbDetailOpen(card.dataset.pbId, card); return; }
  const k = e.key.toLowerCase();
  if (k === 's' && card.querySelector('[data-pb-until="1h"]')) { e.preventDefault(); pbAct({ op: 'snooze', id: card.dataset.pbId, until: '1h' }, card.querySelector('[data-pb-until="1h"]')); }
  if (k === 'd' && card.querySelector('[data-pb-act="done"]')) { e.preventDefault(); pbAct({ op: 'done', id: card.dataset.pbId }, card.querySelector('[data-pb-act="done"]')); }
});
setInterval(() => {
  pbChip();
  if (PB.open && Date.now() - PB.fetchedAt > PB_POLL_MS) pbLoad();
}, 1000);
