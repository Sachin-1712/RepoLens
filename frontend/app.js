'use strict';

const SVG_NS = 'http://www.w3.org/2000/svg';
const MODES = ['docs', 'architecture', 'ask'];

const byId = id => document.getElementById(id);
const panel = byId('workspace');
const inspector = byId('inspector');
const manager = byId('manager');
const selector = byId('repo');
const filterInput = byId('filter');
const treeEl = byId('tree');
const explorerCountEl = byId('explorer-count');

const state = {
  repositories: [],
  capabilities: null,
  repo: null,
  mode: 'docs',
  docs: null,
  arch: null,
  questions: [],
  activeAnswer: null,
  askMode: 'rag',
  activeFile: null,
  returnFocus: null,
  archGroup: 'all',
  archZoom: 1,
  archSelectedNode: null,
  archEdgeQuery: '',
  pendingDeleteId: null,
  asking: false,
};

let repoLoadSeq = 0;
let modeRenderSeq = 0;
let inspectSeq = 0;
let toastTimer = null;
let pollTimer = null;

/* ── DOM & Formatting Helpers (100% textContent, zero innerHTML) ── */

function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  for (const child of children) {
    if (child !== null && child !== undefined && child !== false) {
      node.append(child);
    }
  }
  return node;
}

function svgEl(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, val] of Object.entries(attrs)) {
    if (val !== undefined && val !== null) node.setAttribute(key, String(val));
  }
  for (const child of children) {
    if (child !== null && child !== undefined) node.append(child);
  }
  return node;
}

function iconSvg(paths, viewBox = '0 0 24 24') {
  const svg = svgEl('svg', { 'aria-hidden': 'true', viewBox });
  for (const d of paths) svg.append(svgEl('path', { d }));
  return svg;
}

function btn(label, onClick, className = 'btn') {
  const control = el('button', className, label);
  control.type = 'button';
  if (onClick) control.addEventListener('click', onClick);
  return control;
}

const row = (...items) => el('div', 'row', ...items);
const pill = (text, extraClass = '') => el('span', extraClass ? `pill ${extraClass}` : 'pill', text);
const shortSha = sha => (sha ? String(sha).slice(0, 8) : 'unpinned');
const currentSha = () => state.docs?.commit_sha || state.arch?.commit_sha || state.repo?.commit_sha || null;
const repoBase = () => `/repositories/${encodeURIComponent(state.repo.id)}`;
const symbolName = sym => sym.qualified_name || sym.name || 'symbol';
const formatRange = (start, end) => `L${start}-L${end ?? start}`;
const formatNumber = n => (typeof n === 'number' && Number.isFinite(n) ? n.toLocaleString() : '0');

function formatDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function notify(message) {
  clearTimeout(toastTimer);
  const toast = byId('toast');
  toast.textContent = message;
  toastTimer = setTimeout(() => {
    toast.textContent = '';
  }, 4000);
}

function setManagerFeedback(message, isError = false) {
  const feedback = byId('feedback');
  feedback.textContent = message || '';
  feedback.classList.toggle('error', Boolean(isError));
}

async function api(path, method = 'GET', body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const response = await fetch('/api/v1' + path, options);
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail ?? data?.error;
    const msg = Array.isArray(detail)
      ? detail.map(item => item.msg || String(item)).join('; ')
      : detail?.message || detail?.error || (typeof detail === 'string' ? detail : response.statusText);
    throw new Error(msg || `HTTP ${response.status}`);
  }
  return data;
}

/* ── Theme Persistence ───────────────────────────────────── */

function applyTheme(theme) {
  const next = theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  const toggle = byId('theme');
  if (toggle) {
    toggle.setAttribute('aria-pressed', String(next === 'light'));
    toggle.title = next === 'light' ? 'Switch to dark theme' : 'Switch to light theme';
  }
  try {
    localStorage.setItem('theme', next);
  } catch {
    // Ignore storage quota / private-mode errors
  }
}

(() => {
  let saved = 'dark';
  try {
    saved = localStorage.getItem('theme') || 'dark';
  } catch {
    saved = 'dark';
  }
  applyTheme(saved);
})();

byId('theme').addEventListener('click', () => {
  applyTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
});

/* ── Mobile File Explorer Drawer ─────────────────────────── */

function setDrawer(open) {
  const explorer = byId('explorer');
  const trigger = byId('drawer');
  explorer.classList.toggle('open', open);
  trigger.setAttribute('aria-expanded', String(open));
  if (open) {
    filterInput.focus();
  } else if (trigger.offsetWidth) {
    trigger.focus();
  }
}

byId('drawer').addEventListener('click', () => setDrawer(true));
byId('hideFiles').addEventListener('click', () => setDrawer(false));

/* ── Header Revision & Status Display ────────────────────── */

function renderRevisionBadges() {
  const container = byId('revision');
  container.replaceChildren();
  if (!state.repo) return;

  const status = state.repo.status || 'unknown';
  container.append(pill(status, `status-${status}`));

  if (state.repo.branch) {
    const branchBadge = el('span', 'pill',
      iconSvg(['M6 3v12', 'M18 9a3 3 0 1 0-3-3', 'M6 21a3 3 0 1 0 0-6', 'M18 9a9 9 0 0 1-9 9']),
      state.repo.branch
    );
    branchBadge.title = `Branch: ${state.repo.branch}`;
    container.append(branchBadge);
  }

  const sha = currentSha();
  const shaBadge = pill(`@ ${shortSha(sha)}`, 'sha-pill');
  shaBadge.title = sha ? `Pinned commit SHA: ${sha}` : 'Commit SHA not pinned yet';
  container.append(shaBadge);
}

/* ── Citations & Clipboard ───────────────────────────────── */

function copyCitationButton(path, start, end, sha, extraClass = 'btn btn-sm') {
  return btn('Copy citation', async () => {
    const targetSha = sha || currentSha();
    const citation = `\`${path}:${formatRange(start, end)}\` @ \`${shortSha(targetSha)}\``;
    try {
      await navigator.clipboard.writeText(citation);
      notify(`Copied citation: ${citation}`);
    } catch {
      notify(`Copy unavailable — citation: ${citation}`);
    }
  }, extraClass);
}

function citeButton(path, start, end, label, sha) {
  const s = Number(start) || 1;
  const e = Number(end) || s;
  const button = btn(label || formatRange(s, e), () => inspectSource(path, s, e, sha), 'cite');
  button.title = `Inspect ${path}:${formatRange(s, e)}`;
  return button;
}

/* ── Left Sidebar: File & Symbol Explorer ────────────────── */

function renderTree() {
  treeEl.replaceChildren();
  const modules = state.docs?.modules || [];
  const query = filterInput.value.trim().toLowerCase();

  if (!state.repo) {
    explorerCountEl.textContent = '0 files';
    treeEl.append(el('p', 'muted', 'Select a repository to browse files.'));
    return;
  }

  if (state.repo.status !== 'ready') {
    explorerCountEl.textContent = state.repo.status;
    treeEl.append(el('p', 'muted', `Repository is ${state.repo.status}. Files appear once indexing finishes.`));
    return;
  }

  const groups = new Map();
  let matchedFiles = 0;

  for (const mod of modules) {
    const filePath = mod.file_path;
    const symbols = mod.symbols || [];
    const pathMatches = !query || filePath.toLowerCase().includes(query);
    const matchingSymbols = pathMatches
      ? symbols
      : symbols.filter(sym => symbolName(sym).toLowerCase().includes(query));

    if (!pathMatches && matchingSymbols.length === 0) continue;
    matchedFiles++;

    const slashIdx = filePath.lastIndexOf('/');
    const dir = slashIdx >= 0 ? filePath.slice(0, slashIdx + 1) : './';
    const fileName = slashIdx >= 0 ? filePath.slice(slashIdx + 1) : filePath;

    if (!groups.has(dir)) {
      const groupBody = el('div', 'tree-group-body');
      const details = el('details', '', el('summary', '', dir), groupBody);
      details.open = true;
      groups.set(dir, groupBody);
      treeEl.append(details);
    }

    const groupBody = groups.get(dir);
    const fileBtn = el('button', 'file-btn');
    fileBtn.type = 'button';
    fileBtn.dataset.path = filePath;
    fileBtn.title = filePath;
    fileBtn.classList.toggle('active', filePath === state.activeFile);
    fileBtn.append(
      el('span', 'file-name', fileName),
      el('span', 'file-meta', pill(mod.language || 'text'), `${symbols.length}`)
    );
    fileBtn.addEventListener('click', () => inspectSource(filePath));
    groupBody.append(fileBtn);

    if (matchingSymbols.length > 0) {
      const symList = el('div', 'sym-list');
      const symDetails = el('details', 'sym-details',
        el('summary', '', `${matchingSymbols.length} symbol${matchingSymbols.length === 1 ? '' : 's'}`),
        symList
      );
      symDetails.open = Boolean(query);

      const populateSymbols = () => {
        if (!symDetails.open || symList.childElementCount > 0) return;
        for (const sym of matchingSymbols) {
          const symBtn = el('button', 'file-btn sym-btn');
          symBtn.type = 'button';
          symBtn.title = `${symbolName(sym)} (${formatRange(sym.line_start, sym.line_end)})`;
          symBtn.append(
            el('span', 'file-name', symbolName(sym)),
            el('span', 'file-meta', `L${sym.line_start}`)
          );
          symBtn.addEventListener('click', () => inspectSource(filePath, sym.line_start, sym.line_end));
          symList.append(symBtn);
        }
      };

      symDetails.addEventListener('toggle', populateSymbols);
      populateSymbols();
      groupBody.append(symDetails);
    }
  }

  explorerCountEl.textContent = `${matchedFiles} file${matchedFiles === 1 ? '' : 's'}`;
  if (matchedFiles === 0) {
    treeEl.append(el('p', 'muted', query ? `No files or symbols matching "${filterInput.value.trim()}".` : 'No indexed files found.'));
  }
}

