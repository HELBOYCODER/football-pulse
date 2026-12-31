/* ==========================================================================
   Football Pulse — front-end (vanilla JS, no build step)
   ========================================================================== */
(() => {
  'use strict';

  const FA_DIGITS = '۰۱۲۳۴۵۶۷۸۹';
  const fa = (v) => String(v ?? '').replace(/[0-9]/g, (d) => FA_DIGITS[+d]);
  const pct = (p) => fa(Math.round((Number(p) || 0) * 100)) + '٪';
  const faDec = (n) => fa(Number(n).toFixed(2).replace(/\.00$/, '')).replace('.', '٫');
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const state = {
    data: null,
    activeDay: null,
    league: 'all',
    mixSelection: [],
    lastFocus: null,
    gate: { member: false, token: null, user: null, statusKind: '', statusMsg: '', pendingOpen: null },
  };

  const LEAGUE_ORDER = ['eng.1', 'esp.1', 'ita.1', 'fra.1', 'ger.1', 'uefa.champions'];
  const CONF_HIGH = 82;
  const CONF_MID = 70;

  /* membership gate (@hell_coder) + donate */
  const GATE_API = 'https://vtthwasfqv77sx37a2nqqarr4m.srv.us';
  const GATE_TOKEN_KEY = 'fp-gate-token';
  const TG_HANDLE = '\u2066@hell_coder\u2069'; // LTR-isolated handle for Persian sentences
  const DONATE_ADDRESS = '0x9193975EBa38d01A639dCa9202E224153D51949F';
  let copyDonateTimer = null;

  const confClass = (c) => (c >= CONF_HIGH ? 'high' : c >= CONF_MID ? 'mid' : 'low');

  /* ---------------------------------------------------------------- data -- */
  function allUpcoming() {
    if (!state.data) return [];
    const out = [];
    for (const d of state.data.days) for (const m of d.matches) out.push(m);
    return out;
  }

  function findMatch(id) {
    for (const d of state.data.days) {
      for (const m of d.matches) if (m.id === id) return { match: m, day: d, isResult: false };
    }
    const y = state.data.yesterday;
    if (y) for (const m of y.matches) if (m.id === id) return { match: m, day: y, isResult: true };
    return null;
  }

  /* ------------------------------------------------------------------ gate -- */
  function gatePanelHTML() {
    return `
      <span class="gate-badge">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2.5"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>
        ویژهٔ اعضای <bdi>@hell_coder</bdi>
      </span>
      <h2 class="gate-title">برای دیدن پیش‌بینی‌های کامل و میکس هوشمند، عضو <bdi>@hell_coder</bdi> شو و با تلگرام وارد شو</h2>
      <p class="gate-desc">اول عضو کانال شو، بعد دکمهٔ ورود با تلگرام را بزن تا عضویتت خودکار تأیید شود.</p>
      <a class="gate-join" href="https://t.me/hell_coder" target="_blank" rel="noopener">
        <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M21.9 4.4 18.6 19.9c-.25 1.1-.9 1.37-1.82.85l-5.03-3.7-2.43 2.34c-.27.27-.5.5-1.02.5l.36-5.13L17.98 6.6c.4-.36-.09-.56-.63-.2L6.13 13.5 1.2 11.96c-1.07-.34-1.09-1.07.22-1.59L20.5 2.87c.9-.33 1.68.2 1.4 1.53Z"/></svg>
        عضویت در <bdi>@hell_coder</bdi>
      </a>
      <div class="gate-or">یا اگر عضو هستی، با تلگرام وارد شو</div>
      <div class="gate-widget" data-gate-widget></div>
      <p class="gate-status" data-gate-status role="status" aria-live="polite"></p>
      <button class="gate-logout-link" type="button" data-gate-logout hidden>خروج / تغییر حساب</button>`;
  }

  function mountTelegramWidget(root) {
    const host = root && root.querySelector('[data-gate-widget]');
    if (!host) return;
    host.innerHTML = '';
    const s = document.createElement('script');
    s.async = true;
    s.src = 'https://telegram.org/js/telegram-widget.js?22';
    s.setAttribute('data-telegram-login', 'namira_ipasign_bot');
    s.setAttribute('data-size', 'large');
    s.setAttribute('data-radius', '10');
    s.setAttribute('data-request-access', 'write');
    s.setAttribute('data-onauth', 'onTelegramAuth(user)');
    host.appendChild(s);
  }

  // The Telegram widget script only initialises once per page, so the single mounted
  // widget iframe is re-parented between the glass overlay and the gate modal.
  function ensureGateWidgetIn(root) {
    const panelHost = $('#gatePanel [data-gate-widget]');
    const dst = root && root.querySelector('[data-gate-widget]');
    if (!panelHost || !dst || panelHost === dst) return;
    const move = () => {
      const frame = panelHost.querySelector('iframe');
      if (frame) { dst.appendChild(frame); return true; }
      return false;
    };
    if (move()) return;
    const visible = () => dst.isConnected && dst.getClientRects().length > 0;
    let tries = 0;
    const timer = setInterval(() => {
      tries += 1;
      if (!visible() || tries > 40) { clearInterval(timer); return; }
      if (move()) clearInterval(timer);
    }, 250);
  }

  function restoreGateWidget() {
    const panelHost = $('#gatePanel [data-gate-widget]');
    const modalHost = $('#modalBody [data-gate-widget]');
    if (!panelHost || !modalHost) return;
    const frame = modalHost.querySelector('iframe');
    if (frame) panelHost.appendChild(frame);
  }

  function setGateStatus(kind, msg) {
    state.gate.statusKind = kind || '';
    state.gate.statusMsg = msg || '';
    $$('[data-gate-status]').forEach((el) => {
      el.textContent = msg || '';
      el.classList.remove('is-ok', 'is-err', 'is-loading');
      if (kind) el.classList.add('is-' + kind);
    });
  }

  function syncGateLogoutLinks() {
    const hasToken = !!localStorage.getItem(GATE_TOKEN_KEY);
    $$('[data-gate-logout]').forEach((b) => { b.hidden = !hasToken; });
  }

  function applyGate() {
    const zone = $('#gatedZone');
    if (!zone) return;
    const member = !!state.gate.member;
    zone.classList.toggle('is-locked', !member);
    const gatedBody = $('#gatedBody');
    if (gatedBody) {
      if (member) { gatedBody.removeAttribute('inert'); gatedBody.removeAttribute('aria-hidden'); }
      else { gatedBody.setAttribute('inert', ''); gatedBody.setAttribute('aria-hidden', 'true'); }
    }
    const overlay = $('#gateOverlay');
    if (overlay) overlay.hidden = member;
    const bar = $('#gateMemberBar');
    if (bar) bar.hidden = !member;
    if (!member) {
      const panel = $('#gatePanel');
      if (panel && !panel.firstElementChild) {
        panel.innerHTML = gatePanelHTML();
        mountTelegramWidget(panel);
      } else if (panel) {
        const wh = panel.querySelector('[data-gate-widget]');
        if (wh && !wh.querySelector('iframe, script')) mountTelegramWidget(panel);
      }
      if (!state.gate.statusMsg && localStorage.getItem(GATE_TOKEN_KEY)) {
        setGateStatus('err', 'اول عضو کانال ' + TG_HANDLE + ' شو و دوباره بزن.');
      } else {
        setGateStatus(state.gate.statusKind, state.gate.statusMsg);
      }
    } else {
      $$('[data-gate-status]').forEach((el) => { el.textContent = ''; el.classList.remove('is-ok', 'is-err', 'is-loading'); });
    }
    syncGateLogoutLinks();
  }

  async function verifyTelegramUser(user) {
    setGateStatus('loading', 'در حال بررسی عضویت…');
    try {
      const res = await fetch(GATE_API + '/api/gate/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(user),
      });
      let data = null;
      try { data = await res.json(); } catch (e) { /* non-json */ }
      if (res.ok && data && data.ok && data.member) {
        if (data.token) localStorage.setItem(GATE_TOKEN_KEY, data.token);
        state.gate.member = true;
        state.gate.token = data.token || state.gate.token;
        state.gate.user = data.user || user;
        state.gate.statusKind = '';
        state.gate.statusMsg = '';
        applyGate();
        const pending = state.gate.pendingOpen;
        state.gate.pendingOpen = null;
        restoreGateWidget();
        const modal = $('#modal');
        if (modal && !modal.hidden) { modal.hidden = true; document.body.style.overflow = ''; }
        toast('عضویت تأیید شد — خوش آمدی!');
        if (pending) openModal(pending);
        return;
      }
      if (data && data.token) localStorage.setItem(GATE_TOKEN_KEY, data.token);
      state.gate.member = false;
      state.gate.token = (data && data.token) || state.gate.token;
      state.gate.user = user || null;
      applyGate();
      setGateStatus('err', 'اول عضو کانال ' + TG_HANDLE + ' شو و دوباره بزن.');
      syncGateLogoutLinks();
    } catch (e) {
      setGateStatus('err', 'ارتباط با سرور برقرار نشد؛ چند لحظه بعد دوباره بزن.');
    }
  }

  // Telegram Login Widget calls this global function with the signed user payload
  window.onTelegramAuth = function (user) { verifyTelegramUser(user); };

  async function initGate() {
    state.gate.member = false;
    applyGate();
    const token = localStorage.getItem(GATE_TOKEN_KEY);
    if (!token) return;
    state.gate.token = token;
    try {
      const res = await fetch(GATE_API + '/api/gate/check?token=' + encodeURIComponent(token), { cache: 'no-store' });
      let data = null;
      try { data = await res.json(); } catch (e) { /* non-json */ }
      if (res.ok && data && data.ok && data.member) {
        state.gate.member = true;
        state.gate.user = data.user || null;
        applyGate();
      } else if (res.ok && data && data.ok && !data.member) {
        state.gate.member = false;
        applyGate();
        setGateStatus('err', 'عضویت کانالت تأیید نشد — اول عضو ' + TG_HANDLE + ' شو و دوباره بزن.');
      } else {
        localStorage.removeItem(GATE_TOKEN_KEY);
        state.gate.token = null;
        applyGate();
      }
    } catch (e) {
      // network hiccup: stay locked, keep the token for the next visit
    }
  }

  function gateLogout() {
    localStorage.removeItem(GATE_TOKEN_KEY);
    state.gate.member = false;
    state.gate.token = null;
    state.gate.user = null;
    state.gate.statusKind = '';
    state.gate.statusMsg = '';
    restoreGateWidget();
    const modal = $('#modal');
    if (modal && !modal.hidden) { modal.hidden = true; document.body.style.overflow = ''; }
    setGateStatus('', '');
    applyGate();
    toast('از حساب خارج شدی.');
  }

  function openGateModal() {
    const body = $('#modalBody');
    body.innerHTML = `<div class="gate-panel gate-panel-modal">${gatePanelHTML()}</div>`;
    const panel = body.firstElementChild;
    ensureGateWidgetIn(panel);
    setGateStatus(state.gate.statusKind, state.gate.statusMsg);
    syncGateLogoutLinks();
    const modal = $('#modal');
    modal.hidden = false;
    document.body.style.overflow = 'hidden';
    state.lastFocus = document.activeElement;
    $('.modal-close', modal).focus();
  }

  async function copyDonateAddress() {
    const btn = $('#donateCopy');
    const label = $('#donateCopyLabel');
    let ok = false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(DONATE_ADDRESS);
        ok = true;
      }
    } catch (e) { /* fall back below */ }
    if (!ok) {
      try {
        const ta = document.createElement('textarea');
        ta.value = DONATE_ADDRESS;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.top = '-100px';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        ta.setSelectionRange(0, DONATE_ADDRESS.length);
        ok = document.execCommand('copy');
        ta.remove();
      } catch (e) { ok = false; }
    }
    if (ok) {
      if (btn) btn.classList.add('copied');
      if (label) label.textContent = 'کپی شد ✓';
      toast('آدرس کیف پول کپی شد');
      clearTimeout(copyDonateTimer);
      copyDonateTimer = setTimeout(() => {
        if (btn) btn.classList.remove('copied');
        if (label) label.textContent = 'کپی آدرس';
      }, 2400);
    } else {
      toast('کپی نشد؛ آدرس را دستی انتخاب و کپی کن');
    }
  }

  /* --------------------------------------------------------------- theme -- */
  function initTheme() {
    const saved = localStorage.getItem('fp-theme');
    // Stadium-dark is the default look; light is one tap away and remembered.
    const theme = saved === 'light' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', theme);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', theme === 'light' ? '#f3efe8' : '#111518');
  }

  function toggleTheme() {
    const cur = document.documentElement.getAttribute('data-theme');
    const next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    localStorage.setItem('fp-theme', next);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', next === 'light' ? '#f3efe8' : '#111518');
  }

  /* ---------------------------------------------------------------- toast -- */
  let toastTimer = null;
  function toast(msg) {
    const t = $('#toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove('show'), 2600);
  }

  /* ----------------------------------------------------------------- hero -- */
  function renderHero() {
    const host = $('#hero');
    const d = state.data;
    if (!d.mix.length) {
      host.innerHTML = `
        <div class="hero-card">
          <div class="hero-top">
            <span class="eyebrow"><span class="pulse-dot"></span> پیش‌بینی زنده</span>
            <span class="hero-day">${esc(d.meta.todayWeekday)} ${esc(d.meta.todayFa)}</span>
          </div>
          <div class="hero-pick hero-pick-empty">
            <div class="hero-pick-label">فعلاً بازی بزرگی نیست</div>
            <div class="hero-league">تا ${fa(d.meta.windowDays)} روز آینده در لیگ‌های اصلی بازی‌ای ثبت نشده است. به‌محض رسیدن بازی‌ها، این صفحه خودکار به‌روز می‌شود.</div>
          </div>
        </div>`;
      return;
    }

    const leg = d.mix[0];
    const found = findMatch(leg.id);
    const m = found.match;
    const day = found.day;
    const p = m.pick;
    const cls = confClass(p.confidence);
    const C = 2 * Math.PI * 42;
    const dashOffset = C * (1 - Math.min(1, Math.max(0, p.confidence / 100)));
    const ouProb = m.overUnder.pick === 'بالای ۲٫۵ گل' ? m.overUnder.over : m.overUnder.under;

    host.innerHTML = `
      <div class="hero-card">
        <div class="hero-top">
          <span class="eyebrow"><span class="pulse-dot"></span> مطمئن‌ترین پیش‌بینی روز</span>
          <span class="hero-day">${esc(day.label)} • ${esc(day.dateFa)} • ${esc(m.time)} تهران</span>
        </div>

        <div class="hero-teams">
          <span class="hero-team"><img src="${esc(m.home.logo)}" alt="${esc(m.home.name)}" loading="eager"><span>${esc(m.home.name)}</span></span>
          <span class="hero-vs">–</span>
          <span class="hero-team"><img src="${esc(m.away.logo)}" alt="${esc(m.away.name)}" loading="eager"><span>${esc(m.away.name)}</span></span>
        </div>

        <div class="hero-body">
          <div class="hero-pick">
            <div class="hero-pick-label">${esc(p.label)}</div>
          </div>
          <div class="conf-ring" aria-label="اطمینان ${fa(p.confidence)} درصد">
            <svg viewBox="0 0 100 100" aria-hidden="true">
              <defs>
                <linearGradient id="ringGrad" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0%" stop-color="#FF7A18"/>
                  <stop offset="100%" stop-color="#FFB347"/>
                </linearGradient>
              </defs>
              <circle class="ring-bg" cx="50" cy="50" r="42"/>
              <circle class="ring-fg" cx="50" cy="50" r="42" stroke-dasharray="${C.toFixed(1)}" stroke-dashoffset="${dashOffset.toFixed(1)}"/>
            </svg>
            <div class="ring-text"><strong>${fa(p.confidence)}٪</strong><small>اطمینان</small></div>
          </div>
          <div class="hero-league">${esc(m.leagueFa)} • نتیجهٔ پیش‌بینی‌شده ${fa(m.score.home)} – ${fa(m.score.away)} • ${p.converted ? 'تبدیل‌شده طبق قاعدهٔ ۶۵٪' : 'برد مستقیم بالای ۶۵٪'}</div>
        </div>

        <div class="hero-chips">
          <span class="chip">${esc(m.overUnder.pick)} <b>${pct(ouProb)}</b></span>
          <span class="chip">گل هر دو تیم: <b>${esc(m.btts.pick)}</b></span>
          <span class="chip ${m.basis === 'market' ? 'good' : 'warn'}">${m.basis === 'market' ? 'مدل ۶۰٪ + شاخص بازار ۴۰٪' : 'فقط مدل آماری'}</span>
          <span class="chip">انتظار گل مدل: <b>${faDec(m.expectedGoals.home)} – ${faDec(m.expectedGoals.away)}</b></span>
        </div>

        <div class="hero-actions">
          <button class="cta-btn" type="button" data-open="${esc(m.id)}">
            تحلیل کامل بازی
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M5 12h14M13 6l6 6-6 6"/></svg>
          </button>
        </div>
      </div>`;
  }

  /* --------------------------------------------------------------- record -- */
  function recordCard(title, sub, block, i, label, dateFa) {
    const share = block.share;
    return `
      <article class="record-card" style="--i:${i}">
        <div class="record-head">
          <span class="record-title">${esc(title)}</span>
          <span class="record-sub">${esc(label)} • ${esc(dateFa)}</span>
        </div>
        <div class="record-value">${fa(share)}<span>٪</span></div>
        <div class="record-bar"><i style="width:${share}%"></i></div>
        <div class="record-note"><b>${fa(block.hits)} از ${fa(block.total)}</b> ${esc(sub)}</div>
      </article>`;
  }

  function renderRecord() {
    const sec = $('#recordSection');
    const r = state.data.record;
    if (!r) {
      sec.hidden = true;
      return;
    }
    sec.hidden = false;
    $('#recordSub').textContent =
      `نتایج ${r.label} (${r.dateFa}) • ${fa(r.total)} بازی ارزیابی‌شده` +
      (r.backtest ? ' • بک‌آزمون با آمار پیش از بازی (شاخص بازار برای بازی‌های تمام‌شده موجود نبود)' : ' • از پیش‌بینی‌های ثبت‌شده پیش از شروع بازی');

    $('#recordGrid').innerHTML =
      recordCard('پیش‌بینی نتیجه', 'درست (برد/تساوی/باختِ نتیجهٔ پیش‌بینی‌شده)', r.outcome, 0, r.label, r.dateFa) +
      recordCard('پیشنهاد سودده', 'برد (انتخاب اصلی درست بوده)', r.pick, 1, r.label, r.dateFa);

    const bits = [];
    bits.push(`<span class="mini-stat">نتیجهٔ دقیق دیروز: <b>${fa(r.exact.hits)} از ${fa(r.exact.total)}</b></span>`);
    if (state.data.record7) {
      const w = state.data.record7;
      bits.push(`<span class="mini-stat ${w.pick.share >= 70 ? 'good' : 'warn'}">۷ روز اخیر — سودده: <b>${fa(w.pick.share)}٪</b> (${fa(w.pick.hits)} از ${fa(w.pick.total)})</span>`);
    }
    if (state.data.recordAll) {
      const a = state.data.recordAll;
      bits.push(`<span class="mini-stat ${a.pick.share >= 70 ? 'good' : 'warn'}">کل کارنامه — سودده: <b>${fa(a.pick.share)}٪</b> (${fa(a.pick.hits)} از ${fa(a.pick.total)})</span>`);
    }
    if (r.backtest) bits.push(`<span class="mini-stat warn">بک‌آزمون</span>`);
    $('#recordStrip').innerHTML = bits.join('');
  }

  /* ------------------------------------------------------------------ mix -- */
  function renderMix() {
    const sec = $('#mixSection');
    const d = state.data;
    if (!d.mix.length) {
      sec.hidden = true;
      return;
    }
    sec.hidden = false;
    const mm = d.mixMeta;
    $('#mixSub').textContent = `حداکثر ${fa(mm.maxLegs)} پا از ${fa(d.mix.length)} بازی جدا • هدف هر پا ≥${fa(mm.target)}٪ اطمینان`;
    $('#mixCombined').innerHTML = `<small>احتمال ترکیبی</small><strong>${pct(mm.combined)}</strong>`;

    $('#mixList').innerHTML = d.mix.map((leg, i) => `
      <li>
        <button class="mix-item" type="button" style="--i:${i}" data-open="${esc(leg.id)}">
          <span class="mix-rank">${fa(i + 1)}</span>
          <span class="mix-coins">
            <img src="${esc(leg.coins[0])}" alt="" loading="lazy">
            <img src="${esc(leg.coins[1])}" alt="" loading="lazy">
          </span>
          <span class="mix-info">
            <span class="mix-pick">${esc(leg.pick)}</span>
            <span class="mix-line">${esc(leg.line)}</span>
          </span>
          <span class="conf-badge ${confClass(leg.confidence)}">${fa(leg.confidence)}٪</span>
        </button>
      </li>`).join('');

    if (mm.meetsTarget) {
      $('#mixFine').textContent = `هر ${fa(d.mix.length)} پا به هدف ${fa(mm.target)}٪ رسیده‌اند. احتمال ترکیبی = حاصل‌ضرب احتمال پاها (بازی‌ها مستقل‌اند): ${pct(mm.combined)}.`;
    } else if (mm.legsBelowTarget > 0) {
      $('#mixFine').textContent = `${fa(mm.legsBelowTarget)} پا زیر هدف ${fa(mm.target)}٪ هستند — طبق قانون، اطمینان واقعی هر پا بدون بزرگ‌نمایی نمایش داده می‌شود. احتمال ترکیبی ${pct(mm.combined)}.`;
    } else {
      $('#mixFine').textContent = `احتمال ترکیبی ${pct(mm.combined)}.`;
    }
  }

  /* -------------------------------------------------------------- builder -- */
  function builderPool() {
    return allUpcoming().sort((a, b) => b.pick.prob - a.pick.prob).slice(0, 12);
  }

  function renderBuilder() {
    const sec = $('#builderSection');
    const d = state.data;
    if (!d.mix.length) {
      sec.hidden = true;
      return;
    }
    sec.hidden = false;
    const pool = builderPool();

    // drop selections that no longer exist
    state.mixSelection = state.mixSelection.filter((id) => findMatch(id) && !findMatch(id).isResult);

    $('#builderGrid').innerHTML = pool.map((m) => {
      const selected = state.mixSelection.includes(m.id);
      return `
        <button class="builder-chip ${selected ? 'selected' : ''}" type="button" data-builder="${esc(m.id)}" aria-pressed="${selected}">
          <span class="b-coins">
            <img src="${esc(m.home.logo)}" alt="" loading="lazy">
            <img src="${esc(m.away.logo)}" alt="" loading="lazy">
          </span>
          <span class="b-info">
            <span class="b-pick">${esc(m.pick.label)}</span>
            <span class="b-sub">${esc(m.title)} • ${esc(m.time)}</span>
          </span>
          <span class="conf-badge ${confClass(m.pick.confidence)}">${fa(m.pick.confidence)}٪</span>
          <span class="tick" aria-hidden="true">✓</span>
        </button>`;
    }).join('');

    renderBuilderResult();
  }

  function renderBuilderResult() {
    const box = $('#builderResult');
    const clearBtn = $('#builderClear');
    const ids = state.mixSelection;
    if (!ids.length) {
      box.classList.remove('filled');
      clearBtn.hidden = true;
      box.innerHTML = `<div class="builder-empty">یک بازی از فهرست پایین انتخاب کن (تا ۳ پا) تا احتمال ترکیبی میکس را زنده ببینی.</div>`;
      return;
    }
    const legs = ids.map((id) => findMatch(id).match);
    const combined = legs.reduce((acc, l) => acc * l.pick.prob, 1);
    clearBtn.hidden = false;
    box.classList.add('filled');
    box.innerHTML = `
      <div class="builder-summary">
        <div class="builder-combined">
          <strong>${pct(combined)}</strong>
          <small>احتمال ترکیبی ${fa(legs.length)} پا</small>
        </div>
        <span class="chip ${legs.length === 3 ? 'warn' : ''}">${fa(legs.length)} از ${fa(state.data.mixMeta.maxLegs)} پای مجاز</span>
      </div>
      <div class="builder-legs">
        ${legs.map((l) => `
          <span class="leg-chip">
            <img src="${esc(l.home.logo)}" alt="" loading="lazy">
            <img src="${esc(l.away.logo)}" alt="" loading="lazy">
            <b>${esc(l.pick.label)}</b>
            <span>${fa(l.pick.confidence)}٪</span>
            <button class="x" type="button" data-unpick="${esc(l.id)}" aria-label="حذف ${esc(l.pick.label)}">×</button>
          </span>`).join('')}
      </div>
      <div class="conf-bar"><i class="high" style="width:${Math.round(combined * 100)}%"></i></div>`;
  }

  function toggleBuilderPick(id) {
    const idx = state.mixSelection.indexOf(id);
    if (idx >= 0) {
      state.mixSelection.splice(idx, 1);
    } else {
      if (state.mixSelection.length >= state.data.mixMeta.maxLegs) {
        toast(`طبق قاعدهٔ طلایی، میکس حداکثر ${fa(state.data.mixMeta.maxLegs)} پا دارد.`);
        return;
      }
      state.mixSelection.push(id);
    }
    // update chips in place (keep scroll)
    $$('#builderGrid .builder-chip').forEach((chip) => {
      const on = state.mixSelection.includes(chip.dataset.builder);
      chip.classList.toggle('selected', on);
      chip.setAttribute('aria-pressed', String(on));
    });
    renderBuilderResult();
  }

  /* --------------------------------------------------- filters & day tabs -- */
  function renderLeagueFilter() {
    const counts = {};
    for (const m of allUpcoming()) counts[m.leagueId] = (counts[m.leagueId] || 0) + 1;
    const leagues = LEAGUE_ORDER.filter((id) => counts[id]);
    const total = allUpcoming().length;
    const chips = [`<button class="lf-chip ${state.league === 'all' ? 'active' : ''}" type="button" data-league="all">همه <span class="count">${fa(total)}</span></button>`];
    for (const id of leagues) {
      const meta = allUpcoming().find((m) => m.leagueId === id);
      chips.push(`<button class="lf-chip ${state.league === id ? 'active' : ''}" type="button" data-league="${esc(id)}">${esc(meta.leagueFa)} <span class="count">${fa(counts[id])}</span></button>`);
    }
    $('#leagueFilter').innerHTML = chips.join('');
  }

  function renderDayTabs() {
    const d = state.data;
    $('#daysSection').hidden = !(d.days.length || d.yesterday);
    const tabs = [];
    if (d.yesterday) {
      tabs.push(`<button class="day-tab ${state.activeDay === 'yesterday' ? 'active' : ''}" type="button" role="tab" data-day="yesterday"><b>${esc(d.yesterday.label)}</b><small>${esc(d.yesterday.dateFa)}</small></button>`);
    }
    for (const day of d.days) {
      tabs.push(`<button class="day-tab ${state.activeDay === day.key ? 'active' : ''}" type="button" role="tab" data-day="${esc(day.key)}"><b>${esc(day.label)}</b><small>${esc(day.dateFa)}</small></button>`);
    }
    $('#dayTabs').innerHTML = tabs.join('');
  }

  function matchCard(m, i) {
    const p = m.pick;
    const cls = confClass(p.confidence);
    const ouProb = m.overUnder.pick === 'بالای ۲٫۵ گل' ? m.overUnder.over : m.overUnder.under;
    return `
      <article class="match-card" tabindex="0" role="button" style="--i:${Math.min(i, 14)}" data-open="${esc(m.id)}" aria-label="${esc(m.title)}: ${esc(p.label)} ${fa(p.confidence)} درصد">
        <div class="match-top">
          <span class="league-tag">${esc(m.leagueFa)}</span>
          <span class="match-time">${esc(m.time)}</span>
        </div>
        <div class="match-main">
          <div class="teams">
            <span class="team"><img src="${esc(m.home.logo)}" alt="" loading="lazy"><span>${esc(m.home.name)}</span></span>
            <span class="vs">–</span>
            <span class="team"><img src="${esc(m.away.logo)}" alt="" loading="lazy"><span>${esc(m.away.name)}</span></span>
          </div>
          <div class="score-badge"><small>نتیجهٔ مدل</small><strong>${fa(m.score.home)} – ${fa(m.score.away)}</strong></div>
        </div>
        <div class="pick-row">
          <span class="pick-label">${esc(p.label)}${p.converted ? '<span class="conv">تبدیل‌شده</span>' : ''}</span>
          <span class="conf-badge ${cls}">${fa(p.confidence)}٪</span>
        </div>
        <div class="conf-bar"><i class="${cls}" style="width:${p.confidence}%"></i></div>
        <p class="analysis">${esc(m.analysis)}</p>
        <div class="match-chips">
          <span class="chip">${esc(m.overUnder.pick)} <b>${pct(ouProb)}</b></span>
          <span class="chip">گل هر دو: <b>${esc(m.btts.pick)}</b></span>
          <span class="chip ${m.basis === 'market' ? '' : 'warn'}">${m.basis === 'market' ? 'مدل + بازار' : 'فقط مدل آماری'}</span>
        </div>
      </article>`;
  }

  function resultCard(m, i) {
    const ev = m.eval;
    return `
      <article class="match-card result" tabindex="0" role="button" style="--i:${Math.min(i, 14)}" data-open="${esc(m.id)}" aria-label="${esc(m.title)} — نتیجهٔ نهایی ${fa(m.finalScore.home)}–${fa(m.finalScore.away)}">
        <div class="match-top">
          <span class="league-tag">${esc(m.leagueFa)}</span>
          <span class="match-time">${esc(m.time)}</span>
        </div>
        <div class="match-main">
          <div class="teams">
            <span class="team"><img src="${esc(m.coins[0])}" alt="" loading="lazy"><span>${esc(m.title.split(' – ')[0])}</span></span>
            <span class="vs">–</span>
            <span class="team"><img src="${esc(m.coins[1])}" alt="" loading="lazy"><span>${esc(m.title.split(' – ')[1] || '')}</span></span>
          </div>
          <div class="score-badge final"><small>نتیجهٔ نهایی</small><strong>${fa(m.finalScore.home)} – ${fa(m.finalScore.away)}</strong></div>
        </div>
        <div class="pick-row">
          <span class="pick-label">${esc(m.pick.label)}</span>
          <span class="conf-badge ${confClass(m.pick.confidence)}">${fa(m.pick.confidence)}٪</span>
        </div>
        <div class="eval-badges">
          <span class="eval-badge ${ev.pickHit ? 'hit' : 'miss'}">${ev.pickHit ? '✓' : '✗'} پیشنهاد سودده</span>
          <span class="eval-badge ${ev.outcomeHit ? 'hit' : 'miss'}">${ev.outcomeHit ? '✓' : '✗'} پیش‌بینی نتیجه</span>
          <span class="badge-pred">پیش‌بینی مدل: ${fa(m.predScore.home)}–${fa(m.predScore.away)}</span>
        </div>
      </article>`;
  }

  function renderMatches() {
    const host = $('#matchList');
    const d = state.data;
    let list = [];
    let isResult = false;
    let dayLabel = '';

    if (state.activeDay === 'yesterday' && d.yesterday) {
      list = d.yesterday.matches;
      isResult = true;
      dayLabel = `دیروز (${d.yesterday.dateFa})`;
    } else {
      const day = d.days.find((x) => x.key === state.activeDay);
      if (day) {
        list = day.matches;
        dayLabel = `${day.label} (${day.dateFa})`;
      }
    }

    if (state.league !== 'all') list = list.filter((m) => m.leagueId === state.league);

    if (!list.length) {
      host.innerHTML = `<div class="empty-state">در ${esc(dayLabel)} برای این فیلتر بازی‌ای نیست. روز یا لیگ دیگری را امتحان کن.</div>`;
      return;
    }
    host.innerHTML = list.map((m, i) => (isResult ? resultCard(m, i) : matchCard(m, i))).join('');
  }

  /* ---------------------------------------------------------------- modal -- */
  function probRow(label, value, cls, marketValue) {
    const w = Math.max(0, Math.min(100, Math.round(value * 100)));
    const mark = (marketValue !== null && marketValue !== undefined)
      ? `<span class="prob-market-mark" style="inset-inline-end:${Math.round(marketValue * 100)}%" title="احتمال ضمنی بازار"></span>` : '';
    return `
      <div class="prob-row">
        <span class="plabel">${esc(label)}</span>
        <div class="prob-track"><div class="prob-fill ${cls}" style="width:${w}%"></div>${mark}</div>
        <span class="prob-value">${pct(value)}</span>
      </div>`;
  }

  function openModal(id) {
    if (!state.gate.member) {
      state.gate.pendingOpen = id;
      openGateModal();
      return;
    }
    const found = findMatch(id);
    if (!found) return;
    const { match: m, day, isResult } = found;
    const body = $('#modalBody');

    if (isResult) {
      const ev = m.eval;
      body.innerHTML = `
        <div class="modal-head">
          <span class="modal-league">${esc(m.leagueFa)}</span>
          <h2 class="modal-title" id="modalTitle">${esc(m.title)}</h2>
          <span class="modal-when">${esc(day.label)} • ${esc(day.dateFa)} • ساعت ${esc(m.time)} تهران</span>
        </div>
        <div class="modal-scoreline">
          <div class="modal-team"><img src="${esc(m.coins[0])}" alt=""><span>${esc(m.title.split(' – ')[0])}</span></div>
          <div class="modal-score"><small>نتیجهٔ نهایی</small><strong>${fa(m.finalScore.home)} – ${fa(m.finalScore.away)}</strong><span class="final-tag">پایان بازی</span></div>
          <div class="modal-team"><img src="${esc(m.coins[1])}" alt=""><span>${esc(m.title.split(' – ')[1] || '')}</span></div>
        </div>
        <div class="modal-pick">
          <span class="modal-pick-label">${esc(m.pick.label)}</span>
          <span class="conf-badge ${confClass(m.pick.confidence)}">${fa(m.pick.confidence)}٪ اطمینان</span>
        </div>
        <div class="eval-badges" style="margin-bottom:14px">
          <span class="eval-badge ${ev.pickHit ? 'hit' : 'miss'}">${ev.pickHit ? '✓' : '✗'} پیشنهاد سودده</span>
          <span class="eval-badge ${ev.outcomeHit ? 'hit' : 'miss'}">${ev.outcomeHit ? '✓' : '✗'} پیش‌بینی نتیجه</span>
          <span class="eval-badge ${ev.exactHit ? 'hit' : 'miss'}">${ev.exactHit ? '✓' : '✗'} نتیجهٔ دقیق (${fa(m.predScore.home)}–${fa(m.predScore.away)})</span>
        </div>
        ${m.analysis ? `<p class="modal-analysis">${esc(m.analysis)}</p>` : ''}
        <div class="basis-note ${m.kind === 'backtest' ? 'model-only' : ''}">
          <b>پایهٔ محاسبه:</b> ${m.kind === 'backtest'
            ? 'بک‌آزمون — این بازی پیش از راه‌اندازی ثبت نشده بود، بنابراین با آمار جدول پیش از این بازی (بدون ضریب بازار) بازسازی و با نتیجهٔ نهایی ارزیابی شد.'
            : (m.basis === 'market' ? 'ثبت‌شده پیش از شروع بازی با ترکیب ۶۰٪ مدل + ۴۰٪ شاخص بازار.' : 'ثبت‌شده پیش از شروع بازی، فقط با مدل آماری (شاخص بازار موجود نبود).')}
        </div>
      `;
    } else {
      const p = m.pick;
      const cls = confClass(p.confidence);
      const mk = m.marketProbs;
      const ouMarket = m.basis === 'market' && Math.abs(Number(m.marketTotalLine ?? 0) - 2.5) < 1e-6;
      const hs = m.standings.home;
      const as = m.standings.away;

      body.innerHTML = `
        <div class="modal-head">
          <span class="modal-league">${esc(m.leagueFa)}</span>
          <h2 class="modal-title" id="modalTitle">${esc(m.title)}</h2>
          <span class="modal-when">${esc(day.label)} • ${esc(day.dateFa)} • ساعت ${esc(m.time)} به وقت تهران</span>
        </div>

        <div class="modal-scoreline">
          <div class="modal-team"><img src="${esc(m.home.logo)}" alt=""><span>${esc(m.home.name)}</span></div>
          <div class="modal-score"><small>نتیجهٔ پیش‌بینی‌شده</small><strong>${fa(m.score.home)} – ${fa(m.score.away)}</strong></div>
          <div class="modal-team"><img src="${esc(m.away.logo)}" alt=""><span>${esc(m.away.name)}</span></div>
        </div>

        <div class="modal-pick">
          <span class="modal-pick-label">${esc(p.label)}</span>
          <span class="conf-badge ${cls}">${fa(p.confidence)}٪ اطمینان</span>
        </div>

        ${p.reason ? `<div class="reason-box">⚖️ ${esc(p.reason)}</div>` : ''}

        <p class="modal-analysis">${esc(m.analysis)}</p>

        <div class="prob-block">
          <h3>احتمال نتیجه — ${m.basis === 'market' ? '۶۰٪ مدل + ۴۰٪ بازار' : 'فقط مدل آماری'}</h3>
          ${probRow('برد ' + m.home.name, m.probs.home, '', mk ? mk.home : null)}
          ${probRow('تساوی', m.probs.draw, 'slate', mk ? mk.draw : null)}
          ${probRow('برد ' + m.away.name, m.probs.away, 'amber', mk ? mk.away : null)}
          ${mk ? `<div class="prob-legend">خط زرد، احتمال ضمنی بازار (بدون مالیات) است؛ عدد کنار نوار، احتمال نهاییِ ترکیب‌شده.</div>` : `<div class="prob-legend">شاخص بازار موجود نبود؛ اعداد خروجی مستقیم مدل آماری‌اند.</div>`}
        </div>

        <div class="prob-block">
          <h3>بازار گل — خط ۲٫۵ ${ouMarket ? '(۶۰٪ مدل + ۴۰٪ بازار)' : '(فقط مدل آماری)'}</h3>
          ${probRow('بالای ۲٫۵ گل', m.overUnder.over, '', null)}
          ${probRow('زیر ۲٫۵ گل', m.overUnder.under, 'slate', null)}
          ${probRow('گل هر دو تیم: بله', m.btts.yes, 'blue', null)}
          ${probRow('گل هر دو تیم: نه', m.btts.no, 'slate', null)}
        </div>

        <table class="stat-table">
          <thead><tr><th>آمار فصل</th><th>${esc(m.home.name)}</th><th>${esc(m.away.name)}</th></tr></thead>
          <tbody>
            <tr><td>رتبهٔ جدول</td><td>${hs.rank ? fa(hs.rank) : '—'}</td><td>${as.rank ? fa(as.rank) : '—'}</td></tr>
            <tr><td>امتیاز</td><td>${hs.gp ? fa(hs.pts) : '—'}</td><td>${as.gp ? fa(as.pts) : '—'}</td></tr>
            <tr><td>بازی</td><td>${hs.gp ? fa(hs.gp) : '—'}</td><td>${as.gp ? fa(as.gp) : '—'}</td></tr>
            <tr><td>گل زده</td><td>${hs.gp ? fa(hs.gf) : '—'}</td><td>${as.gp ? fa(as.gf) : '—'}</td></tr>
            <tr><td>گل خورده</td><td>${hs.gp ? fa(hs.ga) : '—'}</td><td>${as.gp ? fa(as.ga) : '—'}</td></tr>
            <tr><td>فرم ۵ بازی اخیر</td><td dir="ltr">${esc(m.form.home || '—')}</td><td dir="ltr">${esc(m.form.away || '—')}</td></tr>
            <tr><td>انتظار گل مدل (xG)</td><td>${faDec(m.expectedGoals.home)}</td><td>${faDec(m.expectedGoals.away)}</td></tr>
          </tbody>
        </table>

        <div class="basis-note ${m.basis === 'market' ? '' : 'model-only'}">
          <b>پایهٔ محاسبه:</b> ${m.basis === 'market'
            ? 'ترکیب ۶۰٪ مدل آماری + ۴۰٪ احتمال ضمنی شاخص بازار؛ سپس قاعدهٔ آستانهٔ ۶۵٪ اعمال شده است.'
            : 'برای این بازی شاخص بازار موجود نبود؛ پیش‌بینی صادقانه فقط بر پایهٔ مدل آماری است.'}
          ${p.converted ? ' <b>تبدیل‌شده:</b> برد مستقیم زیر ۶۵٪ بود.' : ''}
        </div>

        <div class="modal-actions">
          <span class="chip">ثبت‌شده پیش از شروع بازی در تاریخچه</span>
        </div>`;
    }

    const modal = $('#modal');
    modal.hidden = false;
    document.body.style.overflow = 'hidden';
    state.lastFocus = document.activeElement;
    $('.modal-close', modal).focus();
  }

  function closeModal() {
    const modal = $('#modal');
    if (modal.hidden) return;
    modal.hidden = true;
    document.body.style.overflow = '';
    state.gate.pendingOpen = null;
    restoreGateWidget();
    if (state.lastFocus && state.lastFocus.focus) state.lastFocus.focus();
    state.lastFocus = null;
  }

  /* ----------------------------------------------------------------- meta -- */
  function renderMeta() {
    const d = state.data;
    const [datePart, timePart] = (d.meta.readAtTehran || '').split(' ');
    const timeFa = fa(timePart || '');
    const pill = $('#updatedPill');
    pill.innerHTML = `<i class="dot"></i><span class="upd-full" id="updatedText">آخرین به‌روزرسانی: ${timeFa} به وقت تهران</span><span class="upd-short">به‌روزرسانی ${timeFa} تهران</span>`;
    pill.title = `آخرین تولید داده: ${d.meta.readAt} UTC — به‌روزرسانی خودکار هر ۲ ساعت با GitHub Actions`;
    $('#footerMeta').textContent =
      `آخرین به‌روزرسانی داده: ${fa(d.meta.todayWeekday)} ${fa(d.meta.todayFa)}، ساعت ${fa(timePart || '')} تهران • ${fa(d.total)} بازی در ${fa(d.days.length)} روز • نسخهٔ مدل ${fa(d.meta.modelVersion)} • تولید خودکار با GitHub Actions (بدون دخالت دستی).`;
  }

  /* ------------------------------------------------------------- JSON-LD -- */
  function injectEventsLd() {
    const old = document.getElementById('ld-events');
    if (old) old.remove();
    const upcoming = allUpcoming().slice(0, 20);
    if (!upcoming.length) return;
    const ld = {
      '@context': 'https://schema.org',
      '@type': 'ItemList',
      name: 'بازی‌های پیش‌رو و پیش‌بینی فوتبال پالس',
      itemListElement: upcoming.map((m, i) => ({
        '@type': 'ListItem',
        position: i + 1,
        item: {
          '@type': 'SportsEvent',
          name: m.title,
          startDate: m.timeISO,
          eventStatus: 'https://schema.org/EventScheduled',
          eventAttendanceMode: 'https://schema.org/OnlineEventAttendanceMode',
          sport: 'https://schema.org/Soccer',
          location: { '@type': 'VirtualLocation', url: 'https://matchpick.us.ci/' },
          competitor: [
            { '@type': 'SportsTeam', name: m.home.name },
            { '@type': 'SportsTeam', name: m.away.name },
          ],
          description: `${m.leagueFa} — ${m.pick.label} با اطمینان ${fa(m.pick.confidence)}٪`,
          url: 'https://matchpick.us.ci/',
          organizer: { '@type': 'Organization', name: 'فوتبال پالس', url: 'https://matchpick.us.ci/' },
        },
      })),
    };
    const s = document.createElement('script');
    s.type = 'application/ld+json';
    s.id = 'ld-events';
    s.textContent = JSON.stringify(ld).replace(/</g, '\\u003c');
    document.head.appendChild(s);
  }

  /* ----------------------------------------------------------------- init -- */
  function renderAll() {
    renderHero();
    renderRecord();
    renderMix();
    renderBuilder();
    renderLeagueFilter();
    renderDayTabs();
    renderMatches();
    renderMeta();
  }

  function bindEvents() {
    document.addEventListener('click', (e) => {
      const gateOut = e.target.closest('[data-gate-logout]');
      if (gateOut) { gateLogout(); return; }

      const openEl = e.target.closest('[data-open]');
      if (openEl) { openModal(openEl.dataset.open); return; }

      const closeEl = e.target.closest('[data-close]');
      if (closeEl) { closeModal(); return; }

      const dayEl = e.target.closest('[data-day]');
      if (dayEl) {
        state.activeDay = dayEl.dataset.day;
        renderDayTabs();
        renderMatches();
        const list = $('#matchList');
        if (list && list.scrollIntoView) {
          const top = list.getBoundingClientRect().top + window.scrollY - 70;
          if (top < window.scrollY) window.scrollTo({ top, behavior: 'smooth' });
        }
        return;
      }

      const leagueEl = e.target.closest('[data-league]');
      if (leagueEl) {
        state.league = leagueEl.dataset.league;
        renderLeagueFilter();
        renderMatches();
        return;
      }

      const builderEl = e.target.closest('[data-builder]');
      if (builderEl) { toggleBuilderPick(builderEl.dataset.builder); return; }

      const unpickEl = e.target.closest('[data-unpick]');
      if (unpickEl) { toggleBuilderPick(unpickEl.dataset.unpick); return; }
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeModal();
      if ((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('.match-card')) {
        e.preventDefault();
        openModal(e.target.dataset.open);
      }
    });

    $('#themeToggle').addEventListener('click', toggleTheme);
    const donateBtn = $('#donateCopy');
    if (donateBtn) donateBtn.addEventListener('click', copyDonateAddress);
    $('#builderClear').addEventListener('click', () => {
      state.mixSelection = [];
      $$('#builderGrid .builder-chip').forEach((c) => { c.classList.remove('selected'); c.setAttribute('aria-pressed', 'false'); });
      renderBuilderResult();
    });
  }

  async function init() {
    initTheme();
    bindEvents();
    try {
      const res = await fetch('data/predictions.json?ts=' + Date.now(), { cache: 'no-store' });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      state.data = data;
      state.activeDay = data.days.length ? data.days[0].key : (data.yesterday ? 'yesterday' : null);
      if (!state.activeDay) state.activeDay = data.days.length ? data.days[0].key : 'none';

      $('#boot').hidden = true;
      $('#app').hidden = false;
      renderAll();
      injectEventsLd();
      initGate();
    } catch (err) {
      console.error(err);
      $('#boot').hidden = true;
      $('#errorState').hidden = false;
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
