/* Copilot 도입 지표 대시보드 — 프레임워크 없음. 데이터는 모두 같은 출처의 /api/v1/* 계약 API에서 받는다.
   서버 값은 textContent로만 넣는다(innerHTML 사용 안 함). */
(() => {
  'use strict';

  const STATUS_KO = { leading: '선도', growing: '성장', stalled: '정체', not_started: '미시작' };
  const LEVEL_KO = { elementary: '초등학교', middle: '중학교', high: '고등학교' };
  const TYPE_KO = { not_started: '미시작', stalled: '정체', training_gap: '연수 공백', champion: '챔피언 후보' };
  const APP_KO = { word: 'Word', excel: 'Excel', powerpoint: 'PowerPoint', outlook: 'Outlook', teams: 'Teams', onenote: 'OneNote' };
  const PERIOD_DAYS = { D7: 7, D28: 28, D90: 90, D180: 180 };
  const PAGE_SIZE = window.matchMedia('(max-width: 720px)').matches ? 10 : 20;
  const INSIGHTS_COLLAPSED = 4;

  const state = {
    period: 'D28', level: 'all', status: 'all', sort: 'activeRate', order: 'desc', q: '',
    page: 0, rows: [], all: [], names: new Map(), selected: null, concealed: false,
    insights: [], insightsOpen: false, k: 10, loadSeq: 0,
  };

  const $ = (id) => document.getElementById(id);
  const SVG_NS = 'http://www.w3.org/2000/svg';

  function el(tag, props, ...kids) {
    const node = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v == null || v === false) continue;
        if (k === 'class') node.className = v;
        else if (k === 'text') node.textContent = v;
        else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, v === true ? '' : String(v));
      }
    }
    for (const kid of kids.flat()) {
      if (kid == null || kid === false) continue;
      node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return node;
  }

  function svg(tag, attrs, text) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, String(v));
    if (text != null) node.textContent = text;
    return node;
  }

  const fmtInt = (n) => (n == null ? '—' : n.toLocaleString('ko-KR'));
  const fmtPct = (x) => (x == null ? '—' : `${x.toFixed(1)}%`);
  const fmtNum = (x) => (x == null ? '—' : x.toFixed(1));

  function deltaNode(x, suffix = '%p') {
    if (x == null) return el('span', { class: 'nil', text: '—' });
    if (x === 0) return el('span', { class: 'delta flat' }, `0.0${suffix}`, el('span', { class: 'sr-only', text: ' (변화 없음)' }));
    const up = x > 0;
    return el('span', { class: `delta ${up ? 'up' : 'down'}` },
      el('span', { 'aria-hidden': 'true', text: up ? '▲ ' : '▼ ' }),
      `${up ? '+' : ''}${x.toFixed(1)}${suffix}`,
      el('span', { class: 'sr-only', text: up ? ' (상승)' : ' (하락)' }));
  }

  function badge(status) {
    if (!status) return el('span', { class: 'badge hidden', title: `라이선스 사용자 ${state.k}명 미만 등으로 숨김`, text: '숨김' });
    return el('span', { class: `badge ${status}`, text: STATUS_KO[status] });
  }

  // ---------------------------------------------------------------- API
  class ApiError extends Error {
    constructor(status, code, message) { super(message); this.status = status; this.code = code; }
  }

  async function api(path, params) {
    const qs = params ? `?${new URLSearchParams(params)}` : '';
    const res = await fetch(`/api/v1/${path}${qs}`, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
    if (!res.ok) {
      let body = {};
      try { body = await res.json(); } catch (_) { /* 본문 없음 */ }
      throw new ApiError(res.status, body.code || 'http_error', body.error || `요청 실패(HTTP ${res.status})`);
    }
    return res.json();
  }

  // limit 1~50 계약을 지키며 offset으로 전체를 받는다.
  async function fetchAllSchools(params) {
    const out = [];
    let total = Infinity;
    for (let offset = 0; offset < total; offset += 50) {
      const page = await api('schools', { ...params, limit: 50, offset });
      total = page.total;
      out.push(...page.items);
      if (!page.items.length) break;
    }
    return out;
  }

  function setStatus(text, isError = false) {
    const node = $('status-line');
    node.textContent = text;
    node.classList.toggle('error', isError);
  }

  // ---------------------------------------------------------------- 요약
  function renderSummary(s) {
    state.k = s.kAnonymity;
    document.querySelectorAll('.k-value').forEach((n) => { n.textContent = String(s.kAnonymity); });
    $('district-name').textContent = s.district;
    document.title = `Copilot 도입 지표 · ${s.district}`;
    const days = PERIOD_DAYS[s.period];
    const banner = $('data-banner');
    if (s.dataMode !== 'synthetic') {
      banner.classList.add('real');
      $('banner-text').textContent = 'Graph 사용량 보고서 실데이터 — 가명처리 후 학교·교육청 단위로만 집계했습니다. 개인 단위 값은 없습니다.';
    }
    const generated = new Date(s.generatedAt);
    const genText = Number.isNaN(generated.getTime()) ? s.generatedAt
      : generated.toLocaleString('ko-KR', { dateStyle: 'medium', timeStyle: 'short' });
    $('footer-generated').textContent = `집계 생성 ${genText}`;

    const cards = [
      ['라이선스 사용자', fmtInt(s.licensedUsers), `학교 ${fmtInt(s.schoolCount)}곳`],
      ['활성 사용자', fmtInt(s.activeUsers), `최근 ${days}일 1회 이상`],
      ['활성률', fmtPct(s.activeRate), deltaNode(s.weekOverWeekDelta), ' 전주 대비'],
      ['습관화율', fmtPct(s.habitualRate), '28일 중 8일 이상 사용'],
      ['활성 1인당 프롬프트', fmtNum(s.promptsPerActiveUser), `최근 ${days}일 합계 기준`],
      ['숨김 기준(k)', `${s.kAnonymity}명`, '미만 학교는 비율 숨김'],
    ];
    $('cards').replaceChildren(...cards.map(([k, v, ...sub]) => el('div', { class: 'card' },
      el('p', { class: 'card-k', text: k }),
      el('p', { class: 'card-v', text: v }),
      el('p', { class: 'card-s' }, ...sub))));

    const habitual = s.habitualRate == null ? null : Math.round(s.licensedUsers * s.habitualRate / 100);
    const rows = [
      ['라이선스 사용자', s.licensedUsers, 100, ''],
      ['활성 사용자', s.activeUsers, s.activeRate, 'active'],
      ['습관 사용자', habitual, s.habitualRate, 'habit'],
    ];
    $('funnel-sub').textContent = `라이선스 → 활성(최근 ${days}일) → 습관(28일 중 8일 이상)`;
    const unused = s.activeUsers == null ? null : s.licensedUsers - s.activeUsers;
    const conversion = s.activeRate && s.habitualRate != null ? (100 * s.habitualRate) / s.activeRate : null;
    $('funnel').replaceChildren(
      ...rows.map(([label, n, rate, cls]) => {
        const fill = el('div', { class: `f-fill ${cls}` });
        fill.style.width = `${rate == null ? 0 : Math.max(0.5, rate)}%`;
        return el('div', { class: 'f-row' },
          el('div', { class: 'f-label', text: label }),
          el('div', { class: 'f-track', role: 'img', 'aria-label': `${label} ${fmtInt(n)}명, ${fmtPct(rate)}` }, fill),
          el('div', { class: 'f-val' }, el('strong', { text: `${fmtInt(n)}명` }), ` · ${fmtPct(rate)}`));
      }),
      el('dl', { class: 'f-stats' },
        el('div', null, el('dt', { text: `최근 ${days}일 미사용 라이선스` }),
          el('dd', null, `${fmtInt(unused)}명`, el('small', { text: unused == null ? '' : ` · ${fmtPct(100 - s.activeRate)}` })),
          el('p', { class: 'f-hint', text: '재배정·첫 연수 대상' })),
        el('div', null, el('dt', { text: '활성 사용자 중 습관 사용자' }),
          el('dd', { text: conversion == null ? '—' : fmtPct(Math.round(conversion * 10) / 10) }),
          el('p', { class: 'f-hint', text: '써 본 사람이 계속 쓰는 비율' }))),
      el('p', { class: 'f-note', text: '습관 사용자 수는 습관화율 × 라이선스 사용자로 계산한 값입니다.' }));
  }

  // ---------------------------------------------------------------- 상태 분포
  function renderDistribution(all) {
    const keys = ['leading', 'growing', 'stalled', 'not_started', 'hidden'];
    const counts = Object.fromEntries(keys.map((k) => [k, 0]));
    for (const s of all) counts[s.suppressed || !s.status ? 'hidden' : s.status] += 1;
    const total = all.length || 1;
    const bar = el('div', { class: 'dist-bar', role: 'img',
      'aria-label': keys.map((k) => `${k === 'hidden' ? '숨김' : STATUS_KO[k]} ${counts[k]}곳`).join(', ') });
    for (const k of keys) {
      if (!counts[k]) continue;
      const seg = el('div', { class: `dist-seg seg-${k}` });
      seg.style.width = `${(100 * counts[k]) / total}%`;
      bar.append(seg);
    }
    const legend = el('ul', { class: 'dist-legend' }, keys.map((k) => el('li', null,
      el('span', { class: 'lg-k' }, el('span', { class: `swatch sw-${k}`, 'aria-hidden': 'true' }), k === 'hidden' ? '숨김(k 미만)' : STATUS_KO[k]),
      el('span', { class: 'lg-v' }, String(counts[k]), el('small', { text: `곳 · ${Math.round((100 * counts[k]) / total)}%` })))));
    // 학교급별 상태 학교 수(사람 수가 아니라 학교 수라서 추가 노출이 없다)
    const head = el('tr', null, el('th', { scope: 'col', text: '학교급' }),
      ...keys.map((k) => el('th', { scope: 'col', class: 'num', text: k === 'hidden' ? '숨김' : STATUS_KO[k] })),
      el('th', { scope: 'col', class: 'num', text: '계' }));
    const body = Object.keys(LEVEL_KO).map((lv) => {
      const sub = all.filter((s) => s.level === lv);
      const c = Object.fromEntries(keys.map((k) => [k, sub.filter((s) => (s.suppressed || !s.status ? 'hidden' : s.status) === k).length]));
      return el('tr', null, el('th', { scope: 'row', text: LEVEL_KO[lv] }),
        ...keys.map((k) => el('td', { class: 'num', text: String(c[k]) })), el('td', { class: 'num', text: String(sub.length) }));
    });
    const table = el('table', { class: 'dist-table' }, el('caption', { text: '학교급별 상태(학교 수)' }), el('thead', null, head), el('tbody', null, body));
    $('dist').replaceChildren(bar, legend, table);
  }

  // ---------------------------------------------------------------- 인사이트
  function renderInsights() {
    const list = $('insights');
    const more = $('insights-more');
    const items = state.insightsOpen ? state.insights : state.insights.slice(0, INSIGHTS_COLLAPSED);
    if (!state.insights.length) {
      list.replaceChildren(el('li', { class: 'muted', text: '표시할 인사이트가 없습니다.' }));
      more.hidden = true;
      return;
    }
    list.replaceChildren(...items.map((it) => el('li', { class: `insight t-${it.type}` },
      el('h3', { class: 'insight-title' }, el('span', { class: `badge t-${it.type}`, text: TYPE_KO[it.type] }), it.title_ko),
      el('p', { class: 'insight-detail', text: it.detail_ko }),
      el('p', { class: 'insight-action' }, el('strong', { text: '권장 조치 ' }), it.action_ko),
      el('ul', { class: 'chips', 'aria-label': '해당 학교' }, it.schoolIds.map((id) => el('li', null,
        el('button', { type: 'button', class: 'chip', text: state.names.get(id) || id,
          'aria-label': `${state.names.get(id) || id} 상세 보기`, onclick: () => openDetail(id, true) })))))));
    more.hidden = state.insights.length <= INSIGHTS_COLLAPSED;
    more.textContent = state.insightsOpen ? '접기' : `인사이트 모두 보기(${state.insights.length}개)`;
    more.setAttribute('aria-expanded', String(state.insightsOpen));
  }

  // ---------------------------------------------------------------- 학교 표
  function visibleRows() {
    const q = state.q.trim();
    return q ? state.rows.filter((r) => r.name.includes(q)) : state.rows;
  }

  function rateCell(x) {
    if (x == null) return el('span', { class: 'nil', text: '—' });
    const fill = el('span');
    fill.style.width = `${Math.min(100, x)}%`;
    return el('span', { class: 'rate' }, el('span', { class: 'mini', 'aria-hidden': 'true' }, fill), fmtPct(x));
  }

  function renderTable() {
    const rows = visibleRows();
    const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
    state.page = Math.min(state.page, pages - 1);
    const start = state.page * PAGE_SIZE;
    const slice = rows.slice(start, start + PAGE_SIZE);
    const body = $('schools-body');
    if (!slice.length) {
      body.replaceChildren(el('tr', null, el('td', { colspan: 8, class: 'muted', text: '조건에 맞는 학교가 없습니다.' })));
    } else {
      body.replaceChildren(...slice.map((s) => {
        const tr = el('tr', { class: s.schoolId === state.selected ? 'selected' : null },
          el('td', { class: 'td-name', 'data-label': '학교' }, el('button', {
            type: 'button', class: 'school-btn', text: s.name, 'aria-controls': 'detail',
            'aria-current': s.schoolId === state.selected ? 'true' : null, onclick: () => openDetail(s.schoolId, true) })),
          el('td', { 'data-label': '학교급', text: LEVEL_KO[s.level] }),
          el('td', { class: 'num', 'data-label': '라이선스', text: fmtInt(s.licensedUsers) }),
          el('td', { class: 'num', 'data-label': '활성률' }, rateCell(s.activeRate)),
          el('td', { class: 'num', 'data-label': '습관화율' }, s.habitualRate == null ? el('span', { class: 'nil', text: '—' }) : fmtPct(s.habitualRate)),
          el('td', { class: 'num', 'data-label': '1인당 프롬프트' }, s.promptsPerActiveUser == null ? el('span', { class: 'nil', text: '—' }) : fmtNum(s.promptsPerActiveUser)),
          el('td', { class: 'num', 'data-label': '전주 대비' }, deltaNode(s.trendDelta)),
          el('td', { 'data-label': '상태' }, badge(s.status)));
        return tr;
      }));
    }
    const filtered = state.q.trim() ? ` · ‘${state.q.trim()}’ 검색 ${rows.length}곳` : '';
    $('table-count').textContent = `조건에 맞는 학교 ${state.rows.length}곳${filtered}`;
    $('page-info').textContent = rows.length ? `${start + 1}–${Math.min(rows.length, start + PAGE_SIZE)} / ${rows.length}` : '0 / 0';
    $('prev-page').disabled = state.page === 0;
    $('next-page').disabled = state.page >= pages - 1;
    document.querySelectorAll('#schools-table th[data-sort]').forEach((th) => {
      const active = th.dataset.sort === state.sort;
      th.setAttribute('aria-sort', active ? (state.order === 'asc' ? 'ascending' : 'descending') : 'none');
    });
  }

  async function loadTable() {
    const seq = ++state.loadSeq;
    $('table-count').textContent = '학교 목록을 불러오는 중…';
    const rows = await fetchAllSchools({ period: state.period, level: state.level, status: state.status, sort: state.sort, order: state.order });
    if (seq !== state.loadSeq) return; // 더 최근 요청이 있으면 버린다
    state.rows = rows;
    state.page = 0;
    renderTable();
  }

  // ---------------------------------------------------------------- 상세
  function trendChart(weekly, days) {
    const W = 360, H = 170, L = 34, R = 16, T = 12, B = 26;
    const w = W - L - R, h = H - T - B;
    const vals = weekly.map((p) => p.activeRate);
    const known = vals.filter((v) => v != null);
    const top = Math.min(100, Math.max(20, Math.ceil((Math.max(...known, 60) + 5) / 20) * 20));
    const n = Math.max(1, weekly.length - 1);
    const x = (i) => L + (w * i) / n;
    const y = (v) => T + h * (1 - v / top);
    const root = svg('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-labelledby': 'trend-title trend-desc' });
    root.append(svg('title', { id: 'trend-title' }, `주간 활성률 추세(매주 최근 ${days}일 기준)`));
    const first = weekly.find((p) => p.activeRate != null);
    const last = [...weekly].reverse().find((p) => p.activeRate != null);
    root.append(svg('desc', { id: 'trend-desc' }, first && last
      ? `${first.week} ${fmtPct(first.activeRate)}에서 ${last.week} ${fmtPct(last.activeRate)}로 변했습니다.` : '값이 없습니다.'));
    for (let g = 0; g <= top; g += 20) {
      root.append(svg('line', { x1: L, x2: W - R, y1: y(g), y2: y(g), class: 'grid' }));
      root.append(svg('text', { x: L - 6, y: y(g) + 4, 'text-anchor': 'end', class: 'axis' }, `${g}%`));
    }
    if (top >= 60) {
      // 선도 기준선 라벨은 선이 겹치기 쉬운 오른쪽 대신 왼쪽 위에 둔다(흰 테두리로 가독성 확보).
      root.append(svg('line', { x1: L, x2: W - R, y1: y(60), y2: y(60), class: 'ref' }));
      root.append(svg('text', { x: L + 4, y: y(60) - 4, 'text-anchor': 'start', class: 'ref-label' }, '선도 기준 60%'));
    }
    const pts = weekly.map((p, i) => (p.activeRate == null ? null : [x(i), y(p.activeRate)]));
    const segs = [];
    let cur = [];
    for (const p of pts) { if (p) cur.push(p); else if (cur.length) { segs.push(cur); cur = []; } }
    if (cur.length) segs.push(cur);
    for (const s of segs) {
      if (s.length > 1) {
        const area = `${s[0][0]},${y(0)} ${s.map((p) => p.join(',')).join(' ')} ${s[s.length - 1][0]},${y(0)}`;
        root.append(svg('polygon', { points: area, class: 'area' }));
      }
      root.append(svg('polyline', { points: s.map((p) => p.join(',')).join(' '), class: 'line' }));
    }
    weekly.forEach((p, i) => {
      if (p.activeRate != null) {
        const c = svg('circle', { cx: x(i), cy: y(p.activeRate), r: 3, class: 'dot' });
        c.append(svg('title', null, `${p.week}: ${fmtPct(p.activeRate)}`));
        root.append(c);
      }
      if (i % 2 === 1 || i === weekly.length - 1) {
        const [, m, d] = p.week.split('-');
        const anchor = i === weekly.length - 1 ? 'end' : 'middle';
        root.append(svg('text', { x: anchor === 'end' ? x(i) + 4 : x(i), y: H - 8, 'text-anchor': anchor, class: 'axis' }, `${Number(m)}/${Number(d)}`));
      }
    });
    const table = el('table', null,
      el('thead', null, el('tr', null, el('th', { scope: 'col', text: '주(기준일)' }), el('th', { scope: 'col', text: '활성률' }))),
      el('tbody', null, weekly.map((p) => el('tr', null, el('td', { text: p.week }), el('td', { text: fmtPct(p.activeRate) })))));
    return el('div', { class: 'trend' }, root, el('details', null, el('summary', { text: '표로 보기' }), table));
  }

  // 좁은 화면에서는 상세가 목록 아래에 있으므로, 고른 학교 버튼으로 돌아가는 길을 준다.
  function backToList() {
    const btn = document.querySelector('#schools-body button[aria-current="true"]') || document.querySelector('#schools-body .school-btn');
    if (btn) {
      btn.focus({ preventScroll: true });
      btn.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }

  async function openDetail(id, focus) {
    state.selected = id;
    renderTable();
    const box = $('detail');
    box.replaceChildren(el('h3', { id: 'detail-h', text: '학교 상세' }), el('p', { class: 'muted', text: '불러오는 중…' }));
    let d;
    try {
      d = await api(`schools/${encodeURIComponent(id)}`, { period: state.period });
    } catch (e) {
      box.replaceChildren(el('h3', { id: 'detail-h', text: '학교 상세' }), el('p', { class: 'notice', text: e.message }));
      return;
    }
    if (state.selected !== id) return;
    const days = PERIOD_DAYS[state.period];
    const last = d.weekly.length ? d.weekly[d.weekly.length - 1].week : null;
    if (last) $('asof').textContent = `보고서 기준일 ${last} · 매주 월요일 스냅숏 ${d.weekly.length}주`;
    const parts = [
      el('button', { type: 'button', class: 'back-link', text: '← 학교 목록으로', onclick: backToList }),
      el('h3', { id: 'detail-h', text: d.name }),
      el('p', { class: 'detail-meta' }, `${LEVEL_KO[d.level]} · 라이선스 ${fmtInt(d.licensedUsers)}명 · ${d.schoolId}`, badge(d.status)),
    ];
    if (d.suppressed) {
      parts.push(el('p', { class: 'notice', text: `라이선스 사용자가 적어(k=${state.k} 기준) 이 학교의 비율·상태·추세는 숨겼습니다.` }));
    } else {
      parts.push(el('dl', { class: 'kv' },
        el('div', null, el('dt', { text: `활성률(${days}일)` }), el('dd', { text: fmtPct(d.activeRate) })),
        el('div', null, el('dt', { text: '습관화율' }), el('dd', { text: fmtPct(d.habitualRate) })),
        el('div', null, el('dt', { text: '1인당 프롬프트' }), el('dd', { text: fmtNum(d.promptsPerActiveUser) })),
        el('div', null, el('dt', { text: '전주 대비' }), el('dd', null, deltaNode(d.trendDelta)))));
      parts.push(el('h4', { text: '주간 활성률 추세' }), trendChart(d.weekly, days));
      const apps = Object.entries(d.appBreadth);
      parts.push(el('h4', { text: '앱별 Copilot 사용(활성 사용자 중)' }));
      if (apps.every(([, v]) => v == null)) {
        parts.push(el('p', { class: 'muted', text: `활성 사용자가 ${state.k}명 미만이라 앱별 비율을 숨겼습니다.` }));
      } else {
        parts.push(el('ul', { class: 'apps' }, apps.map(([k, v]) => {
          const fill = el('span');
          fill.style.width = `${v || 0}%`;
          return el('li', null, el('span', { text: APP_KO[k] }),
            el('span', { class: 'bar', role: 'img', 'aria-label': `${APP_KO[k]} ${fmtPct(v)}` }, fill),
            el('span', { class: 'v', text: fmtPct(v) }));
        })));
      }
    }
    parts.push(el('h4', { text: '권고' }), el('ul', { class: 'recs' }, d.recommendations_ko.map((t) => el('li', { text: t }))));
    box.replaceChildren(...parts);
    if (focus) {
      box.focus({ preventScroll: true });
      if (window.matchMedia('(max-width: 1200px)').matches) box.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  // ---------------------------------------------------------------- 전체 불러오기
  async function loadAll() {
    setStatus('불러오는 중…');
    try {
      const summary = await api('summary', { period: state.period });
      renderSummary(summary);
      $('schools-sub').textContent = `학교 ${summary.schoolCount}곳 · 숨김 기준 k=${summary.kAnonymity}`;
      try {
        state.all = await fetchAllSchools({ period: state.period, sort: 'name', order: 'asc' });
        state.concealed = false;
      } catch (e) {
        if (e.code !== 'school_breakdown_unavailable') throw e;
        state.concealed = true;
        state.all = [];
        $('schools-notice').hidden = false;
        $('schools-notice').textContent = e.message;
        $('schools-layout').hidden = true;
        $('insights-panel').hidden = true;
        $('dist').replaceChildren(el('p', { class: 'muted', text: '학교별 집계가 없어 분포를 표시할 수 없습니다.' }));
      }
      state.names = new Map(state.all.map((s) => [s.schoolId, s.name]));
      if (!state.concealed) {
        renderDistribution(state.all);
        const ins = await api('insights', { period: state.period, limit: 20 });
        state.insights = ins.items;
        renderInsights();
        await loadTable();
        const pick = state.selected && state.names.has(state.selected) ? state.selected
          : (state.rows.find((r) => !r.suppressed) || state.rows[0] || {}).schoolId;
        if (pick) await openDetail(pick, false);
      }
      setStatus('');
    } catch (e) {
      setStatus(e.message || '데이터를 불러오지 못했습니다.', true);
    }
  }

  // ---------------------------------------------------------------- 이벤트
  function bind() {
    document.querySelectorAll('.period-btn').forEach((btn) => btn.addEventListener('click', () => {
      if (btn.dataset.period === state.period) return;
      state.period = btn.dataset.period;
      document.querySelectorAll('.period-btn').forEach((b) => b.setAttribute('aria-pressed', String(b === btn)));
      loadAll();
    }));
    const onFilter = () => {
      state.level = $('f-level').value;
      state.status = $('f-status').value;
      state.sort = $('f-sort').value;
      state.order = $('f-order').value;
      loadTable().catch((e) => setStatus(e.message, true));
    };
    ['f-level', 'f-status', 'f-sort', 'f-order'].forEach((id) => $(id).addEventListener('change', onFilter));
    $('f-q').addEventListener('input', () => { state.q = $('f-q').value; state.page = 0; renderTable(); });
    $('filters').addEventListener('submit', (e) => e.preventDefault());
    document.querySelectorAll('#schools-table th[data-sort] .th-btn').forEach((b) => b.addEventListener('click', () => {
      const key = b.closest('th').dataset.sort;
      if (state.sort === key) state.order = state.order === 'asc' ? 'desc' : 'asc';
      else { state.sort = key; state.order = key === 'name' ? 'asc' : 'desc'; }
      $('f-sort').value = state.sort;
      $('f-order').value = state.order;
      loadTable().catch((e) => setStatus(e.message, true));
    }));
    $('prev-page').addEventListener('click', () => { state.page -= 1; renderTable(); });
    $('next-page').addEventListener('click', () => { state.page += 1; renderTable(); });
    $('insights-more').addEventListener('click', () => { state.insightsOpen = !state.insightsOpen; renderInsights(); });
  }

  document.addEventListener('DOMContentLoaded', () => { bind(); loadAll(); });
})();