filterInput.addEventListener('input', renderTree);

/* ── Right Split Pane: Exact-Line Source Inspector ───────── */

function closeSource() {
  inspectSeq++;
  inspector.hidden = true;
  state.activeFile = null;
  treeEl.querySelectorAll('.file-btn.active').forEach(item => item.classList.remove('active'));
  if (state.returnFocus && state.returnFocus.isConnected) {
    state.returnFocus.focus();
  }
  state.returnFocus = null;
}

async function fetchFileSlice(path, startLine, endLine) {
  const params = new URLSearchParams({ path });
  if (startLine) params.set('start_line', String(startLine));
  if (endLine) params.set('end_line', String(endLine));
  return api(`${repoBase()}/files/content?${params.toString()}`);
}

async function inspectSource(path, start, end, expectedSha = currentSha(), full = false) {
  if (!state.repo || !path) return;
  const requestId = ++inspectSeq;

  if (!inspector.contains(document.activeElement)) {
    state.returnFocus = document.activeElement;
  }
  if (byId('explorer').classList.contains('open')) {
    setDrawer(false);
    state.returnFocus = byId('drawer');
  }

  state.activeFile = path;
  treeEl.querySelectorAll('[data-path]').forEach(item => {
    item.classList.toggle('active', item.dataset.path === path);
  });

  const targetStart = start ? Math.max(1, Number(start)) : null;
  const targetEnd = targetStart ? Math.max(targetStart, Number(end || targetStart)) : null;

  inspector.hidden = false;
  const header = row(el('strong', '', 'Source Inspector'), btn('Close', closeSource, 'btn btn-sm'));
  header.style.justifyContent = 'space-between';
  const pathBanner = el('code', 'inspector-path', path);
  const statusEl = el('p', 'muted', 'Loading verified source lines…');
  inspector.replaceChildren(header, pathBanner, statusEl);
  inspector.focus();

  try {
    let source;
    if (targetStart && !full) {
      const ctxStart = Math.max(1, targetStart - 8);
      const ctxEnd = targetEnd + 8;
      source = await fetchFileSlice(path, ctxStart, ctxEnd);
    } else {
      source = await fetchFileSlice(path, 1, null);
      if (requestId !== inspectSeq) return;
      // If full file requested and file spans >400 lines, pull additional chunks up to 2000 lines
      let chunks = 1;
      while (full && source.end_line < source.total_lines && chunks < 5) {
        const nextChunk = await fetchFileSlice(path, source.end_line + 1, null);
        if (requestId !== inspectSeq) return;
        if (!nextChunk.lines || nextChunk.lines.length === 0) break;
        source.lines = source.lines.concat(nextChunk.lines);
        source.end_line = nextChunk.end_line;
        chunks++;
      }
    }

    if (requestId !== inspectSeq) return;

    const nodes = [];
    if (expectedSha && source.commit_sha && expectedSha !== source.commit_sha && !source.commit_sha.startsWith(expectedSha)) {
      nodes.push(el('div', 'drift-warn',
        `Revision drift: citation referenced @ ${shortSha(expectedSha)}, currently inspecting @ ${shortSha(source.commit_sha)}.`
      ));
    }

    const displayStart = targetStart || source.start_line;
    const displayEnd = targetEnd || source.end_line;

    const metaRow = row(
      pill(`@ ${shortSha(source.commit_sha)}`, 'sha-pill'),
      pill(formatRange(displayStart, displayEnd)),
      source.verified === false ? pill('Reconstructed', 'candidate') : pill('Verified source', 'verified')
    );

    const symbols = source.symbols || [];
    const jumpSelect = el('select');
    jumpSelect.setAttribute('aria-label', 'Jump to symbol in file');
    jumpSelect.add(new Option(symbols.length ? `Jump to symbol (${symbols.length})` : 'No AST symbols', ''));
    symbols.forEach((sym, idx) => {
      jumpSelect.add(new Option(`${symbolName(sym)} (${formatRange(sym.line_start, sym.line_end)})`, String(idx)));
    });
    jumpSelect.disabled = symbols.length === 0;
    jumpSelect.addEventListener('change', () => {
      const chosen = symbols[Number(jumpSelect.value)];
      if (chosen) inspectSource(path, chosen.line_start, chosen.line_end, source.commit_sha, false);
    });

    const actionsRow = row(
      copyCitationButton(path, displayStart, displayEnd, source.commit_sha),
      btn(
        full ? `Showing lines ${source.start_line}-${source.end_line} of ${source.total_lines}` : 'Show full file',
        () => inspectSource(path, targetStart, targetEnd, source.commit_sha, true),
        'btn btn-sm'
      ),
      jumpSelect
    );

    const codeView = el('div', 'source-view');
    codeView.tabIndex = 0;
    codeView.setAttribute('role', 'region');
    codeView.setAttribute('aria-label', `Source code for ${path}`);

    const appendLines = lines => {
      const frag = document.createDocumentFragment();
      for (const line of lines) {
        const num = line.line_number;
        const lineEl = el('div', 'source-line',
          el('span', 'line-num', String(num)),
          el('span', 'line-text', line.text)
        );
        if (targetStart && num >= targetStart && num <= targetEnd) {
          lineEl.classList.add('is-highlighted');
          lineEl.setAttribute('aria-current', 'location');
        }
        frag.append(lineEl);
      }
      codeView.append(frag);
    };

    appendLines(source.lines || []);

    nodes.push(metaRow, actionsRow, codeView);

    if (source.end_line < source.total_lines) {
      let loadedEnd = source.end_line;
      const loadMoreBtn = btn(
        `Load more lines (${loadedEnd} / ${source.total_lines})`,
        async () => {
          loadMoreBtn.disabled = true;
          try {
            const more = await fetchFileSlice(path, loadedEnd + 1, null);
            if (requestId !== inspectSeq) return;
            appendLines(more.lines || []);
            loadedEnd = more.end_line;
            if (loadedEnd >= more.total_lines) {
              loadMoreBtn.remove();
            } else {
              loadMoreBtn.textContent = `Load more lines (${loadedEnd} / ${more.total_lines})`;
              loadMoreBtn.disabled = false;
            }
          } catch (err) {
            notify(`Failed to load more lines: ${err.message}`);
            loadMoreBtn.disabled = false;
          }
        },
        'btn btn-sm'
      );
      nodes.push(loadMoreBtn);
    }

    statusEl.replaceWith(...nodes);

    const firstHighlighted = codeView.querySelector('.is-highlighted');
    if (firstHighlighted) {
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      firstHighlighted.scrollIntoView({ block: 'center', behavior: reduced ? 'instant' : 'smooth' });
    }
  } catch (err) {
    if (requestId === inspectSeq) {
      statusEl.textContent = `Could not load source: ${err.message}`;
    }
  }
}

/* ── Docs Tab ────────────────────────────────────────────── */

