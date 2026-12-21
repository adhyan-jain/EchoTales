/* EchoTales RI Human Annotation Studio client */
(() => {
  const state = {
    meta: null,
    chapter: null,
    workspace: {
      annotator: 'adhyan',
      characters: [],
      mentions: [],
      cannot_link: [],
      offices: [],
      events: [],
      claims: [],
      probes: [],
      speakers: [],
    },
    candidates: [],
    activeCand: null,
    focus: { id: null, t0: 0, acc: {} }, // per-item focus seconds (paused while the tab is hidden)
    splitFilter: 'all',
    editingMentionId: null,
    lastSelection: null, // { surface, offset, blockIndex, blockOffset }
  };

  const $ = (id) => document.getElementById(id);

  function uid(prefix) {
    return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
  }

  function escapeHtml(s) {
    return String(s ?? '')
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;');
  }

  // The novel selector reloads the page with ?novel=<id>; every API call carries it so the server picks the right DB.
  const NOVEL = new URLSearchParams(location.search).get('novel') || '';
  function withNovel(url) {
    return NOVEL ? `${url}${url.includes('?') ? '&' : '?'}novel=${encodeURIComponent(NOVEL)}` : url;
  }

  async function apiGet(url) {
    const res = await fetch(withNovel(url));
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async function apiSave() {
    $('saveStatus').textContent = 'Saving...';
    $('saveStatus').style.color = 'var(--warn)';
    state.workspace.annotator = $('annotatorInput').value.trim() || 'owner';
    try {
      const res = await fetch(withNovel('/api/annotations'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(state.workspace),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      $('saveStatus').textContent = `Saved (${data.counts.mentions})`;
      $('saveStatus').style.color = 'var(--ok)';
      renderCoverage();
      await refreshMetaChapters();
    } catch (err) {
      $('saveStatus').textContent = 'Save error';
      $('saveStatus').style.color = 'var(--danger)';
      console.error(err);
    }
  }

  async function refreshMetaChapters() {
    const meta = await apiGet('/api/meta');
    state.meta = meta;
    renderChapters();
  }

  function switchTab(tabName) {
    document.querySelectorAll('#inspectorTabs .tab').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.tab === tabName);
    });
    document.querySelectorAll('.tab-body').forEach((panel) => {
      panel.hidden = panel.id !== `tab-${tabName}`;
    });
  }

  function inferDefaultsFromSurface(surface) {
    const low = surface.trim().toLowerCase();
    const pronouns = new Set(['he', 'him', 'his', 'himself', 'she', 'her', 'hers', 'herself', 'i', 'me', 'my', 'mine', 'you', 'your', 'yours', 'they', 'them', 'their']);
    if (pronouns.has(low)) {
      return { cat: 'pronoun', aliasType: 'GENERIC_DESCRIPTOR', kind: 'character' };
    }
    if (/^(his|her|their|my|your|our)\s+/i.test(surface)) {
      return { cat: 'relational', aliasType: 'RELATIONAL_DEICTIC', kind: 'character' };
    }
    if (/^(the|a|an|that|this)\s+/i.test(surface)) {
      return { cat: 'nominal', aliasType: 'GENERIC_DESCRIPTOR', kind: 'character' };
    }
    if (/\b(elder|head|leader|master|lord|patriarch|chief|sir|brother|sister|uncle|aunt)\b/i.test(surface)) {
      return { cat: 'title', aliasType: 'TRANSFERABLE_TITLE', kind: 'character' };
    }
    return { cat: 'proper', aliasType: 'RIGID_NAME', kind: 'character' };
  }

  function renderChapters() {
    if (!state.meta) return;
    const query = $('chapterSearch').value.trim().toLowerCase();
    const list = $('chapterList');
    const items = state.meta.chapters.filter((ch) => {
      if (state.splitFilter === 'dev' && ch.split !== 'dev') return false;
      if (state.splitFilter === 'test' && ch.split !== 'test') return false;
      if (state.splitFilter === 'annotated' && !ch.mention_count) return false;
      if (!query) return true;
      return String(ch.number).includes(query) || (ch.title || '').toLowerCase().includes(query);
    });
    $('chapterCountLabel').textContent = `${items.length}/${state.meta.chapters.length}`;
    list.innerHTML = items.map((ch) => {
      const active = state.chapter && state.chapter.chapter === ch.number ? 'active' : '';
      const splitTag = ch.split ? `<span class="split-tag split-${ch.split}">${ch.split.toUpperCase()}</span>` : '';
      const cnt = ch.mention_count ? `<span class="muted">${ch.mention_count}</span>` : '';
      return `<div class="chapter-row ${active}" data-ch="${ch.number}">
        <span>Ch ${ch.number}: ${escapeHtml(ch.title || '')}</span>
        <span>${splitTag} ${cnt}</span>
      </div>`;
    }).join('');
    list.querySelectorAll('.chapter-row').forEach((row) => {
      row.addEventListener('click', () => loadChapter(Number(row.dataset.ch)));
    });
  }

  function renderCharacters() {
    const q = $('charSearch').value.trim().toLowerCase();
    const chars = (state.workspace.characters || []).filter((c) => {
      if (!q) return true;
      return c.name.toLowerCase().includes(q) || (c.aliases || []).some((a) => a.toLowerCase().includes(q));
    });
    $('charCount').textContent = String((state.workspace.characters || []).length);
    $('characterNamesList').innerHTML = (state.workspace.characters || [])
      .map((c) => `<option value="${escapeHtml(c.name)}">${escapeHtml((c.aliases || []).join(', '))}</option>`)
      .join('');
    $('charList').innerHTML = chars.map((c) => `
      <div class="char-row" data-name="${escapeHtml(c.name)}">
        <div>
          <strong>${escapeHtml(c.name)}</strong>
          <div class="muted" style="font-size:11px">${escapeHtml(c.kind || 'character')}${c.aliases && c.aliases.length ? ' · ' + escapeHtml(c.aliases.join(', ')) : ''}</div>
        </div>
        <button class="btn tiny danger" data-del-char="${escapeHtml(c.id)}" title="Delete character">&times;</button>
      </div>
    `).join('') || '<div class="muted small">No human characters registered yet.</div>';

    $('charList').querySelectorAll('.char-row').forEach((el) => {
      el.addEventListener('click', (e) => {
        if (e.target.dataset.delChar) {
          state.workspace.characters = state.workspace.characters.filter((c) => c.id !== e.target.dataset.delChar);
          renderCharacters();
          apiSave();
          return;
        }
        $('mIdentity').value = el.dataset.name;
        $('mUnresolved').checked = false;
      });
    });
  }

  function renderCoverage() {
    const w = state.workspace;
    const unresolved = (w.mentions || []).filter((m) => m.is_unresolved).length;
    const cells = [
      ['Mentions', (w.mentions || []).length],
      ['Unresolved', unresolved],
      ['Neg Links', (w.cannot_link || []).length],
      ['Offices', (w.offices || []).length],
      ['Events', (w.events || []).length],
      ['Claims/Probes', (w.claims || []).length + (w.probes || []).length],
    ];
    $('coverageGrid').innerHTML = cells.map(([lbl, n]) =>
      `<div class="cov-cell"><strong>${n}</strong><span>${lbl}</span></div>`
    ).join('');
  }

  function ensureCharacterExists(name, kind = 'character') {
    const clean = (name || '').trim();
    if (!clean) return;
    const exists = (state.workspace.characters || []).some((c) => c.name.toLowerCase() === clean.toLowerCase());
    if (!exists) {
      state.workspace.characters.push({ id: uid('char'), name: clean, kind: kind === 'not_an_entity' ? 'character' : kind, aliases: [], note: '' });
      renderCharacters();
    }
  }

  function renderProse() {
    if (!state.chapter) return;
    const chNum = state.chapter.chapter;
    const chMentions = (state.workspace.mentions || []).filter((m) => Number(m.chapter) === Number(chNum));
    const container = $('proseContainer');
    container.classList.toggle('hide-highlights', !$('showHighlightsToggle').checked);

    container.innerHTML = state.chapter.blocks.map((blk) => {
      const ev = activeEvidence(chNum);
      const evSpan = ev && Math.max(ev.start, blk.start) < Math.min(ev.end, blk.end)
        ? [{ offset: Math.max(ev.start, blk.start), surface: 'x'.repeat(Math.min(ev.end, blk.end) - Math.max(ev.start, blk.start)), evidence: ev.cid }] : [];
      const localMentions = [...evSpan, ...chMentions, ...candidateMentions(chNum)]
        .filter((m) => m.offset >= blk.start && m.offset + m.surface.length <= blk.end)
        .sort((a, b) => a.offset - b.offset || b.surface.length - a.surface.length);

      let html = '';
      let cursor = 0;
      const text = blk.text;
      for (const m of localMentions) {
        const relStart = m.offset - blk.start;
        const relEnd = relStart + m.surface.length;
        if (relStart < cursor) continue; // skip overlapping inner span in display
        html += escapeHtml(text.slice(cursor, relStart));
        if (m.evidence) {
          html += `<span class="hl hl-evidence" data-cid="${escapeHtml(m.evidence)}" title="Evidence cited by the AI record">${escapeHtml(text.slice(relStart, relEnd))}</span>`;
          cursor = relEnd;
          continue;
        }
        const cls = m.kind === 'not_an_entity' ? 'cat-not_an_entity' : `cat-${m.mention_category || 'proper'}`;
        const unresCls = m.is_unresolved ? ' hl-unresolved' : '';
        const title = m.is_unresolved ? 'Unresolved' : (m.identity || m.kind);
        const machine = m.status === 'machine_candidate';
        const attr = machine ? `data-cid="${escapeHtml(m.cand_id)}"` : `data-mid="${escapeHtml(m.id)}"`;
        html += `<span class="hl ${cls}${unresCls}${machine ? ' hl-machine' : ''}${machine && m.cand_id === state.activeCand ? ' hl-active' : ''}" ${attr} title="${escapeHtml(machine ? 'AI candidate: ' + title : title)}">${escapeHtml(text.slice(relStart, relEnd))}</span>`;
        cursor = relEnd;
      }
      html += escapeHtml(text.slice(cursor));
      return `<p class="prose-block" data-block-index="${blk.block_index}" data-block-start="${blk.start}"><span class="block-num">#${blk.block_index}</span><span class="block-body">${html}</span></p>`;
    }).join('');

    container.querySelectorAll('.hl-machine, .hl-evidence').forEach((el) => {
      el.addEventListener('click', (e) => {
        e.stopPropagation();
        switchTab('aireview');
        focusCandidate(el.dataset.cid);
      });
    });
    container.querySelectorAll('.hl:not(.hl-machine)').forEach((el) => {
      el.addEventListener('click', (e) => {
        e.stopPropagation();
        const m = state.workspace.mentions.find((x) => x.id === el.dataset.mid);
        if (m) loadMentionIntoForm(m);
      });
    });
  }

  function renderChapterLists() {
    if (!state.chapter) return;
    const chNum = state.chapter.chapter;
    const filter = $('mFilterCat').value;
    const chMentions = (state.workspace.mentions || [])
      .filter((m) => Number(m.chapter) === Number(chNum))
      .filter((m) => {
        if (filter === 'all') return true;
        if (filter === 'unresolved') return Boolean(m.is_unresolved);
        return m.mention_category === filter;
      })
      .sort((a, b) => a.offset - b.offset);

    $('chMentionCount').textContent = String(chMentions.length);
    $('chMentionsList').innerHTML = chMentions.map((m) => `
      <div class="item-card">
        <div class="item-card-top">
          <div>
            <span class="tag ${m.kind === 'not_an_entity' ? 'cat-not_an_entity' : 'cat-' + (m.mention_category || 'proper')}">${escapeHtml(m.kind === 'not_an_entity' ? 'not_entity' : m.mention_category)}</span>
            <strong>${escapeHtml(m.surface)}</strong>
            <span class="muted">@${m.offset}</span>
          </div>
          <div class="item-card-actions">
            <button class="btn tiny" data-edit-m="${escapeHtml(m.id)}">Edit</button>
            <button class="btn tiny danger" data-del-m="${escapeHtml(m.id)}">&times;</button>
          </div>
        </div>
        <div class="muted small">
          &rarr; <b>${m.is_unresolved ? 'UNRESOLVED / UNKNOWN' : escapeHtml(m.identity || '(none)')}</b>
          · ${escapeHtml(m.alias_type)}
          ${m.possessor ? `· possessor: ${escapeHtml(m.possessor)}` : ''}
          ${m.note ? `· ${escapeHtml(m.note)}` : ''}
        </div>
      </div>
    `).join('') || '<div class="muted small">No mentions annotated in this chapter yet. Highlight text to add one.</div>';

    $('chMentionsList').querySelectorAll('[data-edit-m]').forEach((b) => {
      b.addEventListener('click', () => {
        const m = state.workspace.mentions.find((x) => x.id === b.dataset.editM);
        if (m) loadMentionIntoForm(m);
      });
    });
    $('chMentionsList').querySelectorAll('[data-del-m]').forEach((b) => {
      b.addEventListener('click', () => {
        state.workspace.mentions = state.workspace.mentions.filter((x) => x.id !== b.dataset.delM);
        renderProse();
        renderChapterLists();
        apiSave();
      });
    });

    // Sidecar lists
    renderSidecarList('cannotLinkList', 'cannot_link', (x) =>
      `<b>${escapeHtml(x.entity_a)}</b> &ne; <b>${escapeHtml(x.entity_b)}</b> <span class="muted">[ch${x.chapter} · ${escapeHtml(x.reason)} · ${x.is_hard ? 'HARD' : 'soft'}]</span><div class="muted small">${escapeHtml(x.evidence_quote || '')}</div>`
    );
    renderSidecarList('officesList', 'offices', (x) =>
      `<b>${escapeHtml(x.title)}</b> (${escapeHtml(x.org || '—')}) &rarr; <b>${escapeHtml(x.holder)}</b> <span class="muted">[ch${x.valid_from}..${x.valid_until || '∞'}]</span>`
    );
    renderSidecarList('eventsList', 'events', (x) =>
      `<b>${escapeHtml(x.event_type)}</b> · ${escapeHtml(x.self_identity)} / ${escapeHtml(x.persona || '—')} <span class="muted">[story ch${x.story_chapter}, read ch${x.learned_chapter}]</span><div class="muted small">Observers: ${escapeHtml((x.observers || []).join(', '))}</div>`
    );
    renderSidecarList('claimsList', 'claims', (x) =>
      `<b>[${escapeHtml(x.truth_status)}]</b> ${escapeHtml(x.subject)}.${escapeHtml(x.key)} = <b>${escapeHtml(x.value)}</b> <span class="muted">(by ${escapeHtml(x.asserted_by)}${x.asserter_name ? ':' + escapeHtml(x.asserter_name) : ''}, ch${x.chapter})</span>`
    );
    renderSidecarList('probesList', 'probes', (x) =>
      `<b>[${escapeHtml(x.probe_type)} @ ch${x.query_chapter}, obs=${escapeHtml(x.observer)}]</b> ${escapeHtml(x.question)}<div class="muted small">&rarr; <b>${escapeHtml(x.gold_answer)}</b></div>`
    );
  }

  function renderSidecarList(containerId, wsKey, renderBody) {
    const items = state.workspace[wsKey] || [];
    $(containerId).innerHTML = items.slice().reverse().map((x) => `
      <div class="item-card">
        <div class="item-card-top">
          <div>${renderBody(x)}</div>
          <button class="btn tiny danger" data-del-side="${escapeHtml(x.id)}">&times;</button>
        </div>
      </div>
    `).join('') || '<div class="muted small">None recorded yet.</div>';
    $(containerId).querySelectorAll('[data-del-side]').forEach((b) => {
      b.addEventListener('click', () => {
        state.workspace[wsKey] = state.workspace[wsKey].filter((x) => x.id !== b.dataset.delSide);
        renderChapterLists();
        apiSave();
      });
    });
  }

  function loadMentionIntoForm(m) {
    switchTab('mentions');
    state.editingMentionId = m.id;
    $('mSurface').value = m.surface;
    $('mOffset').value = m.offset;
    $('mCategory').value = m.mention_category || 'proper';
    $('mKind').value = m.kind || 'character';
    $('mAliasType').value = m.alias_type || 'RIGID_NAME';
    $('mIsAddress').checked = Boolean(m.is_address);
    $('mUnresolved').checked = Boolean(m.is_unresolved);
    $('mIdentity').value = m.identity || '';
    $('mPossessor').value = m.possessor || '';
    $('mSpeaker').value = m.speaker || '';
    $('mNote').value = m.note || '';
    $('mSaveBtn').textContent = 'Update Mention';
  }

  function resetMentionForm() {
    state.editingMentionId = null;
    $('mentionForm').reset();
    $('mOffset').value = '';
    $('mSaveBtn').textContent = 'Save Mention (Enter)';
  }

  function computeSelection() {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount) return null;
    const range = sel.getRangeAt(0);
    const bodyEl = range.startContainer.nodeType === 3
      ? range.startContainer.parentElement.closest('.block-body')
      : range.startContainer.closest?.('.block-body');
    const endBodyEl = range.endContainer.nodeType === 3
      ? range.endContainer.parentElement.closest('.block-body')
      : range.endContainer.closest?.('.block-body');
    if (!bodyEl || bodyEl !== endBodyEl) return null;

    const preRange = document.createRange();
    preRange.selectNodeContents(bodyEl);
    preRange.setEnd(range.startContainer, range.startOffset);
    const blockOffset = preRange.toString().length;
    const rawSurface = range.toString();
    const leadTrim = rawSurface.length - rawSurface.trimStart().length;
    const surface = rawSurface.trim();
    if (!surface) return null;

    const pEl = bodyEl.closest('.prose-block');
    const blockStart = Number(pEl.dataset.blockStart);
    const blockIndex = Number(pEl.dataset.blockIndex);
    const offset = blockStart + blockOffset + leadTrim;
    const rect = range.getBoundingClientRect();
    return { surface, offset, blockIndex, blockOffset: blockOffset + leadTrim, rect };
  }

  function populateMentionFromSelection(sel, forceNotEntity = false) {
    switchTab('mentions');
    state.editingMentionId = null;
    $('mSurface').value = sel.surface;
    $('mOffset').value = sel.offset;
    const d = inferDefaultsFromSurface(sel.surface);
    $('mCategory').value = d.cat;
    $('mAliasType').value = d.aliasType;
    $('mKind').value = forceNotEntity ? 'not_an_entity' : d.kind;
    $('mIsAddress').checked = d.cat === 'vocative';
    $('mUnresolved').checked = false;
    $('mSaveBtn').textContent = 'Save Mention (Enter)';
    $('mIdentity').focus();
  }

  async function loadChapter(number) {
    const data = await apiGet(`/api/chapter?number=${encodeURIComponent(number)}`);
    state.chapter = data;
    const chMeta = state.meta?.chapters.find((c) => Number(c.number) === Number(number));
    $('chapterHeading').textContent = `Chapter ${data.chapter}${data.title ? ` — ${data.title}` : ''}`;
    $('splitBadge').textContent = chMeta?.split ? `(${chMeta.split.toUpperCase()} SPLIT)` : '';
    $('offFrom').value = data.chapter;
    $('evStoryCh').value = data.chapter;
    $('evLearnedCh').value = data.chapter;
    $('pChapter').value = data.chapter;
    renderChapters();
    renderProse();
    renderChapterLists();
    if ($('aiQueueMode').value !== 'queue') await loadCandidates();
    else renderAiReview();
  }

  function wireEvents() {
    document.querySelectorAll('#inspectorTabs .tab').forEach((btn) => {
      btn.addEventListener('click', () => switchTab(btn.dataset.tab));
    });
    document.querySelectorAll('.split-filters .chip-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.split-filters .chip-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        state.splitFilter = btn.dataset.split;
        renderChapters();
      });
    });

    $('chapterSearch').addEventListener('input', renderChapters);
    $('charSearch').addEventListener('input', renderCharacters);
    $('showHighlightsToggle').addEventListener('change', renderProse);
    $('mFilterCat').addEventListener('change', renderChapterLists);
    $('saveNowBtn').addEventListener('click', apiSave);

    $('prevChBtn').addEventListener('click', () => {
      if (!state.meta || !state.chapter) return;
      const idx = state.meta.chapters.findIndex((c) => Number(c.number) === Number(state.chapter.chapter));
      if (idx > 0) loadChapter(state.meta.chapters[idx - 1].number);
    });
    $('nextChBtn').addEventListener('click', () => {
      if (!state.meta || !state.chapter) return;
      const idx = state.meta.chapters.findIndex((c) => Number(c.number) === Number(state.chapter.chapter));
      if (idx >= 0 && idx + 1 < state.meta.chapters.length) loadChapter(state.meta.chapters[idx + 1].number);
    });

    // Prose selection popover
    $('proseContainer').addEventListener('mouseup', () => {
      const sel = computeSelection();
      const pop = $('selPopover');
      if (!sel) {
        pop.hidden = true;
        return;
      }
      state.lastSelection = sel;
      $('selPreview').textContent = sel.surface;
      $('selectionBanner').textContent = `Selected "${sel.surface}" @ ch${state.chapter.chapter} block #${sel.blockIndex} (offset ${sel.offset})`;
      pop.style.left = `${Math.min(window.innerWidth - 320, Math.max(12, sel.rect.left))}px`;
      pop.style.top = `${Math.max(58, sel.rect.top - 42)}px`;
      pop.hidden = false;
    });

    $('selPopover').addEventListener('click', (e) => {
      const action = e.target.dataset.action;
      if (!action) return;
      $('selPopover').hidden = true;
      if (!state.lastSelection) return;
      if (action === 'mention') populateMentionFromSelection(state.lastSelection, false);
      if (action === 'not_entity') populateMentionFromSelection(state.lastSelection, true);
      if (action === 'quote') {
        const activeTab = document.querySelector('#inspectorTabs .tab.active')?.dataset.tab;
        const targetMap = { negatives: 'clQuote', events: 'evQuote', claims: 'cQuote', probes: 'pQuote' };
        const tid = targetMap[activeTab] || 'cQuote';
        if (!targetMap[activeTab]) switchTab('claims');
        $(tid).value = state.lastSelection.surface;
      }
    });

    document.querySelectorAll('.capture-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (!state.lastSelection) return;
        $(btn.dataset.target).value = state.lastSelection.surface;
      });
    });

    // Mention form submit
    $('mentionForm').addEventListener('submit', (e) => {
      e.preventDefault();
      if (!state.chapter) return;
      const surface = $('mSurface').value.trim();
      const offset = Number($('mOffset').value);
      if (!surface || Number.isNaN(offset)) return;
      const kind = $('mKind').value;
      const isUnresolved = $('mUnresolved').checked;
      const identity = kind === 'not_an_entity' || isUnresolved ? '' : $('mIdentity').value.trim();
      if (identity) ensureCharacterExists(identity, kind);

      const rec = {
        id: state.editingMentionId || uid('m'),
        chapter: state.chapter.chapter,
        offset,
        surface,
        mention_category: $('mCategory').value,
        kind,
        alias_type: $('mAliasType').value,
        is_address: $('mIsAddress').checked,
        is_unresolved: isUnresolved,
        identity,
        possessor: $('mPossessor').value.trim(),
        speaker: $('mSpeaker').value.trim(),
        note: $('mNote').value.trim(),
      };
      if (state.editingMentionId) {
        state.workspace.mentions = state.workspace.mentions.map((x) => (x.id === rec.id ? rec : x));
      } else {
        state.workspace.mentions.push(rec);
      }
      resetMentionForm();
      renderProse();
      renderChapterLists();
      apiSave();
    });
    $('mCancelBtn').addEventListener('click', resetMentionForm);

    // Register character modal
    $('quickAddCharBtn').addEventListener('click', () => $('charDialog').showModal());
    $('mAddNewCharBtn').addEventListener('click', () => {
      $('newCharName').value = $('mIdentity').value.trim() || $('mSurface').value.trim();
      $('charDialog').showModal();
    });
    $('closeCharModalBtn').addEventListener('click', () => $('charDialog').close());
    $('charModalForm').addEventListener('submit', (e) => {
      e.preventDefault();
      const name = $('newCharName').value.trim();
      if (!name) return;
      const aliases = $('newCharAliases').value.split(',').map((s) => s.trim()).filter(Boolean);
      state.workspace.characters.push({
        id: uid('char'),
        name,
        kind: $('newCharKind').value,
        aliases,
        note: $('newCharNote').value.trim(),
      });
      $('mIdentity').value = name;
      $('charModalForm').reset();
      $('charDialog').close();
      renderCharacters();
      apiSave();
    });

    // Sidecar forms
    $('cannotLinkForm').addEventListener('submit', (e) => {
      e.preventDefault();
      state.workspace.cannot_link.push({
        id: uid('cl'),
        chapter: state.chapter?.chapter || 1,
        entity_a: $('clA').value.trim(),
        entity_b: $('clB').value.trim(),
        reason: $('clReason').value,
        is_hard: $('clHard').checked,
        evidence_quote: $('clQuote').value.trim(),
      });
      $('cannotLinkForm').reset();
      $('clHard').checked = true;
      renderChapterLists();
      apiSave();
    });

    $('officeForm').addEventListener('submit', (e) => {
      e.preventDefault();
      state.workspace.offices.push({
        id: uid('off'),
        title: $('offTitle').value.trim(),
        org: $('offOrg').value.trim(),
        holder: $('offHolder').value.trim(),
        valid_from: Number($('offFrom').value),
        valid_until: $('offUntil').value ? Number($('offUntil').value) : null,
        evidence_quote: $('offQuote').value.trim(),
      });
      $('officeForm').reset();
      $('offFrom').value = state.chapter?.chapter || 1;
      renderChapterLists();
      apiSave();
    });

    $('eventForm').addEventListener('submit', (e) => {
      e.preventDefault();
      state.workspace.events.push({
        id: uid('ev'),
        event_type: $('evType').value,
        story_chapter: Number($('evStoryCh').value),
        learned_chapter: Number($('evLearnedCh').value),
        self_identity: $('evSelf').value.trim(),
        persona: $('evPersona').value.trim(),
        observers: $('evObservers').value.split(',').map((s) => s.trim()).filter(Boolean),
        evidence_quote: $('evQuote').value.trim(),
        note: $('evNote').value.trim(),
      });
      $('eventForm').reset();
      $('evStoryCh').value = state.chapter?.chapter || 1;
      $('evLearnedCh').value = state.chapter?.chapter || 1;
      $('evObservers').value = 'READER';
      renderChapterLists();
      apiSave();
    });

    $('claimForm').addEventListener('submit', (e) => {
      e.preventDefault();
      state.workspace.claims.push({
        id: uid('clm'),
        chapter: state.chapter?.chapter || 1,
        category: $('cCategory').value,
        truth_status: $('cTruth').value,
        subject: $('cSubject').value.trim(),
        key: $('cKey').value.trim(),
        value: $('cValue').value.trim(),
        asserted_by: $('cAssertedBy').value,
        asserter_name: $('cAsserterName').value.trim(),
        witnesses: $('cWitnesses').value.split(',').map((s) => s.trim()).filter(Boolean),
        retracted_at_chapter: $('cRetractedAt').value ? Number($('cRetractedAt').value) : null,
        evidence_quote: $('cQuote').value.trim(),
      });
      $('claimForm').reset();
      renderChapterLists();
      apiSave();
    });

    $('pSetUnknownBtn').addEventListener('click', () => { $('pAnswer').value = 'UNKNOWN'; });
    $('probeForm').addEventListener('submit', (e) => {
      e.preventDefault();
      state.workspace.probes.push({
        id: uid('prb'),
        probe_type: $('pType').value,
        query_chapter: Number($('pChapter').value),
        observer: $('pObserver').value.trim() || 'READER',
        question: $('pQuestion').value.trim(),
        gold_answer: $('pAnswer').value.trim(),
        evidence_quote: $('pQuote').value.trim(),
      });
      $('probeForm').reset();
      $('pChapter').value = state.chapter?.chapter || 1;
      $('pObserver').value = 'READER';
      renderChapterLists();
      apiSave();
    });

    $('guideModalBtn').addEventListener('click', () => $('guideDialog').showModal());
    $('closeGuideModalBtn').addEventListener('click', () => $('guideDialog').close());
    $('exportJsonBtn').addEventListener('click', () => {
      const blob = new Blob([JSON.stringify(state.workspace, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${state.meta?.novel_id || 'ri'}-annotations.json`;
      a.click();
      URL.revokeObjectURL(url);
    });

    document.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        apiSave();
      } else if (e.key === 'Escape') {
        $('selPopover').hidden = true;
      } else {
        onReviewKey(e);
      }
    });
  }

  // ---- AI review (machine candidates) ----------------------------------------------------------

  const CAND_HIDDEN = ['cand_id', 'evidence_ok', 'layer', 'status', 'machine_provenance', 'review', 'id'];

  function isBlind() { return $('blindModeToggle').checked; }

  function candChapter(c) {
    const v = c.chapter ?? c.story_chapter ?? c.query_chapter ?? c.evidence_chapter;
    return v === undefined || v === null ? null : Number(v);
  }

  const PENDING = ['machine_candidate', 'uncertain_machine'];
  const isPending = (c) => PENDING.includes(c.status);
  // Fields worth showing per layer on the card (everything is still editable via Correct).
  const CARD_FIELDS = {
    claims: ['category', 'truth_status', 'subject', 'key', 'value', 'observer', 'asserted_by', 'witnesses', 'retracted_at_chapter'],
    probes: ['probe_type', 'observer', 'question', 'gold_answer'],
    characters: ['name', 'kind', 'aliases', 'identity_status', 'note'],
    cannot_link: ['entity_a', 'entity_b', 'reason', 'is_hard'],
    events: ['event_type', 'self_identity', 'persona', 'observers', 'learned_chapter', 'note'],
    offices: ['title', 'org', 'holder', 'valid_from', 'valid_until', 'observed_at_chapter'],
    speakers: ['speaker', 'span_type', 'note'],
  };
  let layerFilter = 'all';
  const CARD_CAP = 150;

  function candidateMentions(chNum) {
    if (isBlind()) return [];
    return state.candidates.filter((c) => c.layer === 'mentions' && isPending(c) && Number(c.chapter) === Number(chNum));
  }

  // The focused non-mention record's evidence span, so the owner sees exactly what the machine cited.
  function activeEvidence(chNum) {
    if (isBlind() || !state.activeCand) return null;
    const c = state.candidates.find((x) => x.cand_id === state.activeCand);
    if (!c || c.layer === 'mentions' || Number(c.evidence_chapter ?? candChapter(c)) !== Number(chNum)) return null;
    return c.evidence_start == null ? null : { cid: c.cand_id, start: Number(c.evidence_start), end: Number(c.evidence_end) };
  }

  // Focus time per item: a card counts only while it is the active one and the page is visible.
  function focusTick() {
    const f = state.focus;
    if (f.id && f.t0) f.acc[f.id] = (f.acc[f.id] || 0) + (performance.now() - f.t0) / 1000;
    f.t0 = f.id && !document.hidden ? performance.now() : 0;
  }

  async function focusCandidate(cid) {
    focusTick();
    state.focus.id = cid;
    state.focus.t0 = performance.now();
    state.activeCand = cid;
    const candidate = state.candidates.find((c) => c.cand_id === cid);
    const chapter = candidate && (candidate.evidence_chapter ?? candChapter(candidate));
    if (chapter != null && Number(state.chapter?.chapter) !== Number(chapter)) await loadChapter(chapter);
    renderAiReview();
    renderProse();
    document.querySelector(`.ai-card[data-cid="${CSS.escape(cid)}"]`)?.scrollIntoView({ block: 'nearest' });
    document.querySelector('.hl-evidence, .hl-active')?.scrollIntoView({ block: 'center' });
  }

  function candSummary(c) {
    if (c.layer === 'mentions') return `${c.surface}${c.identity ? ' -> ' + c.identity : ''}`;
    if (c.layer === 'speakers') return `speaker: ${c.speaker || '(unnamed)'} | ${c.span_type || 'speech'}${c.note ? ' | ' + c.note : ''}`;
    const keys = CARD_FIELDS[c.layer] || Object.keys(c).filter((k) => !CAND_HIDDEN.includes(k) && !k.startsWith('evidence_'));
    return keys.filter((k) => c[k] !== undefined && c[k] !== null && c[k] !== '' && !(Array.isArray(c[k]) && !c[k].length))
      .map((k) => `${k}: ${typeof c[k] === 'object' ? JSON.stringify(c[k]) : c[k]}`).join(' | ');
  }

  function visibleCandidates() {
    const chNum = state.chapter ? Number(state.chapter.chapter) : null;
    return state.candidates
      .filter((c) => isPending(c) && ($('aiQueueMode').value === 'queue' || candChapter(c) === chNum)
        && (layerFilter === 'all' || c.layer === layerFilter));
  }

  async function loadProgress() {
    state.progress = await apiGet('/api/review_progress');
    renderProgress();
  }

  function renderProgress() {
    const el = $('aiProgress');
    if (!el || !state.progress) return;
    const chNum = state.chapter ? String(Number(state.chapter.chapter)) : '';
    const here = state.progress.by_chapter[chNum] || {};
    const cell = (d) => (d ? `${d.reviewed}/${d.total}${d.uncertain ? ` (${d.uncertain}?)` : ''}` : '-');
    const layers = [...new Set([...Object.keys(state.progress.total)])].sort();
    el.innerHTML = `<table class="ai-progress"><thead><tr><th>layer</th><th>this chapter</th><th>all</th></tr></thead><tbody>${
      layers.map((l) => `<tr><td>${escapeHtml(l)}</td><td>${cell(here[l])}</td><td>${cell(state.progress.total[l])}</td></tr>`).join('')
    }</tbody></table><div class="muted small">reviewed / total; (n?) = marked uncertain, still open</div>`;
  }

  function renderAiReview() {
    const pendingAll = state.meta?.pending_candidates ?? state.candidates.filter(isPending).length;
    $('aiPendingBadge').textContent = String(pendingAll);
    renderProgress();
    $('aiSetCounts').textContent = Object.entries(state.candidateCounts || {}).map(([name, c]) =>
      `${name}: ${c.total} total, ${c.pending} pending, ${c.approved} approved, ${c.corrected} corrected, ${c.rejected} rejected`).join(' · ');
    if (isBlind()) {
      $('aiSummary').textContent = `(${pendingAll} hidden: blind mode)`;
      $('aiList').innerHTML = '<p class="muted">Blind mode is on. Turn it off in the top bar to see AI drafts.</p>';
      return;
    }
    const here = visibleCandidates();
    // here.length is capped by the 300-row queue fetch, so the queue view reports the server's pending_total.
    $('aiSummary').textContent = $('aiQueueMode').value === 'queue' && state.queuePendingTotal != null
      ? `(${here.length} loaded of ${state.queuePendingTotal} in queue, ${pendingAll} total)`
      : `(${here.length} open in this chapter, ${pendingAll} total)`;
    $('aiList').innerHTML = here.slice(0, CARD_CAP).map((c) => {
      const ev = c.evidence_ok === true ? '<span class="ev-ok">evidence matches</span>'
        : c.evidence_ok === false ? '<span class="ev-bad">evidence does NOT match source</span>' : '<span class="muted">evidence unchecked</span>';
      const mp = c.machine_provenance || {};
      const dup = c.duplicate_key ? `<span class="ev-bad" title="Same chapter and offset as ${c.duplicate_count - 1} other mention(s). Approve one, reject the rest.">DUPLICATE x${c.duplicate_count} @${escapeHtml(c.duplicate_key)}</span> ` : '';
      const unc = c.status === 'uncertain_machine' ? '<span class="ai-badge">uncertain</span> ' : '';
      return `<div class="ai-card${state.activeCand === c.cand_id ? ' active' : ''}" data-cid="${escapeHtml(c.cand_id)}">
        <span class="ai-badge">AI</span> ${unc}${dup}<strong>Ch ${escapeHtml(candChapter(c) ?? '?')} · ${escapeHtml(c.layer)}</strong> ${escapeHtml(candSummary(c))}
        <div class="muted">${ev} - ${escapeHtml(mp.model_id || '')}</div>
        <div class="muted">"${escapeHtml(String(c.evidence_quote || '').slice(0, 120))}"</div>
        <div class="ai-actions">
          <button class="btn primary" data-act="approve" title="a">Approve</button>
          <button class="btn ghost" data-act="correct" title="c">Correct</button>
          <button class="btn ghost" data-act="uncertain" title="u">Uncertain</button>
          <button class="btn ghost" data-act="reject" title="r">Reject</button>
        </div></div>`;
    }).join('') + (here.length > CARD_CAP ? `<p class="muted">Showing first ${CARD_CAP} of ${here.length}; review these and the rest appear.</p>` : '')
      || '<p class="muted">No open AI candidates here.</p>';
    if (!here.length) $('aiList').innerHTML = '<p class="muted">No open AI candidates here.</p>';
    $('aiList').querySelectorAll('.ai-card').forEach((card) => {
      const cid = card.dataset.cid;
      card.addEventListener('click', (e) => { if (!e.target.closest('button,textarea,input') && state.focus.id !== cid) focusCandidate(cid); });
      card.querySelectorAll('button[data-act]').forEach((b) => b.addEventListener('click', () => onCandidateAction(cid, b.dataset.act, card)));
    });
  }

  async function postReview(cid, action, edited) {
    focusTick();
    const seconds = state.focus.acc[cid] || 0;
    // Where the cursor goes next: the card after this one in the current list.
    const list = visibleCandidates().map((c) => c.cand_id);
    const idx = list.indexOf(cid);
    await apiSave(); // flush unsaved human edits first: the server returns the authoritative workspace
    const res = await fetch(withNovel('/api/review'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cand_id: cid, action, edited, seconds_on_item: seconds, reviewer: $('annotatorInput').value.trim() || 'owner' }),
    });
    if (!res.ok) throw new Error((await res.json()).error || `HTTP ${res.status}`);
    const data = await res.json();
    state.workspace = Object.assign(state.workspace, data.workspace);
    await loadCandidates();
    delete state.focus.acc[cid];
    await refreshMetaChapters();
    await loadProgress();
    const after = list.slice(idx + 1).find((id) => id !== cid) ?? list.slice(0, idx).pop() ?? null;
    state.activeCand = null;
    state.focus.id = null; state.focus.t0 = 0;
    renderCharacters(); renderCoverage(); renderProse(); renderChapterLists(); renderAiReview();
    if (after) await focusCandidate(after);
  }

  async function onCandidateAction(cid, action, card) {
    if (action === 'correct') {
      if (card.querySelector('textarea, input')) return;
      const c = state.candidates.find((x) => x.cand_id === cid);
      if (c.layer === 'speakers') {
        // A speaker row has three owner-facing fields; a JSON blob would invite editing offsets by accident.
        const speaker = document.createElement('input');
        speaker.type = 'text'; speaker.value = c.speaker || ''; speaker.placeholder = 'speaker name (blank = unnamed)';
        const spanType = document.createElement('input');
        spanType.type = 'text'; spanType.value = c.span_type || 'speech'; spanType.placeholder = 'speech | thought | ...';
        const note = document.createElement('input');
        note.type = 'text'; note.value = c.note || ''; note.placeholder = 'note';
        const go = document.createElement('button');
        go.className = 'btn primary'; go.textContent = 'Apply correction';
        go.addEventListener('click', async () => {
          try {
            await postReview(cid, 'correct', { speaker: speaker.value.trim(), span_type: spanType.value.trim() || 'speech', note: note.value });
          } catch (e) { alert(e.message); }
        });
        card.append(speaker, spanType, note, go);
        speaker.focus();
        return;
      }
      const editable = Object.fromEntries(Object.entries(c).filter(([k]) => !CAND_HIDDEN.includes(k) && k !== 'machine_provenance'));
      const ta = document.createElement('textarea');
      ta.value = JSON.stringify(editable, null, 2);
      const apply = document.createElement('button');
      apply.className = 'btn primary'; apply.textContent = 'Apply correction';
      apply.addEventListener('click', async () => {
        try { await postReview(cid, 'correct', JSON.parse(ta.value)); } catch (e) { alert(e.message); }
      });
      card.append(ta, apply);
      ta.focus();
      return;
    }
    try { await postReview(cid, action); } catch (e) { alert(e.message); }
  }

  // Keys on the AI Review tab: j/k move, a approve, c correct, u uncertain, r reject (ignored while typing).
  function onReviewKey(e) {
    if (e.ctrlKey || e.metaKey || e.altKey || $('tab-aireview').hidden || isBlind()) return;
    if (['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName)) return;
    const list = visibleCandidates().map((c) => c.cand_id);
    if (!list.length) return;
    const idx = list.indexOf(state.activeCand);
    const k = e.key.toLowerCase();
    if (k === 'j' || k === 'arrowdown') focusCandidate(list[Math.min(idx + 1, list.length - 1)]);
    else if (k === 'k' || k === 'arrowup') focusCandidate(list[Math.max(idx - 1, 0)]);
    else if (idx >= 0 && ['a', 'c', 'u', 'r'].includes(k)) {
      const act = { a: 'approve', c: 'correct', u: 'uncertain', r: 'reject' }[k];
      onCandidateAction(list[idx], act, document.querySelector(`.ai-card[data-cid="${CSS.escape(list[idx])}"]`));
    } else return;
    e.preventDefault();
  }

  async function loadCandidates() {
    const chNum = state.chapter ? Number(state.chapter.chapter) : null;
    const queueMode = $('aiQueueMode').value === 'queue';
    if (!queueMode && chNum === null) { state.candidates = []; renderAiReview(); return; }
    const data = await apiGet(queueMode ? '/api/queue?limit=300'
      : `/api/candidates?all=1&chapter=${encodeURIComponent(chNum)}`);
    state.candidates = data.candidates;
    state.candidateCounts = data.counts;
    state.queuePendingTotal = queueMode ? data.pending_total : null;
    if (!state.candidates.some((c) => c.cand_id === state.activeCand)) state.activeCand = null;
    renderAiReview();
  }

  function renderNovelSelector(meta) {
    const pill = $('novelPill');
    pill.textContent = meta.novel_id;
    if ((meta.novels || []).length < 2) return;
    const sel = document.createElement('select');
    sel.id = 'novelSelect';
    sel.className = pill.className;
    sel.setAttribute('aria-label', 'Novel');
    for (const id of meta.novels) sel.add(new Option(id, id, false, id === meta.novel_id));
    sel.addEventListener('change', () => {
      location.search = `?novel=${encodeURIComponent(sel.value)}`;
    });
    pill.replaceWith(sel);
  }

  async function init() {
    wireEvents();
    const [meta, ws] = await Promise.all([apiGet('/api/meta'), apiGet('/api/annotations')]);
    state.meta = meta;
    renderNovelSelector(meta);
    state.workspace = Object.assign(state.workspace, ws);
    if (state.workspace.annotator) $('annotatorInput').value = state.workspace.annotator;
    renderCharacters();
    renderCoverage();
    renderChapters();
    $('blindModeToggle').checked = localStorage.getItem('studioBlind') !== '0';
    $('aiLayerFilter').addEventListener('change', (e) => { layerFilter = e.target.value; renderAiReview(); });
    $('aiQueueMode').addEventListener('change', () => { loadCandidates().catch(console.error); });
    $('blindModeToggle').addEventListener('change', () => {
      localStorage.setItem('studioBlind', isBlind() ? '1' : '0');
      renderProse(); renderAiReview();
    });
    document.addEventListener('visibilitychange', focusTick);
    await loadProgress();
    await loadCandidates();
    const firstCh = meta.chapters.find((c) => c.split === 'dev')?.number ?? meta.chapters[0]?.number;
    if (firstCh !== undefined) await loadChapter(firstCh);
  }

  init().catch((err) => {
    console.error(err);
    $('chapterHeading').textContent = 'Failed to load Annotation Studio';
  });
})();
