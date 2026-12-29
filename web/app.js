(function () {
  'use strict';

  function getCsrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') || '' : '';
  }

  function isReadOnly() {
    return document.body.dataset.readOnly === 'true';
  }

  function showFeedback(el, message, isError) {
    if (!el) return;
    el.textContent = message;
    el.classList.remove('hidden', 'feedback-error', 'feedback-warn', 'feedback-ok');
    if (isError === 'warn') {
      el.classList.add('feedback-warn');
    } else {
      el.classList.add(isError ? 'feedback-error' : 'feedback-ok');
    }
  }

  function clearFeedback(el) {
    if (!el) return;
    el.textContent = '';
    el.classList.add('hidden');
  }

  function clearChildren(el) {
    if (!el) return;
    while (el.firstChild) {
      el.removeChild(el.firstChild);
    }
  }

  var SVG_ICONS = {
    edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    trash: '<path d="M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2m3 0v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6h14Z"/><path d="M10 11v6M14 11v6"/>',
    external: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    close: '<path d="M18 6 6 18M6 6l12 12"/>',
    video: '<rect x="2" y="6" width="14" height="12" rx="2"/><path d="m22 8-6 4 6 4V8Z"/>',
    chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    paperclip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
    expand: '<polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/>',
    collapse: '<polyline points="4 14 10 14 10 20"/><polyline points="20 10 14 10 14 4"/><line x1="14" y1="10" x2="21" y2="3"/><line x1="3" y1="21" x2="10" y2="14"/>'
  };

  function setIconContent(el, name, size) {
    var sz = size || 14;
    el.innerHTML = (
      '<svg class="icon" width="' + sz + '" height="' + sz + '" viewBox="0 0 24 24" ' +
      'fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" ' +
      'stroke-linejoin="round" aria-hidden="true">' + (SVG_ICONS[name] || '') + '</svg>'
    );
  }

  function isTransientNetworkError(err) {
    if (!err) return false;
    if (err.isNetwork) return true;
    if (err.status === 502 || err.status === 503 || err.status === 504) return true;
    var msg = String(err.message || err || '').toLowerCase();
    return (
      err.name === 'AbortError' ||
      msg.indexOf('failed to fetch') !== -1 ||
      msg.indexOf('load failed') !== -1 ||
      msg.indexOf('networkerror') !== -1 ||
      msg.indexOf('network request failed') !== -1 ||
      msg.indexOf('timed out') !== -1 ||
      msg.indexOf('t3 unavailable') !== -1
    );
  }

  async function getJson(url, options) {
    var opts = options || {};
    var timeoutMs = opts.timeoutMs || 15000;
    var controller = (typeof AbortController !== 'undefined') ? new AbortController() : null;
    var timerId = null;
    if (controller && timeoutMs > 0) {
      timerId = setTimeout(function () {
        controller.abort();
      }, timeoutMs);
    }
    var resp;
    try {
      resp = await fetch(url, {
        headers: { 'Accept': 'application/json' },
        signal: controller ? controller.signal : undefined
      });
    } catch (fetchErr) {
      var netErr = new Error(
        (fetchErr && fetchErr.name === 'AbortError')
          ? 'Request timed out.'
          : ((fetchErr && fetchErr.message) || 'Network error.')
      );
      netErr.isNetwork = true;
      throw netErr;
    } finally {
      if (timerId !== null) clearTimeout(timerId);
    }
    var data = {};
    var parseError = false;
    try {
      data = await resp.json();
    } catch (_err) {
      parseError = true;
      data = { error: 'Unexpected server response.' };
    }
    if (!resp.ok) {
      var httpErr = new Error(data.error || ('Request failed with status ' + resp.status));
      httpErr.status = resp.status;
      if (resp.status === 502 || resp.status === 503 || resp.status === 504) {
        httpErr.isNetwork = true;
      }
      throw httpErr;
    }
    if (parseError) {
      var parseErr = new Error('Unexpected server response.');
      parseErr.status = resp.status;
      throw parseErr;
    }
    return data;
  }

  async function postJson(url, payload) {
    var resp = await fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': getCsrfToken()
      },
      body: JSON.stringify(payload)
    });
    var data = {};
    var parseError = false;
    try {
      data = await resp.json();
    } catch (_err) {
      parseError = true;
      data = { error: 'Unexpected server response.' };
    }
    if (!resp.ok) {
      throw new Error(data.error || ('Request failed with status ' + resp.status));
    }
    if (parseError) {
      throw new Error('Unexpected server response.');
    }
    return data;
  }

  // Live Detroit clock updater in left rail
  var clockEl = document.getElementById('rail-clock-time');
  if (clockEl && typeof Intl !== 'undefined' && Intl.DateTimeFormat) {
    var detroitFmt = new Intl.DateTimeFormat('en-US', {
      timeZone: 'America/Detroit',
      weekday: 'short',
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
      hour12: true
    });
    setInterval(function () {
      try {
        clockEl.textContent = detroitFmt.format(new Date());
      } catch (_err) {
        // Ignore if browser lacks tz support
      }
    }, 30000);
  }

  // Left-rail view tabs + narrow/mobile Chat view coordination
  var cockpitShell = document.querySelector('.cockpit-shell');
  var railTabs = Array.prototype.slice.call(document.querySelectorAll('.rail-tab'));
  var viewPanes = Array.prototype.slice.call(document.querySelectorAll('.view-pane'));
  var currentView = 'today';
  var lastWorkspaceView = 'today';
  var onChatTabActivated = null;
  var onChatTabDeactivated = null;
  var onChatExpandChange = null;
  var chatExpanded = false;

  function setChatExpanded(expanded) {
    chatExpanded = Boolean(expanded);
    if (cockpitShell) {
      cockpitShell.classList.toggle('chat-expanded', chatExpanded);
    }
    try {
      window.sessionStorage.setItem('staff.chatExpanded', chatExpanded ? '1' : '0');
    } catch (_err) {
      // Ignore storage errors
    }
    if (onChatExpandChange) {
      onChatExpandChange(chatExpanded);
    }
  }

  function isNarrowViewport() {
    if (window.matchMedia) {
      return window.matchMedia('(max-width: 959px)').matches;
    }
    return window.innerWidth <= 959;
  }

  function activateView(viewName) {
    if (!viewName) return;
    if (viewName === 'chat' && !isNarrowViewport()) {
      viewName = lastWorkspaceView || 'today';
    }
    var prevView = currentView;
    currentView = viewName;
    if (viewName !== 'chat') {
      lastWorkspaceView = viewName;
      try {
        window.sessionStorage.setItem('staff.activeView', viewName);
      } catch (_err) {
        // Ignore storage errors
      }
    }
    if (cockpitShell) {
      cockpitShell.classList.toggle('chat-active', viewName === 'chat');
    }
    railTabs.forEach(function (tab) {
      var active = tab.dataset.view === viewName;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    if (viewName !== 'chat') {
      viewPanes.forEach(function (pane) {
        pane.classList.toggle('hidden', pane.dataset.view !== viewName);
      });
      if (prevView === 'chat' && onChatTabDeactivated) {
        onChatTabDeactivated();
      }
    } else if (onChatTabActivated) {
      onChatTabActivated();
    }
  }

  railTabs.forEach(function (tab) {
    tab.addEventListener('click', function () {
      if (chatExpanded && !isNarrowViewport() && tab.dataset.view !== 'chat') {
        setChatExpanded(false);
      }
      activateView(tab.dataset.view);
    });
  });

  if (railTabs.length) {
    try {
      var savedView = window.sessionStorage.getItem('staff.activeView');
      if (savedView && railTabs.some(function (t) { return t.dataset.view === savedView; })) {
        activateView(savedView);
      }
    } catch (_err) {
      // Ignore storage errors
    }
  }

  if (window.matchMedia) {
    var narrowMq = window.matchMedia('(max-width: 959px)');
    var onMqChange = function (ev) {
      if (!ev.matches && currentView === 'chat') {
        activateView(lastWorkspaceView || 'today');
      }
    };
    if (typeof narrowMq.addEventListener === 'function') {
      narrowMq.addEventListener('change', onMqChange);
    } else if (typeof narrowMq.addListener === 'function') {
      narrowMq.addListener(onMqChange);
    }
  }

  // Slide-over drawer infrastructure
  var drawerBackdrop = document.getElementById('drawer-backdrop');
  var slideDrawer = document.getElementById('slide-drawer');
  var drawerTitle = document.getElementById('slide-drawer-title');
  var drawerSubtitle = document.getElementById('slide-drawer-subtitle');
  var drawerActions = document.getElementById('slide-drawer-actions');
  var drawerBody = document.getElementById('slide-drawer-body');
  var drawerCloseBtn = document.getElementById('slide-drawer-close');
  var drawerSaveHandler = null;

  function openDrawer(title, subtitle) {
    if (!slideDrawer || !drawerBackdrop) return;
    drawerSaveHandler = null;
    if (drawerTitle) drawerTitle.textContent = title || '';
    if (drawerSubtitle) drawerSubtitle.textContent = subtitle || '';
    clearChildren(drawerActions);
    clearChildren(drawerBody);
    drawerBackdrop.classList.remove('hidden');
    slideDrawer.classList.remove('hidden');
    slideDrawer.setAttribute('aria-hidden', 'false');
  }

  function closeDrawer() {
    if (!slideDrawer || !drawerBackdrop) return;
    drawerSaveHandler = null;
    drawerBackdrop.classList.add('hidden');
    slideDrawer.classList.add('hidden');
    slideDrawer.setAttribute('aria-hidden', 'true');
  }

  if (drawerCloseBtn) drawerCloseBtn.addEventListener('click', closeDrawer);
  if (drawerBackdrop) drawerBackdrop.addEventListener('click', closeDrawer);

  document.addEventListener('keydown', function (ev) {
    if (ev.key === 'Escape' && slideDrawer && !slideDrawer.classList.contains('hidden')) {
      closeDrawer();
    }
    if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === 's') {
      if (drawerSaveHandler && slideDrawer && !slideDrawer.classList.contains('hidden')) {
        ev.preventDefault();
        drawerSaveHandler();
      }
    }
  });

  function addDrawerHeaderLink(label, href, newTab) {
    if (!drawerActions) return;
    var a = document.createElement('a');
    a.className = 'btn btn-icon';
    a.title = label;
    a.setAttribute('aria-label', label);
    setIconContent(a, 'external', 14);
    a.href = href;
    if (newTab) {
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
    } else {
      a.dataset.fullPage = 'true';
    }
    drawerActions.appendChild(a);
  }

  // 1. File preview drawer
  async function openFilePreview(filePath, label) {
    openDrawer(label || filePath, 'Loading file preview...');
    var loading = document.createElement('div');
    loading.className = 'empty-state';
    loading.textContent = 'Loading preview...';
    drawerBody.appendChild(loading);
    try {
      var data = await getJson('/api/file?path=' + encodeURIComponent(filePath));
      if (drawerTitle) drawerTitle.textContent = label || data.name || filePath;
      if (drawerSubtitle) {
        drawerSubtitle.textContent = data.path + ' · ' + data.size + ' bytes · ' + (data.modified || '');
      }
      clearChildren(drawerActions);
      addDrawerHeaderLink('Open in new tab', data.raw_url, true);
      clearChildren(drawerBody);

      if (data.kind === 'pdf') {
        var frame = document.createElement('iframe');
        frame.className = 'drawer-pdf-frame';
        frame.src = data.raw_url;
        frame.title = data.name || 'PDF preview';
        drawerBody.appendChild(frame);
      } else if (data.kind === 'image') {
        var img = document.createElement('img');
        img.className = 'drawer-img';
        img.src = data.raw_url;
        img.alt = data.name || 'Image preview';
        drawerBody.appendChild(img);
      } else if (data.kind === 'markdown') {
        var mdWrap = document.createElement('div');
        mdWrap.innerHTML = data.rendered_html || '';
        drawerBody.appendChild(mdWrap);
      } else if (data.kind === 'csv') {
        var meta = document.createElement('p');
        meta.className = 'panel-sub tabular';
        meta.textContent = data.truncated
          ? ('Showing first ' + data.rows.length + ' of ' + data.total_rows + ' rows.')
          : ('Total rows: ' + data.total_rows);
        drawerBody.appendChild(meta);

        var wrap = document.createElement('div');
        wrap.className = 'table-wrap';
        var tbl = document.createElement('table');
        if (data.headers && data.headers.length) {
          var thead = document.createElement('thead');
          var hr = document.createElement('tr');
          data.headers.forEach(function (h) {
            var th = document.createElement('th');
            th.textContent = h;
            hr.appendChild(th);
          });
          thead.appendChild(hr);
          tbl.appendChild(thead);
        }
        var tbody = document.createElement('tbody');
        (data.rows || []).forEach(function (row) {
          var tr = document.createElement('tr');
          row.forEach(function (cell) {
            var td = document.createElement('td');
            td.textContent = cell;
            tr.appendChild(td);
          });
          tbody.appendChild(tr);
        });
        tbl.appendChild(tbody);
        wrap.appendChild(tbl);
        drawerBody.appendChild(wrap);
      } else {
        var pre = document.createElement('pre');
        pre.className = 'drawer-code';
        pre.textContent = data.text || '';
        drawerBody.appendChild(pre);
      }
    } catch (err) {
      clearChildren(drawerBody);
      var fb = document.createElement('div');
      fb.className = 'feedback feedback-error';
      fb.textContent = err.message;
      drawerBody.appendChild(fb);
    }
  }

  // 2. Private note reader & inline editor drawer
  async function openNoteDrawer(noteName) {
    openDrawer(noteName, 'Private note');
    addDrawerHeaderLink('Open full page', '/note/' + encodeURIComponent(noteName), false);
    var loading = document.createElement('div');
    loading.className = 'empty-state';
    loading.textContent = 'Loading note...';
    drawerBody.appendChild(loading);
    try {
      var data = await getJson('/api/note/' + encodeURIComponent(noteName));
      if (drawerSubtitle) {
        drawerSubtitle.textContent = 'Updated ' + data.modified + ' · ' + data.size + ' bytes';
      }
      clearChildren(drawerBody);

      var fb = document.createElement('div');
      fb.className = 'feedback hidden';
      drawerBody.appendChild(fb);

      var viewDiv = document.createElement('div');
      viewDiv.innerHTML = data.rendered_html || '';
      drawerBody.appendChild(viewDiv);

      if (!isReadOnly()) {
        var savedContent = data.content || '';
        var editBtn = document.createElement('button');
        editBtn.type = 'button';
        editBtn.className = 'btn btn-icon';
        editBtn.title = 'Edit note';
        editBtn.setAttribute('aria-label', 'Edit note');
        setIconContent(editBtn, 'edit', 14);
        drawerActions.insertBefore(editBtn, drawerActions.firstChild);

        var delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn btn-icon btn-danger';
        delBtn.title = 'Delete note';
        delBtn.setAttribute('aria-label', 'Delete note');
        setIconContent(delBtn, 'trash', 14);
        delBtn.addEventListener('click', function () {
          deleteNoteWithConfirm(noteName, false, { triggerBtn: delBtn, feedbackEl: fb });
        });
        drawerActions.appendChild(delBtn);

        var editorBox = document.createElement('div');
        editorBox.className = 'hidden';

        var ta = document.createElement('textarea');
        ta.className = 'md-editor';
        ta.value = savedContent;
        editorBox.appendChild(ta);

        var actions = document.createElement('div');
        actions.className = 'form-actions';
        var saveBtn = document.createElement('button');
        saveBtn.type = 'button';
        saveBtn.className = 'btn btn-primary';
        saveBtn.textContent = 'Save (Cmd/Ctrl+S)';
        var cancelBtn = document.createElement('button');
        cancelBtn.type = 'button';
        cancelBtn.className = 'btn';
        cancelBtn.textContent = 'Cancel';
        actions.appendChild(saveBtn);
        actions.appendChild(cancelBtn);
        editorBox.appendChild(actions);
        drawerBody.appendChild(editorBox);

        async function doSave() {
          clearFeedback(fb);
          saveBtn.disabled = true;
          try {
            var res = await postJson('/api/note/' + encodeURIComponent(noteName), {
              content: ta.value
            });
            savedContent = res.content;
            ta.value = savedContent;
            viewDiv.innerHTML = res.rendered_html;
            if (drawerSubtitle) {
              drawerSubtitle.textContent = 'Updated ' + res.modified + ' · ' + res.size + ' bytes';
            }
            editorBox.classList.add('hidden');
            viewDiv.classList.remove('hidden');
            editBtn.classList.remove('hidden');
            drawerSaveHandler = null;
            showFeedback(fb, 'Note saved.', false);
          } catch (err) {
            showFeedback(fb, err.message, true);
          } finally {
            saveBtn.disabled = false;
          }
        }

        editBtn.addEventListener('click', function () {
          clearFeedback(fb);
          ta.value = savedContent;
          viewDiv.classList.add('hidden');
          editorBox.classList.remove('hidden');
          editBtn.classList.add('hidden');
          drawerSaveHandler = doSave;
          ta.focus();
        });
        cancelBtn.addEventListener('click', function () {
          clearFeedback(fb);
          ta.value = savedContent;
          editorBox.classList.add('hidden');
          viewDiv.classList.remove('hidden');
          editBtn.classList.remove('hidden');
          drawerSaveHandler = null;
        });
        saveBtn.addEventListener('click', doSave);
      }
    } catch (err) {
      clearChildren(drawerBody);
      var errEl = document.createElement('div');
      errEl.className = 'feedback feedback-error';
      errEl.textContent = err.message;
      drawerBody.appendChild(errEl);
    }
  }

  // 3. Meeting note editor drawer
  function renderMeetingEditorIntoDrawer(data) {
    var noteName = data.name;
    if (drawerTitle) drawerTitle.textContent = noteName;
    if (drawerSubtitle) {
      drawerSubtitle.textContent = 'Meeting note · Updated ' + (data.modified || '') + ' · ' + (data.size || 0) + ' bytes';
    }
    clearChildren(drawerActions);
    clearChildren(drawerBody);

    var fb = document.createElement('div');
    fb.className = 'feedback hidden';
    drawerBody.appendChild(fb);

    var modeTabs = document.createElement('div');
    modeTabs.className = 'mode-tabs';
    var writeTab = document.createElement('button');
    writeTab.type = 'button';
    writeTab.className = 'mode-tab active';
    writeTab.textContent = 'Write';
    var previewTab = document.createElement('button');
    previewTab.type = 'button';
    previewTab.className = 'mode-tab';
    previewTab.textContent = 'Preview';
    modeTabs.appendChild(writeTab);
    modeTabs.appendChild(previewTab);

    var previewPane = document.createElement('div');
    previewPane.innerHTML = data.rendered_html || '';

    if (isReadOnly()) {
      drawerBody.appendChild(previewPane);
      return;
    }

    var delMeetingBtn = document.createElement('button');
    delMeetingBtn.type = 'button';
    delMeetingBtn.className = 'btn btn-icon btn-danger';
    delMeetingBtn.title = 'Delete meeting note';
    delMeetingBtn.setAttribute('aria-label', 'Delete meeting note');
    setIconContent(delMeetingBtn, 'trash', 14);
    delMeetingBtn.addEventListener('click', function () {
      deleteNoteWithConfirm(noteName, true, { triggerBtn: delMeetingBtn, feedbackEl: fb });
    });
    drawerActions.appendChild(delMeetingBtn);

    drawerBody.appendChild(modeTabs);

    var writePane = document.createElement('div');
    var ta = document.createElement('textarea');
    ta.className = 'md-editor';
    ta.placeholder = 'Start typing meeting notes...';
    ta.value = (typeof data.body === 'string') ? data.body : '';
    writePane.appendChild(ta);

    var actions = document.createElement('div');
    actions.className = 'form-actions';
    var saveBtn = document.createElement('button');
    saveBtn.type = 'button';
    saveBtn.className = 'btn btn-primary';
    saveBtn.textContent = 'Save note (Cmd/Ctrl+S)';
    actions.appendChild(saveBtn);
    writePane.appendChild(actions);

    previewPane.classList.add('hidden');
    drawerBody.appendChild(writePane);
    drawerBody.appendChild(previewPane);

    async function saveMeetingNote() {
      clearFeedback(fb);
      saveBtn.disabled = true;
      try {
        var res = await postJson('/api/meetings/save', {
          name: noteName,
          body: ta.value
        });
        ta.value = (typeof res.body === 'string') ? res.body : '';
        previewPane.innerHTML = res.rendered_html || '';
        if (drawerSubtitle) {
          drawerSubtitle.textContent = 'Meeting note · Updated ' + res.modified + ' · ' + res.size + ' bytes';
        }
        showFeedback(fb, 'Meeting note saved.', false);
      } catch (err) {
        showFeedback(fb, err.message, true);
      } finally {
        saveBtn.disabled = false;
      }
    }

    drawerSaveHandler = saveMeetingNote;
    saveBtn.addEventListener('click', saveMeetingNote);

    writeTab.addEventListener('click', function () {
      writeTab.classList.add('active');
      previewTab.classList.remove('active');
      writePane.classList.remove('hidden');
      previewPane.classList.add('hidden');
      ta.focus();
    });

    previewTab.addEventListener('click', async function () {
      writeTab.classList.remove('active');
      previewTab.classList.add('active');
      writePane.classList.add('hidden');
      previewPane.classList.remove('hidden');
      try {
        var res = await postJson('/api/markdown/preview', { content: ta.value });
        previewPane.innerHTML = res.rendered_html || '';
      } catch (err) {
        showFeedback(fb, err.message, true);
      }
    });

    ta.focus();
  }

  async function openMeetingNoteByName(name) {
    openDrawer(name, 'Loading meeting note...');
    var loading = document.createElement('div');
    loading.className = 'empty-state';
    loading.textContent = 'Loading meeting note...';
    drawerBody.appendChild(loading);
    try {
      var data = await getJson('/api/meetings/' + encodeURIComponent(name));
      renderMeetingEditorIntoDrawer(data);
    } catch (err) {
      clearChildren(drawerBody);
      var fb = document.createElement('div');
      fb.className = 'feedback feedback-error';
      fb.textContent = err.message;
      drawerBody.appendChild(fb);
    }
  }

  async function openOrCreateMeetingForEvent(btn) {
    var existing = btn.dataset.noteName || '';
    if (existing) {
      openMeetingNoteByName(existing);
      return;
    }
    if (isReadOnly()) return;
    var title = btn.dataset.title || 'Meeting';
    openDrawer(title, 'Creating meeting note...');
    var loading = document.createElement('div');
    loading.className = 'empty-state';
    loading.textContent = 'Preparing meeting note...';
    drawerBody.appendChild(loading);
    try {
      var attendees = [];
      try {
        attendees = JSON.parse(btn.dataset.attendees || '[]');
      } catch (_err) {
        attendees = [];
      }
      var data = await postJson('/api/meetings/save', {
        event_id: btn.dataset.eventId || '',
        calendar_id: btn.dataset.calendarId || 'primary',
        title: title,
        start: btn.dataset.start || '',
        date: btn.dataset.date || '',
        attendees: attendees
      });
      btn.dataset.noteName = data.name;
      btn.textContent = 'Open note';
      renderMeetingEditorIntoDrawer(data);
    } catch (err) {
      clearChildren(drawerBody);
      var fb = document.createElement('div');
      fb.className = 'feedback feedback-error';
      fb.textContent = err.message;
      drawerBody.appendChild(fb);
    }
  }

  function openNewMeetingNoteDrawer() {
    if (isReadOnly()) return;
    openDrawer('New meeting note', 'Creates a file in memory/private/meetings/');
    var fb = document.createElement('div');
    fb.className = 'feedback hidden';
    drawerBody.appendChild(fb);

    var form = document.createElement('form');
    var grid = document.createElement('div');
    grid.className = 'form-grid';

    function makeField(labelText, name, placeholder, required, full) {
      var wrap = document.createElement('div');
      wrap.className = 'form-field' + (full ? ' full' : '');
      var lbl = document.createElement('label');
      lbl.textContent = labelText;
      var inp = document.createElement('input');
      inp.type = 'text';
      inp.name = name;
      inp.placeholder = placeholder || '';
      if (required) inp.required = true;
      wrap.appendChild(lbl);
      wrap.appendChild(inp);
      grid.appendChild(wrap);
      return inp;
    }

    var titleInp = makeField('Meeting title', 'title', 'Weekly sync', true, true);
    var dateInp = makeField('Date', 'date', 'YYYY-MM-DD (blank for today)', false, false);
    var attendeesInp = makeField('Attendees', 'attendees', 'Comma-separated names', false, false);
    form.appendChild(grid);

    var actions = document.createElement('div');
    actions.className = 'form-actions';
    var submitBtn = document.createElement('button');
    submitBtn.type = 'submit';
    submitBtn.className = 'btn btn-primary';
    submitBtn.textContent = 'Create meeting note';
    actions.appendChild(submitBtn);
    form.appendChild(actions);
    drawerBody.appendChild(form);

    form.addEventListener('submit', async function (ev) {
      ev.preventDefault();
      clearFeedback(fb);
      submitBtn.disabled = true;
      try {
        var att = attendeesInp.value
          .split(',')
          .map(function (s) { return s.trim(); })
          .filter(Boolean);
        var data = await postJson('/api/meetings/save', {
          title: titleInp.value.trim(),
          date: dateInp.value.trim(),
          attendees: att
        });
        renderMeetingEditorIntoDrawer(data);
      } catch (err) {
        showFeedback(fb, err.message, true);
        submitBtn.disabled = false;
      }
    });
    titleInp.focus();
  }

  // 4. Commitment add & edit + audit history drawer
  function openAddCommitmentDrawer() {
    if (isReadOnly()) return;
    openDrawer('Add commitment', 'Writes to .staff/staff.sqlite3 with audit event');
    var fb = document.createElement('div');
    fb.className = 'feedback hidden';
    drawerBody.appendChild(fb);

    var form = document.createElement('form');
    var grid = document.createElement('div');
    grid.className = 'form-grid';

    function field(labelText, name, type, placeholder, required, full, options) {
      var wrap = document.createElement('div');
      wrap.className = 'form-field' + (full ? ' full' : '');
      var lbl = document.createElement('label');
      lbl.textContent = labelText;
      var ctrl;
      if (type === 'select') {
        ctrl = document.createElement('select');
        options.forEach(function (optVal) {
          var o = document.createElement('option');
          o.value = optVal;
          o.textContent = optVal;
          ctrl.appendChild(o);
        });
      } else {
        ctrl = document.createElement('input');
        ctrl.type = 'text';
        ctrl.placeholder = placeholder || '';
      }
      ctrl.name = name;
      if (required) ctrl.required = true;
      wrap.appendChild(lbl);
      wrap.appendChild(ctrl);
      grid.appendChild(wrap);
      return ctrl;
    }

    var keyInp = field('Key slug', 'key', 'text', 'project-review', true, false);
    field('Owner', 'owner', 'text', 'Bryan', true, false);
    field('Status', 'status', 'select', '', false, false, ['open', 'decision', 'waiting']);
    field('Action', 'action', 'text', 'Describe the commitment', true, true);
    field('Confirmed due', 'due', 'text', 'YYYY-MM-DD', false, false);
    field('Internal review', 'review_on', 'text', 'YYYY-MM-DD', false, false);
    field('Source', 'source', 'text', 'meeting note', true, false);
    form.appendChild(grid);

    var actions = document.createElement('div');
    actions.className = 'form-actions';
    var submitBtn = document.createElement('button');
    submitBtn.type = 'submit';
    submitBtn.className = 'btn btn-primary';
    submitBtn.textContent = 'Add commitment';
    actions.appendChild(submitBtn);
    form.appendChild(actions);
    drawerBody.appendChild(form);

    form.addEventListener('submit', async function (ev) {
      ev.preventDefault();
      clearFeedback(fb);
      submitBtn.disabled = true;
      try {
        var fd = new FormData(form);
        await postJson('/api/commitments/add', {
          key: fd.get('key') || '',
          action: fd.get('action') || '',
          owner: fd.get('owner') || '',
          status: fd.get('status') || 'open',
          due: fd.get('due') || '',
          review_on: fd.get('review_on') || '',
          source: fd.get('source') || ''
        });
        window.location.reload();
      } catch (err) {
        showFeedback(fb, err.message, true);
        submitBtn.disabled = false;
      }
    });
    keyInp.focus();
  }

  async function openCommitmentDrawer(key) {
    openDrawer(key, 'Commitment details and audit history');
    addDrawerHeaderLink('Open full page', '/item/' + encodeURIComponent(key), false);
    var loading = document.createElement('div');
    loading.className = 'empty-state';
    loading.textContent = 'Loading commitment...';
    drawerBody.appendChild(loading);
    try {
      var data = await getJson('/api/item/' + encodeURIComponent(key));
      var item = data.item;
      var events = data.events || [];
      clearChildren(drawerBody);

      var fb = document.createElement('div');
      fb.className = 'feedback hidden';
      drawerBody.appendChild(fb);

      if (item && !isReadOnly()) {
        var form = document.createElement('form');
        var grid = document.createElement('div');
        grid.className = 'form-grid';

        function field(labelText, name, val, type, full, options) {
          var wrap = document.createElement('div');
          wrap.className = 'form-field' + (full ? ' full' : '');
          var lbl = document.createElement('label');
          lbl.textContent = labelText;
          var ctrl;
          if (type === 'select') {
            ctrl = document.createElement('select');
            options.forEach(function (optVal) {
              var o = document.createElement('option');
              o.value = optVal;
              o.textContent = optVal;
              if (optVal === val) o.selected = true;
              ctrl.appendChild(o);
            });
          } else {
            ctrl = document.createElement('input');
            ctrl.type = 'text';
            ctrl.value = val || '';
          }
          ctrl.name = name;
          wrap.appendChild(lbl);
          wrap.appendChild(ctrl);
          grid.appendChild(wrap);
          return ctrl;
        }

        field('Action', 'action', item.action, 'text', true);
        field('Owner', 'owner', item.owner, 'text', false);
        field('Status', 'status', item.status, 'select', false, ['decision', 'open', 'waiting', 'done', 'dropped']);
        field('Confirmed due', 'due', item.due || '', 'text', false);
        field('Internal review', 'review_on', item.review_on || '', 'text', false);
        field('Source', 'source', item.source, 'text', false);
        field('Reason', 'reason', '', 'text', true);
        form.appendChild(grid);

        var actions = document.createElement('div');
        actions.className = 'form-actions';
        var saveBtn = document.createElement('button');
        saveBtn.type = 'submit';
        saveBtn.className = 'btn btn-primary';
        saveBtn.textContent = 'Save changes';
        actions.appendChild(saveBtn);

        if (item.status !== 'done' && item.status !== 'dropped') {
          var doneBtn = document.createElement('button');
          doneBtn.type = 'button';
          doneBtn.className = 'btn';
          doneBtn.textContent = 'Mark done';
          doneBtn.addEventListener('click', async function () {
            doneBtn.disabled = true;
            try {
              await postJson('/api/commitments/update', {
                key: item.key,
                status: 'done',
                reason: 'Marked done via dashboard'
              });
              window.location.reload();
            } catch (err) {
              showFeedback(fb, err.message, true);
              doneBtn.disabled = false;
            }
          });
          actions.appendChild(doneBtn);
        }
        form.appendChild(actions);
        drawerBody.appendChild(form);

        form.addEventListener('submit', async function (ev) {
          ev.preventDefault();
          clearFeedback(fb);
          saveBtn.disabled = true;
          try {
            var fd = new FormData(form);
            await postJson('/api/commitments/update', {
              key: item.key,
              action: fd.get('action') || '',
              owner: fd.get('owner') || '',
              status: fd.get('status') || '',
              due: fd.get('due') || '',
              review_on: fd.get('review_on') || '',
              source: fd.get('source') || '',
              reason: fd.get('reason') || ''
            });
            window.location.reload();
          } catch (err) {
            showFeedback(fb, err.message, true);
            saveBtn.disabled = false;
          }
        });
      } else if (item) {
        var meta = document.createElement('div');
        meta.className = 'detail-grid';
        [
          ['Status', item.status],
          ['Owner', item.owner],
          ['Confirmed due', item.due || 'Not set'],
          ['Internal review', item.review_on || 'Not set'],
          ['Source', item.source]
        ].forEach(function (pair) {
          var box = document.createElement('div');
          box.className = 'detail-field';
          var l = document.createElement('div');
          l.className = 'label';
          l.textContent = pair[0];
          var v = document.createElement('div');
          v.className = 'value';
          v.textContent = pair[1] || '';
          box.appendChild(l);
          box.appendChild(v);
          meta.appendChild(box);
        });
        var actP = document.createElement('p');
        actP.textContent = item.action || '';
        drawerBody.appendChild(actP);
        drawerBody.appendChild(meta);
      }

      var h = document.createElement('h3');
      h.className = 'group-title';
      h.textContent = 'Audit history (' + events.length + ')';
      drawerBody.appendChild(h);

      if (!events.length) {
        var empty = document.createElement('div');
        empty.className = 'empty-state';
        empty.textContent = 'No audit history events recorded.';
        drawerBody.appendChild(empty);
      } else {
        var wrap = document.createElement('div');
        wrap.className = 'table-wrap';
        var tbl = document.createElement('table');
        var thead = document.createElement('thead');
        var hr = document.createElement('tr');
        ['Event', 'Reason', 'Status', 'Owner', 'Due', 'Review', 'Updated'].forEach(function (col) {
          var th = document.createElement('th');
          th.textContent = col;
          hr.appendChild(th);
        });
        thead.appendChild(hr);
        tbl.appendChild(thead);

        var tbody = document.createElement('tbody');
        events.forEach(function (ev) {
          var snap = ev.snapshot || {};
          var tr = document.createElement('tr');
          [
            '#' + ev.id,
            ev.reason || '',
            snap.status || '',
            snap.owner || '',
            snap.due || 'Not set',
            snap.review_on || 'Not set',
            ev.updated_formatted || snap.updated || ''
          ].forEach(function (val) {
            var td = document.createElement('td');
            td.textContent = String(val);
            tr.appendChild(td);
          });
          tbody.appendChild(tr);
        });
        tbl.appendChild(tbody);
        wrap.appendChild(tbl);
        drawerBody.appendChild(wrap);
      }
    } catch (err) {
      clearChildren(drawerBody);
      var errEl = document.createElement('div');
      errEl.className = 'feedback feedback-error';
      errEl.textContent = err.message;
      drawerBody.appendChild(errEl);
    }
  }

  // 5. Ticket detail drawer
  async function openJobDrawer(ticket) {
    openDrawer(ticket, 'Assignment ticket');
    addDrawerHeaderLink('Open full page', '/job/' + encodeURIComponent(ticket), false);
    var loading = document.createElement('div');
    loading.className = 'empty-state';
    loading.textContent = 'Loading ticket...';
    drawerBody.appendChild(loading);
    try {
      var data = await getJson('/api/job/' + encodeURIComponent(ticket));
      var job = data.job;
      clearChildren(drawerBody);

      var grid = document.createElement('div');
      grid.className = 'detail-grid';
      [
        ['Role', job.role],
        ['State', job.state],
        ['Thread ID', job.thread],
        ['Run ID', job.run || 'Not set'],
        ['Updated', data.updated_formatted || job.updated || '']
      ].forEach(function (pair) {
        var box = document.createElement('div');
        box.className = 'detail-field';
        var l = document.createElement('div');
        l.className = 'label';
        l.textContent = pair[0];
        var v = document.createElement('div');
        v.className = 'value mono';
        v.textContent = pair[1] || '';
        box.appendChild(l);
        box.appendChild(v);
        grid.appendChild(box);
      });
      drawerBody.appendChild(grid);

      var bh = document.createElement('h3');
      bh.className = 'group-title';
      bh.textContent = 'Brief';
      drawerBody.appendChild(bh);

      var bpre = document.createElement('pre');
      bpre.className = 'pre-text';
      bpre.textContent = job.brief || '';
      drawerBody.appendChild(bpre);

      var rh = document.createElement('h3');
      rh.className = 'group-title';
      rh.textContent = 'Reply';
      drawerBody.appendChild(rh);

      var rbox = document.createElement('div');
      if (data.reply_html) {
        rbox.innerHTML = data.reply_html;
      } else {
        rbox.className = 'empty-state';
        rbox.textContent = 'No reply recorded yet.';
      }
      drawerBody.appendChild(rbox);
    } catch (err) {
      clearChildren(drawerBody);
      var errEl = document.createElement('div');
      errEl.className = 'feedback feedback-error';
      errEl.textContent = err.message;
      drawerBody.appendChild(errEl);
    }
  }

  async function deleteNoteWithConfirm(name, isMeeting, opts) {
    if (isReadOnly() || !name) return;
    var options = opts || {};
    var label = isMeeting ? 'meeting note' : 'note';
    if (!window.confirm('Delete ' + label + ' "' + name + '"? This cannot be undone.')) {
      return;
    }
    var btn = options.triggerBtn || null;
    if (btn) btn.disabled = true;
    try {
      var endpoint = isMeeting ? '/api/meetings/delete' : '/api/note/delete';
      await postJson(endpoint, { name: name });
      if (options.redirectHome) {
        window.location.href = '/';
      } else {
        window.location.reload();
      }
    } catch (err) {
      if (btn) btn.disabled = false;
      var fb = options.feedbackEl || document.getElementById('commitments-feedback');
      showFeedback(fb, err.message, true);
    }
  }

  // Global delegated click handlers (file previews, drawer links, commitment actions, meetings)
  document.addEventListener('click', function (ev) {
    if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey || ev.button !== 0) {
      return;
    }

    var fileLink = ev.target.closest('a.file-link[data-preview-path]');
    if (fileLink && slideDrawer) {
      ev.preventDefault();
      openFilePreview(fileLink.dataset.previewPath, fileLink.dataset.previewLabel || fileLink.textContent);
      return;
    }

    var noteLink = ev.target.closest('a[href^="/note/"]');
    if (noteLink && slideDrawer && noteLink.dataset.fullPage !== 'true') {
      ev.preventDefault();
      var rawNote = noteLink.getAttribute('href').slice('/note/'.length);
      openNoteDrawer(decodeURIComponent(rawNote));
      return;
    }

    var itemLink = ev.target.closest('a[href^="/item/"]');
    if (itemLink && slideDrawer && itemLink.dataset.fullPage !== 'true') {
      ev.preventDefault();
      var rawKey = itemLink.getAttribute('href').slice('/item/'.length);
      openCommitmentDrawer(decodeURIComponent(rawKey));
      return;
    }

    var jobLink = ev.target.closest('a[href^="/job/"]');
    if (jobLink && slideDrawer && jobLink.dataset.fullPage !== 'true') {
      ev.preventDefault();
      var rawTicket = jobLink.getAttribute('href').slice('/job/'.length);
      openJobDrawer(decodeURIComponent(rawTicket));
      return;
    }

    var clickableRow = ev.target.closest('tr.clickable-row[data-key]');
    if (clickableRow && slideDrawer && !ev.target.closest('a, button, input, select, textarea')) {
      ev.preventDefault();
      openCommitmentDrawer(clickableRow.dataset.key || '');
      return;
    }

    var meetingNoteBtn = ev.target.closest('.js-open-meeting-note');
    if (meetingNoteBtn && slideDrawer) {
      ev.preventDefault();
      openMeetingNoteByName(meetingNoteBtn.dataset.meetingName || '');
      return;
    }

    var delNoteBtn = ev.target.closest('.js-delete-note');
    if (delNoteBtn) {
      ev.preventDefault();
      deleteNoteWithConfirm(delNoteBtn.dataset.noteName || '', false, { triggerBtn: delNoteBtn });
      return;
    }

    var delMeetingBtn = ev.target.closest('.js-delete-meeting-note');
    if (delMeetingBtn) {
      ev.preventDefault();
      deleteNoteWithConfirm(delMeetingBtn.dataset.meetingName || '', true, { triggerBtn: delMeetingBtn });
      return;
    }

    var calNoteBtn = ev.target.closest('.js-calendar-note');
    if (calNoteBtn && slideDrawer) {
      ev.preventDefault();
      openOrCreateMeetingForEvent(calNoteBtn);
      return;
    }

    var calDismissBtn = ev.target.closest('.js-dismiss-calendar-event');
    if (calDismissBtn) {
      ev.preventDefault();
      dismissCalendarEvent(calDismissBtn);
      return;
    }

    var calRestoreBtn = ev.target.closest('.js-restore-calendar-events');
    if (calRestoreBtn) {
      ev.preventDefault();
      restoreCalendarEvents(calRestoreBtn);
      return;
    }

    var editBtn = ev.target.closest('.js-edit-commitment');
    if (editBtn && slideDrawer) {
      ev.preventDefault();
      openCommitmentDrawer(editBtn.dataset.key || '');
      return;
    }

    var doneBtn = ev.target.closest('.js-mark-done');
    if (doneBtn) {
      ev.preventDefault();
      var key = doneBtn.dataset.key;
      if (!key) return;
      doneBtn.disabled = true;
      postJson('/api/commitments/update', {
        key: key,
        status: 'done',
        reason: 'Marked done via dashboard'
      }).then(function () {
        window.location.reload();
      }).catch(function (err) {
        doneBtn.disabled = false;
        var fb = document.getElementById('commitments-feedback');
        showFeedback(fb, err.message, true);
      });
      return;
    }

    var askBtn = ev.target.closest('.js-ask-chief');
    if (askBtn) {
      ev.preventDefault();
      var cKey = askBtn.dataset.key || '';
      var cAction = askBtn.dataset.action || '';
      focusChatRole('chief', 'Regarding commitment ' + cKey + ' (' + cAction + '): ');
      return;
    }

    var teamBtn = ev.target.closest('.js-focus-role');
    if (teamBtn) {
      ev.preventDefault();
      focusChatRole(teamBtn.dataset.role || '');
      return;
    }

    var syncBtn = ev.target.closest('.js-sync-calendar');
    if (syncBtn) {
      ev.preventDefault();
      syncCalendar(syncBtn);
      return;
    }

    var summaryCard = ev.target.closest('.js-summary-card');
    if (summaryCard) {
      ev.preventDefault();
      var targetView = summaryCard.dataset.targetView || '';
      var targetFilter = summaryCard.dataset.targetFilter || '';
      if (targetView) {
        activateView(targetView);
      }
      if (targetFilter) {
        setCommitmentFilter(targetFilter);
      }
      return;
    }

    var mobileChatBtn = ev.target.closest('.js-toggle-mobile-chat');
    if (mobileChatBtn) {
      ev.preventDefault();
      if (currentView === 'chat') {
        activateView(lastWorkspaceView || 'today');
      } else {
        activateView('chat');
      }
      return;
    }
  });

  // 6. Push notifications (ntfy.sh) settings drawer
  async function openNtfySettingsDrawer() {
    if (isReadOnly()) return;
    openDrawer('Push notifications', 'ntfy.sh');
    var loading = document.createElement('div');
    loading.className = 'empty-state';
    loading.textContent = 'Loading notification settings...';
    drawerBody.appendChild(loading);
    try {
      var cfg = await getJson('/api/ntfy');
      clearChildren(drawerBody);

      var fb = document.createElement('div');
      fb.className = 'feedback hidden';
      drawerBody.appendChild(fb);

      var intro = document.createElement('p');
      intro.className = 'panel-sub';
      intro.textContent = 'Subscribe to your private topic in the ntfy app on iOS, macOS, or web to receive push alerts for new staff replies, waiting threads, and 1-minute meeting reminders.';
      drawerBody.appendChild(intro);

      var form = document.createElement('form');
      form.className = 'form-grid';

      function makeCheckRow(name, labelText, checked) {
        var wrap = document.createElement('label');
        wrap.className = 'form-field full check-row';
        var inp = document.createElement('input');
        inp.type = 'checkbox';
        inp.name = name;
        inp.checked = Boolean(checked);
        var span = document.createElement('span');
        span.textContent = labelText;
        wrap.appendChild(inp);
        wrap.appendChild(span);
        return wrap;
      }

      function makeInputField(name, labelText, value, placeholder, full, type) {
        var wrap = document.createElement('div');
        wrap.className = full ? 'form-field full' : 'form-field';
        var lbl = document.createElement('label');
        lbl.textContent = labelText;
        var inp = document.createElement('input');
        inp.type = type || 'text';
        inp.name = name;
        inp.value = value || '';
        if (placeholder) inp.placeholder = placeholder;
        wrap.appendChild(lbl);
        wrap.appendChild(inp);
        return wrap;
      }

      form.appendChild(makeCheckRow('enabled', 'Enable ntfy.sh push notifications', cfg.enabled));
      form.appendChild(makeInputField('topic', 'Topic name', cfg.topic || '', 'e.g. bryan-staff-9f3a2c', true));
      form.appendChild(makeInputField('server_url', 'Server URL', cfg.server_url || 'https://ntfy.sh', 'https://ntfy.sh', true));
      form.appendChild(makeInputField(
        'token',
        cfg.has_token ? 'Access token (saved; enter to replace)' : 'Access token (optional)',
        '',
        cfg.has_token ? '•••••••• (unchanged if blank)' : 'tk_... (leave blank if public topic)',
        true,
        'password'
      ));
      form.appendChild(makeInputField(
        'dashboard_url',
        'Dashboard click URL (optional)',
        cfg.dashboard_url || '',
        window.location.origin,
        true
      ));
      form.appendChild(makeInputField(
        'roles',
        'Watched chat roles (comma-separated)',
        Array.isArray(cfg.roles) ? cfg.roles.join(', ') : 'chief',
        'chief',
        true
      ));
      form.appendChild(makeCheckRow('notify_replies', 'Push on new staff replies and waiting-for-input alerts', cfg.notify_replies !== false));
      form.appendChild(makeCheckRow('notify_meetings', 'Push 1 minute before scheduled meetings (with Join button)', cfg.notify_meetings !== false));

      var actions = document.createElement('div');
      actions.className = 'form-actions full';
      var saveBtn = document.createElement('button');
      saveBtn.type = 'submit';
      saveBtn.className = 'btn btn-primary';
      saveBtn.textContent = 'Save settings';
      var testBtn = document.createElement('button');
      testBtn.type = 'button';
      testBtn.className = 'btn';
      testBtn.textContent = 'Send test';
      actions.appendChild(saveBtn);
      actions.appendChild(testBtn);
      if (cfg.has_token) {
        var clearTokBtn = document.createElement('button');
        clearTokBtn.type = 'button';
        clearTokBtn.className = 'btn btn-danger';
        clearTokBtn.textContent = 'Clear token';
        clearTokBtn.addEventListener('click', async function () {
          clearFeedback(fb);
          clearTokBtn.disabled = true;
          try {
            await postJson('/api/ntfy', { clear_token: true });
            showFeedback(fb, 'Stored access token cleared.', false);
            clearTokBtn.remove();
          } catch (err) {
            showFeedback(fb, err.message, true);
            clearTokBtn.disabled = false;
          }
        });
        actions.appendChild(clearTokBtn);
      }
      form.appendChild(actions);
      drawerBody.appendChild(form);

      function collectPayload() {
        var p = {
          enabled: Boolean(form.elements.enabled.checked),
          topic: (form.elements.topic.value || '').trim(),
          server_url: (form.elements.server_url.value || '').trim() || 'https://ntfy.sh',
          dashboard_url: (form.elements.dashboard_url.value || '').trim(),
          roles: (form.elements.roles.value || 'chief').trim(),
          notify_replies: Boolean(form.elements.notify_replies.checked),
          notify_meetings: Boolean(form.elements.notify_meetings.checked)
        };
        var tok = (form.elements.token.value || '').trim();
        if (tok) p.token = tok;
        return p;
      }

      form.addEventListener('submit', async function (ev) {
        ev.preventDefault();
        clearFeedback(fb);
        saveBtn.disabled = true;
        try {
          var saved = await postJson('/api/ntfy', collectPayload());
          form.elements.token.value = '';
          var bellBtn = document.getElementById('rail-ntfy-btn');
          if (bellBtn) {
            bellBtn.classList.toggle('btn-accent-tint', Boolean(saved.enabled));
          }
          showFeedback(fb, saved.enabled ? 'ntfy.sh notifications enabled for ' + saved.topic + '.' : 'Settings saved (notifications disabled).', false);
        } catch (err) {
          showFeedback(fb, err.message, true);
        } finally {
          saveBtn.disabled = false;
        }
      });

      testBtn.addEventListener('click', async function () {
        clearFeedback(fb);
        testBtn.disabled = true;
        try {
          var res = await postJson('/api/ntfy/test', collectPayload());
          showFeedback(fb, res.message || 'Test notification sent.', false);
        } catch (err) {
          showFeedback(fb, err.message, true);
        } finally {
          testBtn.disabled = false;
        }
      });
    } catch (err) {
      clearChildren(drawerBody);
      var errEl = document.createElement('div');
      errEl.className = 'feedback feedback-error';
      errEl.textContent = err.message;
      drawerBody.appendChild(errEl);
    }
  }

  // Left-rail action buttons
  var railAddCommitment = document.getElementById('rail-add-commitment');
  if (railAddCommitment) {
    railAddCommitment.addEventListener('click', openAddCommitmentDrawer);
  }
  var railNewMeeting = document.getElementById('rail-new-meeting');
  if (railNewMeeting) {
    railNewMeeting.addEventListener('click', openNewMeetingNoteDrawer);
  }
  var railNtfyBtn = document.getElementById('rail-ntfy-btn');
  if (railNtfyBtn) {
    railNtfyBtn.addEventListener('click', openNtfySettingsDrawer);
  }

  // Commitments search + filter pills
  var filterPills = Array.prototype.slice.call(document.querySelectorAll('.js-commitment-filter'));
  var searchInput = document.getElementById('commitments-search');
  var activeFilter = 'active';

  function applyCommitmentFilter() {
    var q = searchInput ? searchInput.value.trim().toLowerCase() : '';
    var rows = document.querySelectorAll('#commitments-table-body tr[data-bucket]');
    rows.forEach(function (tr) {
      var bucket = tr.dataset.bucket || '';
      var urgent = tr.dataset.urgent === 'true';
      var hay = (tr.dataset.search || '').toLowerCase();
      var matchesBucket = (
        (activeFilter === 'active' && bucket !== 'closed') ||
        (activeFilter === 'needs_bryan' && bucket === 'needs_bryan') ||
        (activeFilter === 'waiting_external' && bucket === 'waiting_external') ||
        (activeFilter === 'urgent' && bucket !== 'closed' && urgent) ||
        (activeFilter === 'closed' && bucket === 'closed')
      );
      var matchesSearch = !q || hay.indexOf(q) !== -1;
      tr.classList.toggle('hidden', !(matchesBucket && matchesSearch));
    });
  }

  function setCommitmentFilter(filterName) {
    activeFilter = filterName || 'active';
    filterPills.forEach(function (p) {
      p.classList.toggle('active', (p.dataset.filter || 'active') === activeFilter);
    });
    if (searchInput) {
      searchInput.value = '';
    }
    applyCommitmentFilter();
  }

  filterPills.forEach(function (pill) {
    pill.addEventListener('click', function () {
      setCommitmentFilter(pill.dataset.filter || 'active');
    });
  });

  if (searchInput) {
    searchInput.addEventListener('input', applyCommitmentFilter);
  }

  // Calendar sync, dismiss, and restore handlers
  function getActiveCalendarFeedbackEl() {
    if (currentView === 'calendar') {
      return document.getElementById('calendar-feedback') || document.getElementById('today-calendar-feedback');
    }
    return document.getElementById('today-calendar-feedback') || document.getElementById('calendar-feedback');
  }

  function showCalendarUndoFeedback(title, dismissKey) {
    var fb = getActiveCalendarFeedbackEl();
    if (!fb) return;
    clearChildren(fb);
    fb.className = 'feedback feedback-ok';
    fb.classList.remove('hidden');
    var msg = document.createElement('span');
    msg.textContent = 'Dismissed "' + (title || 'event') + '". ';
    fb.appendChild(msg);
    var undoBtn = document.createElement('button');
    undoBtn.type = 'button';
    undoBtn.className = 'btn btn-sm btn-ghost';
    undoBtn.textContent = 'Undo';
    undoBtn.addEventListener('click', async function () {
      undoBtn.disabled = true;
      try {
        await postJson('/api/calendar/restore', { dismiss_key: dismissKey });
        window.location.reload();
      } catch (err) {
        showFeedback(fb, err.message, true);
      }
    });
    fb.appendChild(undoBtn);
  }

  async function dismissCalendarEvent(triggerBtn) {
    if (isReadOnly()) return;
    var dismissKey = triggerBtn.dataset.dismissKey || '';
    var eventId = triggerBtn.dataset.eventId || '';
    var title = triggerBtn.dataset.title || '';
    var start = triggerBtn.dataset.start || '';
    if (!dismissKey && !eventId && !title) return;
    triggerBtn.disabled = true;
    var fb = getActiveCalendarFeedbackEl();
    clearFeedback(fb);
    try {
      var data = await postJson('/api/calendar/dismiss', {
        dismiss_key: dismissKey,
        event_id: eventId,
        title: title,
        start: start
      });
      var keyToRemove = data.dismissed_key || dismissKey;
      document.querySelectorAll('.cal-event-row').forEach(function (row) {
        if (row.dataset.dismissKey === keyToRemove) {
          var group = row.closest('.cal-day-group');
          var cardBody = row.closest('.cal-card-body');
          row.remove();
          if (group && !group.querySelector('.cal-event-row')) {
            group.remove();
          }
          if (cardBody && !cardBody.querySelector('.cal-event-row')) {
            clearChildren(cardBody);
            var empty = document.createElement('div');
            empty.className = 'empty-state';
            empty.textContent = 'No upcoming meetings or reservations.';
            cardBody.appendChild(empty);
          }
        }
      });
      var countEl = document.getElementById('today-cal-count');
      if (countEl && Array.isArray(data.events)) {
        countEl.textContent = String(data.events.length);
      }
      var railCount = document.querySelector('.rail-tab[data-view="calendar"] .rail-count');
      if (railCount && Array.isArray(data.events)) {
        railCount.textContent = String(data.events.length);
      }
      showCalendarUndoFeedback(title, keyToRemove);
    } catch (err) {
      triggerBtn.disabled = false;
      showFeedback(fb, err.message, true);
    }
  }

  async function restoreCalendarEvents(triggerBtn) {
    if (isReadOnly()) return;
    triggerBtn.disabled = true;
    var fb = getActiveCalendarFeedbackEl();
    clearFeedback(fb);
    try {
      await postJson('/api/calendar/restore', { all: true });
      window.location.reload();
    } catch (err) {
      triggerBtn.disabled = false;
      showFeedback(fb, err.message, true);
    }
  }

  async function syncCalendar(triggerBtn) {
    if (isReadOnly()) return;
    var fb = getActiveCalendarFeedbackEl();
    clearFeedback(fb);
    var allSyncBtns = Array.prototype.slice.call(document.querySelectorAll('.js-sync-calendar'));
    allSyncBtns.forEach(function (b) {
      b.disabled = true;
      b.classList.add('is-spinning');
    });
    try {
      await postJson('/api/calendar/sync', {});
      window.location.reload();
    } catch (err) {
      showFeedback(fb, err.message, true);
      allSyncBtns.forEach(function (b) {
        b.disabled = false;
        b.classList.remove('is-spinning');
      });
    }
  }

  // Standalone /item/<key> inline edit form
  var editDrawer = document.getElementById('commitment-edit-drawer');
  var editForm = document.getElementById('edit-commitment-form');
  var editCancel = document.getElementById('edit-commitment-cancel');
  var editFeedback = document.getElementById('edit-commitment-feedback');
  var editTitle = document.getElementById('edit-commitment-title');

  if (editDrawer && editForm && !slideDrawer) {
    document.querySelectorAll('.js-edit-commitment').forEach(function (btn) {
      btn.addEventListener('click', function () {
        clearFeedback(editFeedback);
        var d = btn.dataset;
        editForm.elements.key.value = d.key || '';
        editForm.elements.action.value = d.action || '';
        editForm.elements.owner.value = d.owner || '';
        editForm.elements.status.value = d.status || 'open';
        editForm.elements.due.value = d.due || '';
        editForm.elements.review_on.value = d.reviewOn || '';
        editForm.elements.source.value = d.source || '';
        editForm.elements.reason.value = '';
        if (editTitle) editTitle.textContent = 'Edit ' + (d.key || '');
        editDrawer.classList.remove('hidden');
      });
    });
    if (editCancel) {
      editCancel.addEventListener('click', function () {
        editDrawer.classList.add('hidden');
        clearFeedback(editFeedback);
      });
    }
    editForm.addEventListener('submit', async function (ev) {
      ev.preventDefault();
      clearFeedback(editFeedback);
      var btn = editForm.querySelector('button[type="submit"]');
      if (btn) btn.disabled = true;
      try {
        var fd = new FormData(editForm);
        await postJson('/api/commitments/update', {
          key: fd.get('key') || '',
          action: fd.get('action') || '',
          owner: fd.get('owner') || '',
          status: fd.get('status') || '',
          due: fd.get('due') || '',
          review_on: fd.get('review_on') || '',
          source: fd.get('source') || '',
          reason: fd.get('reason') || ''
        });
        window.location.reload();
      } catch (err) {
        showFeedback(editFeedback, err.message, true);
        if (btn) btn.disabled = false;
      }
    });
  }

  // Priorities inline editor
  var prioEditBtn = document.getElementById('priorities-edit-btn');
  var prioView = document.getElementById('priorities-view');
  var prioEditor = document.getElementById('priorities-editor');
  var prioTextarea = document.getElementById('priorities-textarea');
  var prioSaveBtn = document.getElementById('priorities-save-btn');
  var prioCancelBtn = document.getElementById('priorities-cancel-btn');
  var prioFeedback = document.getElementById('priorities-feedback');
  var prioSaved = prioTextarea ? prioTextarea.value : '';

  if (prioEditBtn && prioView && prioEditor && prioTextarea) {
    prioEditBtn.addEventListener('click', function () {
      clearFeedback(prioFeedback);
      prioTextarea.value = prioSaved;
      prioView.classList.add('hidden');
      prioEditor.classList.remove('hidden');
      prioEditBtn.classList.add('hidden');
      prioTextarea.focus();
    });
    prioCancelBtn.addEventListener('click', function () {
      clearFeedback(prioFeedback);
      prioTextarea.value = prioSaved;
      prioEditor.classList.add('hidden');
      prioView.classList.remove('hidden');
      prioEditBtn.classList.remove('hidden');
    });
    prioSaveBtn.addEventListener('click', async function () {
      clearFeedback(prioFeedback);
      prioSaveBtn.disabled = true;
      try {
        var data = await postJson('/api/priorities', { content: prioTextarea.value });
        prioSaved = data.content;
        prioTextarea.value = prioSaved;
        prioView.innerHTML = data.rendered_html;
        prioEditor.classList.add('hidden');
        prioView.classList.remove('hidden');
        prioEditBtn.classList.remove('hidden');
        showFeedback(prioFeedback, 'Priorities saved.', false);
      } catch (err) {
        showFeedback(prioFeedback, err.message, true);
      } finally {
        prioSaveBtn.disabled = false;
      }
    });
  }

  // Standalone /note/<name> inline editor
  var noteEditBtn = document.getElementById('note-edit-btn');
  var noteDeleteBtn = document.getElementById('note-delete-btn');
  var noteView = document.getElementById('note-view');
  var noteEditor = document.getElementById('note-editor');
  var noteTextarea = document.getElementById('note-textarea');
  var noteSaveBtn = document.getElementById('note-save-btn');
  var noteCancelBtn = document.getElementById('note-cancel-btn');
  var noteFeedback = document.getElementById('note-feedback');
  var noteMeta = document.getElementById('note-meta');
  var noteSaved = noteTextarea ? noteTextarea.value : '';

  if (noteDeleteBtn) {
    noteDeleteBtn.addEventListener('click', function () {
      deleteNoteWithConfirm(noteDeleteBtn.dataset.noteName || '', false, {
        triggerBtn: noteDeleteBtn,
        feedbackEl: noteFeedback,
        redirectHome: true
      });
    });
  }

  if (noteEditBtn && noteView && noteEditor && noteTextarea) {
    var noteName = noteEditBtn.dataset.noteName || '';
    noteEditBtn.addEventListener('click', function () {
      clearFeedback(noteFeedback);
      noteTextarea.value = noteSaved;
      noteView.classList.add('hidden');
      noteEditor.classList.remove('hidden');
      noteEditBtn.classList.add('hidden');
      noteTextarea.focus();
    });
    noteCancelBtn.addEventListener('click', function () {
      clearFeedback(noteFeedback);
      noteTextarea.value = noteSaved;
      noteEditor.classList.add('hidden');
      noteView.classList.remove('hidden');
      noteEditBtn.classList.remove('hidden');
    });
    noteSaveBtn.addEventListener('click', async function () {
      clearFeedback(noteFeedback);
      noteSaveBtn.disabled = true;
      try {
        var data = await postJson('/api/note/' + encodeURIComponent(noteName), {
          content: noteTextarea.value
        });
        noteSaved = data.content;
        noteTextarea.value = noteSaved;
        noteView.innerHTML = data.rendered_html;
        if (noteMeta && data.modified !== undefined) {
          noteMeta.textContent = 'Updated ' + data.modified + ' · ' + data.size + ' bytes';
        }
        noteEditor.classList.add('hidden');
        noteView.classList.remove('hidden');
        noteEditBtn.classList.remove('hidden');
        showFeedback(noteFeedback, 'Note saved.', false);
      } catch (err) {
        showFeedback(noteFeedback, err.message, true);
      } finally {
        noteSaveBtn.disabled = false;
      }
    });
  }

  // Shared browser tab badge controller (unread messages, waiting threads, imminent meetings)
  var baseTitle = document.title || 'Staff dashboard';
  var badgeState = {
    unread: 0,
    waiting: false,
    meetingTitle: ''
  };

  function updateTabBadge() {
    var showBadge = badgeState.unread > 0 || badgeState.waiting || Boolean(badgeState.meetingTitle);
    if (badgeState.meetingTitle) {
      document.title = '(JOIN) ' + badgeState.meetingTitle + ' - ' + baseTitle;
    } else if (badgeState.unread > 0) {
      document.title = '(' + badgeState.unread + ') ' + baseTitle;
    } else if (badgeState.waiting) {
      document.title = '(!) ' + baseTitle;
    } else {
      document.title = baseTitle;
    }
    var svgLink = document.getElementById('favicon-svg');
    if (svgLink) {
      var nextSvg = showBadge ? '/favicon-unread.svg' : '/favicon.svg';
      if (svgLink.getAttribute('href') !== nextSvg) {
        svgLink.setAttribute('href', nextSvg);
      }
    }
    var pngLink = document.getElementById('favicon-png');
    if (pngLink) {
      var nextPng = showBadge ? '/favicon-unread.png' : '/favicon.png';
      if (pngLink.getAttribute('href') !== nextPng) {
        pngLink.setAttribute('href', nextPng);
      }
    }
    ['mobile-chat-badge', 'mobile-chat-fab-badge'].forEach(function (id) {
      var el = document.getElementById(id);
      if (!el) return;
      if (badgeState.unread > 0) {
        el.textContent = String(badgeState.unread);
        el.classList.remove('hidden');
      } else if (badgeState.waiting) {
        el.textContent = '!';
        el.classList.remove('hidden');
      } else {
        el.textContent = '0';
        el.classList.add('hidden');
      }
    });
  }

  // 1-minute-before-meeting reminder monitor
  var meetingAlertBanner = document.getElementById('meeting-alert-banner');
  if (meetingAlertBanner) {
    var cachedCalEvents = [];
    var alertedMeetings = {};
    var dismissedMeetings = {};

    function playMeetingChime() {
      try {
        var AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (!AudioCtx) return;
        var ctx = new AudioCtx();
        var now = ctx.currentTime;
        [660, 880].forEach(function (freq, idx) {
          var osc = ctx.createOscillator();
          var gain = ctx.createGain();
          osc.type = 'sine';
          osc.frequency.setValueAtTime(freq, now + idx * 0.16);
          gain.gain.setValueAtTime(0.08, now + idx * 0.16);
          gain.gain.exponentialRampToValueAtTime(0.001, now + idx * 0.16 + 0.25);
          osc.connect(gain);
          gain.connect(ctx.destination);
          osc.start(now + idx * 0.16);
          osc.stop(now + idx * 0.16 + 0.26);
        });
      } catch (_err) {
        // Ignore if browser blocks audio
      }
    }

    function meetingKey(ev) {
      return String(ev.event_id || ev.title || '') + '@' + String(ev.start || '');
    }

    function evaluateMeetingAlerts() {
      var nowMs = Date.now();
      var active = [];
      cachedCalEvents.forEach(function (ev) {
        if (!ev || ev.all_day || !ev.start) return;
        var startMs = Date.parse(ev.start);
        if (!isFinite(startMs)) return;
        var endMs = ev.end ? Date.parse(ev.end) : (startMs + 30 * 60 * 1000);
        if (!isFinite(endMs) || endMs <= startMs) endMs = startMs + 30 * 60 * 1000;
        var msUntil = startMs - nowMs;
        var msSince = nowMs - startMs;
        var maxAfter = Math.min(5 * 60 * 1000, endMs - startMs);
        if (msUntil <= 60 * 1000 && msSince <= maxAfter) {
          var key = meetingKey(ev);
          if (!dismissedMeetings[key]) {
            active.push({ ev: ev, key: key, msUntil: msUntil, msSince: msSince });
          }
        }
      });

      clearChildren(meetingAlertBanner);
      if (!active.length) {
        meetingAlertBanner.classList.add('hidden');
        if (badgeState.meetingTitle) {
          badgeState.meetingTitle = '';
          updateTabBadge();
        }
        return;
      }

      meetingAlertBanner.classList.remove('hidden');
      var newlyAlerted = false;
      active.forEach(function (item) {
        var ev = item.ev;
        if (!alertedMeetings[item.key]) {
          alertedMeetings[item.key] = true;
          newlyAlerted = true;
          if (typeof window.Notification !== 'undefined' && window.Notification.permission === 'granted') {
            try {
              new window.Notification('Meeting starting in 1 minute', {
                body: ev.title + (ev.video_url ? ' — click Join in Staff dashboard' : '')
              });
            } catch (_err) {
              // Ignore notification errors
            }
          }
        }

        var card = document.createElement('div');
        card.className = 'meeting-alert-item';

        var info = document.createElement('div');
        info.className = 'meeting-alert-info';

        var timing = '';
        if (item.msUntil > 5000) {
          timing = 'Starts in ' + Math.ceil(item.msUntil / 1000) + 's';
        } else if (item.msUntil > -30000) {
          timing = 'Starting now';
        } else {
          timing = 'Started ' + Math.max(1, Math.floor(item.msSince / 60000)) + 'm ago';
        }

        var titleEl = document.createElement('div');
        titleEl.className = 'meeting-alert-title';
        titleEl.textContent = timing + ': ' + (ev.title || 'Meeting');
        info.appendChild(titleEl);

        var bits = [];
        if (ev.time_label) bits.push(ev.time_label);
        if (ev.meeting_code) bits.push('ID ' + ev.meeting_code);
        if (ev.passcode) bits.push('Passcode ' + ev.passcode);
        if (ev.dial_in) bits.push('Dial-in ' + ev.dial_in);
        if (bits.length) {
          var sub = document.createElement('div');
          sub.className = 'meeting-alert-sub';
          sub.textContent = bits.join(' · ');
          info.appendChild(sub);
        }
        card.appendChild(info);

        var actions = document.createElement('div');
        actions.className = 'meeting-alert-actions';
        if (ev.video_url) {
          var joinA = document.createElement('a');
          joinA.className = 'btn btn-primary btn-sm cal-join-btn';
          joinA.href = ev.video_url;
          joinA.target = '_blank';
          joinA.rel = 'noopener noreferrer';
          var vLabel = ev.video_label || 'Join call';
          var shortLbl = vLabel.toLowerCase().indexOf('join ') === 0 ? vLabel.slice(5) : vLabel;
          joinA.title = vLabel;
          joinA.setAttribute('aria-label', vLabel);
          setIconContent(joinA, 'video', 14);
          var txtSpan = document.createElement('span');
          txtSpan.textContent = shortLbl;
          joinA.appendChild(txtSpan);
          actions.appendChild(joinA);
        }
        var dismissBtn = document.createElement('button');
        dismissBtn.type = 'button';
        dismissBtn.className = 'btn btn-icon';
        dismissBtn.title = 'Dismiss reminder';
        dismissBtn.setAttribute('aria-label', 'Dismiss reminder');
        setIconContent(dismissBtn, 'close', 14);
        dismissBtn.addEventListener('click', function () {
          dismissedMeetings[item.key] = true;
          evaluateMeetingAlerts();
        });
        actions.appendChild(dismissBtn);
        card.appendChild(actions);

        meetingAlertBanner.appendChild(card);
      });

      if (newlyAlerted) {
        playMeetingChime();
      }
      badgeState.meetingTitle = active[0].ev.title || 'Meeting';
      updateTabBadge();
    }

    async function refreshCalendarForAlerts() {
      try {
        var data = await getJson('/api/calendar');
        cachedCalEvents = Array.isArray(data.events) ? data.events : [];
        evaluateMeetingAlerts();
      } catch (_err) {
        // Ignore transient calendar poll errors
      }
    }

    refreshCalendarForAlerts();
    setInterval(evaluateMeetingAlerts, 10000);
    setInterval(refreshCalendarForAlerts, 300000);
  }

  // Persistent Right T3-backed Chat Pane
  var chatPanel = document.getElementById('chat');
  var focusChatRoleImpl = null;

  function focusChatRole(role, prefillText) {
    if (focusChatRoleImpl) {
      focusChatRoleImpl(role, prefillText);
    }
  }

  if (chatPanel) {
    var tabButtons = Array.prototype.slice.call(chatPanel.querySelectorAll('.chat-tab'));
    var chatTitle = document.getElementById('chat-title');
    var chatModel = document.getElementById('chat-model');
    var chatStatus = document.getElementById('chat-status');
    var chatMessages = document.getElementById('chat-messages');
    var chatFeedback = document.getElementById('chat-feedback');
    var chatRefresh = document.getElementById('chat-refresh-btn');
    var chatExpandBtn = document.getElementById('chat-expand-btn');
    var chatForm = document.getElementById('chat-form');
    var chatInput = document.getElementById('chat-input');
    var chatSendBtn = document.getElementById('chat-send-btn');
    var chatAttachmentsEl = document.getElementById('chat-attachments');
    var chatFileInput = document.getElementById('chat-file-input');
    var chatAttachBtn = document.getElementById('chat-attach-btn');
    var chatDropHint = document.getElementById('chat-drop-hint');

    var activeRole = chatPanel.dataset.defaultRole || '';
    var pendingAttachments = [];
    var uploadingCount = 0;
    var dragDepth = 0;
    var pollTimer = null;
    var summaryTimer = null;
    var tickTimer = null;
    var requestSeq = 0;
    var consecutiveChatErrors = 0;
    var wasDisconnected = false;
    var pendingByRole = {};
    var lastDataByRole = {};
    var lastMsgFingerprint = {};
    var lastAssistantKeyByRole = {};
    var waitingRoles = {};
    var unreadRoles = {};

    var SEEN_TURNS_STORAGE_KEY = 'staff.seenTurns.v1';
    var seenTurnsByRole = {};
    var hadStoredSeenTurns = false;
    try {
      var rawSeen = window.localStorage.getItem(SEEN_TURNS_STORAGE_KEY);
      if (rawSeen) {
        var parsedSeen = JSON.parse(rawSeen);
        if (parsedSeen && typeof parsedSeen === 'object') {
          seenTurnsByRole = parsedSeen;
          hadStoredSeenTurns = true;
        }
      }
    } catch (_err) {
      seenTurnsByRole = {};
    }

    function saveSeenTurns() {
      try {
        window.localStorage.setItem(SEEN_TURNS_STORAGE_KEY, JSON.stringify(seenTurnsByRole));
      } catch (_err) {
        // Ignore storage errors
      }
    }

    function markRoleSeen(role, key) {
      if (!role) return;
      if (key) {
        seenTurnsByRole[role] = key;
        lastAssistantKeyByRole[role] = key;
        saveSeenTurns();
      }
      if (unreadRoles[role]) {
        delete unreadRoles[role];
      }
      renderTabUnreadDots();
      syncChatBadgeState();
    }

    function renderTabUnreadDots() {
      tabButtons.forEach(function (btn) {
        var r = btn.dataset.role || '';
        var isUnread = Boolean(r && unreadRoles[r] && r !== activeRole);
        btn.classList.toggle('has-unread', isUnread);
        if (isUnread) {
          btn.title = (btn.textContent || r) + ' (new message)';
        } else {
          btn.removeAttribute('title');
        }
      });
    }

    function syncChatBadgeState() {
      var unreadTabCount = Object.keys(unreadRoles).filter(function (r) {
        return Boolean(unreadRoles[r]);
      }).length;
      badgeState.unread = unreadTabCount;
      badgeState.waiting = Object.keys(waitingRoles).some(function (r) {
        return Boolean(waitingRoles[r]);
      });
      updateTabBadge();
    }

    function clearUnreadBadge() {
      if (activeRole && lastAssistantKeyByRole[activeRole]) {
        seenTurnsByRole[activeRole] = lastAssistantKeyByRole[activeRole];
        saveSeenTurns();
      }
      if (activeRole && unreadRoles[activeRole]) {
        delete unreadRoles[activeRole];
      }
      renderTabUnreadDots();
      syncChatBadgeState();
    }

    function syncExpandButtonUI(expanded) {
      if (!chatExpandBtn) return;
      chatExpandBtn.setAttribute('aria-pressed', expanded ? 'true' : 'false');
      var lbl = expanded ? 'Restore split view' : 'Expand chat';
      chatExpandBtn.title = lbl;
      chatExpandBtn.setAttribute('aria-label', lbl);
      setIconContent(chatExpandBtn, expanded ? 'collapse' : 'expand', 14);
    }

    onChatExpandChange = function (expanded) {
      syncExpandButtonUI(expanded);
      if (expanded && chatInput && !isNarrowViewport()) {
        chatInput.focus();
      }
    };

    if (chatExpandBtn) {
      chatExpandBtn.addEventListener('click', function () {
        setChatExpanded(!chatExpanded);
      });
      try {
        if (window.sessionStorage.getItem('staff.chatExpanded') === '1' && !isNarrowViewport()) {
          setChatExpanded(true);
        } else {
          syncExpandButtonUI(false);
        }
      } catch (_err) {
        syncExpandButtonUI(false);
      }
    }

    function lastAssistantTurnKey(messages) {
      if (!messages || !messages.length) return '';
      var asstCount = 0;
      var lastAsst = null;
      for (var i = 0; i < messages.length; i++) {
        if (messages[i].role === 'assistant') {
          asstCount += 1;
          lastAsst = messages[i];
        }
      }
      if (!lastAsst) return '';
      if (lastAsst.runId !== undefined && lastAsst.runId !== null && String(lastAsst.runId) !== '') {
        return 'run:' + String(lastAsst.runId);
      }
      if (lastAsst.timestamp) {
        return 'ts:' + String(lastAsst.timestamp) + ':' + String((lastAsst.text || '').slice(0, 64));
      }
      return 'idx:' + String(asstCount) + ':' + String((lastAsst.text || '').slice(0, 80));
    }

    function updateWaitingThreadsBanner() {
      var banner = document.getElementById('waiting-threads-box');
      if (!banner) return;
      var roles = Object.keys(waitingRoles).filter(function (r) { return waitingRoles[r]; });
      clearChildren(banner);
      if (!roles.length) {
        banner.classList.add('hidden');
        return;
      }
      banner.classList.remove('hidden');
      roles.forEach(function (r) {
        var row = document.createElement('div');
        row.className = 'compact-row row-today';
        var main = document.createElement('div');
        main.className = 'compact-main';
        var l1 = document.createElement('div');
        l1.className = 'compact-line1';
        var badge = document.createElement('span');
        badge.className = 'badge badge-warn';
        badge.textContent = 'Thread waiting';
        l1.appendChild(badge);
        var txt = document.createElement('span');
        txt.className = 'compact-action';
        txt.textContent = waitingRoles[r] + ' is waiting for your input';
        l1.appendChild(txt);
        main.appendChild(l1);
        row.appendChild(main);

        var act = document.createElement('div');
        act.className = 'compact-actions';
        var openBtn = document.createElement('button');
        openBtn.type = 'button';
        openBtn.className = 'btn btn-icon';
        openBtn.title = 'Reply';
        openBtn.setAttribute('aria-label', 'Reply');
        setIconContent(openBtn, 'chat', 14);
        openBtn.addEventListener('click', function () { focusChatRole(r); });
        act.appendChild(openBtn);
        row.appendChild(act);
        banner.appendChild(row);
      });
    }

    function stopPolling() {
      if (pollTimer !== null) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
    }

    function schedulePoll(role, delayMs) {
      stopPolling();
      var effectiveDelay = (document.hidden && delayMs > 2000)
        ? Math.max(delayMs, 12000)
        : delayMs;
      pollTimer = setTimeout(function () {
        if (role !== activeRole) return;
        loadChat(role, true);
      }, effectiveDelay);
    }

    function stopTicker() {
      if (tickTimer !== null) {
        clearInterval(tickTimer);
        tickTimer = null;
      }
    }

    function statusClass(status) {
      if (status === 'running' || status === 'queued' || status === 'in_progress' || status === 'streaming' || status === 'sending' || status === 'working') {
        return 'badge-accent is-running';
      }
      if (status === 'completed' || status === 'idle') {
        return 'badge-ok';
      }
      if (status === 'waiting' || status === 'error') {
        return 'badge-warn';
      }
      return 'badge-neutral';
    }

    function setChatStatusBadge(label, statusKey, sinceMs) {
      if (!chatStatus) return;
      var cls = statusClass(statusKey);
      chatStatus.className = 'badge ' + cls;
      clearChildren(chatStatus);
      if (cls.indexOf('is-running') !== -1) {
        var dot = document.createElement('span');
        dot.className = 'pulse-dot';
        dot.setAttribute('aria-hidden', 'true');
        chatStatus.appendChild(dot);
      }
      chatStatus.appendChild(document.createTextNode(label));
      if (cls.indexOf('is-running') !== -1 && sinceMs) {
        var elapsed = document.createElement('span');
        elapsed.id = 'chat-working-elapsed';
        elapsed.className = 'mono tabular';
        elapsed.dataset.since = String(sinceMs);
        elapsed.textContent = formatElapsed(sinceMs);
        chatStatus.appendChild(elapsed);
        stopTicker();
        tickTimer = setInterval(updateWorkingElapsed, 1000);
      } else {
        stopTicker();
      }
    }

    function isRunningStatus(data) {
      if (!data) return false;
      var st = (data.status || '').toLowerCase();
      return Boolean(
        data.activeRunId ||
        st === 'running' ||
        st === 'queued' ||
        st === 'in_progress' ||
        st === 'streaming'
      );
    }

    function countAssistantMessages(messages) {
      if (!messages) return 0;
      var n = 0;
      for (var i = 0; i < messages.length; i++) {
        if (messages[i].role === 'assistant') n += 1;
      }
      return n;
    }

    function lastUserTextMatches(messages, pending) {
      if (!messages || !messages.length || !pending) return false;
      var needle = pending.matchToken || pending.text || '';
      if (!needle) return false;
      for (var i = messages.length - 1; i >= 0; i--) {
        if (messages[i].role === 'user') {
          return (messages[i].text || '').indexOf(needle) !== -1;
        }
      }
      return false;
    }

    function openUploadedImageDrawer(url, label) {
      if (!slideDrawer) {
        window.open(url, '_blank', 'noopener');
        return;
      }
      openDrawer(label || 'Image', 'Attached screenshot');
      addDrawerHeaderLink('Open image', url, true);
      var img = document.createElement('img');
      img.className = 'preview-image';
      img.src = url;
      img.alt = label || 'Attached screenshot';
      drawerBody.appendChild(img);
    }

    function renderAttachmentTray() {
      if (!chatAttachmentsEl) return;
      clearChildren(chatAttachmentsEl);
      if (!pendingAttachments.length && uploadingCount <= 0) {
        chatAttachmentsEl.classList.add('hidden');
        return;
      }
      chatAttachmentsEl.classList.remove('hidden');
      pendingAttachments.forEach(function (att, idx) {
        var chip = document.createElement('div');
        chip.className = 'chat-att-chip';
        var img = document.createElement('img');
        img.src = att.url;
        img.alt = att.original_name || att.name;
        chip.appendChild(img);
        var nameSpan = document.createElement('span');
        nameSpan.className = 'chat-att-name';
        nameSpan.textContent = att.original_name || att.name;
        chip.appendChild(nameSpan);
        var rmBtn = document.createElement('button');
        rmBtn.type = 'button';
        rmBtn.className = 'chat-att-remove';
        rmBtn.title = 'Remove image';
        rmBtn.setAttribute('aria-label', 'Remove image');
        setIconContent(rmBtn, 'close', 13);
        rmBtn.addEventListener('click', function () {
          pendingAttachments.splice(idx, 1);
          renderAttachmentTray();
        });
        chip.appendChild(rmBtn);
        chatAttachmentsEl.appendChild(chip);
      });
      if (uploadingCount > 0) {
        var up = document.createElement('div');
        up.className = 'chat-att-chip';
        up.textContent = 'Uploading image' + (uploadingCount > 1 ? 's' : '') + '...';
        chatAttachmentsEl.appendChild(up);
      }
    }

    function readFileAsDataUrl(file) {
      return new Promise(function (resolve, reject) {
        var reader = new FileReader();
        reader.onload = function () { resolve(String(reader.result || '')); };
        reader.onerror = function () { reject(new Error('Could not read dropped file.')); };
        reader.readAsDataURL(file);
      });
    }

    async function handleImageFiles(fileList) {
      if (isReadOnly() || !fileList || !fileList.length) return;
      var files = Array.prototype.slice.call(fileList).filter(function (f) {
        if (!f) return false;
        if (f.type && f.type.indexOf('image/') === 0) return true;
        return /\.(png|jpe?g|webp|gif)$/i.test(f.name || '');
      });
      if (!files.length) {
        showFeedback(chatFeedback, 'Drop or paste a PNG, JPEG, WebP, or GIF image.', true);
        return;
      }
      clearFeedback(chatFeedback);
      for (var i = 0; i < files.length; i++) {
        var file = files[i];
        if (pendingAttachments.length >= 6) {
          showFeedback(chatFeedback, 'Up to 6 images can be attached per message.', true);
          break;
        }
        if (file.size > 10 * 1024 * 1024) {
          showFeedback(chatFeedback, (file.name || 'Image') + ' exceeds the 10 MB limit.', true);
          continue;
        }
        uploadingCount += 1;
        renderAttachmentTray();
        try {
          var dataUrl = await readFileAsDataUrl(file);
          var uploaded = await postJson('/api/upload', {
            filename: file.name || 'screenshot.png',
            data_base64: dataUrl
          });
          pendingAttachments.push({
            name: uploaded.name,
            original_name: uploaded.original_name || file.name || uploaded.name,
            url: uploaded.url
          });
        } catch (err) {
          showFeedback(chatFeedback, err.message, true);
        } finally {
          uploadingCount = Math.max(0, uploadingCount - 1);
          renderAttachmentTray();
        }
      }
      if (chatInput) chatInput.focus();
    }

    function formatElapsed(sinceMs) {
      var secs = Math.max(0, Math.floor((Date.now() - sinceMs) / 1000));
      if (secs < 60) return secs + 's';
      var mins = Math.floor(secs / 60);
      var rem = secs % 60;
      return mins + 'm ' + (rem < 10 ? '0' : '') + rem + 's';
    }

    function updateWorkingElapsed() {
      var el = document.getElementById('chat-working-elapsed');
      if (!el) {
        stopTicker();
        return;
      }
      var since = Number(el.dataset.since || '0');
      if (since > 0) {
        el.textContent = formatElapsed(since);
      }
    }

    function renderMessages(messages, options) {
      if (!chatMessages) return;
      var opts = options || {};
      var forceScroll = Boolean(opts.forceScroll);
      var pending = opts.pending || null;
      var running = Boolean(opts.running);
      var roleTitle = opts.title || activeRole || 'Staff';

      var wasNearBottom = (
        forceScroll ||
        chatMessages.scrollHeight - chatMessages.scrollTop - chatMessages.clientHeight < 80
      );
      clearChildren(chatMessages);

      var hasServerMsgs = Boolean(messages && messages.length > 0);
      var showOptimisticUser = Boolean(pending && !lastUserTextMatches(messages, pending));

      if (!hasServerMsgs && !showOptimisticUser && !running) {
        var empty = document.createElement('div');
        empty.className = 'empty-state';
        empty.textContent = 'No messages in this thread yet.';
        chatMessages.appendChild(empty);
        stopTicker();
        return;
      }

      if (hasServerMsgs) {
        messages.forEach(function (msg) {
          var item = document.createElement('article');
          var roleKey = (msg.role === 'user') ? 'role-user' : 'role-assistant';
          item.className = 'chat-msg ' + roleKey;

          var head = document.createElement('div');
          head.className = 'chat-msg-head';

          var who = document.createElement('strong');
          if (msg.role === 'user') {
            who.textContent = 'Bryan';
          } else if (msg.role === 'assistant') {
            who.textContent = roleTitle;
          } else {
            who.textContent = msg.role || 'unknown';
          }
          head.appendChild(who);

          if (msg.timestamp) {
            var ts = document.createElement('span');
            ts.className = 'mono tabular';
            ts.textContent = msg.timestamp;
            head.appendChild(ts);
          }

          var body = document.createElement('div');
          body.className = 'chat-body';
          body.innerHTML = msg.rendered_html || '';

          item.appendChild(head);
          if (msg.rendered_html) {
            item.appendChild(body);
          }

          if (msg.attachments && msg.attachments.length) {
            var attRow = document.createElement('div');
            attRow.className = 'chat-msg-attachments';
            msg.attachments.forEach(function (att) {
              if (att.is_image && att.url) {
                var link = document.createElement('a');
                link.className = 'chat-att-link';
                link.href = att.url;
                link.target = '_blank';
                link.rel = 'noopener';
                link.addEventListener('click', function (ev) {
                  if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey || ev.button !== 0) return;
                  ev.preventDefault();
                  openUploadedImageDrawer(att.url, att.label);
                });
                var img = document.createElement('img');
                img.className = 'chat-att-thumb';
                img.src = att.url;
                img.alt = att.label || 'Attached screenshot';
                link.appendChild(img);
                attRow.appendChild(link);
              } else {
                var pill = document.createElement('span');
                pill.className = 'badge badge-neutral';
                pill.textContent = 'Attached image: ' + (att.label || 'image');
                attRow.appendChild(pill);
              }
            });
            item.appendChild(attRow);
          }

          if (msg.output_files && msg.output_files.length) {
            var filesRow = document.createElement('div');
            filesRow.className = 'chat-output-files';
            msg.output_files.forEach(function (f) {
              var a = document.createElement('a');
              a.className = 'file-link';
              a.href = f.raw_url;
              a.dataset.previewPath = f.path;
              a.dataset.previewLabel = f.label;
              a.target = '_blank';
              a.rel = 'noopener';
              setIconContent(a, 'paperclip', 12);
              var lbl = document.createElement('span');
              lbl.textContent = f.label;
              a.appendChild(lbl);
              filesRow.appendChild(a);
            });
            item.appendChild(filesRow);
          }

          chatMessages.appendChild(item);
        });
      }

      if (showOptimisticUser) {
        var optItem = document.createElement('article');
        optItem.className = 'chat-msg role-user';
        var optHead = document.createElement('div');
        optHead.className = 'chat-msg-head';
        var optWho = document.createElement('strong');
        optWho.textContent = 'Bryan';
        optHead.appendChild(optWho);
        var optTag = document.createElement('span');
        optTag.className = 'mono';
        optTag.textContent = pending.sending ? 'Sending...' : 'Received';
        optHead.appendChild(optTag);
        var optBody = document.createElement('div');
        optBody.className = 'chat-body';
        if (pending.text) {
          var optP = document.createElement('p');
          optP.textContent = pending.text;
          optBody.appendChild(optP);
        }
        optItem.appendChild(optHead);
        if (pending.text) {
          optItem.appendChild(optBody);
        }
        if (pending.attachments && pending.attachments.length) {
          var optAtts = document.createElement('div');
          optAtts.className = 'chat-msg-attachments';
          pending.attachments.forEach(function (att) {
            var link = document.createElement('a');
            link.className = 'chat-att-link';
            link.href = att.url;
            link.target = '_blank';
            link.rel = 'noopener';
            var img = document.createElement('img');
            img.className = 'chat-att-thumb';
            img.src = att.url;
            img.alt = att.original_name || att.name;
            link.appendChild(img);
            optAtts.appendChild(link);
          });
          optItem.appendChild(optAtts);
        }
        chatMessages.appendChild(optItem);
      }

      if (wasNearBottom) {
        chatMessages.scrollTop = chatMessages.scrollHeight;
      }
    }

    function isChatActivelyViewed() {
      return !document.hidden && document.hasFocus() && (!isNarrowViewport() || currentView === 'chat');
    }

    function reportChatInactive(role) {
      if (!role) return;
      try {
        fetch('/api/chat/' + encodeURIComponent(role) + '?presence=0', {
          method: 'GET',
          keepalive: true,
          headers: { 'Accept': 'application/json' }
        }).catch(function () {});
      } catch (_err) {
        // Ignore unload errors
      }
    }

    async function loadChat(role, keepScroll) {
      if (!role) return;
      stopPolling();
      var seq = ++requestSeq;
      if (!keepScroll) {
        clearFeedback(chatFeedback);
      }
      try {
        var activeFlag = isChatActivelyViewed() ? '1' : '0';
        var data = await getJson('/api/chat/' + encodeURIComponent(role) + '?messages=25&active=' + activeFlag);
        if (seq !== requestSeq || role !== activeRole) return;

        var recoveredFromDisconnect = wasDisconnected || consecutiveChatErrors > 0;
        consecutiveChatErrors = 0;
        wasDisconnected = false;
        clearFeedback(chatFeedback);

        var prevData = lastDataByRole[role] || null;
        var prevRunningSince = (prevData && prevData._runningSince) || null;
        var running = isRunningStatus(data);
        var pending = pendingByRole[role] || null;

        if (pending) {
          var asstCount = countAssistantMessages(data.messages);
          var hasReply = asstCount > pending.prevAssistantCount || (
            data.messages && data.messages.length > pending.prevTotalCount &&
            data.messages[data.messages.length - 1].role === 'assistant'
          );
          var agedOut = (Date.now() - pending.startedAt) > 15000;
          if (!running && (hasReply || agedOut)) {
            delete pendingByRole[role];
            pending = null;
            clearFeedback(chatFeedback);
          } else if (running) {
            pending.seenRunning = true;
          }
        }

        if (running) {
          data._runningSince = (pending && pending.startedAt) || prevRunningSince || Date.now();
        } else {
          data._runningSince = null;
        }
        lastDataByRole[role] = data;

        var title = data.title || role;
        waitingRoles[role] = data.waitingForInput ? title : '';
        updateWaitingThreadsBanner();

        if (chatTitle) chatTitle.textContent = title;
        if (chatModel) {
          var parts = [];
          if (data.providerInstanceId) parts.push(data.providerInstanceId);
          if (data.model) parts.push(data.model);
          chatModel.textContent = parts.length ? parts.join(' / ') : 'Default model';
        }
        if (data.waitingForInput) {
          setChatStatusBadge('waiting for input', 'waiting');
        } else if (running || pending) {
          var started = (pending && pending.startedAt) || data._runningSince || Date.now();
          setChatStatusBadge('working', 'working', started);
        } else {
          setChatStatusBadge(data.status || 'unknown', data.status);
        }

        var prevFingerprint = lastMsgFingerprint[role] || '';
        var nextMsgs = data.messages || [];
        var currentAsstKey = lastAssistantTurnKey(nextMsgs);
        if (!keepScroll) {
          lastAssistantKeyByRole[role] = currentAsstKey;
          if (currentAsstKey && (!document.hidden && (!isNarrowViewport() || currentView === 'chat'))) {
            seenTurnsByRole[role] = currentAsstKey;
            saveSeenTurns();
            delete unreadRoles[role];
          }
        } else if (!running || data.waitingForInput) {
          var prevSeenKey = seenTurnsByRole[role] || lastAssistantKeyByRole[role] || '';
          if (currentAsstKey && prevSeenKey && currentAsstKey !== prevSeenKey) {
            if (document.hidden || !document.hasFocus() || (isNarrowViewport() && currentView !== 'chat')) {
              unreadRoles[role] = true;
            } else {
              seenTurnsByRole[role] = currentAsstKey;
              saveSeenTurns();
              delete unreadRoles[role];
            }
          } else if (currentAsstKey && !seenTurnsByRole[role]) {
            seenTurnsByRole[role] = currentAsstKey;
            saveSeenTurns();
          }
          lastAssistantKeyByRole[role] = currentAsstKey;
        }
        renderTabUnreadDots();
        syncChatBadgeState();

        var lastMsg = nextMsgs.length ? nextMsgs[nextMsgs.length - 1] : null;
        var nextFingerprint = (
          String(nextMsgs.length) + '|' +
          (lastMsg ? (String(lastMsg.role || '') + ':' + String((lastMsg.text || '').length) + ':' + String(lastMsg.runId || '')) : '') +
          '|' + String(running) + '|' + String(Boolean(pending))
        );
        lastMsgFingerprint[role] = nextFingerprint;

        if (!keepScroll || nextFingerprint !== prevFingerprint) {
          renderMessages(nextMsgs, {
            forceScroll: !keepScroll || (nextFingerprint !== prevFingerprint && !running),
            pending: pending,
            running: running,
            title: title
          });
        }

        if (recoveredFromDisconnect) {
          pollChatSummary();
        }

        if (running || pending) {
          schedulePoll(role, 1500);
        } else {
          schedulePoll(role, 8000);
        }
      } catch (err) {
        if (seq !== requestSeq || role !== activeRole) return;
        consecutiveChatErrors += 1;
        var transient = isTransientNetworkError(err);
        if (transient) {
          wasDisconnected = true;
          setChatStatusBadge('reconnecting', 'waiting');
          if (consecutiveChatErrors >= 2) {
            var detail = (err && err.status === 503 && err.message) ? (' (' + err.message + ')') : '';
            showFeedback(chatFeedback, 'Connection paused' + detail + '. Reconnecting automatically...', 'warn');
          }
          var retryDelay = Math.min(15000, 1500 * Math.pow(2, Math.min(consecutiveChatErrors - 1, 3)));
          schedulePoll(role, retryDelay);
        } else {
          showFeedback(chatFeedback, err.message, true);
          setChatStatusBadge('unavailable', 'error');
          schedulePoll(role, 10000);
        }
      }
    }

    function stopSummaryPolling() {
      if (summaryTimer !== null) {
        clearTimeout(summaryTimer);
        summaryTimer = null;
      }
    }

    function scheduleSummaryPoll(delayMs) {
      stopSummaryPolling();
      var eff = document.hidden ? Math.max(delayMs, 45000) : delayMs;
      summaryTimer = setTimeout(function () {
        pollChatSummary();
      }, eff);
    }

    function isRecentIsoTimestamp(isoStr, maxAgeMs) {
      if (!isoStr) return false;
      var parsed = Date.parse(isoStr);
      if (!isFinite(parsed)) return false;
      var age = Date.now() - parsed;
      return age >= 0 && age <= maxAgeMs;
    }

    async function pollChatSummary() {
      stopSummaryPolling();
      try {
        var summary = await getJson('/api/chat/summary', { timeoutMs: 15000 });
        var rolesMap = (summary && summary.roles) || {};
        var changedSeen = false;
        Object.keys(rolesMap).forEach(function (r) {
          var info = rolesMap[r] || {};
          var key = String(info.last_assistant_key || '');
          var title = info.title || r;
          waitingRoles[r] = info.waitingForInput ? title : '';
          if (key) {
            lastAssistantKeyByRole[r] = key;
          }
          if (r === activeRole) {
            if (key && isChatActivelyViewed()) {
              if (seenTurnsByRole[r] !== key) {
                seenTurnsByRole[r] = key;
                changedSeen = true;
              }
              delete unreadRoles[r];
            }
            return;
          }
          if (!key || info.running) return;
          var stored = seenTurnsByRole[r];
          if (stored) {
            if (stored !== key) {
              unreadRoles[r] = true;
            } else {
              delete unreadRoles[r];
            }
          } else if (!hadStoredSeenTurns) {
            // On first-ever seed: surface a recent Daily Briefing (last 18h) as unread,
            // and seed older dormant specialist threads so stale history does not false-alert.
            if (r === 'briefings' && isRecentIsoTimestamp(info.last_assistant_at, 18 * 60 * 60 * 1000)) {
              unreadRoles[r] = true;
            } else {
              seenTurnsByRole[r] = key;
              changedSeen = true;
            }
          } else {
            // New role with a reply that was never seen before
            unreadRoles[r] = true;
          }
        });
        if (!hadStoredSeenTurns) {
          hadStoredSeenTurns = true;
          changedSeen = true;
        }
        if (changedSeen) {
          saveSeenTurns();
        }
        updateWaitingThreadsBanner();
        renderTabUnreadDots();
        syncChatBadgeState();
        scheduleSummaryPoll(25000);
      } catch (_err) {
        scheduleSummaryPoll(30000);
      }
    }

    onChatTabActivated = function () {
      clearUnreadBadge();
      if (chatMessages) {
        chatMessages.scrollTop = chatMessages.scrollHeight;
      }
      if (chatInput) {
        chatInput.focus();
      }
      if (activeRole) {
        loadChat(activeRole, true);
      }
    };

    onChatTabDeactivated = function () {
      if (activeRole) {
        reportChatInactive(activeRole);
      }
    };

    focusChatRoleImpl = function (role, prefillText) {
      var targetTab = tabButtons.find(function (b) { return b.dataset.role === role; });
      if (!targetTab) {
        return;
      }
      if (isNarrowViewport()) {
        activateView('chat');
      }
      activeRole = role;
      tabButtons.forEach(function (b) {
        b.classList.toggle('active', b === targetTab);
      });
      loadChat(activeRole, false);
      if (chatInput) {
        if (prefillText) {
          chatInput.value = prefillText;
        }
        chatInput.focus();
      }
    };

    function handleWakeOrReconnect() {
      if (document.hidden) return;
      consecutiveChatErrors = 0;
      if (!isNarrowViewport() || currentView === 'chat') {
        clearUnreadBadge();
      }
      if (activeRole) {
        loadChat(activeRole, true);
      }
      pollChatSummary();
    }

    document.addEventListener('visibilitychange', function () {
      if (document.hidden) {
        if (activeRole) {
          reportChatInactive(activeRole);
        }
        return;
      }
      handleWakeOrReconnect();
    });
    window.addEventListener('focus', handleWakeOrReconnect);
    window.addEventListener('online', handleWakeOrReconnect);
    window.addEventListener('pageshow', handleWakeOrReconnect);
    window.addEventListener('blur', function () {
      if (activeRole) {
        reportChatInactive(activeRole);
      }
    });
    window.addEventListener('pagehide', function () {
      if (activeRole) {
        reportChatInactive(activeRole);
      }
    });
    chatPanel.addEventListener('pointerdown', clearUnreadBadge);
    chatPanel.addEventListener('keydown', clearUnreadBadge);

    tabButtons.forEach(function (btn) {
      btn.addEventListener('click', function () {
        var role = btn.dataset.role || '';
        if (!role) return;
        activeRole = role;
        markRoleSeen(role, lastAssistantKeyByRole[role] || '');
        tabButtons.forEach(function (b) {
          b.classList.toggle('active', b === btn);
        });
        loadChat(activeRole, false);
        if (chatInput) {
          chatInput.focus();
        }
      });
    });

    if (chatRefresh) {
      chatRefresh.addEventListener('click', function () {
        consecutiveChatErrors = 0;
        clearUnreadBadge();
        loadChat(activeRole, false);
        pollChatSummary();
      });
    }

    if (chatForm && chatInput) {
      if (chatAttachBtn && chatFileInput) {
        chatAttachBtn.addEventListener('click', function () {
          chatFileInput.click();
        });
        chatFileInput.addEventListener('change', function () {
          if (chatFileInput.files && chatFileInput.files.length) {
            handleImageFiles(chatFileInput.files);
            chatFileInput.value = '';
          }
        });
      }

      function hasDraggedFiles(ev) {
        var dt = ev.dataTransfer;
        if (!dt) return false;
        if (dt.types) {
          for (var i = 0; i < dt.types.length; i++) {
            if (dt.types[i] === 'Files') return true;
          }
        }
        return Boolean(dt.files && dt.files.length);
      }

      chatPanel.addEventListener('dragenter', function (ev) {
        if (!hasDraggedFiles(ev)) return;
        ev.preventDefault();
        dragDepth += 1;
        chatPanel.classList.add('is-dragover');
        if (chatDropHint) chatDropHint.classList.remove('hidden');
      });

      chatPanel.addEventListener('dragover', function (ev) {
        if (!hasDraggedFiles(ev)) return;
        ev.preventDefault();
        if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'copy';
      });

      chatPanel.addEventListener('dragleave', function (ev) {
        if (!hasDraggedFiles(ev)) return;
        dragDepth = Math.max(0, dragDepth - 1);
        if (dragDepth === 0) {
          chatPanel.classList.remove('is-dragover');
          if (chatDropHint) chatDropHint.classList.add('hidden');
        }
      });

      chatPanel.addEventListener('drop', function (ev) {
        if (!hasDraggedFiles(ev)) return;
        ev.preventDefault();
        dragDepth = 0;
        chatPanel.classList.remove('is-dragover');
        if (chatDropHint) chatDropHint.classList.add('hidden');
        if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length) {
          handleImageFiles(ev.dataTransfer.files);
        }
      });

      chatPanel.addEventListener('paste', function (ev) {
        var cd = ev.clipboardData;
        if (!cd || !cd.items) return;
        var pastedImages = [];
        for (var i = 0; i < cd.items.length; i++) {
          var item = cd.items[i];
          if (item.kind === 'file' && item.type && item.type.indexOf('image/') === 0) {
            var f = item.getAsFile();
            if (f) pastedImages.push(f);
          }
        }
        if (pastedImages.length) {
          ev.preventDefault();
          handleImageFiles(pastedImages);
        }
      });

      chatInput.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
          ev.preventDefault();
          chatForm.requestSubmit();
        }
      });

      chatForm.addEventListener('submit', async function (ev) {
        ev.preventDefault();
        if (!activeRole) return;
        clearUnreadBadge();
        if (uploadingCount > 0) {
          showFeedback(chatFeedback, 'Wait for image upload to finish before sending.', true);
          return;
        }
        var role = activeRole;
        var text = chatInput.value.trim();
        var attsToSend = pendingAttachments.slice();
        if (!text && !attsToSend.length) return;
        clearFeedback(chatFeedback);
        if (chatSendBtn) {
          chatSendBtn.disabled = true;
        }
        var currentData = lastDataByRole[role] || { messages: [] };
        var title = currentData.title || (chatTitle ? chatTitle.textContent : role) || role;
        var pending = {
          text: text,
          attachments: attsToSend,
          matchToken: text || (attsToSend.length ? attsToSend[0].name : ''),
          startedAt: Date.now(),
          sending: true,
          seenRunning: false,
          prevAssistantCount: countAssistantMessages(currentData.messages),
          prevTotalCount: (currentData.messages || []).length
        };
        pendingByRole[role] = pending;
        setChatStatusBadge('sending', 'sending', pending.startedAt);
        renderMessages(currentData.messages || [], {
          forceScroll: true,
          pending: pending,
          running: true,
          title: title
        });

        try {
          var payload = { message: text };
          if (attsToSend.length) {
            payload.attachments = attsToSend.map(function (a) {
              return { name: a.name, original_name: a.original_name };
            });
          }
          await postJson('/api/chat/' + encodeURIComponent(role), payload);
          chatInput.value = '';
          pendingAttachments = [];
          renderAttachmentTray();
          pending.sending = false;
          setChatStatusBadge('working', 'working', pending.startedAt);
          renderMessages(currentData.messages || [], {
            forceScroll: true,
            pending: pending,
            running: true,
            title: title
          });
          schedulePoll(role, 1200);
        } catch (err) {
          delete pendingByRole[role];
          showFeedback(chatFeedback, err.message, true);
          loadChat(role, true);
        } finally {
          if (chatSendBtn) {
            chatSendBtn.disabled = false;
          }
        }
      });
    }

    if (activeRole) {
      loadChat(activeRole, false);
      pollChatSummary();
    }
  }
})();