function renderDocsView(container) {
  const docs = state.docs;
  if (!docs) {
    container.replaceChildren(el('div', 'card empty-state', el('p', '', 'Documentation data is not available for this repository.')));
    return;
  }

  const scope = docs.indexed_scope || {};
  const indexedFiles = scope.indexed_files ?? (docs.modules ? docs.modules.length : 0);
  const skippedFiles = scope.skipped_files ?? 0;
  const totalLines = scope.total_lines ?? state.repo?.total_lines ?? 0;
  const totalSymbols = (docs.modules || []).reduce((acc, m) => acc + (m.symbols?.length || 0), 0);

  const bannerHeader = el('div', 'card-header',
    row(el('h2', '', 'Indexed scope & revision'), pill(`@ ${shortSha(currentSha())}`, 'sha-pill')),
    pill(`${formatNumber(totalSymbols)} AST symbols`, 'verified')
  );

  const statsGrid = el('div', 'stats-grid',
    el('div', 'stat-tile', el('span', '', 'Indexed files'), el('strong', '', formatNumber(indexedFiles))),
    el('div', skippedFiles > 0 ? 'stat-tile warn' : 'stat-tile',
      el('span', '', 'Skipped files'),
      el('strong', '', formatNumber(skippedFiles))
    ),
    el('div', 'stat-tile', el('span', '', 'Indexed lines'), el('strong', '', formatNumber(totalLines))),
    el('div', 'stat-tile', el('span', '', 'Branch'), el('strong', '', state.repo?.branch || 'main'))
  );

  const langTotals = new Map();
  for (const mod of docs.modules || []) {
    const lang = mod.language || 'unknown';
    langTotals.set(lang, (langTotals.get(lang) || 0) + (mod.line_count || 0));
  }
  if (langTotals.size === 0 && scope.languages) {
    for (const [lang, count] of Object.entries(scope.languages)) {
      const numeric = typeof count === 'number' ? count : Number(count?.lines || count?.files || 1);
      if (numeric > 0) langTotals.set(lang, numeric);
    }
  }

  const langBar = el('div', 'lang-bar');
  const langLegend = el('div', 'lang-legend');
  const sortedLangs = [...langTotals.entries()].sort((a, b) => b[1] - a[1]);
  const langSum = sortedLangs.reduce((sum, [, count]) => sum + count, 0) || 1;

  sortedLangs.forEach(([lang, count], idx) => {
    const color = `hsl(${(162 + idx * 53) % 360} 66% 56%)`;
    const segment = el('span');
    segment.style.flexGrow = String(count);
    segment.style.background = color;
    segment.title = `${lang}: ${formatNumber(count)} lines`;
    langBar.append(segment);

    const dot = el('span', 'lang-dot');
    dot.style.background = color;
    const pct = Math.round((count / langSum) * 100);
    langLegend.append(el('span', '', dot, `${lang} · ${pct}% (${formatNumber(count)})`));
  });

  const scopeNote = skippedFiles > 0
    ? el('p', 'muted', `${formatNumber(skippedFiles)} non-indexed, oversized, or excluded file(s) were skipped during indexing.`)
    : el('p', 'muted', 'All discovered source files within repository scope are indexed at this revision.');

  const banner = el('article', 'card scope-banner', bannerHeader, statsGrid, scopeNote);
  if (sortedLangs.length > 0) banner.append(langBar, langLegend);

  const heading = el('div', 'card-header',
    el('h1', '', `Module documentation — ${docs.repository_name || state.repo?.name || ''}`),
    el('span', 'muted', `${(docs.modules || []).length} modules`)
  );

  const wrapper = el('div', 'workspace-inner', heading, banner);

  if (!docs.modules || docs.modules.length === 0) {
    wrapper.append(el('div', 'card empty-state', el('p', '', 'No indexed modules found in this repository.')));
    container.replaceChildren(wrapper);
    return;
  }

  for (const mod of docs.modules) {
    const modSymbols = mod.symbols || [];
    const modHeader = el('div', 'card-header',
      row(
        btn(mod.file_path, () => inspectSource(mod.file_path), 'cite'),
        pill(mod.language || 'text')
      ),
      row(
        el('span', 'muted mono', `${formatNumber(mod.line_count)} lines`),
        pill(`${modSymbols.length} symbol${modSymbols.length === 1 ? '' : 's'}`, 'muted-pill')
      )
    );

    const card = el('article', 'card', modHeader);
    if (mod.module_docstring) {
      card.append(el('p', 'prose', mod.module_docstring));
    }

    if (modSymbols.length === 0) {
      card.append(el('p', 'prose-muted', 'No classes or functions extracted — open file to inspect raw source.'));
    } else {
      for (const sym of modSymbols) {
        const symHeader = el('div', 'card-header',
          row(
            pill(sym.kind || 'symbol', sym.kind === 'class' ? 'sha-pill' : 'verified'),
            el('strong', 'mono', symbolName(sym))
          ),
          citeButton(mod.file_path, sym.line_start, sym.line_end)
        );
        const block = el('div', 'symbol-block', symHeader);
        if (sym.signature) {
          block.append(el('code', 'symbol-sig', sym.signature));
        }
        if (sym.docstring) {
          block.append(el('p', 'prose', sym.docstring));
        }
        card.append(block);
      }
    }

    wrapper.append(card);
  }

  container.replaceChildren(wrapper);
}

/* ── Architecture Tab (Interactive SVG Graph + Edges Table) ── */

function truncateLabel(text, maxLen = 22) {
  if (!text || text.length <= maxLen) return text || '';
  return text.slice(0, maxLen - 1) + '…';
}

