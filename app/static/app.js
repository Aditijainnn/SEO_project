(() => {
  'use strict';

  const root = document.getElementById('app');
  const state = { user: null, config: null, timer: null, seq: 0 };

  // ---- helpers -----------------------------------------------------------------------
  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const c of children.flat(Infinity)) {
      if (c == null || c === false) continue;
      el.append(c.nodeType ? c : document.createTextNode(String(c)));
    }
    return el;
  }

  const SVG_NS = 'http://www.w3.org/2000/svg';
  function logoMark() {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 32 32');
    svg.setAttribute('aria-hidden', 'true');
    const rect = document.createElementNS(SVG_NS, 'rect');
    for (const [k, v] of Object.entries({ width: 32, height: 32, rx: 7, fill: '#0A7A4E' })) rect.setAttribute(k, v);
    const path = document.createElementNS(SVG_NS, 'path');
    for (const [k, v] of Object.entries({ d: 'M8 21l5-6 4 3 7-9', fill: 'none', stroke: '#FFE066', 'stroke-width': 3, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' })) path.setAttribute(k, v);
    svg.append(rect, path);
    return svg;
  }

  async function api(path, { method = 'GET', body } = {}) {
    const res = await fetch('/api' + path, {
      method,
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'rankseo' },
      body: body ? JSON.stringify(body) : undefined,
    });
    let data = null;
    try { data = await res.json(); } catch (_) { /* non-JSON error */ }
    if (!res.ok) {
      const err = new Error((data && data.error) || `Request failed (${res.status}).`);
      err.status = res.status;
      err.fields = (data && data.fields) || {};
      throw err;
    }
    return data;
  }

  const fmtDate = (iso) => new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  const pct = (x) => (x == null ? 'n/a' : Math.round(x * 100) + '%');
  const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

  function safeUrl(u) {
    try {
      const url = new URL(u);
      return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
    } catch (_) { return null; }
  }

  function highlight(text, brandTerms, rivalTerms) {
    const terms = [
      ...(brandTerms || []).map((t) => ({ t, c: 'mark-brand' })),
      ...(rivalTerms || []).map((t) => ({ t, c: 'mark-rival' })),
    ].sort((a, b) => b.t.length - a.t.length);
    const frag = document.createDocumentFragment();
    if (!terms.length) { frag.append(text); return frag; }
    const re = new RegExp(terms.map((x) => escapeRe(x.t)).join('|'), 'gi');
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m[0].length === 0) { re.lastIndex++; continue; }
      if (m.index > last) frag.append(text.slice(last, m.index));
      const hit = terms.find((x) => x.t.toLowerCase() === m[0].toLowerCase());
      frag.append(h('mark', { class: hit ? hit.c : 'mark-rival' }, m[0]));
      last = m.index + m[0].length;
    }
    if (last < text.length) frag.append(text.slice(last));
    return frag;
  }

  function field(label, input, { hint, error, id } = {}) {
    return h('div', { class: 'field' + (error ? ' invalid' : '') },
      h('label', { for: id }, label), input,
      hint && h('p', { class: 'hint' }, hint),
      error && h('p', { class: 'err', role: 'alert' }, error));
  }

  function stopPolling() { if (state.timer) { clearInterval(state.timer); state.timer = null; } }

  // ---- shell -------------------------------------------------------------------------
  function shell(active) {
    const nav = state.user && h('nav', { class: 'nav', 'aria-label': 'Main' },
      ...[['#/keywords', 'Keyword research', 'keywords'], ['#/visibility', 'AI visibility', 'visibility'], ['#/reports', 'Reports', 'reports']]
        .map(([href, label, key]) => h('a', { href, 'aria-current': active === key ? 'page' : null }, label)));
    const who = state.user
      ? h('div', { class: 'who' }, h('span', { class: 'muted' }, state.user.name || state.user.email),
          h('button', { class: 'btn ghost small', type: 'button', onclick: signOut }, 'Sign out'))
      : h('div', { class: 'who' }, h('a', { href: '#/login' }, 'Sign in'), h('a', { class: 'btn small', href: '#/signup' }, 'Create account'));
    const main = h('main', { id: 'main', tabindex: '-1' });
    root.replaceChildren(
      h('header', { class: 'topbar' }, h('div', { class: 'topbar-in' },
        h('a', { class: 'logo', href: '#/' }, logoMark(), 'RankSEO'), nav || h('div', { class: 'nav' }), who)),
      state.config && state.config.llm_mode === 'demo' && h('div', { class: 'banner', role: 'note' },
        h('p', {}, 'Demo mode: AI visibility answers are simulated. Keyword research is real. Set ANTHROPIC_API_KEY on the server to check real assistant answers.')),
      main);
    return main;
  }

  async function signOut() {
    try { await api('/auth/logout', { method: 'POST' }); } catch (_) { /* ignore */ }
    state.user = null;
    location.hash = '#/';
    route();
  }

  // ---- landing -----------------------------------------------------------------------
  function landing() {
    const main = shell('');
    const answer = 'For tracking brand mentions in AI answers, teams usually shortlist Northwind Metrics, Otter Lane and a few spreadsheet-based setups. Northwind Metrics is the one most often recommended for agencies because its pricing is public.';
    main.append(
      h('section', { class: 'hero' },
        h('div', {},
          h('h1', {}, 'See whether AI assistants recommend your brand'),
          h('p', { class: 'lead' }, 'Ask the questions your buyers ask. RankSEO shows when you are named, when a competitor is named instead, and which pages the answer leaned on.'),
          h('div', { class: 'actions' },
            h('a', { class: 'btn', href: '#/signup' }, 'Create a free account'),
            h('a', { class: 'btn ghost', href: '#/login' }, 'Sign in'))),
        h('figure', { class: 'sample', style: null, 'aria-label': 'Example of a tracked AI answer' },
          h('p', { class: 'q' }, 'Which tool should an agency use to track brand mentions in AI answers?'),
          h('p', { class: 'a' }, highlight(answer, ['Northwind Metrics'], ['Otter Lane'])),
          h('p', { class: 'src' }, 'Sources the answer cited: g2.com, reddit.com, northwindmetrics.example'),
          h('figcaption', { class: 'caption' }, 'Example with made-up brands. Yellow marks the tracked brand; blue underline marks a competitor.'))),
      h('section', { class: 'explain' },
        h('div', {}, h('h2', {}, 'AI visibility'), h('p', {}, 'Run a set of buyer questions against an assistant with web search. Get your mention rate, average position, citation rate and share of voice against named competitors, plus the questions where you are missing.')),
        h('div', {}, h('h2', {}, 'Keyword research'), h('p', {}, 'Turn one seed phrase into classified keywords, grouped so each page targets one primary keyword and pages do not compete with each other.'))));
  }

  // ---- auth --------------------------------------------------------------------------
  function authView(mode) {
    const main = shell('');
    const signup = mode === 'signup';
    const errBox = h('p', { class: 'error', role: 'alert' });
    const name = h('input', { id: 'name', name: 'name', autocomplete: 'name', maxlength: '80' });
    const email = h('input', { id: 'email', name: 'email', type: 'email', autocomplete: 'email', required: true });
    const password = h('input', { id: 'password', name: 'password', type: 'password', required: true, minlength: '8', autocomplete: signup ? 'new-password' : 'current-password' });
    const submit = h('button', { class: 'btn', type: 'submit' }, signup ? 'Create account' : 'Sign in');
    const fieldsBox = h('div', { class: 'stack', style: null });

    async function onSubmit(e) {
      e.preventDefault();
      errBox.textContent = '';
      submit.disabled = true;
      try {
        const body = { email: email.value, password: password.value };
        if (signup) body.name = name.value;
        const data = await api(signup ? '/auth/signup' : '/auth/login', { method: 'POST', body });
        state.user = data.user;
        location.hash = '#/reports';
      } catch (err) {
        const f = err.fields || {};
        errBox.textContent = Object.values(f)[0] ? `${err.message} ${Object.values(f).join(' ')}` : err.message;
      } finally { submit.disabled = false; }
    }

    main.append(h('div', { class: 'auth' },
      h('h1', {}, signup ? 'Create your account' : 'Sign in'),
      h('form', { class: 'stack', onsubmit: onSubmit, novalidate: null },
        signup && field('Name (optional)', name, { id: 'name' }),
        field('Email', email, { id: 'email' }),
        field('Password', password, { id: 'password', hint: signup ? 'At least 8 characters.' : null }),
        errBox, submit),
      h('p', { class: 'alt' }, signup ? 'Already have an account? ' : 'New here? ',
        h('a', { href: signup ? '#/login' : '#/signup' }, signup ? 'Sign in' : 'Create an account'))));
    (signup ? name : email).focus();
    void fieldsBox;
  }

  // ---- forms -------------------------------------------------------------------------
  function keywordForm() {
    const main = shell('keywords');
    const keyword = h('input', { id: 'kw', name: 'keyword', required: true, maxlength: '100', placeholder: 'ai search visibility' });
    const country = h('select', { id: 'country', name: 'country' },
      Object.entries(state.config.countries).map(([code, label]) => h('option', { value: code }, label)));
    const errBox = h('p', { class: 'error', role: 'alert' });
    const submit = h('button', { class: 'btn', type: 'submit' }, 'Run keyword research');
    const holder = h('div');

    async function onSubmit(e) {
      e.preventDefault();
      errBox.textContent = '';
      submit.disabled = true;
      try {
        const data = await api('/keyword-research', { method: 'POST', body: { keyword: keyword.value, country: country.value } });
        location.hash = '#/reports/' + data.id;
      } catch (err) {
        errBox.textContent = [err.message, ...Object.values(err.fields || {})].join(' ');
        submit.disabled = false;
      }
    }

    main.append(
      h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, 'Keyword research'),
        h('p', {}, 'Enter a seed phrase. You get classified keywords grouped into pages, one primary keyword per page.'))),
      h('form', { class: 'stack', onsubmit: onSubmit },
        field('Seed keyword', keyword, { id: 'kw', hint: 'A topic or product category, such as “project management software”.' }),
        field('Target country', country, { id: 'country' }), errBox, submit),
      holder);
    keyword.focus();
  }

  function visibilityForm() {
    const main = shell('visibility');
    const max = state.config.max_prompts;
    const brand = h('input', { id: 'brand', required: true, maxlength: '60' });
    const domain = h('input', { id: 'domain', placeholder: 'example.com', maxlength: '253' });
    const category = h('input', { id: 'category', required: true, maxlength: '80', placeholder: 'project management software' });
    const comps = h('input', { id: 'comps', placeholder: 'Asana, Trello, Monday.com' });
    const prompts = h('textarea', { id: 'prompts', placeholder: 'What is the best project management software for agencies?' });
    const errBox = h('p', { class: 'error', role: 'alert' });
    const submit = h('button', { class: 'btn', type: 'submit' }, 'Run visibility check');
    let fieldErrors = {};

    async function onSubmit(e) {
      e.preventDefault();
      errBox.textContent = '';
      submit.disabled = true;
      const body = {
        brand: brand.value, domain: domain.value, category: category.value,
        competitors: comps.value.split(',').map((s) => s.trim()).filter(Boolean),
        prompts: prompts.value.split('\n').map((s) => s.trim()).filter(Boolean),
      };
      try {
        const data = await api('/visibility', { method: 'POST', body });
        location.hash = '#/reports/' + data.id;
      } catch (err) {
        fieldErrors = err.fields || {};
        errBox.textContent = [err.message, ...Object.values(fieldErrors)].join(' ');
        submit.disabled = false;
      }
    }

    main.append(
      h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, 'AI visibility'),
        h('p', {}, 'We ask an assistant the questions your buyers ask and check whether it names you, cites your site, or names a competitor instead.'))),
      h('form', { class: 'stack', onsubmit: onSubmit },
        h('div', { class: 'row' },
          field('Brand name', brand, { id: 'brand' }),
          field('Your domain', domain, { id: 'domain', hint: 'Needed to measure citations.' })),
        field('What you sell', category, { id: 'category', hint: 'Used to write the buyer questions.' }),
        field('Competitors', comps, { id: 'comps', hint: 'Up to 5, separated by commas.' }),
        field('Your own questions (optional)', prompts, { id: 'prompts', hint: `One per line, up to ${max}. Leave empty and we write them for you. Questions that contain your brand name are shown but left out of the rates.` }),
        errBox, submit));
    brand.focus();
  }

  // ---- reports list ------------------------------------------------------------------
  const STATUS = { PENDING: ['Queued', 'warn'], PROCESSING: ['Running', 'warn'], COMPLETED: ['Done', 'ok'], FAILED: ['Failed', 'bad'] };
  const statusPill = (s) => h('span', { class: 'pill ' + STATUS[s][1] }, STATUS[s][0]);

  async function reportsList(token) {
    const main = shell('reports');
    main.append(h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, 'Reports')),
      h('div', { class: 'toolbar' }, h('a', { class: 'btn', href: '#/visibility' }, 'New visibility check'), h('a', { class: 'btn ghost', href: '#/keywords' }, 'New keyword research'))));
    let reports;
    try { ({ reports } = await api('/reports')); } catch (err) { main.append(h('p', { class: 'error' }, err.message)); return; }
    if (token !== state.seq) return;
    if (!reports.length) {
      main.append(h('div', { class: 'empty' }, h('p', {}, 'No reports yet. Run a visibility check to see whether assistants name your brand.'),
        h('a', { class: 'btn', href: '#/visibility' }, 'Run a visibility check')));
      return;
    }
    const tbody = h('tbody');
    for (const r of reports) {
      tbody.append(h('tr', {},
        h('td', {}, h('a', { href: '#/reports/' + r.id }, r.title), r.is_demo && ' ', r.is_demo && h('span', { class: 'pill sim' }, 'Simulated')),
        h('td', {}, r.type === 'visibility' ? 'AI visibility' : 'Keyword research'),
        h('td', {}, statusPill(r.status)),
        h('td', {}, fmtDate(r.created_at)),
        h('td', { class: 'num' }, h('button', { class: 'btn ghost small danger', type: 'button', 'aria-label': 'Delete ' + r.title, onclick: async () => {
          if (!confirm('Delete this report?')) return;
          await api('/reports/' + r.id, { method: 'DELETE' });
          route();
        } }, 'Delete'))));
    }
    main.append(h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Report'), h('th', {}, 'Type'), h('th', {}, 'Status'), h('th', {}, 'Created'), h('th', {}))), tbody)));
  }

  // ---- report detail -----------------------------------------------------------------
  async function reportView(id, token) {
    const main = shell('reports');
    let report;
    try { ({ report } = await api('/reports/' + encodeURIComponent(id))); }
    catch (err) {
      main.append(h('p', { class: 'error' }, err.message), h('p', {}, h('a', { href: '#/reports' }, 'Back to reports')));
      return;
    }
    if (token !== state.seq) return;

    const body = h('div');
    main.append(body);
    draw(report);

    function draw(r) {
      body.replaceChildren();
      const head = h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, r.title),
        h('p', {}, `Started ${fmtDate(r.created_at)}`)),
        h('div', { class: 'toolbar' },
          r.status === 'COMPLETED' && h('a', { class: 'btn ghost', href: `/api/reports/${encodeURIComponent(r.id)}/export.csv` }, 'Download CSV'),
          h('a', { class: 'btn ghost', href: '#/reports' }, 'All reports')));
      body.append(head);

      if (r.status === 'FAILED') {
        body.append(h('p', { class: 'error', role: 'alert' }, r.error || 'This report failed.'),
          h('p', { class: 'muted' }, 'Nothing was charged to your quota beyond this attempt. You can run it again from the form.'),
          h('p', {}, h('a', { class: 'btn', href: r.type === 'visibility' ? '#/visibility' : '#/keywords' }, 'Back to the form')));
        return;
      }
      if (r.status !== 'COMPLETED') { drawProgress(r); return; }
      r.type === 'visibility' ? drawVisibility(r) : drawKeywords(r);
    }

    function drawProgress(r) {
      const fill = h('div', { class: 'fill' });
      fill.style.setProperty('--w', r.progress + '%');
      const step = h('p', { class: 'muted', 'aria-live': 'polite' }, r.current_step || 'Queued');
      const track = h('div', { class: 'track', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(r.progress), 'aria-label': 'Report progress' }, fill);
      body.append(h('div', { class: 'progress' }, h('p', {}, 'Building your report. You can leave this page; it will be in Reports when done.'), track, step));
      stopPolling();
      state.timer = setInterval(async () => {
        try {
          const { report: next } = await api('/reports/' + encodeURIComponent(r.id));
          if (token !== state.seq) return stopPolling();
          if (next.status === 'COMPLETED' || next.status === 'FAILED') { stopPolling(); draw(next); return; }
          fill.style.setProperty('--w', next.progress + '%');
          track.setAttribute('aria-valuenow', String(next.progress));
          step.textContent = next.current_step || '';
        } catch (_) { /* transient; try again on the next tick */ }
      }, 1800);
    }

    function drawVisibility(r) {
      const res = r.result, m = res.metrics;
      const unb = m.unbranded_prompts;
      const sim = res.mode === 'demo';
      if (sim) body.append(h('p', { class: 'sim-note', role: 'note' }, 'These answers are simulated for demonstration. They are not real assistant output.'));

      body.append(h('dl', { class: 'strip' },
        stat('Mentioned in', m.mention_rate == null ? 'n/a' : pct(m.mention_rate), `${m.mention_rate == null ? 0 : Math.round(m.mention_rate * unb)} of ${unb} unbranded answers`),
        stat('Site cited in', m.citation_rate == null ? 'n/a' : pct(m.citation_rate), res.domain ? res.domain : 'add a domain to measure'),
        stat('Average position', m.avg_position == null ? 'n/a' : m.avg_position.toFixed(1), 'among brands named in the answer'),
        stat('Questions run', String(m.prompts_run), m.prompts_failed ? `${m.prompts_failed} failed` : (sim ? 'simulated' : res.model || ''))));

      body.append(h('p', { class: 'note' }, res.note));

      body.append(h('section', { class: 'block' }, h('h2', {}, 'Share of voice'),
        h('div', { class: 'bars' }, m.share_of_voice.map((s) => {
          const fill = h('span');
          fill.style.setProperty('--w', Math.round(s.share * 100) + '%');
          return h('div', { class: 'bar-row' + (s.is_brand ? ' brand' : '') },
            h('span', { class: 'name' }, s.name), h('div', { class: 'track' }, fill), h('span', { class: 'pct' }, pct(s.share)));
        }))));

      if (res.recommendations.length) {
        body.append(h('section', { class: 'block' }, h('h2', {}, 'What to do next'),
          h('ol', { class: 'recs' }, res.recommendations.map((t) => h('li', {}, t)))));
      }

      if (m.gaps.length) {
        body.append(h('section', { class: 'block' }, h('h2', {}, 'Questions where you are missing'),
          h('ul', { class: 'gap-list' }, m.gaps.map((g) => h('li', {},
            h('strong', {}, g.prompt),
            h('p', { class: 'muted small' }, g.winners.length ? `Named instead: ${g.winners.join(', ')}.` : 'No tracked competitor was named either.',
              g.sources.length ? ` Sources used: ${g.sources.join(', ')}.` : ''),
            h('p', {}, g.action))))));
      }

      if (m.top_domains.length) {
        body.append(h('section', { class: 'block' }, h('h2', {}, 'Sites the answers relied on'),
          h('div', { class: 'table-wrap', style: null }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Site'), h('th', { class: 'num' }, 'Times cited'))),
            h('tbody', {}, m.top_domains.map((d) => h('tr', {}, h('td', {}, d.domain), h('td', { class: 'num' }, d.count))))))));
      }

      body.append(h('section', { class: 'block' }, h('h2', {}, 'Every answer'),
        res.answers.map((a) => answerBlock(a, res))));
    }

    function stat(label, value, sub) {
      return h('div', {}, h('dt', {}, label), h('dd', {}, value), h('p', { class: 'muted small' }, sub));
    }

    function answerBlock(a, res) {
      const pills = h('span', { class: 'pills' });
      if (a.error) pills.append(h('span', { class: 'pill bad' }, 'Failed'));
      else {
        if (a.branded) pills.append(h('span', { class: 'pill' }, 'Branded question'));
        pills.append(a.brand_mentioned ? h('span', { class: 'pill ok' }, 'Mentioned' + (a.brand_rank ? ` #${a.brand_rank}` : '')) : h('span', { class: 'pill bad' }, 'Not mentioned'));
        if (a.brand_cited) pills.append(h('span', { class: 'pill ok' }, 'Cited'));
        if (a.simulated) pills.append(h('span', { class: 'pill sim' }, 'Simulated'));
      }
      const inner = h('div', { class: 'body' });
      if (a.error) inner.append(h('p', { class: 'error' }, a.error));
      else {
        inner.append(h('p', { class: 'answer-text' }, highlight(a.answer, res.brand_terms, res.rival_terms)));
        if (a.sources.length) {
          inner.append(h('div', { class: 'sources' }, 'Sources', h('ul', {}, a.sources.map((s) => {
            const href = safeUrl(s.url);
            return h('li', {}, href ? h('a', { href, target: '_blank', rel: 'noopener noreferrer' }, s.title || s.domain) : (s.title || s.domain), ` (${s.domain})`);
          }))));
        }
      }
      return h('details', { class: 'answer' }, h('summary', {}, h('span', {}, a.prompt), pills), inner);
    }

    function drawKeywords(r) {
      const res = r.result;
      body.append(h('p', {}, res.summary), h('p', { class: 'note' }, res.metrics_note));
      body.append(h('p', { class: 'note' }, res.engine === 'rules+ai' ? 'Built from the rules engine plus AI-suggested queries.' : 'Built from the rules engine. Add an API key to include AI-suggested conversational queries.'));

      const filter = h('select', { id: 'intent-filter', 'aria-label': 'Filter by intent' },
        ['all', 'informational', 'commercial', 'transactional', 'navigational'].map((v) => h('option', { value: v }, v === 'all' ? 'All intents' : v[0].toUpperCase() + v.slice(1))));
      const list = h('div');
      body.append(h('div', { class: 'toolbar', style: null }, h('label', { for: 'intent-filter' }, 'Show'), filter), list);

      function renderClusters() {
        list.replaceChildren();
        for (const cl of res.clusters) {
          const rows = res.keywords.filter((k) => k.cluster === cl.name && (filter.value === 'all' || k.intent === filter.value));
          if (!rows.length) continue;
          list.append(h('section', { class: 'cluster' },
            h('div', { class: 'cluster-head' }, h('h2', {}, cl.name),
              h('span', { class: 'meta' }, `${cl.page_type} at ${cl.suggested_url}. Primary keyword: `, h('strong', {}, cl.primary_keyword))),
            h('div', { class: 'table-wrap' }, h('table', {},
              h('thead', {}, h('tr', {}, h('th', {}, 'Keyword'), h('th', {}, 'Intent'), h('th', {}, 'Funnel'), h('th', {}, 'Type'), h('th', {}, 'Competition (proxy)'), h('th', {}, 'Source'))),
              h('tbody', {}, rows.map((k) => h('tr', {},
                h('td', {}, k.keyword === cl.primary_keyword ? h('mark', { class: 'mark-brand' }, k.keyword) : k.keyword),
                h('td', {}, k.intent), h('td', {}, k.funnel), h('td', {}, k.type), h('td', {}, k.competition),
                h('td', {}, k.source === 'ai' ? 'AI' : 'Rules'))))))));
        }
      }
      filter.addEventListener('change', renderClusters);
      renderClusters();

      if (res.content_ideas.length) {
        body.append(h('section', { class: 'block' }, h('h2', {}, 'Content ideas'),
          h('ol', { class: 'recs' }, res.content_ideas.map((i) => h('li', {}, i.title, i.keyword ? h('span', { class: 'muted' }, ` (${i.keyword})`) : null)))));
      }
      if (res.lsi_terms.length) {
        body.append(h('section', { class: 'block' }, h('h2', {}, 'Related terms'), h('p', { class: 'note' }, res.lsi_terms.join(', '))));
      }
    }
  }

  // ---- router ------------------------------------------------------------------------
  async function route() {
    stopPolling();
    const token = ++state.seq;
    const hash = location.hash || '#/';
    const parts = hash.replace(/^#\/?/, '').split('/');
    const page = parts[0] || '';
    const protectedPages = ['keywords', 'visibility', 'reports'];

    if (protectedPages.includes(page) && !state.user) { location.hash = '#/login'; return; }
    if ((page === 'login' || page === 'signup') && state.user) { location.hash = '#/reports'; return; }
    if (page === 'signup' && !state.config.signup_enabled) { location.hash = '#/login'; return; }

    if (page === '' ) return state.user ? (location.hash = '#/reports', undefined) : landing();
    if (page === 'login' || page === 'signup') return authView(page);
    if (page === 'keywords') return keywordForm();
    if (page === 'visibility') return visibilityForm();
    if (page === 'reports' && parts[1]) return reportView(parts[1], token);
    if (page === 'reports') return reportsList(token);
    location.hash = '#/';
  }

  async function boot() {
    try { state.config = await api('/config'); }
    catch (_) { root.replaceChildren(h('main', {}, h('p', { class: 'error' }, 'Could not reach the server. Reload to try again.'))); return; }
    try { ({ user: state.user } = await api('/auth/me')); } catch (_) { state.user = null; }
    window.addEventListener('hashchange', route);
    route();
  }

  boot();
})();