function renderArchitectureView(container) {
  const arch = state.arch;
  if (!arch) {
    container.replaceChildren(el('div', 'card empty-state', el('p', '', 'Architecture data is not available for this repository.')));
    return;
  }

  const allNodes = arch.nodes || [];
  const allEdges = arch.edges || [];
  const groups = arch.summary?.groups?.length
    ? arch.summary.groups
    : [...new Set(allNodes.map(n => n.group || '.'))].sort();

  if (state.archGroup !== 'all' && !groups.includes(state.archGroup)) {
    state.archGroup = 'all';
  }

  const heading = el('div', 'card-header',
    el('h1', '', `Architecture & dependencies — ${arch.repository_name || state.repo?.name || ''}`),
    row(
      pill(`${formatNumber(arch.summary?.node_count ?? allNodes.length)} modules`),
      pill(`${formatNumber(arch.summary?.edge_count ?? allEdges.length)} import edges`, 'sha-pill'),
      pill(`@ ${shortSha(arch.commit_sha || currentSha())}`, 'sha-pill')
    )
  );

  // Graph controls
  const groupSelect = el('select');
  groupSelect.setAttribute('aria-label', 'Filter dependency graph by directory group');
  groupSelect.add(new Option(`All groups (${groups.length})`, 'all'));
  for (const g of groups) {
    const count = allNodes.filter(n => (n.group || '.') === g).length;
    groupSelect.add(new Option(`${g} (${count})`, g));
  }
  groupSelect.value = state.archGroup;

  const zoomReadout = el('span', 'pill muted-pill', `${Math.round(state.archZoom * 100)}%`);
  const graphStatus = el('span', 'muted', 'Hover a module to trace imports · Click a module to inspect source');
  const graphCanvas = el('div', 'graph-canvas');

  let baseSvgWidth = 800;
  let baseSvgHeight = 360;
  let currentSvg = null;

  function applyZoom() {
    zoomReadout.textContent = `${Math.round(state.archZoom * 100)}%`;
    if (currentSvg) {
      currentSvg.style.width = `${Math.round(baseSvgWidth * state.archZoom)}px`;
      currentSvg.style.height = `${Math.round(baseSvgHeight * state.archZoom)}px`;
    }
  }

  function buildGraph() {
    graphCanvas.replaceChildren();
    const visibleNodes = state.archGroup === 'all'
      ? allNodes
      : allNodes.filter(n => (n.group || '.') === state.archGroup);

    if (visibleNodes.length === 0) {
      graphCanvas.append(el('div', 'empty-state', el('p', '', 'No modules match the selected directory group.')));
      currentSvg = null;
      return;
    }

    const visibleIds = new Set(visibleNodes.map(n => n.id));
    const visibleEdges = allEdges.filter(e => visibleIds.has(e.source) && visibleIds.has(e.target));

    // Group nodes into directory columns ordered left-to-right by net dependency flow (callers -> core)
    const grouped = new Map();
    for (const node of visibleNodes) {
      const g = node.group || '.';
      if (!grouped.has(g)) grouped.set(g, []);
      grouped.get(g).push(node);
    }

    const orderedGroups = [...grouped.entries()].sort((a, b) => {
      const score = list => list.reduce((s, n) => s + ((n.out_degree || 0) - (n.in_degree || 0)), 0) / list.length;
      const diff = score(b[1]) - score(a[1]);
      return diff !== 0 ? diff : a[0].localeCompare(b[0]);
    });

    const nodeWidth = 196;
    const subColGap = 20;
    const rowGap = 14;
    const groupPadX = 16;
    const groupPadTop = 34;
    const groupPadBottom = 16;
    const groupGapX = 54;
    const margin = 24;
    const maxPerCol = 9;

    const positions = new Map();
    const groupBoxes = [];
    let cursorX = margin;
    let maxCanvasHeight = 220;

    for (const [groupName, groupNodes] of orderedGroups) {
      groupNodes.sort((a, b) => (b.symbol_count - a.symbol_count) || a.id.localeCompare(b.id));
      const subCols = Math.max(1, Math.ceil(groupNodes.length / maxPerCol));
      const perCol = Math.ceil(groupNodes.length / subCols);

      const boxX = cursorX;
      const boxY = margin;
      let colMaxHeight = 0;

      for (let c = 0; c < subCols; c++) {
        let cursorY = boxY + groupPadTop;
        const slice = groupNodes.slice(c * perCol, (c + 1) * perCol);
        for (const node of slice) {
          const h = 44 + Math.min(14, Math.floor((node.symbol_count || 0) / 4) * 3);
          const x = boxX + groupPadX + c * (nodeWidth + subColGap);
          positions.set(node.id, { x, y: cursorY, w: nodeWidth, h, node });
          cursorY += h + rowGap;
        }
        colMaxHeight = Math.max(colMaxHeight, cursorY - boxY - rowGap + groupPadBottom);
      }

      const boxW = groupPadX * 2 + subCols * nodeWidth + (subCols - 1) * subColGap;
      const boxH = Math.max(96, colMaxHeight);
      groupBoxes.push({ name: groupName, count: groupNodes.length, x: boxX, y: boxY, w: boxW, h: boxH });
      cursorX += boxW + groupGapX;
      maxCanvasHeight = Math.max(maxCanvasHeight, boxY + boxH + margin);
    }

    baseSvgWidth = Math.max(640, cursorX - groupGapX + margin);
    baseSvgHeight = maxCanvasHeight;

    const svg = svgEl('svg', {
      class: 'graph',
      viewBox: `0 0 ${baseSvgWidth} ${baseSvgHeight}`,
      role: 'img',
      'aria-label': `Module dependency graph with ${visibleNodes.length} modules and ${visibleEdges.length} import edges`,
    });

    // Arrowhead markers
    const defs = svgEl('defs');
    const makeMarker = (id, color) => {
      const m = svgEl('marker', {
        id, viewBox: '0 0 10 10', refX: '9', refY: '5',
        markerWidth: '6', markerHeight: '6', orient: 'auto-start-reverse',
      });
      m.append(svgEl('path', { d: 'M 0 1 L 10 5 L 0 9 z', fill: color }));
      return m;
    };
    defs.append(
      makeMarker('arrow-default', 'var(--dim)'),
      makeMarker('arrow-in', 'var(--link)'),
      makeMarker('arrow-out', 'var(--accent)')
    );
    svg.append(defs);

    // Group containers
    for (const box of groupBoxes) {
      svg.append(svgEl('rect', { class: 'group-box', x: box.x, y: box.y, width: box.w, height: box.h }));
      const title = svgEl('text', { class: 'group-title', x: box.x + 12, y: box.y + 21 });
      title.textContent = `${truncateLabel(box.name, 26)} (${box.count})`;
      svg.append(title);
    }

    // Edges layer
    const edgeLayer = svgEl('g');
    const edgeItems = [];

    for (const edge of visibleEdges) {
      const from = positions.get(edge.source);
      const to = positions.get(edge.target);
      if (!from || !to) continue;

      let pathD;
      if (Math.abs(from.x - to.x) < 10) {
        // Same column arc on the right side
        const x1 = from.x + from.w;
        const y1 = from.y + from.h / 2;
        const x2 = to.x + to.w;
        const y2 = to.y + to.h / 2;
        const bend = Math.min(90, 28 + Math.abs(y2 - y1) * 0.25);
        pathD = `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 + bend} ${y2}, ${x2} ${y2}`;
      } else if (from.x < to.x) {
        const x1 = from.x + from.w;
        const y1 = from.y + from.h / 2;
        const x2 = to.x;
        const y2 = to.y + to.h / 2;
        const dx = Math.max(36, (x2 - x1) * 0.45);
        pathD = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
      } else {
        const x1 = from.x;
        const y1 = from.y + from.h / 2;
        const x2 = to.x + to.w;
        const y2 = to.y + to.h / 2;
        const dx = Math.max(36, (x1 - x2) * 0.45);
        pathD = `M ${x1} ${y1} C ${x1 - dx} ${y1}, ${x2 + dx} ${y2}, ${x2} ${y2}`;
      }

      const path = svgEl('path', {
        class: 'edge',
        d: pathD,
        'marker-end': 'url(#arrow-default)',
      });
      const tip = svgEl('title');
      tip.textContent = `${edge.source}:L${edge.line_number} -> ${edge.target}\n${edge.statement}`;
      path.append(tip);
      edgeLayer.append(path);
      edgeItems.push({ el: path, edge });
    }
    svg.append(edgeLayer);

    // Nodes layer
    const nodeLayer = svgEl('g');
    const nodeEls = new Map();

    function applyHighlight(focusId) {
      if (!focusId || !positions.has(focusId)) {
        for (const [, g] of nodeEls) g.classList.remove('active', 'neighbor-in', 'neighbor-out', 'fade');
        for (const item of edgeItems) {
          item.el.classList.remove('in', 'out', 'fade');
          item.el.setAttribute('marker-end', 'url(#arrow-default)');
        }
        graphStatus.textContent = 'Hover a module to trace imports · Click a module to inspect source';
        return;
      }

      const incomingNodes = new Set();
      const outgoingNodes = new Set();
      let inCount = 0;
      let outCount = 0;

      for (const item of edgeItems) {
        if (item.edge.target === focusId) {
          item.el.classList.add('in');
          item.el.classList.remove('out', 'fade');
          item.el.setAttribute('marker-end', 'url(#arrow-in)');
          incomingNodes.add(item.edge.source);
          inCount++;
        } else if (item.edge.source === focusId) {
          item.el.classList.add('out');
          item.el.classList.remove('in', 'fade');
          item.el.setAttribute('marker-end', 'url(#arrow-out)');
          outgoingNodes.add(item.edge.target);
          outCount++;
        } else {
          item.el.classList.remove('in', 'out');
          item.el.classList.add('fade');
          item.el.setAttribute('marker-end', 'url(#arrow-default)');
        }
      }

      for (const [id, g] of nodeEls) {
        g.classList.remove('active', 'neighbor-in', 'neighbor-out', 'fade');
        if (id === focusId) {
          g.classList.add('active');
        } else if (incomingNodes.has(id)) {
          g.classList.add('neighbor-in');
        } else if (outgoingNodes.has(id)) {
          g.classList.add('neighbor-out');
        } else {
          g.classList.add('fade');
        }
      }

      const info = positions.get(focusId).node;
      graphStatus.textContent = `${info.id} — ${inCount} incoming, ${outCount} outgoing · ${info.symbol_count} symbols · ${info.line_count} lines`;
    }

    for (const [id, pos] of positions) {
      const node = pos.node;
      const g = svgEl('g', {
        class: 'node',
        tabindex: '0',
        role: 'button',
        'aria-label': `${node.id}, ${node.symbol_count} symbols, ${node.in_degree} incoming, ${node.out_degree} outgoing`,
      });

      const tip = svgEl('title');
      tip.textContent = `${node.id}\n${node.language} · ${node.line_count} lines · ${node.symbol_count} symbols · in:${node.in_degree} out:${node.out_degree}`;
      g.append(tip);

      g.append(svgEl('rect', {
        class: 'node-bg', x: pos.x, y: pos.y, width: pos.w, height: pos.h, rx: '8',
      }));

      const titleText = svgEl('text', { class: 'node-title', x: pos.x + 10, y: pos.y + 20 });
      titleText.textContent = truncateLabel(node.label || node.id.split('/').pop(), 18);
      g.append(titleText);

      const subText = svgEl('text', { class: 'node-sub', x: pos.x + 10, y: pos.y + pos.h - 10 });
      subText.textContent = `${node.language} · ${node.line_count}L · ↓${node.in_degree} ↑${node.out_degree}`;
      g.append(subText);

      const badgeLabel = `${node.symbol_count}s`;
      const badgeW = Math.max(30, badgeLabel.length * 7 + 12);
      g.append(svgEl('rect', {
        class: 'node-badge-bg',
        x: pos.x + pos.w - badgeW - 8,
        y: pos.y + 8,
        width: badgeW,
        height: 18,
        rx: '9',
      }));
      const badgeText = svgEl('text', {
        class: 'node-badge-text',
        x: pos.x + pos.w - badgeW / 2 - 8,
        y: pos.y + 20.5,
        'text-anchor': 'middle',
      });
      badgeText.textContent = badgeLabel;
      g.append(badgeText);

      g.addEventListener('mouseenter', () => applyHighlight(id));
      g.addEventListener('mouseleave', () => applyHighlight(state.archSelectedNode));
      g.addEventListener('focus', () => applyHighlight(id));
      g.addEventListener('blur', () => applyHighlight(state.archSelectedNode));

      const activate = () => {
        state.archSelectedNode = id;
        applyHighlight(id);
        inspectSource(id);
      };
      g.addEventListener('click', activate);
      g.addEventListener('keydown', ev => {
        if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          activate();
        }
      });

      nodeLayer.append(g);
      nodeEls.set(id, g);
    }
    svg.append(nodeLayer);

    currentSvg = svg;
    graphCanvas.append(svg);
    applyZoom();
    applyHighlight(state.archSelectedNode);
  }

  groupSelect.addEventListener('change', () => {
    state.archGroup = groupSelect.value;
    state.archSelectedNode = null;
    buildGraph();
  });

  const zoomOutBtn = btn('−', () => {
    state.archZoom = Math.max(0.5, Number((state.archZoom - 0.15).toFixed(2)));
    applyZoom();
  }, 'btn btn-sm');
  zoomOutBtn.setAttribute('aria-label', 'Zoom out');

  const zoomResetBtn = btn('Reset', () => {
    state.archZoom = 1;
    state.archSelectedNode = null;
    buildGraph();
  }, 'btn btn-sm');

  const zoomInBtn = btn('+', () => {
    state.archZoom = Math.min(2.2, Number((state.archZoom + 0.15).toFixed(2)));
    applyZoom();
  }, 'btn btn-sm');
  zoomInBtn.setAttribute('aria-label', 'Zoom in');

  const toolbar = el('div', 'graph-toolbar',
    row(el('label', 'muted', 'Group:'), groupSelect),
    el('div', 'zoom-group', zoomOutBtn, zoomReadout, zoomInBtn, zoomResetBtn)
  );

  const swatchIn = el('span', 'legend-swatch');
  swatchIn.style.background = 'var(--link)';
  const swatchOut = el('span', 'legend-swatch');
  swatchOut.style.background = 'var(--accent)';

  const legend = el('div', 'graph-legend',
    graphStatus,
    row(
      el('span', '', swatchIn, 'Incoming (imported by)'),
      el('span', '', swatchOut, 'Outgoing (imports)')
    )
  );

  const graphCard = el('article', 'card', toolbar, graphCanvas, legend);

  // Searchable Import Edges Table
  const edgeSearch = el('input');
  edgeSearch.type = 'search';
  edgeSearch.placeholder = 'Filter edges by source, target, or import statement…';
  edgeSearch.setAttribute('aria-label', 'Filter import edges');
  edgeSearch.value = state.archEdgeQuery;

  const edgeCountPill = pill(`${allEdges.length} edges`, 'muted-pill');
  const tbody = el('tbody');

  function renderEdgeRows() {
    tbody.replaceChildren();
    const q = state.archEdgeQuery.trim().toLowerCase();
    const filtered = q
      ? allEdges.filter(e =>
          e.source.toLowerCase().includes(q) ||
          e.target.toLowerCase().includes(q) ||
          (e.statement || '').toLowerCase().includes(q)
        )
      : allEdges;

    edgeCountPill.textContent = `${filtered.length} of ${allEdges.length} edges`;

    if (filtered.length === 0) {
      const td = el('td', 'muted', q ? 'No import edges match your search.' : 'No internal import edges detected.');
      td.colSpan = 3;
      tbody.append(el('tr', '', td));
      return;
    }

    for (const edge of filtered) {
      const sourceCell = el('td', '',
        citeButton(edge.source, edge.line_number, edge.line_number, `${edge.source}:L${edge.line_number}`, arch.commit_sha)
      );
      const targetBtn = btn(edge.target, () => inspectSource(edge.target, null, null, arch.commit_sha), 'cite');
      const targetCell = el('td', '', targetBtn);
      const stmtCell = el('td', '', el('code', '', edge.statement || ''));
      tbody.append(el('tr', '', sourceCell, targetCell, stmtCell));
    }
  }

  edgeSearch.addEventListener('input', () => {
    state.archEdgeQuery = edgeSearch.value;
    renderEdgeRows();
  });

  const table = el('table', '',
    el('thead', '', el('tr', '',
      el('th', '', 'Source (line)'),
      el('th', '', 'Target module'),
      el('th', '', 'Import statement')
    )),
    tbody
  );

  const tableCard = el('article', 'card',
    el('div', 'card-header',
      row(el('h2', '', 'Import edges'), edgeCountPill),
      edgeSearch
    ),
    el('div', 'table-wrap', table)
  );

  const wrapper = el('div', 'workspace-inner', heading, graphCard, tableCard);
  container.replaceChildren(wrapper);
  buildGraph();
  renderEdgeRows();
}

/* ── Safe Markdown & Inline Citation Renderer (Zero innerHTML) ── */

const EXACT_CITATION_RE = /^((?:[A-Za-z0-9_.\-]+\/)*[A-Za-z0-9_.\-]+\.[A-Za-z0-9]{1,10}):L?(\d+)(?:-L?(\d+))?$/;
const INLINE_CITATION_RE = /(?:^|[\s([{\u2014,;:])((?:[A-Za-z0-9_.\-]+\/)*[A-Za-z0-9_.\-]+\.[A-Za-z0-9]{1,10}):L?(\d+)(?:-L?(\d+))?(?=$|[\s)\]}.,;:!?])/g;

function appendTextWithCitations(parent, text, sha) {
  INLINE_CITATION_RE.lastIndex = 0;
  let cursor = 0;
  let match;
  while ((match = INLINE_CITATION_RE.exec(text)) !== null) {
    const full = match[0];
    const filePath = match[1];
    const start = Number(match[2]);
    const end = match[3] ? Number(match[3]) : start;
    const prefixLen = full.indexOf(filePath);
    const citeStartIdx = match.index + prefixLen;

    if (citeStartIdx > cursor) {
      parent.append(document.createTextNode(text.slice(cursor, citeStartIdx)));
    }
    const label = `${filePath}:${formatRange(start, end)}`;
    parent.append(citeButton(filePath, start, end, label, sha));
    cursor = match.index + full.length;
  }
  if (cursor < text.length) {
    parent.append(document.createTextNode(text.slice(cursor)));
  }
}

function appendRichInline(parent, text, sha) {
  // Split inline code (`...`) and bold (**...**) safely
  const tokenRe = /`([^`\n]+)`|\*\*([^*\n]+)\*\*/g;
  let cursor = 0;
  let match;
  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > cursor) {
      appendTextWithCitations(parent, text.slice(cursor, match.index), sha);
    }
    if (match[1] !== undefined) {
      const codeText = match[1].trim();
      const exact = EXACT_CITATION_RE.exec(codeText);
      if (exact) {
        const start = Number(exact[2]);
        const end = exact[3] ? Number(exact[3]) : start;
        parent.append(citeButton(exact[1], start, end, `${exact[1]}:${formatRange(start, end)}`, sha));
      } else {
        parent.append(el('code', '', match[1]));
      }
    } else if (match[2] !== undefined) {
      const strong = el('strong');
      appendTextWithCitations(strong, match[2], sha);
      parent.append(strong);
    }
    cursor = match.index + match[0].length;
  }
  if (cursor < text.length) {
    appendTextWithCitations(parent, text.slice(cursor), sha);
  }
}

function renderMarkdownSafe(markdown, sha) {
  const container = el('div', 'answer-body');
  const lines = String(markdown || '').replace(/\r\n/g, '\n').split('\n');

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block
    if (/^\s*```/.test(line)) {
      const codeLines = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      container.append(el('pre', '', el('code', '', codeLines.join('\n'))));
      continue;
    }

    // Blank line
    if (!line.trim()) {
      i++;
      continue;
    }

    // Heading
    const headingMatch = /^(#{1,4})\s+(.+)$/.exec(line);
    if (headingMatch) {
      const tag = headingMatch[1].length <= 2 ? 'h3' : 'h4';
      const h = el(tag);
      appendRichInline(h, headingMatch[2], sha);
      container.append(h);
      i++;
      continue;
    }

    // Unordered list
    if (/^\s*[-*]\s+/.test(line)) {
      const ul = el('ul');
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        const li = el('li');
        appendRichInline(li, lines[i].replace(/^\s*[-*]\s+/, ''), sha);
        ul.append(li);
        i++;
      }
      container.append(ul);
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const ol = el('ol');
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        const li = el('li');
        appendRichInline(li, lines[i].replace(/^\s*\d+\.\s+/, ''), sha);
        ol.append(li);
        i++;
      }
      container.append(ol);
      continue;
    }

    // Paragraph (coalesce consecutive plain lines)
    const paraLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^\s*```/.test(lines[i]) &&
      !/^#{1,4}\s+/.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i])
    ) {
      paraLines.push(lines[i]);
      i++;
    }
    const p = el('p');
    appendRichInline(p, paraLines.join(' '), sha);
    container.append(p);
  }

  return container;
}

/* ── Ask Tab ─────────────────────────────────────────────── */

function normalizeSources(rawList, fallbackSha) {
  if (!Array.isArray(rawList)) return [];
  return rawList.map(item => {
    const filePath = item.file_path || item.file || '';
    const lineStart = Number(item.line_start ?? item.start_line ?? 1);
    const lineEnd = Number(item.line_end ?? item.end_line ?? lineStart);
    let verified = false;
    if (item.evidence_type) {
      verified = item.evidence_type === 'verified_span';
    } else if (typeof item.verified === 'boolean') {
      verified = item.verified;
    }
    return {
      file_path: filePath,
      line_start: lineStart,
      line_end: Math.max(lineStart, lineEnd),
      symbol_name: item.symbol_name || '',
      relevance_score: typeof item.relevance_score === 'number' ? item.relevance_score : null,
      snippet: item.snippet || '',
      commit_sha: item.commit_sha || fallbackSha || currentSha(),
      verified,
      evidence_type: verified ? 'verified_span' : 'retrieval_candidate',
    };
  }).filter(src => Boolean(src.file_path));
}

function normalizeAnswerRecord(data, fallbackQuestion = '') {
  const sha = data.commit_sha || currentSha();
  return {
    question_id: data.question_id ?? data.id ?? null,
    repository_id: data.repository_id ?? state.repo?.id ?? null,
    question: data.question || fallbackQuestion,
    answer: data.answer || '',
    confidence_score: typeof data.confidence_score === 'number' ? data.confidence_score : null,
    model_used: data.model_used || data.model || '',
    processing_time_ms: data.processing_time_ms ?? data.latency_ms ?? null,
    created_at: data.created_at || new Date().toISOString(),
    commit_sha: sha,
    tool_calls: Array.isArray(data.tool_calls) ? data.tool_calls : [],
    sources: normalizeSources(data.sources || data.citations || [], sha),
  };
}

function buildStarterQuestions() {
  const repoName = state.repo?.name || 'this repository';
  const modules = state.docs?.modules || [];
  const suggestions = [];

  // Pick a prominent symbol from indexed modules
  const rankedMods = [...modules].sort((a, b) => (b.symbols?.length || 0) - (a.symbols?.length || 0));
  if (rankedMods[0]?.symbols?.length) {
    const topMod = rankedMods[0];
    const topSym = topMod.symbols.find(s => s.kind === 'class' || s.kind === 'function') || topMod.symbols[0];
    suggestions.push(`Where is ${symbolName(topSym)} defined and how does it work?`);
  }
  if (rankedMods[1]) {
    suggestions.push(`What responsibilities are implemented in ${rankedMods[1].file_path}?`);
  } else if (rankedMods[0]) {
    suggestions.push(`Walk through the main entry points in ${rankedMods[0].file_path}.`);
  }
  suggestions.push(`How are the core modules structured and wired together in ${repoName}?`);
  suggestions.push(`Where are errors, validation, or configuration handled in ${repoName}?`);
  return suggestions.slice(0, 4);
}

function adkUnavailableReason() {
  const adk = state.capabilities?.adk_agent;
  if (!adk) return 'ADK capability status unavailable';
  if (adk.available) return '';
  if (!adk.enabled) return 'ADK Agent is disabled on this server (ADK_ENABLED=false)';
  if (!adk.runtime_installed) return 'Google ADK runtime package is not installed';
  return 'ADK Agent requires a configured Gemini or Vertex AI key';
}

function renderAskView(container) {
  const adkAvailable = Boolean(state.capabilities?.adk_agent?.available);
  if (!adkAvailable && state.askMode === 'adk') {
    state.askMode = 'rag';
  }

  const heading = el('div', 'card-header',
    el('h1', '', `Ask with verified evidence — ${state.repo?.name || ''}`),
    pill(`@ ${shortSha(currentSha())}`, 'sha-pill')
  );

  // Mode switch: Evidence RAG vs ADK Agent
  const ragBtn = btn('Evidence RAG', () => {
    state.askMode = 'rag';
    renderAskView(container);
  }, `mode-option${state.askMode === 'rag' ? ' active' : ''}`);
  ragBtn.setAttribute('aria-pressed', String(state.askMode === 'rag'));

  const adkLabel = adkAvailable ? 'ADK Agent' : 'ADK Agent (Unavailable)';
  const adkBtn = btn(adkLabel, () => {
    if (!adkAvailable) return;
    state.askMode = 'adk';
    renderAskView(container);
  }, `mode-option${state.askMode === 'adk' ? ' active' : ''}`);
  adkBtn.disabled = !adkAvailable;
  adkBtn.setAttribute('aria-pressed', String(state.askMode === 'adk'));
  if (!adkAvailable) {
    adkBtn.title = adkUnavailableReason();
  }

  const modeHint = el('small', 'muted',
    adkAvailable
      ? (state.askMode === 'adk'
          ? 'ADK Agent actively queries repository tools before answering.'
          : 'Evidence RAG retrieves verified AST spans and cites exact line ranges.')
      : adkUnavailableReason()
  );

  const modeBar = el('div', 'card-header',
    el('div', 'mode-switch', ragBtn, adkBtn),
    modeHint
  );

  // Question form
  const form = el('form', 'ask-form');
  const textarea = el('textarea');
  textarea.id = 'question-input';
  textarea.placeholder = 'Ask where a behavior is implemented, how a symbol works, or how modules interact…';
  textarea.setAttribute('aria-label', 'Ask a question about this repository');
  textarea.required = true;

  const submitBtn = el('button', 'btn primary', state.asking ? 'Investigating…' : 'Ask question');
  submitBtn.type = 'submit';
  submitBtn.disabled = state.asking;

  const formError = el('p', 'feedback error');
  formError.hidden = true;

  async function submitQuestion(rawText) {
    const q = rawText.trim();
    if (q.length < 3) {
      formError.textContent = 'Please enter a question of at least 3 characters.';
      formError.hidden = false;
      textarea.focus();
      return;
    }
    formError.hidden = true;
    state.asking = true;
    submitBtn.disabled = true;
    submitBtn.textContent = state.askMode === 'adk' ? 'Running ADK Agent…' : 'Retrieving evidence…';

    try {
      const endpoint = state.askMode === 'adk'
        ? `${repoBase()}/agent/questions`
        : `${repoBase()}/questions`;
      const result = await api(endpoint, 'POST', { question: q });
      const record = normalizeAnswerRecord(result, q);
      state.activeAnswer = record;
      if (record.question_id) {
        state.questions = [record, ...state.questions.filter(item => item.question_id !== record.question_id)];
      }
      notify('Answer ready with source citations');
    } catch (err) {
      formError.textContent = err.message;
      formError.hidden = false;
      notify(`Question failed: ${err.message}`);
    } finally {
      state.asking = false;
      renderAskView(container);
    }
  }

  form.addEventListener('submit', ev => {
    ev.preventDefault();
    submitQuestion(textarea.value);
  });

  textarea.addEventListener('keydown', ev => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key === 'Enter') {
      ev.preventDefault();
      submitQuestion(textarea.value);
    }
  });

  const submitRow = row(submitBtn, el('small', 'muted', 'Tip: Ctrl+Enter to submit'));
  form.append(textarea, formError, submitRow);

  // Starter questions
  const starters = el('div', 'starter-list');
  for (const prompt of buildStarterQuestions()) {
    const chip = btn(prompt, () => {
      textarea.value = prompt;
      submitQuestion(prompt);
    }, 'starter-chip');
    chip.disabled = state.asking;
    starters.append(chip);
  }

  const composerCard = el('article', 'card',
    modeBar,
    form,
    el('div', '', el('small', 'muted', 'Suggested questions:'), starters)
  );

  const wrapper = el('div', 'workspace-inner', heading, composerCard);

  // Active Answer + Evidence Verification Cards
  if (state.activeAnswer) {
    const ans = state.activeAnswer;
    const metaPills = [];
    if (ans.model_used) metaPills.push(pill(ans.model_used, 'sha-pill'));
    if (typeof ans.processing_time_ms === 'number') metaPills.push(pill(`${ans.processing_time_ms} ms`, 'muted-pill'));
    if (typeof ans.confidence_score === 'number') metaPills.push(pill(`Top match ${Math.round(ans.confidence_score * 100)}%`, 'muted-pill'));
    if (ans.created_at) metaPills.push(el('small', 'muted', formatDate(ans.created_at)));

    const answerCard = el('article', 'card',
      el('div', 'card-header', el('h2', '', ans.question), row(...metaPills)),
      renderMarkdownSafe(ans.answer, ans.commit_sha)
    );

    if (ans.tool_calls && ans.tool_calls.length > 0) {
      const toolRow = row(
        el('small', 'muted', 'Agent tool calls:'),
        ...ans.tool_calls.map(tc => pill(`${tc.tool} · ${tc.status}`, tc.status === 'success' ? 'verified' : 'candidate'))
      );
      toolRow.style.marginTop = '12px';
      answerCard.append(toolRow);
    }

    wrapper.append(answerCard);

    // Evidence Verification Cards
    const sources = ans.sources || [];
    const verifiedCount = sources.filter(s => s.verified).length;
    const candidateCount = sources.length - verifiedCount;

    const evHeader = el('div', 'card-header',
      el('h2', '', 'Evidence verification'),
      row(
        pill(`${verifiedCount} verified span${verifiedCount === 1 ? '' : 's'}`, 'verified'),
        candidateCount > 0 ? pill(`${candidateCount} retrieval candidate${candidateCount === 1 ? '' : 's'}`, 'candidate') : null
      )
    );

    const evGrid = el('div', 'evidence-grid');
    if (sources.length === 0) {
      evGrid.append(el('p', 'muted', 'No source spans were attached to this answer.'));
    } else {
      for (const src of sources) {
        const badgeEl = src.verified
          ? pill('Verified span', 'verified')
          : pill('Retrieval candidate', 'candidate');

        const scorePill = src.relevance_score !== null
          ? pill(`Score ${src.relevance_score.toFixed(2)}`, 'muted-pill')
          : null;

        const symPill = src.symbol_name ? pill(src.symbol_name, 'sha-pill') : null;

        const cardTop = el('div', 'card-header',
          row(badgeEl, symPill, el('code', '', `${src.file_path}:${formatRange(src.line_start, src.line_end)}`)),
          scorePill
        );

        const evCard = el('div', `evidence-card ${src.verified ? 'is-verified' : 'is-candidate'}`, cardTop);

        if (src.snippet) {
          evCard.append(el('pre', 'snippet-pre', el('code', '', src.snippet)));
        }

        evCard.append(row(
          btn('Inspect lines', () => inspectSource(src.file_path, src.line_start, src.line_end, src.commit_sha), 'btn btn-sm primary'),
          copyCitationButton(src.file_path, src.line_start, src.line_end, src.commit_sha)
        ));

        evGrid.append(evCard);
      }
    }

    wrapper.append(el('article', 'card', evHeader, evGrid));
  }

  // Saved Question History
  const historyList = el('div', 'history-list');
  if (state.questions.length === 0) {
    historyList.append(el('p', 'muted', 'No saved questions for this repository yet. Ask one above!'));
  } else {
    for (const item of state.questions) {
      const isCurrent = state.activeAnswer && state.activeAnswer.question_id === item.question_id;
      const histBtn = el('button', `history-item${isCurrent ? ' active' : ''}`);
      histBtn.type = 'button';
      histBtn.append(
        el('span', 'history-q', item.question),
        row(
          pill(`${(item.sources || []).length} source${(item.sources || []).length === 1 ? '' : 's'}`, 'muted-pill'),
          item.created_at ? el('small', 'muted', formatDate(item.created_at)) : null
        )
      );
      histBtn.addEventListener('click', () => {
        state.activeAnswer = item;
        if (item.question_id) {
          history.replaceState(null, '', `#question=${encodeURIComponent(item.question_id)}`);
        }
        renderAskView(container);
      });
      historyList.append(histBtn);
    }
  }

  wrapper.append(el('article', 'card',
    el('div', 'card-header',
      el('h2', '', 'Saved question history'),
      pill(`${state.questions.length} saved`, 'muted-pill')
    ),
    historyList
  ));

  container.replaceChildren(wrapper);
}

/* ── Workspace Mode Switching ────────────────────────────── */

function updateTabSelection(activeMode) {
  for (const m of MODES) {
    const tab = byId(`tab-${m}`);
    if (!tab) continue;
    const selected = m === activeMode;
    tab.setAttribute('aria-selected', String(selected));
    tab.tabIndex = selected ? 0 : -1;
  }
  panel.setAttribute('aria-labelledby', `tab-${activeMode}`);
}

async function renderCurrentMode() {
  const seq = ++modeRenderSeq;
  updateTabSelection(state.mode);

  if (!state.repo) {
    panel.replaceChildren(el('div', 'workspace-inner',
      el('div', 'card empty-state',
        el('h2', '', 'Welcome to RepoLens Evidence Studio'),
        el('p', '', 'No repositories are indexed yet. Add a GitHub repository to explore AST documentation, module dependencies, and exact-line evidence.'),
        btn('Manage Repositories', () => openManager(), 'btn primary')
      )
    ));
    return;
  }

  if (state.repo.status !== 'ready') {
    const isWorking = state.repo.status === 'pending' || state.repo.status === 'analyzing';
    panel.replaceChildren(el('div', 'workspace-inner',
      el('div', 'card empty-state',
        el('h2', '', `${state.repo.name} is ${state.repo.status}`),
        el('p', '', isWorking
          ? 'Indexing is in progress. This workspace refreshes automatically when analysis completes.'
          : 'This repository is not ready for exploration. Open Manage Repos to sync or re-analyze it.'),
        row(
          btn('Refresh status', () => refreshRepositories(state.repo.id), 'btn primary'),
          btn('Manage Repos', () => openManager(), 'btn')
        )
      )
    ));
    return;
  }

  if (state.mode === 'docs') {
    if (!state.docs) {
      panel.replaceChildren(el('div', 'workspace-inner', el('div', 'card', el('p', 'muted', 'Loading module documentation…'))));
      try {
        state.docs = await api(`${repoBase()}/docs`);
        if (seq !== modeRenderSeq) return;
        renderRevisionBadges();
        renderTree();
      } catch (err) {
        if (seq === modeRenderSeq) {
          panel.replaceChildren(el('div', 'workspace-inner',
            el('div', 'card empty-state',
              el('h2', '', 'Unable to load documentation'),
              el('p', '', err.message),
              btn('Retry', () => renderCurrentMode(), 'btn')
            )
          ));
        }
        return;
      }
    }
    renderDocsView(panel);
    return;
  }

  if (state.mode === 'architecture') {
    if (!state.arch) {
      panel.replaceChildren(el('div', 'workspace-inner', el('div', 'card', el('p', 'muted', 'Building architecture dependency graph…'))));
      try {
        state.arch = await api(`${repoBase()}/architecture`);
        if (seq !== modeRenderSeq) return;
        renderRevisionBadges();
      } catch (err) {
        if (seq === modeRenderSeq) {
          panel.replaceChildren(el('div', 'workspace-inner',
            el('div', 'card empty-state',
              el('h2', '', 'Unable to load architecture graph'),
              el('p', '', err.message),
              btn('Retry', () => renderCurrentMode(), 'btn')
            )
          ));
        }
        return;
      }
    }
    renderArchitectureView(panel);
    return;
  }

  if (state.mode === 'ask') {
    renderAskView(panel);
    try {
      const data = await api(`${repoBase()}/questions?limit=30`);
      if (seq !== modeRenderSeq) return;
      state.questions = (data.questions || []).map(q => normalizeAnswerRecord(q));
      if (!state.activeAnswer && state.questions.length > 0) {
        state.activeAnswer = state.questions[0];
      }
      renderAskView(panel);
    } catch {
      // History load failure shouldn't block asking new questions
    }
  }
}

function setMode(nextMode, updateHash = true) {
  if (!MODES.includes(nextMode)) return;
  state.mode = nextMode;
  if (updateHash && !location.hash.startsWith('#question=')) {
    history.replaceState(null, '', `#${nextMode}`);
  } else if (updateHash && nextMode !== 'ask') {
    history.replaceState(null, '', `#${nextMode}`);
  }
  renderCurrentMode();
}

for (const m of MODES) {
  const tab = byId(`tab-${m}`);
  tab.addEventListener('click', () => setMode(m));
  tab.addEventListener('keydown', ev => {
    const idx = MODES.indexOf(m);
    let nextIdx = null;
    if (ev.key === 'ArrowRight') nextIdx = (idx + 1) % MODES.length;
    else if (ev.key === 'ArrowLeft') nextIdx = (idx - 1 + MODES.length) % MODES.length;
    else if (ev.key === 'Home') nextIdx = 0;
    else if (ev.key === 'End') nextIdx = MODES.length - 1;
    if (nextIdx !== null) {
      ev.preventDefault();
      const targetMode = MODES[nextIdx];
      byId(`tab-${targetMode}`).focus();
      setMode(targetMode);
    }
  });
}

/* ── Repository Selection & Polling ──────────────────────── */

function stopPolling() {
  clearTimeout(pollTimer);
  pollTimer = null;
}

function schedulePollingIfNeeded() {
  stopPolling();
  const hasActiveJob = state.repositories.some(r => r.status === 'pending' || r.status === 'analyzing');
  if (hasActiveJob) {
    pollTimer = setTimeout(() => refreshRepositories(state.repo?.id, true), 4000);
  }
}

function renderRepoSelector() {
  selector.replaceChildren();
  if (state.repositories.length === 0) {
    selector.add(new Option('No repositories indexed', ''));
    selector.disabled = true;
    return;
  }
  selector.disabled = false;
  for (const r of state.repositories) {
    const opt = new Option(`${r.name} (${r.status})`, String(r.id));
    selector.add(opt);
  }
  if (state.repo) {
    selector.value = String(state.repo.id);
  }
}

async function selectRepository(repoId, options = {}) {
  const seq = ++repoLoadSeq;
  const found = state.repositories.find(r => String(r.id) === String(repoId)) || state.repositories[0] || null;
  const changed = !state.repo || !found || state.repo.id !== found.id || options.forceReload;

  state.repo = found;
  renderRepoSelector();

  if (changed) {
    state.docs = null;
    state.arch = null;
    state.questions = [];
    if (!options.keepAnswer) state.activeAnswer = null;
    state.archGroup = 'all';
    state.archSelectedNode = null;
    state.archZoom = 1;
    closeSource();
  }

  renderRevisionBadges();
  renderTree();

  if (state.repo && state.repo.status === 'ready' && !state.docs) {
    try {
      const docsData = await api(`${repoBase()}/docs`);
      if (seq !== repoLoadSeq) return;
      state.docs = docsData;
      renderRevisionBadges();
      renderTree();
    } catch {
      // Handled gracefully when rendering Docs tab
    }
  }

  if (seq === repoLoadSeq) {
    await renderCurrentMode();
  }
}

selector.addEventListener('change', () => {
  if (selector.value) selectRepository(Number(selector.value));
});

async function refreshRepositories(preferredId = null, silent = false) {
  try {
    const data = await api('/repositories?limit=100');
    const prevStatus = state.repo?.status;
    state.repositories = data.repositories || [];
    renderRepoSelector();
    if (manager.open) renderManagerList();
    schedulePollingIfNeeded();

    const targetId = preferredId ?? state.repo?.id ?? state.repositories.find(r => r.status === 'ready')?.id ?? state.repositories[0]?.id;
    const updatedTarget = state.repositories.find(r => String(r.id) === String(targetId));
    const becameReady = prevStatus && prevStatus !== 'ready' && updatedTarget?.status === 'ready';

    if (!silent || becameReady || !state.repo) {
      await selectRepository(targetId, { forceReload: becameReady });
    } else if (updatedTarget) {
      state.repo = updatedTarget;
      renderRevisionBadges();
    }
  } catch (err) {
    if (!silent) notify(`Failed to load repositories: ${err.message}`);
  }
}

/* ── Manage Repositories Modal ───────────────────────────── */

function isReadOnly() {
  return Boolean(state.capabilities?.deployment?.read_only);
}

function normalizeGitHubUrl(raw) {
  const trimmed = raw.trim().replace(/\.git$/i, '').replace(/\/+$/, '');
  if (/^https:\/\/github\.com\/[^/]+\/[^/]+/i.test(trimmed)) return trimmed;
  if (/^[A-Za-z0-9_.\-]+\/[A-Za-z0-9_.\-]+$/.test(trimmed)) {
    return `https://github.com/${trimmed}`;
  }
  return trimmed;
}

function updateReadOnlyNotice() {
  const ro = isReadOnly();
  const notice = byId('notice');
  notice.hidden = !ro;
  notice.textContent = ro
    ? 'Read-only deployment: adding, syncing, and deleting repositories are disabled on this instance.'
    : '';
  byId('url').disabled = ro;
  byId('branch').disabled = ro;
  byId('addSubmit').disabled = ro;
}

function renderManagerList() {
  const listEl = byId('repositories');
  listEl.replaceChildren();
  updateReadOnlyNotice();

  if (state.repositories.length === 0) {
    listEl.append(el('p', 'muted', 'No repositories indexed yet. Add one above to get started.'));
    return;
  }

  const ro = isReadOnly();

  for (const r of state.repositories) {
    const isCurrent = state.repo && state.repo.id === r.id;
    const statusBadge = pill(r.status || 'unknown', `status-${r.status || 'unknown'}`);
    const branchBadge = pill(r.branch || 'main');
    const shaBadge = r.commit_sha ? pill(`@ ${shortSha(r.commit_sha)}`, 'sha-pill') : null;

    const openBtn = btn(isCurrent ? 'Active' : 'Open', async () => {
      await selectRepository(r.id);
      closeManager();
    }, isCurrent ? 'btn btn-sm primary' : 'btn btn-sm');

    const syncBtn = btn('Sync', async () => {
      syncBtn.disabled = true;
      syncBtn.textContent = 'Syncing…';
      setManagerFeedback('');
      try {
        const res = await api(`/repositories/${encodeURIComponent(r.id)}/sync`, 'POST');
        const msg = res.message || (res.reindexed
          ? `Synced ${r.name}: ${res.changed_files} changed, ${res.added_files} added, ${res.deleted_files} deleted.`
          : `${r.name} is up to date.`);
        setManagerFeedback(msg, false);
        notify(msg);
        await refreshRepositories(r.id, false);
        if (state.repo && state.repo.id === r.id) {
          await selectRepository(r.id, { forceReload: true });
        }
      } catch (err) {
        setManagerFeedback(err.message, true);
        notify(`Sync failed: ${err.message}`);
      } finally {
        renderManagerList();
      }
    }, 'btn btn-sm');
    syncBtn.disabled = ro;
    if (ro) syncBtn.title = 'Disabled in read-only mode';

    const actionItems = [openBtn, syncBtn];

    if (state.pendingDeleteId === r.id) {
      const confirmBtn = btn('Confirm delete', async () => {
        confirmBtn.disabled = true;
        try {
          await api(`/repositories/${encodeURIComponent(r.id)}`, 'DELETE');
          state.pendingDeleteId = null;
          setManagerFeedback(`Deleted repository "${r.name}".`, false);
          notify(`Deleted ${r.name}`);
          if (state.repo?.id === r.id) state.repo = null;
          await refreshRepositories(null, false);
        } catch (err) {
          setManagerFeedback(err.message, true);
        } finally {
          renderManagerList();
        }
      }, 'btn btn-sm danger');
      const cancelBtn = btn('Cancel', () => {
        state.pendingDeleteId = null;
        renderManagerList();
      }, 'btn btn-sm');
      actionItems.push(confirmBtn, cancelBtn);
    } else {
      const deleteBtn = btn('Delete', () => {
        state.pendingDeleteId = r.id;
        renderManagerList();
      }, 'btn btn-sm danger');
      deleteBtn.disabled = ro;
      if (ro) deleteBtn.title = 'Disabled in read-only mode';
      actionItems.push(deleteBtn);
    }

    const topRow = el('div', 'card-header',
      row(el('strong', '', r.name), statusBadge, branchBadge, shaBadge),
      row(...actionItems)
    );
    topRow.style.marginBottom = '0';

    const subRow = row(
      el('code', 'muted', r.repo_url),
      el('small', 'muted', `${formatNumber(r.total_files)} files · ${formatNumber(r.total_lines)} lines`)
    );

    listEl.append(el('div', `repo-card${isCurrent ? ' current' : ''}`, topRow, subRow));
  }
}

function openManager() {
  state.pendingDeleteId = null;
  setManagerFeedback('');
  renderManagerList();
  if (!manager.open) {
    manager.showModal();
  }
}

function closeManager() {
  state.pendingDeleteId = null;
  if (manager.open) {
    manager.close();
  }
  if (location.hash === '#repos') {
    history.replaceState(null, '', `#${state.mode}`);
  }
}

byId('manage').addEventListener('click', openManager);
byId('dismiss').addEventListener('click', closeManager);

manager.addEventListener('click', ev => {
  if (ev.target === manager) closeManager();
});

manager.addEventListener('close', () => {
  state.pendingDeleteId = null;
  if (location.hash === '#repos') {
    history.replaceState(null, '', `#${state.mode}`);
  }
});

byId('add').addEventListener('submit', async ev => {
  ev.preventDefault();
  if (isReadOnly()) return;

  const urlInput = byId('url');
  const branchInput = byId('branch');
  const submitBtn = byId('addSubmit');

  const repoUrl = normalizeGitHubUrl(urlInput.value);
  const branch = branchInput.value.trim() || 'main';

  submitBtn.disabled = true;
  submitBtn.textContent = 'Adding…';
  setManagerFeedback('');

  try {
    const created = await api('/repositories', 'POST', { repo_url: repoUrl, branch });
    urlInput.value = '';
    setManagerFeedback(created.message || `Queued indexing for ${created.name}.`, false);
    notify(`Added ${created.name} (${created.status})`);
    await refreshRepositories(created.id, false);
  } catch (err) {
    setManagerFeedback(err.message, true);
  } finally {
    submitBtn.disabled = isReadOnly();
    submitBtn.textContent = 'Add repository';
  }
});

/* ── Deep Link & Hash Routing ────────────────────────────── */

async function loadQuestionDeepLink(questionId) {
  try {
    const data = await api(`/questions/${encodeURIComponent(questionId)}`);
    const record = normalizeAnswerRecord(data);
    state.activeAnswer = record;
    state.mode = 'ask';
    if (record.repository_id && (!state.repo || state.repo.id !== record.repository_id)) {
      await selectRepository(record.repository_id, { keepAnswer: true });
    } else {
      await renderCurrentMode();
    }
  } catch (err) {
    notify(`Saved question #${questionId} could not be loaded: ${err.message}`);
    setMode('ask', false);
  }
}

async function handleHash() {
  const hash = location.hash.replace(/^#/, '');
  if (!hash) return;

  if (hash === 'repos') {
    openManager();
    return;
  }
  if (hash.startsWith('question=')) {
    const qid = decodeURIComponent(hash.slice('question='.length));
    if (qid) await loadQuestionDeepLink(qid);
    return;
  }
  if (MODES.includes(hash)) {
    state.mode = hash;
    renderCurrentMode();
  }
}

window.addEventListener('hashchange', handleHash);

/* ── Global Keyboard Shortcuts ───────────────────────────── */

function isEditableTarget(target) {
  if (!target) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
}

document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape') {
    if (manager.open) {
      closeManager();
    } else if (byId('explorer').classList.contains('open')) {
      setDrawer(false);
    } else if (!inspector.hidden) {
      closeSource();
    }
    return;
  }

  if (manager.open || ev.ctrlKey || ev.metaKey || ev.altKey || isEditableTarget(ev.target)) {
    return;
  }

  if (ev.key === '/') {
    ev.preventDefault();
    if (byId('drawer').offsetWidth && !byId('explorer').classList.contains('open')) {
      setDrawer(true);
    } else {
      filterInput.focus();
      filterInput.select();
    }
  } else if (ev.key === '1') {
    setMode('docs');
  } else if (ev.key === '2') {
    setMode('architecture');
  } else if (ev.key === '3') {
    setMode('ask');
  }
});

/* ── Bootstrap ───────────────────────────────────────────── */

async function init() {
  const [capsResult, reposResult] = await Promise.allSettled([
    api('/capabilities'),
    api('/repositories?limit=100'),
  ]);

  if (capsResult.status === 'fulfilled') {
    state.capabilities = capsResult.value;
  } else {
    state.capabilities = {
      classic_rag: { available: true, generative_configured: false },
      adk_agent: { available: false, enabled: false, runtime_installed: false },
      deployment: { read_only: false },
    };
  }

  if (reposResult.status === 'fulfilled') {
    state.repositories = reposResult.value?.repositories || [];
  } else {
    notify(`Could not fetch repositories: ${reposResult.reason?.message || 'Network error'}`);
  }

  renderRepoSelector();
  schedulePollingIfNeeded();

  const initialHash = location.hash.replace(/^#/, '');
  if (initialHash.startsWith('question=')) {
    const qid = decodeURIComponent(initialHash.slice('question='.length));
    if (qid) {
      await loadQuestionDeepLink(qid);
      return;
    }
  }

  if (MODES.includes(initialHash)) {
    state.mode = initialHash;
  }

  const defaultRepo = state.repositories.find(r => r.status === 'ready') || state.repositories[0] || null;
  if (defaultRepo) {
    await selectRepository(defaultRepo.id);
  } else {
    renderTree();
    renderCurrentMode();
  }

  if (initialHash === 'repos') {
    openManager();
  }
}

init();
